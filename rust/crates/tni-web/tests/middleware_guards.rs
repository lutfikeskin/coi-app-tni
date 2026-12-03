use axum::body::Body;
use axum::http::{header, Request, StatusCode};
use http_body_util::BodyExt;
use tni_core::{AppRuntime, WebSettings};
use tni_web::app;
use tower::ServiceExt;

async fn authed_runtime() -> (AppRuntime, tempfile::TempDir, String, String) {
    let dir = tempfile::tempdir().expect("tempdir");
    let mut settings = WebSettings::default();
    settings.local_password = "dev-pass".into();
    settings.max_request_bytes = 1024;
    settings.sqlite_db_path = dir.path().join("guards.db");
    let runtime = AppRuntime::from_settings(settings).await.expect("sqlite");
    let router = app(runtime.clone());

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
        .find_map(|v| {
            let s = v.to_str().ok()?;
            s.strip_prefix("coi_login_csrf=")
                .map(|rest| rest.split(';').next().unwrap().to_string())
        })
        .expect("login csrf");

    let login = router
        .oneshot(
            Request::builder()
                .method("POST")
                .uri("/auth/local-login")
                .header(header::HOST, "127.0.0.1")
                .header(header::CONTENT_TYPE, "application/x-www-form-urlencoded")
                .header(header::COOKIE, format!("coi_login_csrf={login_csrf}"))
                .body(Body::from(format!(
                    "_csrf={login_csrf}&password=dev-pass&next=%2Fdashboard"
                )))
                .unwrap(),
        )
        .await
        .unwrap();
    let session = login
        .headers()
        .get_all(header::SET_COOKIE)
        .iter()
        .find_map(|v| {
            let s = v.to_str().ok()?;
            s.strip_prefix("coi_session=")
                .map(|rest| rest.split(';').next().unwrap().to_string())
        })
        .expect("session");
    let raw = session.clone();
    let resolved = runtime
        .web_sessions()
        .unwrap()
        .resolve(&raw, None, false)
        .await
        .unwrap()
        .expect("resolved");
    (runtime, dir, session, resolved.csrf_token)
}

#[tokio::test]
async fn rejects_untrusted_host() {
    let runtime = AppRuntime::for_tests(WebSettings::default());
    let response = app(runtime)
        .oneshot(
            Request::builder()
                .uri("/health/live")
                .header(header::HOST, "evil.example")
                .body(Body::empty())
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(response.status(), StatusCode::BAD_REQUEST);
    let body = response.into_body().collect().await.unwrap().to_bytes();
    assert_eq!(std::str::from_utf8(&body).unwrap(), "Invalid host header");
}

#[tokio::test]
async fn rejects_oversize_content_length() {
    let mut settings = WebSettings::default();
    settings.max_request_bytes = 128;
    let runtime = AppRuntime::for_tests(settings);
    let response = app(runtime)
        .oneshot(
            Request::builder()
                .method("POST")
                .uri("/auth/logout")
                .header(header::HOST, "127.0.0.1")
                .header(header::CONTENT_TYPE, "application/json")
                .header(header::CONTENT_LENGTH, "9999")
                .body(Body::from(vec![0u8; 16]))
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(response.status(), StatusCode::PAYLOAD_TOO_LARGE);
    let body = response.into_body().collect().await.unwrap().to_bytes();
    let text = std::str::from_utf8(&body).unwrap();
    assert!(text.contains("payload.too_large"));
}

#[tokio::test]
async fn multipart_csrf_success_and_failure() {
    let (runtime, _dir, session, csrf) = authed_runtime().await;
    let router = app(runtime);

    let good = format!(
        "--bound\r\nContent-Disposition: form-data; name=\"_csrf\"\r\n\r\n{csrf}\r\n--bound--\r\n"
    );
    let ok = router
        .oneshot(
            Request::builder()
                .method("POST")
                .uri("/auth/logout")
                .header(header::HOST, "127.0.0.1")
                .header(header::COOKIE, format!("coi_session={session}"))
                .header(header::ACCEPT, "text/html")
                .header(
                    header::CONTENT_TYPE,
                    "multipart/form-data; boundary=bound",
                )
                .body(Body::from(good))
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(ok.status(), StatusCode::SEE_OTHER);

    // Fresh login for failure case.
    let (runtime, _dir, session, _csrf) = authed_runtime().await;
    let router = app(runtime);
    let bad = "--bound\r\nContent-Disposition: form-data; name=\"_csrf\"\r\n\r\nwrong-token\r\n--bound--\r\n";
    let denied = router
        .oneshot(
            Request::builder()
                .method("POST")
                .uri("/auth/logout")
                .header(header::HOST, "127.0.0.1")
                .header(header::COOKIE, format!("coi_session={session}"))
                .header(
                    header::CONTENT_TYPE,
                    "multipart/form-data; boundary=bound",
                )
                .body(Body::from(bad))
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(denied.status(), StatusCode::FORBIDDEN);
    let body = denied.into_body().collect().await.unwrap().to_bytes();
    assert!(std::str::from_utf8(&body).unwrap().contains("csrf.invalid"));
}
