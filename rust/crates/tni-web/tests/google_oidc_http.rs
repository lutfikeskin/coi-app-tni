use axum::body::Body;
use axum::http::{header, Request, StatusCode};
use http_body_util::BodyExt;
use tempfile::TempDir;
use tni_core::{AppRuntime, WebSettings};
use tni_web::security::google_oidc::{FakeGoogleTokenExchanger, GoogleIdentity, GoogleTokenExchanger};
use tni_web::{app, app_with_google_exchanger};
use tower::ServiceExt;

async fn runtime_google_ready() -> (AppRuntime, TempDir) {
    let dir = TempDir::new().expect("tempdir");
    let mut settings = WebSettings::default();
    settings.sqlite_db_path = dir.path().join("oidc.db");
    settings.local_password = "dev-secret".into();
    settings.google_client_id = "test-client".into();
    settings.google_client_secret = "test-secret".into();
    settings.google_redirect_uri = "http://127.0.0.1:8081/auth/callback".into();
    settings.admin_emails = vec!["admin@example.com".into()];
    settings.auto_approved_domains = vec!["approved.example".into()];
    settings.allowed_hosts = vec!["127.0.0.1".into(), "localhost".into(), "testserver".into()];
    settings.auth_rate_limit = 100;
    let runtime = AppRuntime::from_settings(settings)
        .await
        .expect("sqlite runtime");
    (runtime, dir)
}

fn cookie_pair(set_cookies: &[String], name: &str) -> Option<String> {
    for cookie in set_cookies {
        if let Some(rest) = cookie.strip_prefix(&format!("{name}=")) {
            let value = rest.split(';').next()?.to_string();
            if !value.is_empty() {
                return Some(format!("{name}={value}"));
            }
        }
    }
    None
}


fn query_param(location: &str, name: &str) -> Option<String> {
    let query = location.split_once('?')?.1;
    for pair in query.split('&') {
        let mut parts = pair.splitn(2, '=');
        let key = parts.next()?;
        let value = parts.next().unwrap_or("");
        if key == name {
            return Some(value.to_string());
        }
    }
    None
}

fn set_cookies(response: &axum::http::Response<Body>) -> Vec<String> {
    response
        .headers()
        .get_all(header::SET_COOKIE)
        .iter()
        .filter_map(|v| v.to_str().ok().map(str::to_string))
        .collect()
}

#[tokio::test]
async fn sign_in_shows_google_when_configured() {
    let (runtime, _dir) = runtime_google_ready().await;
    let response = app(runtime)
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
    assert_eq!(response.status(), StatusCode::OK);
    let bytes = response.into_body().collect().await.unwrap().to_bytes();
    let body = String::from_utf8_lossy(&bytes);
    assert!(body.contains("/auth/login"));
    assert!(body.contains("Login with Google"));
}

#[tokio::test]
async fn google_login_redirects_with_pkce_cookie() {
    let (runtime, _dir) = runtime_google_ready().await;
    let response = app(runtime)
        .oneshot(
            Request::builder()
                .uri("/auth/login?next=/dashboard")
                .header(header::HOST, "127.0.0.1")
                .body(Body::empty())
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(response.status(), StatusCode::FOUND);
    let location = response
        .headers()
        .get(header::LOCATION)
        .and_then(|v| v.to_str().ok())
        .unwrap_or("");
    assert!(location.contains("accounts.google.com"));
    assert!(location.contains("code_challenge="));
    assert!(location.contains("state="));
    assert!(location.contains("nonce="));
    let cookies = set_cookies(&response);
    assert!(cookies.iter().any(|c| c.starts_with("coi_auth_attempt=")));
    assert!(cookies.iter().any(|c| c.contains("Path=/auth/callback")));
}

#[tokio::test]
async fn google_callback_establishes_session_with_fake_exchanger() {
    let (runtime, _dir) = runtime_google_ready().await;
    let fake = GoogleTokenExchanger::Fake(FakeGoogleTokenExchanger {
        identity: Some(GoogleIdentity {
            email: "admin@example.com".into(),
            name: "Admin".into(),
            subject: "sub-admin".into(),
            issuer: "https://accounts.google.com".into(),
            authenticated_at: None,
        }),
        error: None,
    });
    let app = app_with_google_exchanger(runtime, fake);

    let start = app
        .clone()
        .oneshot(
            Request::builder()
                .uri("/auth/login?next=/dashboard")
                .header(header::HOST, "127.0.0.1")
                .body(Body::empty())
                .unwrap(),
        )
        .await
        .unwrap();
    let location = start
        .headers()
        .get(header::LOCATION)
        .and_then(|v| v.to_str().ok())
        .unwrap()
        .to_string();
    let state = query_param(&location, "state").expect("state query");
    let attempt_cookie = cookie_pair(&set_cookies(&start), "coi_auth_attempt").expect("attempt cookie");

    let callback = app
        .oneshot(
            Request::builder()
                .uri(format!("/auth/callback?code=fake-code&state={state}"))
                .header(header::HOST, "127.0.0.1")
                .header(header::COOKIE, &attempt_cookie)
                .body(Body::empty())
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(callback.status(), StatusCode::SEE_OTHER);
    assert_eq!(
        callback
            .headers()
            .get(header::LOCATION)
            .and_then(|v| v.to_str().ok()),
        Some("/dashboard")
    );
    let cookies = set_cookies(&callback);
    assert!(cookies.iter().any(|c| c.starts_with("coi_session=")));
}

#[tokio::test]
async fn google_callback_pending_without_auto_approve() {
    let (runtime, _dir) = runtime_google_ready().await;
    let fake = GoogleTokenExchanger::Fake(FakeGoogleTokenExchanger {
        identity: Some(GoogleIdentity {
            email: "stranger@elsewhere.test".into(),
            name: "Stranger".into(),
            subject: "sub-stranger".into(),
            issuer: "https://accounts.google.com".into(),
            authenticated_at: None,
        }),
        error: None,
    });
    let app = app_with_google_exchanger(runtime, fake);
    let start = app
        .clone()
        .oneshot(
            Request::builder()
                .uri("/auth/login")
                .header(header::HOST, "127.0.0.1")
                .body(Body::empty())
                .unwrap(),
        )
        .await
        .unwrap();
    let location = start
        .headers()
        .get(header::LOCATION)
        .and_then(|v| v.to_str().ok())
        .unwrap()
        .to_string();
    let state = query_param(&location, "state").expect("state");
    let attempt_cookie = cookie_pair(&set_cookies(&start), "coi_auth_attempt").unwrap();
    let callback = app
        .oneshot(
            Request::builder()
                .uri(format!("/auth/callback?code=x&state={state}"))
                .header(header::HOST, "127.0.0.1")
                .header(header::COOKIE, attempt_cookie)
                .body(Body::empty())
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(callback.status(), StatusCode::ACCEPTED);
    let bytes = callback.into_body().collect().await.unwrap().to_bytes();
    let body = String::from_utf8_lossy(&bytes);
    assert!(body.contains("pending"));
    assert!(body.contains("stranger@elsewhere.test"));
}
