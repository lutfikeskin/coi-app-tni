//! Process Policies page + queue + durable upload create (no Gemini).

use axum::extract::{Multipart, Query, State};
use axum::http::{header, HeaderMap, HeaderValue, StatusCode};
use axum::response::{Html, IntoResponse, Redirect, Response};
use axum::routing::{get, post};
use axum::Router;
use minijinja::context;
use serde::Deserialize;
use serde_json::json;
use sha2::{Digest, Sha256};
use tni_core::{crypto, ExtractionJobError, ExtractionJobRow};

use crate::presenters::process_policies::{
    present_empty_runs, present_queue_from_jobs, present_upload,
};
use crate::presenters::shell::{admin_nav_items, identity_initials};
use crate::routes::auth::require_session;
use crate::sessions::ResolvedSession;
use crate::AppState;

const HTMX_VARY: &str =
    "HX-Request, HX-Request-Type, HX-Target, HX-Boosted, HX-History-Restore-Request";

const MIGRATION_NOTICE: &str = "Rust queues durable extraction jobs and stores quarantined PDFs when \
WEB_ARTIFACT_DIR is set. Gemini extraction, review/save, and S3 remain on the Python process \
(:8080) until those slices are ported.";

const QUEUE_LIMIT: i64 = 25;
const EXTRACTION_UPLOAD_MAX_FILES: usize = 10;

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
    upload_errors: Option<String>,
}

fn role_label(session: &ResolvedSession) -> &'static str {
    if session.role == "admin" {
        "Admin"
    } else {
        "Operator"
    }
}

