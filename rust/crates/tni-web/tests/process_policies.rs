use axum::body::Body;
use axum::http::{header, Request, StatusCode};
use http_body_util::BodyExt;
use tni_core::application::extraction_jobs::sha256_hex;
use tni_core::{AppRuntime, WebSettings};
use tni_web::app;
use tower::ServiceExt;

fn minimal_pdf() -> Vec<u8> {
    let mut bytes = b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n".to_vec();
    bytes.extend_from_slice(b"1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n");
    bytes
}

async fn runtime_ready(password: &str) -> (AppRuntime, tempfile::TempDir) {
    let dir = tempfile::tempdir().expect("tempdir");
    let mut settings = WebSettings::default();
    settings.local_password = password.into();
    settings.sqlite_db_path = dir.path().join("process.db");
    settings.asset_version = "testassets".into();
    settings.extraction_jobs_inline_enabled = true;
    settings.artifact_dir = dir.path().join("artifacts").display().to_string();
    let runtime = AppRuntime::from_settings(settings).await.expect("sqlite");
    (runtime, dir)
}

fn cookie_value(set_cookie: &str, name: &str) -> Option<String> {
    set_cookie.strip_prefix(&format!("{name}=")).map(|rest| {
        rest.split(';').next().unwrap_or("").to_string()
    })
}

async fn login_session(router: &axum::Router, password: &str) -> String {
    let sign_in = router
        .clone()
        .oneshot(
            Request::builder()
                .uri("/")
                .header(header::HOST, "127.0.0.1")
                .header(header::ACCEPT, "text/html")
                .body(Body::empty())
                .unwrap(),
        )
        .await
        .unwrap();
    let login_csrf = sign_in
        .headers()
        .get_all(header::SET_COOKIE)
        .iter()
        .find_map(|v| cookie_value(v.to_str().ok()?, "coi_login_csrf"))
        .expect("login csrf");

    let login = router
        .clone()
        .oneshot(
            Request::builder()
                .method("POST")
                .uri("/auth/local-login")
                .header(header::HOST, "127.0.0.1")
                .header(header::CONTENT_TYPE, "application/x-www-form-urlencoded")
                .header(header::COOKIE, format!("coi_login_csrf={login_csrf}"))
                .body(Body::from(format!(
                    "_csrf={login_csrf}&password={password}&next=%2Fpolicies%2Fprocess"
                )))
                .unwrap(),
        )
        .await
        .unwrap();
    login
        .headers()
        .get_all(header::SET_COOKIE)
        .iter()
        .find_map(|v| cookie_value(v.to_str().ok()?, "coi_session"))
        .expect("session")
}

async fn session_csrf(router: &axum::Router, session: &str) -> String {
    let page = router
        .clone()
        .oneshot(
            Request::builder()
                .uri("/policies/process")
                .header(header::HOST, "127.0.0.1")
                .header(header::ACCEPT, "text/html")
                .header(header::COOKIE, format!("coi_session={session}"))
                .body(Body::empty())
                .unwrap(),
        )
        .await
        .unwrap();
    let body = page.into_body().collect().await.unwrap().to_bytes();
    let html = std::str::from_utf8(&body).unwrap();
    let marker = "name=\"csrf-token\" content=\"";
    let start = html.find(marker).expect("csrf meta") + marker.len();
    let end = html[start..].find('"').expect("csrf end") + start;
    html[start..end].to_string()
}

fn multipart_body(csrf: &str, idempotency_key: &str, filename: &str, pdf: &[u8]) -> Vec<u8> {
    let mut body = Vec::new();
    body.extend_from_slice(
        format!(
            "--bound\r\nContent-Disposition: form-data; name=\"_csrf\"\r\n\r\n{csrf}\r\n\
             --bound\r\nContent-Disposition: form-data; name=\"idempotency_key\"\r\n\r\n{idempotency_key}\r\n\
             --bound\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{filename}\"\r\n\
             Content-Type: application/pdf\r\n\r\n"
        )
        .as_bytes(),
    );
    body.extend_from_slice(pdf);
    body.extend_from_slice(b"\r\n--bound--\r\n");
    body
}

#[tokio::test]
async fn anonymous_process_policies_redirects_to_login() {
    let runtime = AppRuntime::for_tests(WebSettings::default());
    let response = app(runtime)
        .oneshot(
            Request::builder()
                .uri("/policies/process")
                .header(header::HOST, "127.0.0.1")
                .header(header::ACCEPT, "text/html")
                .body(Body::empty())
                .unwrap(),
        )
        .await
        .unwrap();
    assert!(
        response.status() == StatusCode::SEE_OTHER || response.status() == StatusCode::FOUND,
        "status={}",
        response.status()
    );
}

