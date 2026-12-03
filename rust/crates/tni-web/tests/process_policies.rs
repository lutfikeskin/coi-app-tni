use axum::body::Body;
use axum::http::{header, Request, StatusCode};
use http_body_util::BodyExt;
use tni_core::{AppRuntime, WebSettings};
use tni_web::app;
use tower::ServiceExt;

async fn runtime_with_password(password: &str) -> (AppRuntime, tempfile::TempDir) {
    let dir = tempfile::tempdir().expect("tempdir");
    let mut settings = WebSettings::default();
    settings.local_password = password.into();
    settings.sqlite_db_path = dir.path().join("process.db");
    settings.asset_version = "testassets".into();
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
    let location = response
        .headers()
        .get(header::LOCATION)
        .and_then(|v| v.to_str().ok())
        .unwrap_or("");
    assert!(location.contains("next="));
}

#[tokio::test]
async fn authenticated_process_policies_page_is_empty_degraded() {
    let (runtime, _dir) = runtime_with_password("dev-pass").await;
    let router = app(runtime);
    let session = login_session(&router, "dev-pass").await;

    let response = router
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
    assert_eq!(response.status(), StatusCode::OK);
    let body = response.into_body().collect().await.unwrap().to_bytes();
    let html = std::str::from_utf8(&body).unwrap();
    assert!(html.contains("id=\"process-policies-upload\""));
    assert!(html.contains("id=\"process-policies-queue\""));
    assert!(html.contains("id=\"process-policies-stepper\""));
    assert!(html.contains("No extraction runs yet"));
    assert!(html.contains("Waiting for uploads"));
    assert!(html.contains("Enter a policy manually"));
    assert!(html.contains("Durable web upload is disabled") || html.contains("not ported"));
    assert!(html.contains("/static/css/process-policies.css?v=testassets"));
    assert!(html.contains("meta name=\"csrf-token\""));
    assert!(html.contains("aria-current=\"page\""));
    assert!(!html.contains("Start Extraction"));
}

#[tokio::test]
async fn queue_status_fragment_contract() {
    let (runtime, _dir) = runtime_with_password("dev-pass").await;
    let router = app(runtime);
    let session = login_session(&router, "dev-pass").await;

    let poll = router
        .clone()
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
    let poll_html = String::from_utf8(
        poll.into_body().collect().await.unwrap().to_bytes().to_vec(),
    )
    .unwrap();
    assert!(poll_html.contains("id=\"process-policies-queue-inflight\""));
    assert!(!poll_html.contains("<section id=\"process-policies-queue\""));
    assert!(!poll_html.contains("process-policies-stepper"));

    let full = router
        .oneshot(
            Request::builder()
                .uri("/policies/process/queue/status")
                .header(header::HOST, "127.0.0.1")
                .header(header::COOKIE, format!("coi_session={session}"))
                .header("HX-Request", "true")
                .header("HX-Target", "#process-policies-queue")
                .body(Body::empty())
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(full.status(), StatusCode::OK);
    let full_html = String::from_utf8(
        full.into_body().collect().await.unwrap().to_bytes().to_vec(),
    )
    .unwrap();
    assert!(full_html.contains("id=\"process-policies-queue\""));
    assert!(full_html.contains("process-policies-stepper"));
}

#[tokio::test]
async fn upload_requires_csrf_and_rejects_honestly() {
    let (runtime, _dir) = runtime_with_password("dev-pass").await;
    let router = app(runtime);
    let session = login_session(&router, "dev-pass").await;
    let csrf = session_csrf(&router, &session).await;

    let no_csrf = router
        .clone()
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
    assert_eq!(no_csrf.status(), StatusCode::FORBIDDEN);

    let rejected = router
        .oneshot(
            Request::builder()
                .method("POST")
                .uri("/policies/process/uploads")
                .header(header::HOST, "127.0.0.1")
                .header(header::CONTENT_TYPE, "application/x-www-form-urlencoded")
                .header(header::COOKIE, format!("coi_session={session}"))
                .header("X-CSRF-Token", &csrf)
                .body(Body::from("idempotency_key=abc"))
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(rejected.status(), StatusCode::NOT_FOUND);
    let body = rejected.into_body().collect().await.unwrap().to_bytes();
    let json: serde_json::Value = serde_json::from_slice(&body).unwrap();
    assert_eq!(json["error_code"], "extraction.not_ported");
}
