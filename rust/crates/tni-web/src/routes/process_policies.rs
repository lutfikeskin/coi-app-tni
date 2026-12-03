//! Process Policies page + queue poll (empty/degraded strangler slice).
//!
//! Upload/job/review/manual-save pipelines remain Python-owned.

use axum::body::Body;
use axum::extract::{Query, State};
use axum::http::{header, HeaderMap, HeaderValue, StatusCode};
use axum::response::{Html, IntoResponse, Redirect, Response};
use axum::routing::{get, post};
use axum::Router;
use minijinja::context;
use serde::Deserialize;
use serde_json::json;

use crate::presenters::process_policies::{
    present_empty_queue, present_empty_runs, present_upload,
};
use crate::presenters::shell::{admin_nav_items, identity_initials};
use crate::routes::auth::require_session;
use crate::sessions::ResolvedSession;
use crate::AppState;

const HTMX_VARY: &str =
    "HX-Request, HX-Request-Type, HX-Target, HX-Boosted, HX-History-Restore-Request";

const MIGRATION_NOTICE: &str = "Rust Process Policies is a shell/queue smoke surface. \
Durable extraction jobs, Gemini, S3 artifacts, review, and manual save remain on the \
Python process (:8080) until those slices are ported.";

pub fn router() -> Router<AppState> {
    Router::new()
        .route("/policies/process", get(process_policies_page))
        .route(
            "/policies/process/queue/status",
            get(process_policies_queue_status),
        )
        .route("/policies/process/uploads", post(process_policies_upload))
        .route("/policies/process/manual", get(process_policies_manual_stub))
}

#[derive(Debug, Default, Deserialize)]
struct ProcessQuery {
    discarded: Option<String>,
    manual_saved: Option<String>,
    saved: Option<String>,
    uploaded: Option<String>,
}

fn role_label(session: &ResolvedSession) -> &'static str {
    if session.role == "admin" {
        "Admin"
    } else {
        "Operator"
    }
}

async fn process_policies_page(
    State(state): State<AppState>,
    headers: HeaderMap,
    Query(params): Query<ProcessQuery>,
) -> Response {
    let Some(session) = require_session(&headers, &state).await else {
        return Redirect::to("/?next=%2Fpolicies%2Fprocess").into_response();
    };

    let saved =
        params.saved.as_deref() == Some("1") || params.manual_saved.as_deref() == Some("1");
    let upload = present_upload(&state.runtime.settings);
    let runs = present_empty_runs(upload);
    let queue = present_empty_queue(saved);

    if wants_partial_page(&headers) {
        let html = state
            .templates
            .render(
                "fragments/process_policies_run_list.html",
                context! { runs => runs, csrf_token => session.csrf_token.clone() },
            )
            .unwrap_or_else(|err| format!("template error: {err}"));
        return with_htmx_vary(Html(html).into_response());
    }

    let html = state
        .templates
        .render(
            "pages/process_policies.html",
            context! {
                page_title => "Process Policies",
                asset_version => state.runtime.settings.asset_version.clone(),
                nav_items => admin_nav_items(),
                active_path => "/policies/process",
                identity_email => session.email.clone(),
                identity_initials => identity_initials(&session.email),
                role_label => role_label(&session),
                csrf_token => session.csrf_token.clone(),
                runs => runs,
                queue => queue,
                notice_discarded => params.discarded.as_deref() == Some("1"),
                notice_manual_saved => params.manual_saved.as_deref() == Some("1"),
                notice_saved => params.saved.as_deref() == Some("1"),
                notice_uploaded => params.uploaded.clone().unwrap_or_default(),
                migration_notice => MIGRATION_NOTICE,
            },
        )
        .unwrap_or_else(|err| format!("template error: {err}"));
    with_htmx_vary(Html(html).into_response())
}

