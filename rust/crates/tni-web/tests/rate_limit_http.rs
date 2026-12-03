use axum::body::Body;
use axum::http::{Request, StatusCode};
use http_body_util::BodyExt;
use tempfile::TempDir;
use tni_core::{AppRuntime, WebSettings};
use tni_web::app;
use tower::ServiceExt;

async fn runtime_with_tight_mutation_limit() -> (AppRuntime, TempDir) {
    let dir = TempDir::new().expect("tempdir");
    let mut settings = WebSettings::default();
    settings.sqlite_db_path = dir.path().join("rate.db");
    settings.local_password = "development-secret".into();
    settings.mutation_rate_limit = 1;
    settings.auth_rate_limit = 100;
    settings.allowed_hosts = vec!["127.0.0.1".into(), "localhost".into(), "testserver".into()];
    let runtime = AppRuntime::from_settings(settings)
        .await
        .expect("sqlite runtime");
    (runtime, dir)
}

#[tokio::test]
async fn second_mutation_is_rate_limited() {
    let (runtime, _dir) = runtime_with_tight_mutation_limit().await;
    let app = app(runtime);

    let first = app
        .clone()
        .oneshot(
            Request::builder()
                .method("POST")
                .uri("/auth/local-login")
                .header("content-type", "application/x-www-form-urlencoded")
                .header("host", "127.0.0.1:8081")
                .body(Body::from("_csrf=x&password=nope"))
                .unwrap(),
        )
        .await
        .unwrap();
    assert_ne!(first.status(), StatusCode::TOO_MANY_REQUESTS);
    assert!(first.headers().contains_key("x-ratelimit-limit"));

    let second = app
        .oneshot(
            Request::builder()
                .method("POST")
                .uri("/auth/local-login")
                .header("content-type", "application/x-www-form-urlencoded")
                .header("host", "127.0.0.1:8081")
                .body(Body::from("_csrf=x&password=nope"))
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(second.status(), StatusCode::TOO_MANY_REQUESTS);
    assert!(second.headers().contains_key("retry-after"));
    assert_eq!(
        second
            .headers()
            .get("x-ratelimit-remaining")
            .and_then(|v| v.to_str().ok()),
        Some("0")
    );
    let bytes = second.into_body().collect().await.unwrap().to_bytes();
    let body = String::from_utf8_lossy(&bytes);
    assert!(body.contains("rate_limit.exceeded"));
}
