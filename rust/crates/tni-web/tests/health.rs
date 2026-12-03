use axum::body::Body;
use axum::http::{header, Request, StatusCode};
use http_body_util::BodyExt;
use tni_core::{AppRuntime, WebSettings};
use tni_web::app;
use tower::ServiceExt;

#[tokio::test]
async fn live_returns_ok() {
    let runtime = AppRuntime::for_tests(WebSettings::default());
    let response = app(runtime)
        .oneshot(
            Request::builder()
                .uri("/health/live")
                .header(header::HOST, "127.0.0.1")
                .body(Body::empty())
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(response.status(), StatusCode::OK);
    let bytes = response.into_body().collect().await.unwrap().to_bytes();
    assert!(std::str::from_utf8(&bytes).unwrap().contains("\"ok\""));
}

#[tokio::test]
async fn ready_without_db_is_unavailable() {
    let runtime = AppRuntime::for_tests(WebSettings::default());
    let response = app(runtime)
        .oneshot(
            Request::builder()
                .uri("/health/ready")
                .header(header::HOST, "127.0.0.1")
                .body(Body::empty())
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(response.status(), StatusCode::SERVICE_UNAVAILABLE);
}

#[tokio::test]
async fn ready_with_sqlite_is_ok() {
    let dir = std::env::temp_dir().join(format!("tni-web-health-{}", std::process::id()));
    let _ = std::fs::create_dir_all(&dir);
    let db_path = dir.join("ready.db");
    let mut settings = WebSettings::default();
    settings.sqlite_db_path = db_path;
    let runtime = AppRuntime::from_settings(settings)
        .await
        .expect("sqlite connect");
    let response = app(runtime)
        .oneshot(
            Request::builder()
                .uri("/health/ready")
                .header(header::HOST, "127.0.0.1")
                .body(Body::empty())
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(response.status(), StatusCode::OK);
}