async fn process_policies_queue_status(
    State(state): State<AppState>,
    headers: HeaderMap,
    Query(params): Query<ProcessQuery>,
) -> Response {
    let Some(session) = require_session(&headers, &state).await else {
        return Redirect::to("/?next=%2Fpolicies%2Fprocess").into_response();
    };

    if !is_htmx_request(&headers) {
        return Redirect::to("/policies/process").into_response();
    }

    let saved =
        params.saved.as_deref() == Some("1") || params.manual_saved.as_deref() == Some("1");
    let queue = present_empty_queue(saved);
    let poll_partial = hx_target_id(&headers) != "process-policies-queue";
    let template = if poll_partial {
        "fragments/process_policies_queue_poll.html"
    } else {
        "fragments/process_policies_queue_hx.html"
    };
    let html = state
        .templates
        .render(
            template,
            context! {
                queue => queue,
                csrf_token => session.csrf_token.clone(),
                stepper_oob => !poll_partial,
                queue_decisions_oob => poll_partial,
            },
        )
        .unwrap_or_else(|err| format!("template error: {err}"));
    with_htmx_vary(Html(html).into_response())
}

/// Honest reject: do not enqueue or fake extraction success.
async fn process_policies_upload(
    State(_state): State<AppState>,
    headers: HeaderMap,
) -> Response {
    // CSRF + session already enforced by SecurityLayer for POST.
    let correlation = headers
        .get("x-correlation-id")
        .and_then(|v| v.to_str().ok())
        .unwrap_or("local");
    (
        StatusCode::NOT_FOUND,
        [(header::CONTENT_TYPE, "application/json")],
        Body::from(
            json!({
                "message": "Durable extraction upload is not enabled on the Rust server yet.",
                "error_code": "extraction.not_ported",
                "correlation_id": correlation,
                "field_errors": [],
            })
            .to_string(),
        ),
    )
        .into_response()
}

async fn process_policies_manual_stub(
    State(state): State<AppState>,
    headers: HeaderMap,
) -> Response {
    let Some(session) = require_session(&headers, &state).await else {
        return Redirect::to("/?next=%2Fpolicies%2Fprocess%2Fmanual").into_response();
    };
    let html = state
        .templates
        .render(
            "pages/process_policies_manual_stub.html",
            context! {
                page_title => "Manual policy entry",
                asset_version => state.runtime.settings.asset_version.clone(),
                nav_items => admin_nav_items(),
                active_path => "/policies/process/manual",
                identity_email => session.email.clone(),
                identity_initials => identity_initials(&session.email),
                role_label => role_label(&session),
                csrf_token => session.csrf_token.clone(),
            },
        )
        .unwrap_or_else(|err| format!("template error: {err}"));
    with_htmx_vary(Html(html).into_response())
}

fn with_htmx_vary(mut response: Response) -> Response {
    response
        .headers_mut()
        .insert(header::VARY, HeaderValue::from_static(HTMX_VARY));
    response
}

fn is_htmx_request(headers: &HeaderMap) -> bool {
    headers
        .get("hx-request")
        .and_then(|v| v.to_str().ok())
        .map(|v| v.eq_ignore_ascii_case("true"))
        .unwrap_or(false)
}

fn wants_partial_page(headers: &HeaderMap) -> bool {
    if !is_htmx_request(headers) {
        return false;
    }
    if headers
        .get("hx-history-restore-request")
        .and_then(|v| v.to_str().ok())
        .map(|v| v.eq_ignore_ascii_case("true"))
        .unwrap_or(false)
    {
        return false;
    }
    if headers
        .get("hx-boosted")
        .and_then(|v| v.to_str().ok())
        .map(|v| v.eq_ignore_ascii_case("true"))
        .unwrap_or(false)
    {
        return false;
    }
    !headers
        .get("hx-request-type")
        .and_then(|v| v.to_str().ok())
        .map(|v| v.eq_ignore_ascii_case("full"))
        .unwrap_or(false)
}

fn hx_target_id(headers: &HeaderMap) -> String {
    let raw = headers
        .get("hx-target")
        .and_then(|v| v.to_str().ok())
        .unwrap_or("")
        .trim();
    if let Some((_, id)) = raw.rsplit_once('#') {
        id.to_string()
    } else {
        raw.to_string()
    }
}
