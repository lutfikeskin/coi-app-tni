use tempfile::TempDir;
use tni_core::{AppRuntime, WebSettings};

async fn runtime() -> (AppRuntime, TempDir) {
    let dir = TempDir::new().unwrap();
    let mut settings = WebSettings::default();
    settings.sqlite_db_path = dir.path().join("auth_attempts.db");
    let runtime = AppRuntime::from_settings(settings).await.expect("sqlite");
    (runtime, dir)
}

#[tokio::test]
async fn create_and_consume_once() {
    let (runtime, _dir) = runtime().await;
    let created = runtime.web_auth_attempts().unwrap().create("/dashboard", 10).await.unwrap();
    let consumed = runtime.web_auth_attempts().unwrap().consume(Some(&created.state), Some(&created.browser_binding)).await.unwrap().expect("consumed");
    assert_eq!(consumed.code_verifier, created.code_verifier);
    assert!(runtime.web_auth_attempts().unwrap().consume(Some(&created.state), Some(&created.browser_binding)).await.unwrap().is_none());
}

#[tokio::test]
async fn wrong_binding_rejected() {
    let (runtime, _dir) = runtime().await;
    let created = runtime.web_auth_attempts().unwrap().create("/x", 10).await.unwrap();
    assert!(runtime.web_auth_attempts().unwrap().consume(Some(&created.state), Some("bad")).await.unwrap().is_none());
}
