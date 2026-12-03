//! Process Policies view-models for queue + upload (durable jobs, no Gemini).

use serde::Serialize;
use uuid::Uuid;

use tni_core::{ExtractionJobRow, WebSettings};

const EXTRACTION_UPLOAD_MAX_FILES: u32 = 10;
const DEFAULT_MAX_PDF_PAGES: u32 = 10;

#[derive(Debug, Clone, Serialize)]
pub struct PolicyTypeOption {
    pub value: String,
    pub label: String,
    pub selected: bool,
}

#[derive(Debug, Clone, Serialize)]
pub struct UploadView {
    pub enabled: bool,
    pub idempotency_key: String,
    pub max_bytes: u64,
    pub max_bytes_label: String,
    pub max_files: u32,
    pub max_pages: u32,
    pub note: String,
    pub policy_type_options: Vec<PolicyTypeOption>,
}

#[derive(Debug, Clone, Serialize)]
pub struct QueueRowView {
    pub job_uuid: String,
    pub filename: String,
    pub status: String,
    pub status_label: String,
    pub attempt_count: i64,
    pub created_at: String,
    pub error_message: String,
    pub job_href: String,
    pub open_href: String,
    pub can_cancel: bool,
    pub can_retry: bool,
    pub can_discard: bool,
    pub cancel_href: String,
    pub retry_href: String,
    pub retry_idempotency_key: String,
    pub discard_href: String,
    pub system_review_disposition: String,
}

#[derive(Debug, Clone, Serialize)]
pub struct QueueView {
    pub waiting_count: u32,
    pub empty: bool,
    pub poll: bool,
    pub status_href: String,
    pub workflow_step: u8,
    pub inflight_rows: Vec<QueueRowView>,
    pub decision_rows: Vec<QueueRowView>,
    pub recent_rows: Vec<QueueRowView>,
}

#[derive(Debug, Clone, Serialize)]
pub struct PageLinks {
    pub previous: Option<String>,
    pub next: Option<String>,
    pub label: String,
}

#[derive(Debug, Clone, Serialize)]
pub struct RunsView {
    pub rows: Vec<serde_json::Value>,
    pub page: u32,
    pub total_items: u32,
    pub links: PageLinks,
    pub empty: bool,
    pub upload: UploadView,
}

/// Enable upload when extraction jobs are on and FS artifact storage is configured.
/// S3-only configs stay disabled with an honest note (adapter not ported).
pub fn present_upload(settings: &WebSettings) -> UploadView {
    let max_bytes = settings.extraction_upload_max_bytes;
    let max_bytes_label = format!("{} MiB", max_bytes / (1024 * 1024));
    let has_fs = !settings.artifact_dir.trim().is_empty();
    let has_s3 = !settings.s3_bucket.trim().is_empty();
    let enabled = settings.extraction_jobs_enabled() && has_fs;
    let note = if enabled {
        format!(
            "Upload up to {EXTRACTION_UPLOAD_MAX_FILES} PDFs ({max_bytes_label} max each). \
             Jobs queue as durable rows; Gemini extraction still requires the Python worker."
        )
    } else if settings.extraction_jobs_enabled() && has_s3 && !has_fs {
        "Extraction jobs are enabled, but S3 artifact storage is not ported to Rust yet. \
         Set WEB_ARTIFACT_DIR for local filesystem uploads, or use the Python process on :8080."
            .into()
    } else if settings.extraction_jobs_enabled() {
        "Extraction jobs are enabled, but object storage is not configured. \
         Set WEB_ARTIFACT_DIR (filesystem) for Rust uploads."
            .into()
    } else {
        "Durable web upload is disabled. Set WEB_EXTRACTION_JOBS_INLINE=1 \
         (development) or WEB_EXTRACTION_JOBS_CELERY=1, plus WEB_ARTIFACT_DIR."
            .into()
    };
    UploadView {
        enabled,
        idempotency_key: Uuid::new_v4().to_string(),
        max_bytes,
        max_bytes_label,
        max_files: EXTRACTION_UPLOAD_MAX_FILES,
        max_pages: DEFAULT_MAX_PDF_PAGES,
        note,
        policy_type_options: vec![
            PolicyTypeOption {
                value: String::new(),
                label: "Auto-detect".into(),
                selected: false,
            },
            PolicyTypeOption {
                value: "commercial_auto".into(),
                label: "Commercial Auto".into(),
                selected: true,
            },
            PolicyTypeOption {
                value: "personal_auto".into(),
                label: "Personal Auto".into(),
                selected: false,
            },
        ],
    }
}