#[tokio::test]
async fn seeded_job_appears_on_page_and_queue_fragment() {
    let (runtime, _dir) = runtime_ready("dev-pass").await;
    let user_id = runtime
        .app_users()
        .unwrap()
        .upsert_local_admin("local-admin@localhost")
        .await
        .unwrap();
    let pdf = minimal_pdf();
    let sha = sha256_hex(&pdf);
    runtime
        .extraction_jobs()
        .unwrap()
        .create_process_pdf_job(
            user_id,
            &pdf,
            Some("seeded.pdf"),
            Some("application/pdf"),
            &sha,
            "seed-key",
            None,
            false,
        )
        .await
        .unwrap();

    let router = app(runtime);
    let session = login_session(&router, "dev-pass").await;

    let page = router
        .clone()
        .oneshot(
            Request::builder()
                .uri("/policies/process")
                .header(header::HOST, "127.0.0.1")
                .header(header::ACCEPT, "text/html")
                .header(header::COOKIE, format!("coi_session={session}"))
                .body(Body::empty())
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(page.status(), StatusCode::OK);
    let html = String::from_utf8(page.into_body().collect().await.unwrap().to_bytes().to_vec())
        .unwrap();
    assert!(html.contains("seeded.pdf"));
    assert!(html.contains("Queued") || html.contains("queued"));
    assert!(html.contains("Start Extraction"));
    assert!(html.contains("id=\"process-policies-queue\""));

    let poll = router
        .oneshot(
            Request::builder()
                .uri("/policies/process/queue/status")
                .header(header::HOST, "127.0.0.1")
                .header(header::COOKIE, format!("coi_session={session}"))
                .header("HX-Request", "true")
                .header("HX-Target", "process-policies-queue-inflight")
                .body(Body::empty())
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(poll.status(), StatusCode::OK);
    let poll_html =
        String::from_utf8(poll.into_body().collect().await.unwrap().to_bytes().to_vec()).unwrap();
    assert!(poll_html.contains("seeded.pdf"));
    assert!(poll_html.contains("id=\"process-policies-queue-inflight\""));
}

#[tokio::test]
async fn multipart_upload_inline_fail_closed_without_fake_provider() {
    let (runtime, _dir) = runtime_ready("dev-pass").await;
    assert!(!runtime.settings.extraction_fake_provider_enabled);
    let router = app(runtime);
    let session = login_session(&router, "dev-pass").await;
    let csrf = session_csrf(&router, &session).await;
    let pdf = minimal_pdf();
    let body = multipart_body(
        &csrf,
        "upload-1",
        "batch.pdf",
        &pdf,
    );

    let response = router
        .clone()
        .oneshot(
            Request::builder()
                .method("POST")
                .uri("/policies/process/uploads")
                .header(header::HOST, "127.0.0.1")
                .header(header::COOKIE, format!("coi_session={session}"))
                .header(
                    header::CONTENT_TYPE,
                    "multipart/form-data; boundary=bound",
                )
                .body(Body::from(body))
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(response.status(), StatusCode::SEE_OTHER);
    let location = response
        .headers()
        .get(header::LOCATION)
        .and_then(|v| v.to_str().ok())
        .unwrap_or("");
    assert!(location.contains("uploaded=1"), "location={location}");

    let page = router
        .clone()
        .oneshot(
            Request::builder()
                .uri("/policies/process")
                .header(header::HOST, "127.0.0.1")
                .header(header::ACCEPT, "text/html")
                .header(header::COOKIE, format!("coi_session={session}"))
                .body(Body::empty())
                .unwrap(),
        )
        .await
        .unwrap();
    let html = String::from_utf8(page.into_body().collect().await.unwrap().to_bytes().to_vec())
        .unwrap();
    assert!(html.contains("batch.pdf"));
    assert!(
        html.contains("Failed") || html.contains("failed"),
        "expected failed status in queue, got: {html}"
    );
    assert!(
        html.contains("provider.not_ported")
            || html.contains("Extraction provider is not available"),
        "expected honest provider.not_ported detail"
    );

    let poll = router
        .oneshot(
            Request::builder()
                .uri("/policies/process/queue/status")
                .header(header::HOST, "127.0.0.1")
                .header(header::ACCEPT, "text/html")
                .header("HX-Request", "true")
                .header(header::COOKIE, format!("coi_session={session}"))
                .body(Body::empty())
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(poll.status(), StatusCode::OK);
    let poll_html =
        String::from_utf8(poll.into_body().collect().await.unwrap().to_bytes().to_vec()).unwrap();
    assert!(poll_html.contains("batch.pdf"));
    assert!(poll_html.contains("Failed") || poll_html.contains("failed"));
}

#[tokio::test]
async fn multipart_upload_fake_provider_reaches_ready_to_review() {
    let dir = tempfile::tempdir().unwrap();
    let mut settings = WebSettings::default();
    settings.local_password = "dev-pass".into();
    settings.sqlite_db_path = dir.path().join("fake.db");
    settings.asset_version = "testassets".into();
    settings.extraction_jobs_inline_enabled = true;
    settings.extraction_fake_provider_enabled = true;
    settings.artifact_dir = dir.path().join("artifacts").display().to_string();
    let runtime = AppRuntime::from_settings(settings).await.unwrap();
    let router = app(runtime);
    let session = login_session(&router, "dev-pass").await;
    let csrf = session_csrf(&router, &session).await;
    let pdf = minimal_pdf();
    let body = multipart_body(&csrf, "upload-fake", "fake.pdf", &pdf);

    let response = router
        .clone()
        .oneshot(
            Request::builder()
                .method("POST")
                .uri("/policies/process/uploads")
                .header(header::HOST, "127.0.0.1")
                .header(header::COOKIE, format!("coi_session={session}"))
                .header(
                    header::CONTENT_TYPE,
                    "multipart/form-data; boundary=bound",
                )
                .body(Body::from(body))
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(response.status(), StatusCode::SEE_OTHER);

    let page = router
        .oneshot(
            Request::builder()
                .uri("/policies/process")
                .header(header::HOST, "127.0.0.1")
                .header(header::ACCEPT, "text/html")
                .header(header::COOKIE, format!("coi_session={session}"))
                .body(Body::empty())
                .unwrap(),
        )
        .await
        .unwrap();
    let html = String::from_utf8(page.into_body().collect().await.unwrap().to_bytes().to_vec())
        .unwrap();
    assert!(html.contains("fake.pdf"));
    assert!(
        html.contains("Ready to review"),
        "fake provider should leave reviewing/succeeded without inventing PASS"
    );
    assert!(!html.contains("provider.not_ported"));
}

#[tokio::test]
async fn upload_without_storage_fails_honestly() {
    let dir = tempfile::tempdir().unwrap();
    let mut settings = WebSettings::default();
    settings.local_password = "dev-pass".into();
    settings.sqlite_db_path = dir.path().join("no-store.db");
    settings.extraction_jobs_inline_enabled = true;
    settings.artifact_dir.clear();
    let runtime = AppRuntime::from_settings(settings).await.unwrap();
    let router = app(runtime);
    let session = login_session(&router, "dev-pass").await;
    let csrf = session_csrf(&router, &session).await;
    let pdf = minimal_pdf();
    let body = multipart_body(&csrf, "k", "x.pdf", &pdf);
    let response = router
        .oneshot(
            Request::builder()
                .method("POST")
                .uri("/policies/process/uploads")
                .header(header::HOST, "127.0.0.1")
                .header(header::COOKIE, format!("coi_session={session}"))
                .header(
                    header::CONTENT_TYPE,
                    "multipart/form-data; boundary=bound",
                )
                .body(Body::from(body))
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(response.status(), StatusCode::SERVICE_UNAVAILABLE);
    let json: serde_json::Value =
        serde_json::from_slice(&response.into_body().collect().await.unwrap().to_bytes())
            .unwrap();
    assert_eq!(json["error_code"], "artifact.storage_unavailable");
}

#[tokio::test]
async fn upload_requires_csrf() {
    let (runtime, _dir) = runtime_ready("dev-pass").await;
    let router = app(runtime);
    let session = login_session(&router, "dev-pass").await;
    let denied = router
        .oneshot(
            Request::builder()
                .method("POST")
                .uri("/policies/process/uploads")
                .header(header::HOST, "127.0.0.1")
                .header(header::CONTENT_TYPE, "application/x-www-form-urlencoded")
                .header(header::COOKIE, format!("coi_session={session}"))
                .body(Body::from("idempotency_key=abc"))
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(denied.status(), StatusCode::FORBIDDEN);
}
