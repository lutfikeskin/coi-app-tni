//! Authenticated shell stub for local smoke paths.

use axum::extract::State;
use axum::http::HeaderMap;
use axum::response::{Html, IntoResponse, Redirect, Response};
use axum::routing::get;
use axum::Router;
use minijinja::context;

use crate::routes::auth::require_session;
use crate::AppState;

pub fn router() -> Router<AppState> {
    Router::new().route("/dashboard", get(dashboard))
}

async fn dashboard(State(state): State<AppState>, headers: HeaderMap) -> Response {
    let Some(session) = require_session(&headers, &state).await else {
        return Redirect::to("/?next=%2Fdashboard").into_response();
    };

    let html = state
        .templates
        .render(
            "shell/stub.html",
            context! {
                page_title => "Dashboard",
                supporting_copy => "Rust strangler authenticated shell stub. Full navigation remains on Python until route parity.",
                csrf_token => session.csrf_token,
                user_email => session.email,
                user_role => session.role,
            },
        )
        .unwrap_or_else(|err| format!("template error: {err}"));
    Html(html).into_response()
}
