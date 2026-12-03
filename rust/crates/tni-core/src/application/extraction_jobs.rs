//! Durable extraction job list/create (no Gemini execution).
//!
//! Mirrors Python `ExtractionJobService.create_process_pdf_job` /
//! `list_recent_jobs` enough for Process Policies queue smoke.

use chrono::{Duration, Utc};
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use thiserror::Error;
use uuid::Uuid;

use crate::crypto::hex_encode;
use crate::platform::artifact_fs::{ArtifactStoreError, FileSystemArtifactStore};
use crate::platform::config::WebSettings;
use crate::{DbPool, RuntimeError};

pub const EXTRACTION_PROCESS_PDF_JOB_TYPE: &str = "extraction.process_pdf";
pub const EVALUATION_CORPUS_PURPOSE: &str = "evaluation_corpus";

const SUPPORTED_POLICY_TYPES: &[&str] = &["commercial_auto", "personal_auto"];

#[derive(Debug, Error)]
pub enum ExtractionJobError {
    #[error("{message}")]
    StorageUnavailable {
        code: &'static str,
        message: String,
    },
    #[error("{message}")]
    Validation {
        code: &'static str,
        message: String,
    },
    #[error("The idempotency key was already used for different job options.")]
    IdempotencyConflict,
    #[error("Durable extraction upload is not enabled.")]
    NotEnabled,
    #[error(transparent)]
    Runtime(#[from] RuntimeError),
    #[error(transparent)]
    Artifact(#[from] ArtifactStoreError),
    #[error(transparent)]
    Sqlx(#[from] sqlx::Error),
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ExtractionJobRow {
    pub id: i64,
    pub job_uuid: String,
    pub job_type: String,
    pub status: String,
    pub request_json: Value,
    pub result_summary_json: Value,
    pub attempt_count: i64,
    pub error_code: Option<String>,
    pub error_detail: Option<String>,
    pub created_at: String,
    pub purpose: String,
    pub display_filename: String,
}

#[derive(Debug, Clone)]
pub struct CreatedExtractionJob {
    pub job_uuid: String,
    pub created: bool,
}

pub struct ExtractionJobService<'a> {
    pool: &'a DbPool,
    settings: &'a WebSettings,
}

impl<'a> ExtractionJobService<'a> {
    pub fn new(pool: &'a DbPool, settings: &'a WebSettings) -> Self {
        Self { pool, settings }
    }

    pub async fn list_recent_operational(
        &self,
        actor_user_id: i64,
        limit: i64,
    ) -> Result<Vec<ExtractionJobRow>, ExtractionJobError> {
        let fetch_limit = (limit * 4).max(50);
        let rows = match self.pool {
            DbPool::Sqlite(pool) => {
                sqlx::query_as::<_, JobSqlRow>(
                    r#"
                    SELECT id, job_uuid, job_type, status, request_json, result_summary_json,
                           attempt_count, error_code, error_detail, created_at
                    FROM jobs
                    WHERE job_type = ? AND actor_user_id = ?
                    ORDER BY created_at DESC, id DESC
                    LIMIT ?
                    "#,
                )
                .bind(EXTRACTION_PROCESS_PDF_JOB_TYPE)
                .bind(actor_user_id)
                .bind(fetch_limit)
                .fetch_all(pool)
                .await?
            }
            DbPool::Postgres(pool) => {
                sqlx::query_as::<_, JobSqlRow>(
                    r#"
                    SELECT id, job_uuid, job_type, status,
                           request_json::text AS request_json,
                           result_summary_json::text AS result_summary_json,
                           attempt_count, error_code, error_detail,
                           created_at::text AS created_at
                    FROM jobs
                    WHERE job_type = $1 AND actor_user_id = $2
                    ORDER BY created_at DESC, id DESC
                    LIMIT $3
                    "#,
                )
                .bind(EXTRACTION_PROCESS_PDF_JOB_TYPE)
                .bind(actor_user_id as i32)
                .bind(fetch_limit as i32)
                .fetch_all(pool)
                .await?
            }
        };

        let mut out = Vec::new();
        for row in rows {
            let mapped = map_job_row(row)?;
            if mapped.purpose == EVALUATION_CORPUS_PURPOSE {
                continue;
            }
            out.push(mapped);
            if out.len() as i64 >= limit {
                break;
            }
        }
        Ok(out)
    }

    /// Persist a quarantined PDF + queued job. Does **not** run Gemini.
    pub async fn create_process_pdf_job(
        &self,
        actor_user_id: i64,
        content: &[u8],
        filename: Option<&str>,
        content_type: Option<&str>,
        sha256: &str,
        idempotency_key: &str,
        requested_policy_type: Option<&str>,
        force_refresh: bool,
    ) -> Result<CreatedExtractionJob, ExtractionJobError> {
        if !self.settings.extraction_jobs_enabled() {
            return Err(ExtractionJobError::NotEnabled);
        }
        let key = idempotency_key.trim();
        if key.is_empty() || key.len() > 128 {
            return Err(ExtractionJobError::Validation {
                code: "validation.idempotency_key",
                message: "A valid idempotency key is required.".into(),
            });
        }
        let policy_type = requested_policy_type
            .map(str::trim)
            .filter(|v| !v.is_empty())
            .map(str::to_string);
        if let Some(ref policy) = policy_type {
            if !SUPPORTED_POLICY_TYPES.contains(&policy.as_str()) {
                return Err(ExtractionJobError::Validation {
                    code: "validation.policy_type",
                    message: "Choose a supported policy type or use Auto-detect.".into(),
                });
            }
        }

        let max_bytes = self.settings.extraction_upload_max_bytes as usize;
        if content.len() > max_bytes {
            return Err(ExtractionJobError::Validation {
                code: "payload.too_large",
                message: format!("PDFs are limited to {max_bytes} bytes."),
            });
        }
        validate_pdf_magic(content, content_type)?;

        let fingerprint_payload = json!({
            "document_sha256": sha256.to_ascii_lowercase(),
            "requested_policy_type": policy_type.clone().unwrap_or_default(),
            "force_refresh": force_refresh,
        });
        let fingerprint = fingerprint_sha256(&fingerprint_payload);

        if let Some(existing) = self
            .find_by_idempotency(actor_user_id, key)
            .await?
        {
            if existing.request_fingerprint != fingerprint
                || existing.job_type != EXTRACTION_PROCESS_PDF_JOB_TYPE
            {
                return Err(ExtractionJobError::IdempotencyConflict);
            }
            return Ok(CreatedExtractionJob {
                job_uuid: existing.job_uuid,
                created: false,
            });
        }

        let store = resolve_fs_store(self.settings)?;
        let display_filename = sanitize_pdf_filename(filename);
        let storage_key = format!("uploads/{}/{}", Uuid::new_v4(), display_filename);
        let stored = store.put(&storage_key, content, "application/pdf")?;
        let digest = if stored.checksum_sha256.eq_ignore_ascii_case(sha256) {
            stored.checksum_sha256.clone()
        } else {
            stored.checksum_sha256.clone()
        };

        match self
            .insert_job_with_artifact(
                actor_user_id,
                key,
                &fingerprint,
                &digest,
                &display_filename,
                policy_type.as_deref(),
                force_refresh,
                &storage_key,
                &stored,
            )
            .await
        {
            Ok(created) => Ok(created),
            Err(err) => {
                let _ = store.delete(&storage_key);
                Err(err)
            }
        }
    }

    async fn find_by_idempotency(
        &self,
        actor_user_id: i64,
        key: &str,
    ) -> Result<Option<IdempotencyHit>, ExtractionJobError> {
        match self.pool {
            DbPool::Sqlite(pool) => {
                let row = sqlx::query_as::<_, IdempotencyHit>(
                    r#"
                    SELECT job_uuid, job_type, request_fingerprint
                    FROM jobs
                    WHERE actor_user_id = ? AND idempotency_key = ?
                    "#,
                )
                .bind(actor_user_id)
                .bind(key)
                .fetch_optional(pool)
                .await?;
                Ok(row)
            }
            DbPool::Postgres(pool) => {
                let row = sqlx::query_as::<_, IdempotencyHit>(
                    r#"
                    SELECT job_uuid, job_type, request_fingerprint
                    FROM jobs
                    WHERE actor_user_id = $1 AND idempotency_key = $2
                    "#,
                )
                .bind(actor_user_id as i32)
                .bind(key)
                .fetch_optional(pool)
                .await?;
                Ok(row)
            }
        }
    }

    #[allow(clippy::too_many_arguments)]
    async fn insert_job_with_artifact(
        &self,
        actor_user_id: i64,
        idempotency_key: &str,
        fingerprint: &str,
        sha256: &str,
        display_filename: &str,
        policy_type: Option<&str>,
        force_refresh: bool,
        storage_key: &str,
        stored: &crate::platform::artifact_fs::StoredArtifact,
    ) -> Result<CreatedExtractionJob, ExtractionJobError> {
        let now = Utc::now().format("%Y-%m-%d %H:%M:%S%.f").to_string();
        let job_uuid = Uuid::new_v4().to_string();
        let artifact_uuid = Uuid::new_v4().to_string();
        let expires_at = (Utc::now() + Duration::hours(24))
            .format("%Y-%m-%d %H:%M:%S%.f")
            .to_string();
        let request_json = json!({
            "artifact_uuid": "",
            "document_sha256": sha256,
            "requested_policy_type": policy_type.unwrap_or(""),
            "requested_document_type": "",
            "force_refresh": force_refresh,
            "display_filename": display_filename,
        });
        let request_json_text = request_json.to_string();
        let outbox_payload = json!({
            "version": 1,
            "job_id": job_uuid,
        })
        .to_string();
        let message_uuid = Uuid::new_v4().to_string();

        match self.pool {
            DbPool::Sqlite(pool) => {
                let mut tx = pool.begin().await?;
                let job_id: i64 = sqlx::query_scalar(
                    r#"
                    INSERT INTO jobs (
                        job_uuid, job_type, status, request_json, request_fingerprint,
                        idempotency_key, actor_user_id, available_at, result_summary_json,
                        created_at, updated_at
                    ) VALUES (?, ?, 'queued', ?, ?, ?, ?, ?, '{}', ?, ?)
                    RETURNING id
                    "#,
                )
                .bind(&job_uuid)
                .bind(EXTRACTION_PROCESS_PDF_JOB_TYPE)
                .bind(&request_json_text)
                .bind(fingerprint)
                .bind(idempotency_key)
                .bind(actor_user_id)
                .bind(&now)
                .bind(&now)
                .bind(&now)
                .fetch_one(&mut *tx)
                .await?;

                sqlx::query(
                    r#"
                    INSERT INTO job_outbox (
                        message_uuid, job_id, topic, payload_json, status,
                        available_at, created_at, updated_at
                    ) VALUES (?, ?, 'job.execute', ?, 'pending', ?, ?, ?)
                    "#,
                )
                .bind(&message_uuid)
                .bind(job_id)
                .bind(&outbox_payload)
                .bind(&now)
                .bind(&now)
                .bind(&now)
                .execute(&mut *tx)
                .await?;

                sqlx::query(
                    r#"
                    INSERT INTO artifacts (
                        artifact_uuid, job_id, result_slot, kind, purpose, status,
                        storage_backend, storage_key, content_type, filename,
                        byte_count, sha256, created_at, expires_at
                    ) VALUES (?, ?, 'source', 'pdf_upload', 'processing', 'quarantined',
                              ?, ?, 'application/pdf', ?, ?, ?, ?, ?)
                    "#,
                )
                .bind(&artifact_uuid)
                .bind(job_id)
                .bind(FileSystemArtifactStore::BACKEND_NAME)
                .bind(storage_key)
                .bind(display_filename)
                .bind(stored.size_bytes as i64)
                .bind(sha256)
                .bind(&now)
                .bind(&expires_at)
                .execute(&mut *tx)
                .await?;

                let mut updated = request_json;
                if let Some(obj) = updated.as_object_mut() {
                    obj.insert("artifact_uuid".into(), json!(artifact_uuid));
                }
                sqlx::query("UPDATE jobs SET request_json = ? WHERE id = ?")
                    .bind(updated.to_string())
                    .bind(job_id)
                    .execute(&mut *tx)
                    .await?;

                tx.commit().await?;
            }
            DbPool::Postgres(pool) => {
                let mut tx = pool.begin().await?;
                let job_id: i32 = sqlx::query_scalar(
                    r#"
                    INSERT INTO jobs (
                        job_uuid, job_type, status, request_json, request_fingerprint,
                        idempotency_key, actor_user_id, available_at, result_summary_json,
                        created_at, updated_at
                    ) VALUES ($1, $2, 'queued', $3::jsonb, $4, $5, $6, NOW(), '{}'::jsonb, NOW(), NOW())
                    RETURNING id
                    "#,
                )
                .bind(&job_uuid)
                .bind(EXTRACTION_PROCESS_PDF_JOB_TYPE)
                .bind(&request_json_text)
                .bind(fingerprint)
                .bind(idempotency_key)
                .bind(actor_user_id as i32)
                .fetch_one(&mut *tx)
                .await?;

                sqlx::query(
                    r#"
                    INSERT INTO job_outbox (
                        message_uuid, job_id, topic, payload_json, status,
                        available_at, created_at, updated_at
                    ) VALUES ($1, $2, 'job.execute', $3::jsonb, 'pending', NOW(), NOW(), NOW())
                    "#,
                )
                .bind(&message_uuid)
                .bind(job_id)
                .bind(&outbox_payload)
                .execute(&mut *tx)
                .await?;

                sqlx::query(
                    r#"
                    INSERT INTO artifacts (
                        artifact_uuid, job_id, result_slot, kind, purpose, status,
                        storage_backend, storage_key, content_type, filename,
                        byte_count, sha256, created_at, expires_at
                    ) VALUES ($1, $2, 'source', 'pdf_upload', 'processing', 'quarantined',
                              $3, $4, 'application/pdf', $5, $6, $7, NOW(), NOW() + INTERVAL '24 hours')
                    "#,
                )
                .bind(&artifact_uuid)
                .bind(job_id)
                .bind(FileSystemArtifactStore::BACKEND_NAME)
                .bind(storage_key)
                .bind(display_filename)
                .bind(stored.size_bytes as i32)
                .bind(sha256)
                .execute(&mut *tx)
                .await?;

                let mut updated = request_json;
                if let Some(obj) = updated.as_object_mut() {
                    obj.insert("artifact_uuid".into(), json!(artifact_uuid));
                }
                sqlx::query("UPDATE jobs SET request_json = $1::jsonb WHERE id = $2")
                    .bind(updated.to_string())
                    .bind(job_id)
                    .execute(&mut *tx)
                    .await?;

                tx.commit().await?;
            }
        }

        Ok(CreatedExtractionJob {
            job_uuid,
            created: true,
        })
    }
}

#[derive(Debug, sqlx::FromRow)]
struct JobSqlRow {
    id: i64,
    job_uuid: String,
    job_type: String,
    status: String,
    request_json: String,
    result_summary_json: String,
    attempt_count: i64,
    error_code: Option<String>,
    error_detail: Option<String>,
    created_at: String,
}

#[derive(Debug, sqlx::FromRow)]
struct IdempotencyHit {
    job_uuid: String,
    job_type: String,
    request_fingerprint: String,
}

fn map_job_row(row: JobSqlRow) -> Result<ExtractionJobRow, ExtractionJobError> {
    let request: Value = serde_json::from_str(&row.request_json).unwrap_or_else(|_| json!({}));
    let summary: Value =
        serde_json::from_str(&row.result_summary_json).unwrap_or_else(|_| json!({}));
    let purpose = request
        .get("purpose")
        .and_then(|v| v.as_str())
        .unwrap_or("")
        .trim()
        .to_string();
    let display_filename = request
        .get("display_filename")
        .and_then(|v| v.as_str())
        .unwrap_or("document.pdf")
        .to_string();
    Ok(ExtractionJobRow {
        id: row.id,
        job_uuid: row.job_uuid,
        job_type: row.job_type,
        status: row.status,
        request_json: request,
        result_summary_json: summary,
        attempt_count: row.attempt_count,
        error_code: row.error_code,
        error_detail: row.error_detail,
        created_at: row.created_at,
        purpose,
        display_filename,
    })
}

pub fn resolve_fs_store(settings: &WebSettings) -> Result<FileSystemArtifactStore, ExtractionJobError> {
    if !settings.artifact_dir.trim().is_empty() {
        return FileSystemArtifactStore::new(&settings.artifact_dir).map_err(Into::into);
    }
    if !settings.s3_bucket.trim().is_empty() {
        return Err(ExtractionJobError::StorageUnavailable {
            code: "artifact.s3_not_ported",
            message: "S3 artifact storage is not available on the Rust server yet. Set WEB_ARTIFACT_DIR for local filesystem storage, or use the Python process.".into(),
        });
    }
    Err(ExtractionJobError::StorageUnavailable {
        code: "artifact.storage_unavailable",
        message: "Object storage is not configured. Set WEB_ARTIFACT_DIR (or WEB_S3_BUCKET on Python).".into(),
    })
}

pub fn sanitize_pdf_filename(filename: Option<&str>) -> String {
    let raw = filename.unwrap_or("document.pdf").trim().replace('\\', "/");
    let name = raw.rsplit('/').next().unwrap_or("document.pdf");
    let cleaned: String = name
        .chars()
        .map(|c| {
            if c.is_ascii_alphanumeric() || matches!(c, '.' | '_' | '-') {
                c
            } else {
                '_'
            }
        })
        .collect();
    let mut cleaned = cleaned.trim_matches(|c| c == '.' || c == '_').to_string();
    if cleaned.is_empty() {
        cleaned = "document.pdf".into();
    }
    if !cleaned.to_ascii_lowercase().ends_with(".pdf") {
        cleaned.push_str(".pdf");
    }
    cleaned.chars().take(180).collect()
}

pub fn validate_pdf_magic(
    content: &[u8],
    content_type: Option<&str>,
) -> Result<(), ExtractionJobError> {
    if content.len() < 4 || !content.starts_with(b"%PDF") {
        return Err(ExtractionJobError::Validation {
            code: "unsupported_media",
            message: "Only PDF documents are accepted.".into(),
        });
    }
    if let Some(ct) = content_type {
        let normalized = ct.split(';').next().unwrap_or("").trim().to_ascii_lowercase();
        if !normalized.is_empty()
            && normalized != "application/pdf"
            && normalized != "application/x-pdf"
        {
            return Err(ExtractionJobError::Validation {
                code: "unsupported_media",
                message: "Only PDF documents are accepted.".into(),
            });
        }
    }
    Ok(())
}

pub fn fingerprint_sha256(payload: &Value) -> String {
    let canonical = serde_json::to_string(payload).unwrap_or_else(|_| "{}".into());
    // Match Python separators=(",", ":") + sort_keys via BTreeMap-style Value Object
    // serde_json::Map is ordered by insertion; rebuild sorted.
    let sorted = sort_json(payload);
    let canonical = serde_json::to_string(&sorted).unwrap_or(canonical);
    hex_encode(&Sha256::digest(canonical.as_bytes()))
}

fn sort_json(value: &Value) -> Value {
    match value {
        Value::Object(map) => {
            let mut keys: Vec<_> = map.keys().cloned().collect();
            keys.sort();
            let mut out = serde_json::Map::new();
            for key in keys {
                if let Some(v) = map.get(&key) {
                    out.insert(key, sort_json(v));
                }
            }
            Value::Object(out)
        }
        Value::Array(items) => Value::Array(items.iter().map(sort_json).collect()),
        other => other.clone(),
    }
}

pub fn sha256_hex(content: &[u8]) -> String {
    hex_encode(&Sha256::digest(content))
}
