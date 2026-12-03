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
    settings.sqlite_db_path = dir.path().join("shell.db");
    settings.asset_version = "testassets".into();
    let runtime = AppRuntime::from_settings(settings).await.expect("sqlite");
    (runtime, dir)
}

fn cookie_value(set_cookie: &str, name: &str) -> Option<String> {
    set_cookie.strip_prefix(&format!("{name}=")).map(|rest| {
        rest.split(';').next().unwrap_or("").to_string()
    })
}

#[tokio::test]
async fn serves_shared_static_css_js_and_htmx() {
    let runtime = AppRuntime::for_tests(WebSettings::default());
    let router = app(runtime);

    for path in [
        "/static/css/tokens.css",
        "/static/css/shell.css",
        "/static/css/auth.css",
        "/static/js/app.js",
        "/static/vendor/htmx/htmx-4.0.0.min.js",
        "/static/brand/logo.png",
    ] {
        let response = router
            .clone()
            .oneshot(
                Request::builder()
                    .uri(path)
                    .header(header::HOST, "127.0.0.1")
                    .body(Body::empty())
                    .unwrap(),
            )
            .await
            .unwrap();
        assert_eq!(response.status(), StatusCode::OK, "failed for {path}");
        assert!(response.headers().contains_key(header::CACHE_CONTROL));
        let bytes = response.into_body().collect().await.unwrap().to_bytes();
        assert!(!bytes.is_empty(), "empty body for {path}");
    }
}

#[tokio::test]
async fn dashboard_shell_loads_assets_and_nav_after_login() {
    let (runtime, _dir) = runtime_with_password("dev-pass").await;
    let router = app(runtime);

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
    let html = sign_in.into_body().collect().await.unwrap().to_bytes();
    let sign_html = std::str::from_utf8(&html).unwrap();
    assert!(sign_html.contains("/static/css/auth.css?v=testassets"));
    assert!(sign_html.contains("/static/brand/logo.png"));

    // Re-fetch cookies from a fresh sign-in for login.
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
        .find_map(|v| cookie_value(v.to_str().ok()?, "coi_session"))
        .expect("session");

    let dashboard = router
        .oneshot(
            Request::builder()
                .uri("/dashboard")
                .header(header::HOST, "127.0.0.1")
                .header(header::ACCEPT, "text/html")
                .header(header::COOKIE, format!("coi_session={session}"))
                .body(Body::empty())
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(dashboard.status(), StatusCode::OK);
    let body = dashboard.into_body().collect().await.unwrap().to_bytes();
    let html = std::str::from_utf8(&body).unwrap();
    assert!(html.contains("class=\"shell\""));
    assert!(html.contains("id=\"shell-nav\""));
    assert!(html.contains("id=\"main-content\""));
    assert!(html.contains("meta name=\"csrf-token\""));
    assert!(html.contains("/static/css/shell.css?v=testassets"));
    assert!(html.contains("/static/vendor/htmx/htmx-4.0.0.min.js"));
    assert!(html.contains("/static/js/app.js?v=testassets"));
    assert!(html.contains("aria-label=\"Dashboard\""));
    assert!(html.contains("Process Policies"));
    assert!(html.contains("local-admin@localhost"));
}
