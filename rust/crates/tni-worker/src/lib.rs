//! Worker library: claim + execute durable jobs (stub / fake provider).
//! Python Celery task names to preserve as capability IDs:
//! `jobs.execute`, `jobs.reconcile`, `jobs.cleanup_artifacts`,
//! `bitrix.sync_changed`, `bitrix.sync_full`, `ops.operational_smoke`.

use tni_core::{
    AppRuntime, ExecuteError, ExecuteOutcome, ExtractionJobExecutor, RuntimeError,
};

pub fn known_task_names() -> &'static [&'static str] {
    &[
        "ops.operational_smoke",
        "jobs.execute",
        "jobs.reconcile",
        "jobs.cleanup_artifacts",
        "bitrix.sync_changed",
        "bitrix.sync_full",
    ]
}

/// Run `jobs.execute` for one job UUID (system worker; no actor filter).
pub async fn execute_job(
    runtime: &AppRuntime,
    job_uuid: &str,
) -> Result<ExecuteOutcome, ExecuteError> {
    runtime.dispatch_job(job_uuid, None).await
}

/// Claim pending `job.execute` outbox rows and run the extraction stub/fake path.
pub async fn drain_pending_extraction_jobs(
    runtime: &AppRuntime,
    limit: i64,
) -> Result<Vec<ExecuteOutcome>, WorkerError> {
    let pool = runtime.pool().ok_or(WorkerError::DatabaseNotConfigured)?;
    let job_uuids = list_pending_execute_job_uuids(pool, limit).await?;
    let executor = ExtractionJobExecutor::new(pool, &runtime.settings);
    let mut outcomes = Vec::new();
    for job_uuid in job_uuids {
        match executor.execute(&job_uuid, None).await {
            Ok(outcome) => outcomes.push(outcome),
            Err(ExecuteError::NotClaimable) => continue,
            Err(err) => return Err(WorkerError::Execute(err)),
        }
    }
    Ok(outcomes)
}

async fn list_pending_execute_job_uuids(
    pool: &tni_core::DbPool,
    limit: i64,
) -> Result<Vec<String>, sqlx::Error> {
    match pool {
        tni_core::DbPool::Sqlite(pool) => {
            sqlx::query_scalar::<_, String>(
                r#"
                SELECT j.job_uuid
                FROM job_outbox o
                JOIN jobs j ON j.id = o.job_id
                WHERE o.topic = 'job.execute'
                  AND o.status IN ('pending', 'dispatching')
                  AND j.status = 'queued'
                ORDER BY o.id ASC
                LIMIT ?
                "#,
            )
            .bind(limit)
            .fetch_all(pool)
            .await
        }
        tni_core::DbPool::Postgres(pool) => {
            sqlx::query_scalar::<_, String>(
                r#"
                SELECT j.job_uuid
                FROM job_outbox o
                JOIN jobs j ON j.id = o.job_id
                WHERE o.topic = 'job.execute'
                  AND o.status IN ('pending', 'dispatching')
                  AND j.status = 'queued'
                ORDER BY o.id ASC
                LIMIT $1
                "#,
            )
            .bind(limit)
            .fetch_all(pool)
            .await
        }
    }
}

#[derive(Debug, thiserror::Error)]
pub enum WorkerError {
    #[error("database is not configured")]
    DatabaseNotConfigured,
    #[error(transparent)]
    Execute(#[from] ExecuteError),
    #[error(transparent)]
    Sqlx(#[from] sqlx::Error),
    #[error(transparent)]
    Runtime(#[from] RuntimeError),
}
