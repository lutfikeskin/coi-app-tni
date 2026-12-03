//! Claim + execute extraction jobs (stub / fake provider only).
//!
//! Default path marks jobs `failed` with `provider.not_ported`.
//! `TNI_EXTRACTION_FAKE_PROVIDER=1` (non-production only) succeeds with a
//! clearly synthetic result summary for pipeline wiring tests.

use chrono::Utc;
use serde_json::{json, Value};
use thiserror::Error;
use uuid::Uuid;

use crate::application::extraction_jobs::EXTRACTION_PROCESS_PDF_JOB_TYPE;
use crate::platform::config::WebSettings;
use crate::{DbPool, RuntimeError};

const WORKER_ID: &str = "rust-extraction-worker";
const LEASE_SECONDS: i64 = 300;

#[derive(Debug, Error)]
pub enum ExecuteError {
    #[error("job was not claimable (missing, leased, or exhausted)")]
    NotClaimable,
    #[error(transparent)]
    Runtime(#[from] RuntimeError),
    #[error(transparent)]
    Sqlx(#[from] sqlx::Error),
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ExecuteOutcome {
    pub job_uuid: String,
    pub status: String,
    pub error_code: Option<String>,
    pub used_fake_provider: bool,
}

pub struct ExtractionJobExecutor<'a> {
    pool: &'a DbPool,
    settings: &'a WebSettings,
}

impl<'a> ExtractionJobExecutor<'a> {
    pub fn new(pool: &'a DbPool, settings: &'a WebSettings) -> Self {
        Self { pool, settings }
    }

    /// Claim a queued job and finish with honest failure or synthetic fake success.
    ///
    /// When `actor_user_id` is `Some`, the claim UPDATE also requires that actor
    /// (web/inline path). Workers pass `None` and claim by `job_uuid` alone.
    pub async fn execute(
        &self,
        job_uuid: &str,
        actor_user_id: Option<i64>,
    ) -> Result<ExecuteOutcome, ExecuteError> {
        let job_uuid = job_uuid.trim();
        if job_uuid.is_empty() {
            return Err(ExecuteError::NotClaimable);
        }
        let claim = self.claim(job_uuid, actor_user_id).await?;
        self.mark_outbox_dispatched(job_uuid).await?;

        let job_type = self.load_job_type(job_uuid).await?;
        if job_type.as_deref() != Some(EXTRACTION_PROCESS_PDF_JOB_TYPE) {
            self.mark_failed(
                job_uuid,
                &claim.lease_token,
                "unsupported_job_type",
                "The extraction job type is not supported.",
            )
            .await?;
            return Ok(ExecuteOutcome {
                job_uuid: job_uuid.to_string(),
                status: "failed".into(),
                error_code: Some("unsupported_job_type".into()),
                used_fake_provider: false,
            });
        }

        if !self.has_source_artifact(job_uuid).await? {
            self.mark_failed(
                job_uuid,
                &claim.lease_token,
                "missing_source_artifact",
                "The uploaded PDF could not be found.",
            )
            .await?;
            return Ok(ExecuteOutcome {
                job_uuid: job_uuid.to_string(),
                status: "failed".into(),
                error_code: Some("missing_source_artifact".into()),
                used_fake_provider: false,
            });
        }

        if self.settings.extraction_fake_provider_enabled {
            let summary = fake_provider_summary(job_uuid);
            self.mark_succeeded(job_uuid, &claim.lease_token, &summary)
                .await?;
            return Ok(ExecuteOutcome {
                job_uuid: job_uuid.to_string(),
                status: "succeeded".into(),
                error_code: None,
                used_fake_provider: true,
            });
        }

        self.mark_failed(
            job_uuid,
            &claim.lease_token,
            "provider.not_ported",
            "Extraction provider is not available on the Rust server yet. \
             Use the Python worker, or set TNI_EXTRACTION_FAKE_PROVIDER=1 for local wiring tests only.",
        )
        .await?;
        Ok(ExecuteOutcome {
            job_uuid: job_uuid.to_string(),
            status: "failed".into(),
            error_code: Some("provider.not_ported".into()),
            used_fake_provider: false,
        })
    }

    async fn claim(
        &self,
        job_uuid: &str,
        actor_user_id: Option<i64>,
    ) -> Result<Claim, ExecuteError> {
        let now = Utc::now().format("%Y-%m-%d %H:%M:%S%.f").to_string();
        let lease_token = Uuid::new_v4().to_string();
        let lease_expires = (Utc::now() + chrono::Duration::seconds(LEASE_SECONDS))
            .format("%Y-%m-%d %H:%M:%S%.f")
            .to_string();

        let changed = match (self.pool, actor_user_id) {
            (DbPool::Sqlite(pool), None) => {
                sqlx::query(
                    r#"
                    UPDATE jobs
                    SET status = 'running',
                        lease_owner = ?,
                        lease_token = ?,
                        lease_expires_at = ?,
                        heartbeat_at = ?,
                        started_at = COALESCE(started_at, ?),
                        updated_at = ?,
                        attempt_count = attempt_count + 1,
                        error_code = NULL,
                        error_detail = NULL
                    WHERE job_uuid = ?
                      AND available_at <= ?
                      AND attempt_count < max_attempts
                      AND (
                        status = 'queued'
                        OR (status = 'running' AND lease_expires_at IS NOT NULL AND lease_expires_at <= ?)
                      )
                    "#,
                )
                .bind(WORKER_ID)
                .bind(&lease_token)
                .bind(&lease_expires)
                .bind(&now)
                .bind(&now)
                .bind(&now)
                .bind(job_uuid)
                .bind(&now)
                .bind(&now)
                .execute(pool)
                .await?
                .rows_affected()
            }
            (DbPool::Sqlite(pool), Some(actor)) => {
                sqlx::query(
                    r#"
                    UPDATE jobs
                    SET status = 'running',
                        lease_owner = ?,
                        lease_token = ?,
                        lease_expires_at = ?,
                        heartbeat_at = ?,
                        started_at = COALESCE(started_at, ?),
                        updated_at = ?,
                        attempt_count = attempt_count + 1,
                        error_code = NULL,
                        error_detail = NULL
                    WHERE job_uuid = ?
                      AND actor_user_id = ?
                      AND available_at <= ?
                      AND attempt_count < max_attempts
                      AND (
                        status = 'queued'
                        OR (status = 'running' AND lease_expires_at IS NOT NULL AND lease_expires_at <= ?)
                      )
                    "#,
                )
                .bind(WORKER_ID)
                .bind(&lease_token)
                .bind(&lease_expires)
                .bind(&now)
                .bind(&now)
                .bind(&now)
                .bind(job_uuid)
                .bind(actor)
                .bind(&now)
                .bind(&now)
                .execute(pool)
                .await?
                .rows_affected()
            }
            (DbPool::Postgres(pool), None) => {
                sqlx::query(
                    r#"
                    UPDATE jobs
                    SET status = 'running',
                        lease_owner = $1,
                        lease_token = $2,
                        lease_expires_at = NOW() + ($3 || ' seconds')::interval,
                        heartbeat_at = NOW(),
                        started_at = COALESCE(started_at, NOW()),
                        updated_at = NOW(),
                        attempt_count = attempt_count + 1,
                        error_code = NULL,
                        error_detail = NULL
                    WHERE job_uuid = $4
                      AND available_at <= NOW()
                      AND attempt_count < max_attempts
                      AND (
                        status = 'queued'
                        OR (status = 'running' AND lease_expires_at IS NOT NULL AND lease_expires_at <= NOW())
                      )
                    "#,
                )
                .bind(WORKER_ID)
                .bind(&lease_token)
                .bind(LEASE_SECONDS.to_string())
                .bind(job_uuid)
                .execute(pool)
                .await?
                .rows_affected()
            }
            (DbPool::Postgres(pool), Some(actor)) => {
                sqlx::query(
                    r#"
                    UPDATE jobs
                    SET status = 'running',
                        lease_owner = $1,
                        lease_token = $2,
                        lease_expires_at = NOW() + ($3 || ' seconds')::interval,
                        heartbeat_at = NOW(),
                        started_at = COALESCE(started_at, NOW()),
                        updated_at = NOW(),
                        attempt_count = attempt_count + 1,
                        error_code = NULL,
                        error_detail = NULL
                    WHERE job_uuid = $4
                      AND actor_user_id = $5
                      AND available_at <= NOW()
                      AND attempt_count < max_attempts
                      AND (
                        status = 'queued'
                        OR (status = 'running' AND lease_expires_at IS NOT NULL AND lease_expires_at <= NOW())
                      )
                    "#,
                )
                .bind(WORKER_ID)
                .bind(&lease_token)
                .bind(LEASE_SECONDS.to_string())
                .bind(job_uuid)
                .bind(actor as i32)
                .execute(pool)
                .await?
                .rows_affected()
            }
        };
        if changed != 1 {
            return Err(ExecuteError::NotClaimable);
        }
        Ok(Claim { lease_token })
    }

    async fn mark_outbox_dispatched(&self, job_uuid: &str) -> Result<(), ExecuteError> {
        let now = Utc::now().format("%Y-%m-%d %H:%M:%S%.f").to_string();
        match self.pool {
            DbPool::Sqlite(pool) => {
                sqlx::query(
                    r#"
                    UPDATE job_outbox
                    SET status = 'dispatched',
                        dispatched_at = ?,
                        updated_at = ?,
                        lease_owner = NULL,
                        lease_token = NULL,
                        lease_expires_at = NULL
                    WHERE job_id = (SELECT id FROM jobs WHERE job_uuid = ?)
                      AND topic = 'job.execute'
                      AND status IN ('pending', 'dispatching')
                    "#,
                )
                .bind(&now)
                .bind(&now)
                .bind(job_uuid)
                .execute(pool)
                .await?;
            }
            DbPool::Postgres(pool) => {
                sqlx::query(
                    r#"
                    UPDATE job_outbox
                    SET status = 'dispatched',
                        dispatched_at = NOW(),
                        updated_at = NOW(),
                        lease_owner = NULL,
                        lease_token = NULL,
                        lease_expires_at = NULL
                    WHERE job_id = (SELECT id FROM jobs WHERE job_uuid = $1)
                      AND topic = 'job.execute'
                      AND status IN ('pending', 'dispatching')
                    "#,
                )
                .bind(job_uuid)
                .execute(pool)
                .await?;
            }
        }
        Ok(())
    }

    async fn load_job_type(&self, job_uuid: &str) -> Result<Option<String>, ExecuteError> {
        let row = match self.pool {
            DbPool::Sqlite(pool) => {
                sqlx::query_scalar::<_, String>("SELECT job_type FROM jobs WHERE job_uuid = ?")
                    .bind(job_uuid)
                    .fetch_optional(pool)
                    .await?
            }
            DbPool::Postgres(pool) => {
                sqlx::query_scalar::<_, String>("SELECT job_type FROM jobs WHERE job_uuid = $1")
                    .bind(job_uuid)
                    .fetch_optional(pool)
                    .await?
            }
        };
        Ok(row)
    }

    async fn has_source_artifact(&self, job_uuid: &str) -> Result<bool, ExecuteError> {
        let count = match self.pool {
            DbPool::Sqlite(pool) => {
                sqlx::query_scalar::<_, i64>(
                    r#"
                    SELECT COUNT(*) FROM artifacts a
                    JOIN jobs j ON j.id = a.job_id
                    WHERE j.job_uuid = ? AND a.result_slot = 'source'
                    "#,
                )
                .bind(job_uuid)
                .fetch_one(pool)
                .await?
            }
            DbPool::Postgres(pool) => {
                sqlx::query_scalar::<_, i64>(
                    r#"
                    SELECT COUNT(*) FROM artifacts a
                    JOIN jobs j ON j.id = a.job_id
                    WHERE j.job_uuid = $1 AND a.result_slot = 'source'
                    "#,
                )
                .bind(job_uuid)
                .fetch_one(pool)
                .await?
            }
        };
        Ok(count > 0)
    }

    async fn mark_failed(
        &self,
        job_uuid: &str,
        lease_token: &str,
        error_code: &str,
        message: &str,
    ) -> Result<(), ExecuteError> {
        let now = Utc::now().format("%Y-%m-%d %H:%M:%S%.f").to_string();
        let code: String = error_code.chars().take(100).collect();
        let detail: String = message.chars().take(500).collect();
        let changed = match self.pool {
            DbPool::Sqlite(pool) => {
                sqlx::query(
                    r#"
                    UPDATE jobs
                    SET status = 'failed',
                        error_code = ?,
                        error_detail = ?,
                        finished_at = ?,
                        updated_at = ?,
                        lease_owner = NULL,
                        lease_token = NULL,
                        lease_expires_at = NULL
                    WHERE job_uuid = ? AND status = 'running' AND lease_token = ?
                    "#,
                )
                .bind(&code)
                .bind(&detail)
                .bind(&now)
                .bind(&now)
                .bind(job_uuid)
                .bind(lease_token)
                .execute(pool)
                .await?
                .rows_affected()
            }
            DbPool::Postgres(pool) => {
                sqlx::query(
                    r#"
                    UPDATE jobs
                    SET status = 'failed',
                        error_code = $1,
                        error_detail = $2,
                        finished_at = NOW(),
                        updated_at = NOW(),
                        lease_owner = NULL,
                        lease_token = NULL,
                        lease_expires_at = NULL
                    WHERE job_uuid = $3 AND status = 'running' AND lease_token = $4
                    "#,
                )
                .bind(&code)
                .bind(&detail)
                .bind(job_uuid)
                .bind(lease_token)
                .execute(pool)
                .await?
                .rows_affected()
            }
        };
        if changed != 1 {
            return Err(ExecuteError::NotClaimable);
        }
        Ok(())
    }

    async fn mark_succeeded(
        &self,
        job_uuid: &str,
        lease_token: &str,
        summary: &Value,
    ) -> Result<(), ExecuteError> {
        let now = Utc::now().format("%Y-%m-%d %H:%M:%S%.f").to_string();
        let summary_text = summary.to_string();
        let changed = match self.pool {
            DbPool::Sqlite(pool) => {
                sqlx::query(
                    r#"
                    UPDATE jobs
                    SET status = 'succeeded',
                        result_summary_json = ?,
                        progress_current = 1,
                        progress_total = 1,
                        finished_at = ?,
                        updated_at = ?,
                        lease_owner = NULL,
                        lease_token = NULL,
                        lease_expires_at = NULL,
                        error_code = NULL,
                        error_detail = NULL
                    WHERE job_uuid = ? AND status = 'running' AND lease_token = ?
                    "#,
                )
                .bind(&summary_text)
                .bind(&now)
                .bind(&now)
                .bind(job_uuid)
                .bind(lease_token)
                .execute(pool)
                .await?
                .rows_affected()
            }
            DbPool::Postgres(pool) => {
                sqlx::query(
                    r#"
                    UPDATE jobs
                    SET status = 'succeeded',
                        result_summary_json = $1::jsonb,
                        progress_current = 1,
                        progress_total = 1,
                        finished_at = NOW(),
                        updated_at = NOW(),
                        lease_owner = NULL,
                        lease_token = NULL,
                        lease_expires_at = NULL,
                        error_code = NULL,
                        error_detail = NULL
                    WHERE job_uuid = $2 AND status = 'running' AND lease_token = $3
                    "#,
                )
                .bind(&summary_text)
                .bind(job_uuid)
                .bind(lease_token)
                .execute(pool)
                .await?
                .rows_affected()
            }
        };
        if changed != 1 {
            return Err(ExecuteError::NotClaimable);
        }
        Ok(())
    }
}

struct Claim {
    lease_token: String,
}

fn fake_provider_summary(job_uuid: &str) -> Value {
    json!({
        "synthetic": true,
        "fake_provider": true,
        "outcome": "fake_provider_success",
        "message": "Synthetic fixture from TNI_EXTRACTION_FAKE_PROVIDER; not a real extraction.",
        "job_uuid": job_uuid,
        // Leave review_disposition unset so the queue shows "Ready to review"
        // without inventing a PASS/canonical policy payload.
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::application::extraction_jobs::{sha256_hex, ExtractionJobService};
    use crate::platform::config::WebSettings;
    use crate::AppRuntime;

    fn minimal_pdf() -> Vec<u8> {
        let mut bytes = b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n".to_vec();
        bytes.extend_from_slice(b"1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n");
        bytes
    }

    #[tokio::test]
    async fn execute_fail_closed_without_fake_provider() {
        let dir = tempfile::tempdir().unwrap();
        let mut settings = WebSettings::default();
        settings.extraction_jobs_inline_enabled = true;
        settings.artifact_dir = dir.path().join("artifacts").display().to_string();
        settings.sqlite_db_path = dir.path().join("exec.db");
        let runtime = AppRuntime::from_settings(settings).await.unwrap();
        let users = runtime.app_users().unwrap();
        let user_id = users.upsert_local_admin("exec@example.test").await.unwrap();
        let jobs = ExtractionJobService::new(runtime.pool().unwrap(), &runtime.settings);
        let pdf = minimal_pdf();
        let sha = sha256_hex(&pdf);
        let created = jobs
            .create_process_pdf_job(
                user_id,
                &pdf,
                Some("x.pdf"),
                Some("application/pdf"),
                &sha,
                "idem-exec-1",
                None,
                false,
            )
            .await
            .unwrap();
        let outcome = runtime
            .dispatch_job(&created.job_uuid, Some(user_id))
            .await
            .unwrap();
        assert_eq!(outcome.status, "failed");
        assert_eq!(outcome.error_code.as_deref(), Some("provider.not_ported"));
        assert!(!outcome.used_fake_provider);
    }

    #[tokio::test]
    async fn execute_fake_provider_succeeds_synthetically() {
        let dir = tempfile::tempdir().unwrap();
        let mut settings = WebSettings::default();
        settings.extraction_jobs_inline_enabled = true;
        settings.extraction_fake_provider_enabled = true;
        settings.artifact_dir = dir.path().join("artifacts").display().to_string();
        settings.sqlite_db_path = dir.path().join("fake-exec.db");
        let runtime = AppRuntime::from_settings(settings).await.unwrap();
        let users = runtime.app_users().unwrap();
        let user_id = users.upsert_local_admin("fake@example.test").await.unwrap();
        let jobs = ExtractionJobService::new(runtime.pool().unwrap(), &runtime.settings);
        let pdf = minimal_pdf();
        let sha = sha256_hex(&pdf);
        let created = jobs
            .create_process_pdf_job(
                user_id,
                &pdf,
                Some("fake.pdf"),
                Some("application/pdf"),
                &sha,
                "idem-fake-1",
                None,
                false,
            )
            .await
            .unwrap();
        let outcome = runtime
            .dispatch_job(&created.job_uuid, Some(user_id))
            .await
            .unwrap();
        assert_eq!(outcome.status, "succeeded");
        assert!(outcome.used_fake_provider);
        assert!(outcome.error_code.is_none());
    }

    #[tokio::test]
    async fn claim_rejects_wrong_actor() {
        let dir = tempfile::tempdir().unwrap();
        let mut settings = WebSettings::default();
        settings.extraction_jobs_inline_enabled = true;
        settings.artifact_dir = dir.path().join("artifacts").display().to_string();
        settings.sqlite_db_path = dir.path().join("actor.db");
        let runtime = AppRuntime::from_settings(settings).await.unwrap();
        let users = runtime.app_users().unwrap();
        let owner = users.upsert_local_admin("owner@example.test").await.unwrap();
        let other = users.upsert_local_admin("other@example.test").await.unwrap();
        let jobs = ExtractionJobService::new(runtime.pool().unwrap(), &runtime.settings);
        let pdf = minimal_pdf();
        let sha = sha256_hex(&pdf);
        let created = jobs
            .create_process_pdf_job(
                owner,
                &pdf,
                Some("owned.pdf"),
                Some("application/pdf"),
                &sha,
                "idem-actor-1",
                None,
                false,
            )
            .await
            .unwrap();
        let err = runtime
            .dispatch_job(&created.job_uuid, Some(other))
            .await
            .unwrap_err();
        assert!(matches!(err, ExecuteError::NotClaimable));
    }
}