async fn load_jobs(state: &AppState, user_id: i64) -> Vec<ExtractionJobRow> {
    match state.runtime.extraction_jobs() {
        Ok(service) => service
            .list_recent_operational(user_id, QUEUE_LIMIT)
            .await
            .unwrap_or_default(),
        Err(_) => Vec::new(),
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
    let jobs = load_jobs(&state, session.user_id).await;
    let queue = present_queue_from_jobs(&jobs, saved);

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
                notice_upload_errors => params.upload_errors.clone().unwrap_or_default(),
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
    let jobs = load_jobs(&state, session.user_id).await;
    let queue = present_queue_from_jobs(&jobs, saved);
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

async fn process_policies_upload(
    State(state): State<AppState>,
    headers: HeaderMap,
    mut multipart: Multipart,
) -> Response {
    let Some(session) = require_session(&headers, &state).await else {
        return Redirect::to("/?next=%2Fpolicies%2Fprocess").into_response();
    };

    let correlation = headers
        .get("x-correlation-id")
        .and_then(|v| v.to_str().ok())
        .unwrap_or("local")
        .to_string();

    let Ok(service) = state.runtime.extraction_jobs() else {
        return json_error(
            StatusCode::SERVICE_UNAVAILABLE,
            "Database is not configured.",
            "database.unavailable",
            &correlation,
        );
    };

    let mut idempotency_key = String::new();
    let mut requested_policy_type = String::new();
    let mut force_refresh = false;
    let mut files: Vec<(String, Option<String>, Vec<u8>)> = Vec::new();

    while let Ok(Some(field)) = multipart.next_field().await {
        let name = field.name().unwrap_or("").to_string();
        match name.as_str() {
            "_csrf" => {
                let _ = field.bytes().await;
            }
            "idempotency_key" => {
                idempotency_key = field.text().await.unwrap_or_default();
            }
            "requested_policy_type" => {
                requested_policy_type = field.text().await.unwrap_or_default();
            }
            "force_refresh" => {
                let raw = field.text().await.unwrap_or_default();
                force_refresh = matches!(
                    raw.trim().to_ascii_lowercase().as_str(),
                    "1" | "true" | "yes" | "on"
                );
            }
            "file" => {
                let filename = field.file_name().map(str::to_string).unwrap_or_default();
                let content_type = field.content_type().map(str::to_string);
                let bytes = match field.bytes().await {
                    Ok(b) => b.to_vec(),
                    Err(_) => continue,
                };
                if filename.is_empty() && bytes.is_empty() {
                    continue;
                }
                files.push((filename, content_type, bytes));
            }
            _ => {
                let _ = field.bytes().await;
            }
        }
    }

    if files.is_empty() {
        return json_error(
            StatusCode::UNPROCESSABLE_ENTITY,
            "At least one PDF file is required.",
            "validation.file",
            &correlation,
        );
    }
    if files.len() > EXTRACTION_UPLOAD_MAX_FILES {
        return json_error(
            StatusCode::UNPROCESSABLE_ENTITY,
            &format!("Upload up to {EXTRACTION_UPLOAD_MAX_FILES} PDFs at a time."),
            "validation.file",
            &correlation,
        );
    }

    let mut succeeded = 0usize;
    let mut errors = 0usize;
    let mut first_storage_error: Option<(StatusCode, &'static str, String)> = None;
    let mut created_job_uuids: Vec<String> = Vec::new();
    let inline = state.runtime.settings.extraction_jobs_inline_enabled;

    for (filename, content_type, content) in files {
        let label = if filename.is_empty() {
            "document.pdf".into()
        } else {
            filename.clone()
        };
        let sha256 = crypto::hex_encode(&Sha256::digest(&content));
        let per_file_key = per_file_idempotency_key(&idempotency_key, &sha256);
        match service
            .create_process_pdf_job(
                session.user_id,
                &content,
                Some(&label),
                content_type.as_deref(),
                &sha256,
                &per_file_key,
                Some(requested_policy_type.as_str()).filter(|s| !s.is_empty()),
                force_refresh,
            )
            .await
        {
            Ok(created) => {
                succeeded += 1;
                if inline && created.created {
                    created_job_uuids.push(created.job_uuid);
                }
            }
            Err(ExtractionJobError::StorageUnavailable { code, message }) => {
                errors += 1;
                if first_storage_error.is_none() {
                    let status = StatusCode::SERVICE_UNAVAILABLE;
                    first_storage_error = Some((status, code, message));
                }
            }
            Err(ExtractionJobError::NotEnabled) => {
                return json_error(
                    StatusCode::NOT_FOUND,
                    "Durable extraction upload is not enabled.",
                    "extraction.not_enabled",
                    &correlation,
                );
            }
            Err(ExtractionJobError::Validation { code, message }) => {
                errors += 1;
                tracing::info!(%code, %label, "{message}");
            }
            Err(ExtractionJobError::IdempotencyConflict) => {
                errors += 1;
            }
            Err(err) => {
                errors += 1;
                tracing::warn!(error = %err, %label, "extraction job create failed");
            }
        }
    }

    for job_uuid in &created_job_uuids {
        match state
            .runtime
            .dispatch_job(job_uuid, Some(session.user_id))
            .await
        {
            Ok(outcome) => {
                tracing::info!(
                    %job_uuid,
                    status = %outcome.status,
                    error_code = ?outcome.error_code,
                    fake = outcome.used_fake_provider,
                    "inline extraction execute finished"
                );
            }
            Err(err) => {
                tracing::warn!(%job_uuid, error = %err, "inline extraction execute failed to claim");
            }
        }
    }

    if succeeded == 0 {
        if let Some((status, code, message)) = first_storage_error {
            return json_error(status, &message, code, &correlation);
        }
        return json_error(
            StatusCode::UNPROCESSABLE_ENTITY,
            "No PDFs were accepted for extraction.",
            "validation.upload",
            &correlation,
        );
    }

    let mut location = format!("/policies/process?uploaded={succeeded}");
    if errors > 0 {
        location.push_str(&format!("&upload_errors={errors}"));
    }
    let mut response = Redirect::to(&location).into_response();
    *response.status_mut() = StatusCode::SEE_OTHER;
    response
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

fn per_file_idempotency_key(request_key: &str, file_sha256: &str) -> String {
    let combined = format!("{}:{}", request_key, file_sha256.to_ascii_lowercase());
    crypto::hex_encode(&Sha256::digest(combined.as_bytes()))
}

fn json_error(status: StatusCode, message: &str, error_code: &str, correlation: &str) -> Response {
    (
        status,
        [(header::CONTENT_TYPE, "application/json")],
        json!({
            "message": message,
            "error_code": error_code,
            "correlation_id": correlation,
            "field_errors": [],
        })
        .to_string(),
    )
        .into_response()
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
