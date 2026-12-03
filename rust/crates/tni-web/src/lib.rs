//! Axum HTTP layer mirroring Python `web/`.
//!
//! Strangler phase: health, security, local auth, shared static assets, shell smoke.

pub mod auth_attempts;
pub mod middleware;
pub mod presenters;
pub mod routes;
pub mod security;
pub mod sessions;
pub mod static_files;
pub mod templates;

use axum::http::{header, HeaderValue};
use axum::Router;
use tni_core::AppRuntime;
use tower::ServiceBuilder;
use tower_http::services::ServeDir;
use tower_http::set_header::SetResponseHeaderLayer;
use tower_http::trace::TraceLayer;

use crate::middleware::body_limit::BodyLimitLayer;
use crate::middleware::security::SecurityLayer;
use crate::middleware::trusted_host::TrustedHostLayer;
use crate::auth_attempts::AuthAttemptStore;
use crate::security::client_ip::ForwardedAllowList;
use crate::security::google_oidc::GoogleTokenExchanger;
use crate::security::rate_limit::RateLimiter;
use crate::sessions::SessionStore;
use crate::static_files::resolve_static_dir;
use crate::templates::Templates;

#[derive(Clone)]
pub struct AppState {
    pub runtime: AppRuntime,
    pub sessions: SessionStore,
    pub templates: Templates,
    pub rate_limiter: RateLimiter,
    pub auth_attempts: AuthAttemptStore,
    pub google_exchanger: GoogleTokenExchanger,
    pub forwarded_allow: ForwardedAllowList,
}

pub fn app(runtime: AppRuntime) -> Router {
    build_app(runtime, GoogleTokenExchanger::http())
}

/// Same as [`app`] but with an injectable Google token exchanger (tests).
pub fn app_with_google_exchanger(
    runtime: AppRuntime,
    google_exchanger: GoogleTokenExchanger,
) -> Router {
    build_app(runtime, google_exchanger)
}

fn build_app(runtime: AppRuntime, google_exchanger: GoogleTokenExchanger) -> Router {
    let templates = Templates::new().expect("embedded templates must compile");
    let sessions = SessionStore::from_runtime(&runtime);
    let rate_limiter = RateLimiter::from_settings(&runtime.settings)
        .expect("rate limiter configuration");
    let forwarded_allow = ForwardedAllowList::parse(&runtime.settings.forwarded_allow_ips);
    let auth_attempts = AuthAttemptStore::from_runtime(&runtime);
    let allowed_hosts = runtime.settings.allowed_hosts.clone();
    let body_limit = BodyLimitLayer::from_settings(&runtime.settings);
    let state = AppState {
        runtime,
        sessions,
        templates,
        rate_limiter,
        auth_attempts,
        google_exchanger,
        forwarded_allow,
    };
    let security = SecurityLayer::new(state.clone());

    let mut router = Router::new()
        .merge(routes::health::router())
        .merge(routes::auth::router())
        .merge(routes::shell::router())
        .merge(routes::process_policies::router());

    if let Some(static_dir) = resolve_static_dir() {
        tracing::info!(path = %static_dir.display(), "serving shared web/static");
        let cache = HeaderValue::from_static("public, max-age=3600");
        let serve = ServeDir::new(static_dir).append_index_html_on_directories(false);
        router = router.nest_service(
            "/static",
            ServiceBuilder::new()
                .layer(SetResponseHeaderLayer::overriding(header::CACHE_CONTROL, cache))
                .service(serve),
        );
    } else {
        tracing::warn!("web/static not found; set TNI_STATIC_DIR to the Python asset tree");
    }

    // Outermost last: Trace → TrustedHost → BodyLimit → Security → routes
    router
        .layer(security)
        .layer(body_limit)
        .layer(TrustedHostLayer::new(allowed_hosts))
        .layer(TraceLayer::new_for_http())
        .with_state(state)
}

// Retain workspace edges that mirror Python package boundaries.
#[allow(unused_imports)]
use tni_integrations as _;
#[allow(unused_imports)]
use tni_modules as _;
