use axum::body::Body;
use axum::extract::ConnectInfo;
use axum::http::{header, Request, StatusCode};
use std::net::{IpAddr, Ipv4Addr, SocketAddr};
use tempfile::TempDir;
use tni_core::{AppRuntime, WebSettings};
use tni_web::app;
use tower::ServiceExt;

async fn runtime_with_proxy_allow(allow: &str, auth_limit: u32) -> (AppRuntime, TempDir) {
    let dir = TempDir::new().expect("tempdir");
    let mut settings = WebSettings::default();
    settings.sqlite_db_path = dir.path().join("ip.db");
    settings.local_password = "dev-secret".into();
    settings.forwarded_allow_ips = allow.into();
    settings.auth_rate_limit = auth_limit;
    settings.mutation_rate_limit = 100;
    settings.allowed_hosts = vec!["127.0.0.1".into(), "localhost".into(), "testserver".into()];
    let runtime = AppRuntime::from_settings(settings)
        .await
        .expect("sqlite runtime");
    (runtime, dir)
}

fn with_peer(mut request: Request<Body>, peer: IpAddr) -> Request<Body> {
    request.extensions_mut().insert(ConnectInfo(SocketAddr::new(peer, 443)));
    request
}

#[tokio::test]
async fn spoofed_xff_from_untrusted_peer_shares_peer_bucket() {
    let (runtime, _dir) = runtime_with_proxy_allow("10.0.0.10", 1).await;
    let app = app(runtime);
    let peer = IpAddr::V4(Ipv4Addr::new(203, 0, 113, 50));

    let first = app
        .clone()
        .oneshot(with_peer(
            Request::builder()
                .uri("/auth/login")
                .header(header::HOST, "127.0.0.1")
                .header("x-forwarded-for", "198.51.100.1")
                .body(Body::empty())
                .unwrap(),
            peer,
        ))
        .await
        .unwrap();
    // Not configured for Google → redirect away, but still rate-limited as auth GET
    assert_ne!(first.status(), StatusCode::TOO_MANY_REQUESTS);

    let second = app
        .oneshot(with_peer(
            Request::builder()
                .uri("/auth/login")
                .header(header::HOST, "127.0.0.1")
                .header("x-forwarded-for", "198.51.100.99")
                .body(Body::empty())
                .unwrap(),
            peer,
        ))
        .await
        .unwrap();
    assert_eq!(second.status(), StatusCode::TOO_MANY_REQUESTS);
}

#[tokio::test]
async fn trusted_proxy_uses_forwarded_client_for_buckets() {
    let (runtime, _dir) = runtime_with_proxy_allow("10.0.0.10", 1).await;
    let app = app(runtime);
    let proxy = IpAddr::V4(Ipv4Addr::new(10, 0, 0, 10));

    let first = app
        .clone()
        .oneshot(with_peer(
            Request::builder()
                .uri("/auth/login")
                .header(header::HOST, "127.0.0.1")
                .header("x-forwarded-for", "198.51.100.1")
                .body(Body::empty())
                .unwrap(),
            proxy,
        ))
        .await
        .unwrap();
    assert_ne!(first.status(), StatusCode::TOO_MANY_REQUESTS);

    // Different XFF client → separate bucket → still allowed
    let other_client = app
        .clone()
        .oneshot(with_peer(
            Request::builder()
                .uri("/auth/login")
                .header(header::HOST, "127.0.0.1")
                .header("x-forwarded-for", "198.51.100.2")
                .body(Body::empty())
                .unwrap(),
            proxy,
        ))
        .await
        .unwrap();
    assert_ne!(other_client.status(), StatusCode::TOO_MANY_REQUESTS);

    // Same XFF client again → limited
    let same_client = app
        .oneshot(with_peer(
            Request::builder()
                .uri("/auth/login")
                .header(header::HOST, "127.0.0.1")
                .header("x-forwarded-for", "198.51.100.1")
                .body(Body::empty())
                .unwrap(),
            proxy,
        ))
        .await
        .unwrap();
    assert_eq!(same_client.status(), StatusCode::TOO_MANY_REQUESTS);
}
