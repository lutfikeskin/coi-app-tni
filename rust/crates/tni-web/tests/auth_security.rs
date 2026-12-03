use axum::body::Body;
use axum::http::{header, Request, StatusCode};
use http_body_util::BodyExt;
use tni_core::{AppRuntime, WebSettings};
use tni_web::app;
use tower::ServiceExt;

fn runtime_with_password(password: &str) -> AppRuntime {
    let mut settings = WebSettings::default();
    settings.local_password = password.to_string();
    AppRuntime::for_tests(settings)
}

fn set_cookie_values(response: &axum::http::Response<Body>) -> Vec<String> {
    response
        .headers()
        .get_all(header::SET_COOKIE)
        .iter()
        .filter_map(|v| v.to_str().ok().map(str::to_string))
        .collect()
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

#[tokio::test]
async fn live_includes_csp_headers() {
    let response = app(runtime_with_password("secret"))
        .oneshot(
            Request::builder()
                .uri("/health/live")
                .body(Body::empty())
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(response.status(), StatusCode::OK);
    let csp = response
        .headers()
        .get(header::CONTENT_SECURITY_POLICY)
        .and_then(|v| v.to_str().ok())
        .unwrap_or("");
    assert!(csp.contains("default-src 'self'"));
    assert!(csp.contains("frame-ancestors 'none'"));
    assert!(response.headers().contains_key("x-request-id"));
}

#[tokio::test]
async fn sign_in_page_sets_login_csrf() {
    let response = app(runtime_with_password("secret"))
        .oneshot(
            Request::builder()
                .uri("/")
                .header(header::ACCEPT, "text/html")
                .body(Body::empty())
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(response.status(), StatusCode::OK);
    let cookies = set_cookie_values(&response);
    assert!(cookies.iter().any(|c| c.starts_with("coi_login_csrf=")));
    let body = response.into_body().collect().await.unwrap().to_bytes();
    let html = std::str::from_utf8(&body).unwrap();
    assert!(html.contains("Sign in locally"));
    assert!(html.contains("name=\"_csrf\""));
}

#[tokio::test]
async fn local_login_then_dashboard_smoke() {
    let app = app(runtime_with_password("dev-pass"));

    let sign_in = app
        .clone()
        .oneshot(
            Request::builder()
                .uri("/")
                .header(header::ACCEPT, "text/html")
                .body(Body::empty())
                .unwrap(),
        )
        .await
        .unwrap();
    let cookies = set_cookie_values(&sign_in);
    let login_csrf = cookie_pair(&cookies, "coi_login_csrf").expect("login csrf cookie");
    let csrf_value = login_csrf.split('=').nth(1).unwrap().to_string();

    let body = format!(
        "_csrf={csrf_value}&password=dev-pass&next=%2Fdashboard"
    );
    let login = app
        .clone()
        .oneshot(
            Request::builder()
                .method("POST")
                .uri("/auth/local-login")
                .header(header::CONTENT_TYPE, "application/x-www-form-urlencoded")
                .header(header::COOKIE, &login_csrf)
                .header(header::ACCEPT, "text/html")
                .body(Body::from(body))
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(login.status(), StatusCode::SEE_OTHER);
    let login_cookies = set_cookie_values(&login);
    let session = cookie_pair(&login_cookies, "coi_session").expect("session cookie");

    let dashboard = app
        .oneshot(
            Request::builder()
                .uri("/dashboard")
                .header(header::ACCEPT, "text/html")
                .header(header::COOKIE, &session)
                .body(Body::empty())
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(dashboard.status(), StatusCode::OK);
    let html = dashboard.into_body().collect().await.unwrap().to_bytes();
    let html = std::str::from_utf8(&html).unwrap();
    assert!(html.contains("Dashboard"));
    assert!(html.contains("local-admin@localhost"));
    assert!(html.contains("csrf-token"));
}

#[tokio::test]
async fn mutation_without_session_is_unauthorized_json() {
    let response = app(runtime_with_password("secret"))
        .oneshot(
            Request::builder()
                .method("POST")
                .uri("/auth/logout")
                .header(header::CONTENT_TYPE, "application/json")
                .body(Body::empty())
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(response.status(), StatusCode::UNAUTHORIZED);
    let body = response.into_body().collect().await.unwrap().to_bytes();
    let text = std::str::from_utf8(&body).unwrap();
    assert!(text.contains("auth.unauthorized"));
}

#[tokio::test]
async fn mutation_rejects_invalid_csrf_header() {
    let app = app(runtime_with_password("dev-pass"));
    let sign_in = app
        .clone()
        .oneshot(
            Request::builder()
                .uri("/")
                .header(header::ACCEPT, "text/html")
                .body(Body::empty())
                .unwrap(),
        )
        .await
        .unwrap();
    let cookies = set_cookie_values(&sign_in);
    let login_csrf = cookie_pair(&cookies, "coi_login_csrf").unwrap();
    let csrf_value = login_csrf.split('=').nth(1).unwrap().to_string();
    let login = app
        .clone()
        .oneshot(
            Request::builder()
                .method("POST")
                .uri("/auth/local-login")
                .header(header::CONTENT_TYPE, "application/x-www-form-urlencoded")
                .header(header::COOKIE, &login_csrf)
                .body(Body::from(format!(
                    "_csrf={csrf_value}&password=dev-pass&next=%2Fdashboard"
                )))
                .unwrap(),
        )
        .await
        .unwrap();
    let session = cookie_pair(&set_cookie_values(&login), "coi_session").unwrap();

    let response = app
        .oneshot(
            Request::builder()
                .method("POST")
                .uri("/auth/logout")
                .header(header::COOKIE, &session)
                .header("x-csrf-token", "not-the-token")
                .header(header::CONTENT_TYPE, "application/json")
                .body(Body::empty())
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(response.status(), StatusCode::FORBIDDEN);
    let body = response.into_body().collect().await.unwrap().to_bytes();
    assert!(std::str::from_utf8(&body).unwrap().contains("csrf.invalid"));
}
