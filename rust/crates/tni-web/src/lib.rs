//! Axum HTTP layer mirroring Python `web/`.
//!
//! Strangler phase: only health routes are implemented. Preserve FastAPI path
//! contracts as routes are ported.

pub mod routes;

use axum::Router;
use tni_core::AppRuntime;
use tower_http::trace::TraceLayer;

#[derive(Clone)]
pub struct AppState {
    pub runtime: AppRuntime,
}

pub fn app(runtime: AppRuntime) -> Router {
    let state = AppState { runtime };
    Router::new()
        .merge(routes::health::router())
        .layer(TraceLayer::new_for_http())
        .with_state(state)
}

// Retain workspace edges that mirror Python package boundaries.
#[allow(unused_imports)]
use tni_integrations as _;
#[allow(unused_imports)]
use tni_modules as _;
