//! Authenticated shell routes for local smoke paths.

use axum::extract::State;
use axum::http::HeaderMap;
use axum::response::{Html, IntoResponse, Redirect, Response};
use axum::routing::get;
use axum::Router;
use minijinja::context;

use crate::presenters::shell::{admin_nav_items, identity_initials};
use crate::routes::auth::require_session;
use crate::AppState;

pub fn router() -> Router<AppState> {
    Router::new().route("/dashboard", get(dashboard))
}

async fn dashboard(State(state): State<AppState>, headers: HeaderMap) -> Response {
    let Some(session) = require_session(&headers, &state).await else {
        return Redirect::to("/?next=%2Fdashboard").into_response();
    };

    let role_label = if session.role == "admin" {
        "Admin"
    } else {
        "Operator"
    };
    let html = state
        .templates
        .render(
            "pages/dashboard.html",
            context! {
                page_title => "Dashboard",
                supporting_copy => "Welcome to the TNI Ops Platform (Rust strangler).",
                csrf_token => session.csrf_token.clone(),
                asset_version => state.runtime.settings.asset_version.clone(),
                nav_items => admin_nav_items(),
                active_path => "/dashboard",
                identity_email => session.email.clone(),
                identity_initials => identity_initials(&session.email),
                role_label => role_label,
            },
        )
        .unwrap_or_else(|err| format!("template error: {err}"));
    Html(html).into_response()
}