pub fn present_queue_from_jobs(jobs: &[ExtractionJobRow], saved: bool) -> QueueView {
    let mut inflight_rows = Vec::new();
    let mut decision_rows = Vec::new();
    let mut recent_rows = Vec::new();
    let mut waiting_count = 0u32;
    let mut poll = false;

    for job in jobs {
        if job.status == "cancelled" && job.error_code.as_deref() == Some("discarded_by_user") {
            continue;
        }
        let (status_key, status_label) = queue_status(job);
        if status_key == "queued" || status_key == "processing" {
            poll = true;
        }
        if status_key == "queued" {
            waiting_count += 1;
        }
        let row = queue_row(job, &status_key, &status_label);
        match status_key.as_str() {
            "completed" => recent_rows.push(row),
            "reviewing" => decision_rows.push(row),
            _ => inflight_rows.push(row),
        }
    }

    inflight_rows.sort_by_key(|row| match row.status.as_str() {
        "processing" => 0,
        "queued" => 1,
        _ => 2,
    });

    let extracting = waiting_count > 0 || !inflight_rows.is_empty() || !decision_rows.is_empty();
    let empty = inflight_rows.is_empty() && decision_rows.is_empty() && recent_rows.is_empty();
    QueueView {
        waiting_count,
        empty,
        poll,
        status_href: "/policies/process/queue/status".into(),
        workflow_step: if saved {
            3
        } else if extracting {
            2
        } else {
            1
        },
        inflight_rows,
        decision_rows,
        recent_rows,
    }
}

pub fn present_empty_runs(upload: UploadView) -> RunsView {
    RunsView {
        rows: Vec::new(),
        page: 1,
        total_items: 0,
        links: PageLinks {
            previous: None,
            next: None,
            label: "Page 1 of 1 · 0 runs".into(),
        },
        empty: true,
        upload,
    }
}

fn queue_status(job: &ExtractionJobRow) -> (String, String) {
    match job.status.as_str() {
        "queued" => ("queued".into(), "Queued".into()),
        "running" => ("processing".into(), "Reading policy".into()),
        "cancelling" => ("processing".into(), "Cancelling".into()),
        "succeeded" => {
            let disposition = job
                .result_summary_json
                .get("review_disposition")
                .and_then(|v| v.as_str())
                .unwrap_or("");
            match disposition {
                "saved" => ("completed".into(), "Completed".into()),
                "noop_acknowledged" => ("completed".into(), "Completed (no changes)".into()),
                "discarded" => ("completed".into(), "Completed (skipped)".into()),
                _ => ("reviewing".into(), "Ready to review".into()),
            }
        }
        "failed" => ("failed".into(), "Failed".into()),
        "cancelled" => ("cancelled".into(), "Cancelled".into()),
        other => (
            other.to_string(),
            other.replace('_', " "),
        ),
    }
}

fn queue_row(job: &ExtractionJobRow, status_key: &str, status_label: &str) -> QueueRowView {
    let job_href = format!("/policies/process/jobs/{}", job.job_uuid);
    QueueRowView {
        job_uuid: job.job_uuid.clone(),
        filename: job.display_filename.clone(),
        status: status_key.to_string(),
        status_label: status_label.to_string(),
        attempt_count: job.attempt_count,
        created_at: job.created_at.clone(),
        error_message: job.error_detail.clone().unwrap_or_default(),
        job_href: job_href.clone(),
        open_href: job_href.clone(),
        can_cancel: matches!(job.status.as_str(), "queued" | "running"),
        can_retry: false,
        can_discard: matches!(job.status.as_str(), "failed" | "cancelled"),
        cancel_href: format!("/policies/process/jobs/{}/cancel", job.job_uuid),
        retry_href: format!("/policies/process/jobs/{}/retry", job.job_uuid),
        retry_idempotency_key: Uuid::new_v4().to_string(),
        discard_href: format!("/policies/process/jobs/{}/discard", job.job_uuid),
        system_review_disposition: "REVIEW".into(),
    }
}
