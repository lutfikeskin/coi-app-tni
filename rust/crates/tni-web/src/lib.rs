//! Axum HTTP layer mirroring Python `web/`.
//!
//! Strangler phase: health, security middleware MVP, local auth, and a shell stub.
//! Preserve FastAPI path contracts as routes are ported.

pub mod middleware;
pub mod routes;
pub mod security;
pub mod sessions;
pub mod templates;

use axum::Router;
use tni_core::AppRuntime;
use tower_http::trace::TraceLayer;

use crate::middleware::body_limit::BodyLimitLayer;
use crate::middleware::security::SecurityLayer;
use crate::middleware::trusted_host::TrustedHostLayer;
use crate::sessions::SessionStore;
use crate::templates::Templates;

#[derive(Clone)]
pub struct AppState {
    pub runtime: AppRuntime,
    pub sessions: SessionStore,
    pub templates: Templates,
}

pub fn app(runtime: AppRuntime) -> Router {
    let templates = Templates::new().expect("embedded templates must compile");
    let sessions = SessionStore::from_runtime(&runtime);
    let allowed_hosts = runtime.settings.allowed_hosts.clone();
    let body_limit = BodyLimitLayer::from_settings(&runtime.settings);
    let state = AppState {
        runtime,
        sessions,
        templates,
    };
    let security = SecurityLayer::new(state.clone());
    // Outermost last: Trace → TrustedHost → BodyLimit → Security → routes
    // BodyLimit must wrap Security so CSRF buffering respects the byte cap.
    Router::new()
        .merge(routes::health::router())
        .merge(routes::auth::router())
        .merge(routes::shell::router())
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
