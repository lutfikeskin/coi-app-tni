//! Process Policies view-models (empty/degraded strangler slice).
//!
//! Extraction jobs, Gemini, S3 uploads, review, and manual entry remain on
//! Python until those crates are ported. This presenter only shapes the
//! authenticated shell page + queue poll contracts.

use serde::Serialize;
use uuid::Uuid;

use tni_core::WebSettings;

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
pub struct QueueView {
    pub waiting_count: u32,
    pub empty: bool,
    pub poll: bool,
    pub status_href: String,
    pub workflow_step: u8,
    pub inflight_rows: Vec<serde_json::Value>,
    pub decision_rows: Vec<serde_json::Value>,
    pub recent_rows: Vec<serde_json::Value>,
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

/// Honest upload surface: never enabled on Rust until job create/dispatch exists.
pub fn present_upload(settings: &WebSettings) -> UploadView {
    let max_bytes = settings.extraction_upload_max_bytes;
    let max_bytes_label = format!("{} MiB", max_bytes / (1024 * 1024));
    let note = if settings.extraction_jobs_enabled() {
        "Extraction upload settings are present, but durable jobs, Gemini, and \
         artifact storage are not ported to the Rust server yet. Use the Python \
         process on :8080 for real uploads."
            .into()
    } else {
        "Durable web upload is disabled on this Rust server (extraction jobs / \
         Gemini / S3 not ported). Set WEB_EXTRACTION_JOBS_INLINE=1 on the Python \
         process to process PDFs there."
            .into()
    };
    UploadView {
        enabled: false,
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

pub fn present_empty_queue(saved: bool) -> QueueView {
    QueueView {
        waiting_count: 0,
        empty: true,
        poll: false,
        status_href: "/policies/process/queue/status".into(),
        workflow_step: if saved { 3 } else { 1 },
        inflight_rows: Vec::new(),
        decision_rows: Vec::new(),
        recent_rows: Vec::new(),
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
