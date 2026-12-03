//! Local SQLite schema helpers for tables already owned by Alembic on Postgres.
//!
//! Does **not** invent a parallel schema: column names/types match
//! `alembic/versions/b7e2d6c9a4f1_add_app_users_and_oauth_states.py` and
//! `alembic/versions/f2a3b4c5d6e7_add_web_sessions.py` (plus later nullable
//! columns that local login does not require).

use sqlx::SqlitePool;

use crate::RuntimeError;

/// Ensure `app_users` + `web_sessions` exist for local SQLite development.
/// Postgres remains Alembic-authoritative; this is never called for Postgres pools.
pub async fn ensure_sqlite_auth_tables(pool: &SqlitePool) -> Result<(), RuntimeError> {
    sqlx::query(
        r#"
        CREATE TABLE IF NOT EXISTS app_users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            email TEXT NOT NULL UNIQUE,
            name TEXT,
            domain TEXT,
            role TEXT NOT NULL,
            status TEXT NOT NULL,
            approved_by TEXT,
            approved_at TEXT,
            created_at TEXT,
            updated_at TEXT,
            last_login_at TEXT,
            last_seen_at TEXT,
            google_subject TEXT,
            google_issuer TEXT,
            bitrix_user_id TEXT
        )
        "#,
    )
    .execute(pool)
    .await?;

    sqlx::query(
        r#"
        CREATE TABLE IF NOT EXISTS web_sessions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            app_user_id INTEGER NOT NULL REFERENCES app_users(id) ON DELETE CASCADE,
            token_hash TEXT NOT NULL UNIQUE,
            csrf_token TEXT NOT NULL,
            created_at TEXT NOT NULL,
            last_seen_at TEXT NOT NULL,
            idle_expires_at TEXT NOT NULL,
            absolute_expires_at TEXT NOT NULL,
            recently_authenticated_at TEXT NOT NULL,
            revoked_at TEXT,
            revoked_reason TEXT,
            rotated_from_id INTEGER REFERENCES web_sessions(id) ON DELETE SET NULL
        )
        "#,
    )
    .execute(pool)
    .await?;

    sqlx::query(
        "CREATE INDEX IF NOT EXISTS ix_web_sessions_app_user_id ON web_sessions (app_user_id)",
    )
    .execute(pool)
    .await?;
    sqlx::query(
        "CREATE UNIQUE INDEX IF NOT EXISTS ix_web_sessions_token_hash ON web_sessions (token_hash)",
    )
    .execute(pool)
    .await?;
    sqlx::query(
        "CREATE INDEX IF NOT EXISTS ix_web_sessions_idle_expires_at ON web_sessions (idle_expires_at)",
    )
    .execute(pool)
    .await?;
    sqlx::query(
        "CREATE INDEX IF NOT EXISTS ix_web_sessions_absolute_expires_at ON web_sessions (absolute_expires_at)",
    )
    .execute(pool)
    .await?;
    sqlx::query("CREATE INDEX IF NOT EXISTS ix_web_sessions_revoked_at ON web_sessions (revoked_at)")
        .execute(pool)
        .await?;
    sqlx::query(
        "CREATE INDEX IF NOT EXISTS ix_web_sessions_user_active ON web_sessions (app_user_id, revoked_at)",
    )
    .execute(pool)
    .await?;

    sqlx::query(
        r#"
        CREATE TABLE IF NOT EXISTS web_auth_attempts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            state_hash TEXT NOT NULL UNIQUE,
            binding_hash TEXT NOT NULL,
            code_verifier TEXT NOT NULL,
            nonce TEXT NOT NULL,
            return_to TEXT NOT NULL,
            created_at TEXT NOT NULL,
            expires_at TEXT NOT NULL,
            consumed_at TEXT
        )
        "#,
    )
    .execute(pool)
    .await?;
    sqlx::query(
        "CREATE UNIQUE INDEX IF NOT EXISTS ix_web_auth_attempts_state_hash ON web_auth_attempts (state_hash)",
    )
    .execute(pool)
    .await?;
    sqlx::query(
        "CREATE INDEX IF NOT EXISTS ix_web_auth_attempts_binding_hash ON web_auth_attempts (binding_hash)",
    )
    .execute(pool)
    .await?;
    sqlx::query(
        "CREATE INDEX IF NOT EXISTS ix_web_auth_attempts_expires_at ON web_auth_attempts (expires_at)",
    )
    .execute(pool)
    .await?;
    sqlx::query(
        "CREATE INDEX IF NOT EXISTS ix_web_auth_attempts_consumed_at ON web_auth_attempts (consumed_at)",
    )
    .execute(pool)
    .await?;

    ensure_sqlite_job_tables(pool).await?;
    Ok(())
}

/// Ensure `jobs` / `job_outbox` / `artifacts` for local SQLite (Alembic-aligned names).
/// Skips the `artifacts.policy_id → policies` FK so local smoke DBs need no policy tables.
pub async fn ensure_sqlite_job_tables(pool: &SqlitePool) -> Result<(), RuntimeError> {
    sqlx::query(
        r#"
        CREATE TABLE IF NOT EXISTS jobs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            job_uuid TEXT NOT NULL UNIQUE,
            job_type TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'queued',
            request_json TEXT NOT NULL,
            request_fingerprint TEXT NOT NULL,
            idempotency_key TEXT,
            actor_user_id INTEGER REFERENCES app_users(id) ON DELETE SET NULL,
            progress_current INTEGER NOT NULL DEFAULT 0,
            progress_total INTEGER,
            attempt_count INTEGER NOT NULL DEFAULT 0,
            max_attempts INTEGER NOT NULL DEFAULT 3,
            available_at TEXT NOT NULL,
            lease_owner TEXT,
            lease_token TEXT,
            lease_expires_at TEXT,
            heartbeat_at TEXT,
            started_at TEXT,
            finished_at TEXT,
            cancellation_requested INTEGER NOT NULL DEFAULT 0,
            result_summary_json TEXT NOT NULL DEFAULT '{}',
            error_code TEXT,
            error_detail TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            UNIQUE (actor_user_id, idempotency_key)
        )
        "#,
    )
    .execute(pool)
    .await?;

    sqlx::query(
        r#"
        CREATE TABLE IF NOT EXISTS job_outbox (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            message_uuid TEXT NOT NULL UNIQUE,
            job_id INTEGER NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
            topic TEXT NOT NULL DEFAULT 'job.execute',
            payload_json TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending',
            attempt_count INTEGER NOT NULL DEFAULT 0,
            available_at TEXT NOT NULL,
            lease_owner TEXT,
            lease_token TEXT,
            lease_expires_at TEXT,
            last_error_code TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            dispatched_at TEXT,
            UNIQUE (job_id, topic)
        )
        "#,
    )
    .execute(pool)
    .await?;

    sqlx::query(
        r#"
        CREATE TABLE IF NOT EXISTS artifacts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            artifact_uuid TEXT NOT NULL UNIQUE,
            job_id INTEGER NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
            result_slot TEXT NOT NULL DEFAULT 'result',
            kind TEXT NOT NULL,
            purpose TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'ready',
            storage_backend TEXT NOT NULL,
            storage_key TEXT NOT NULL,
            content_type TEXT NOT NULL,
            filename TEXT NOT NULL,
            byte_count INTEGER NOT NULL,
            sha256 TEXT NOT NULL,
            policy_id INTEGER,
            created_at TEXT NOT NULL,
            ready_at TEXT,
            expires_at TEXT,
            deleted_at TEXT,
            delete_error_code TEXT,
            UNIQUE (job_id, result_slot),
            UNIQUE (storage_backend, storage_key)
        )
        "#,
    )
    .execute(pool)
    .await?;

    sqlx::query("CREATE INDEX IF NOT EXISTS ix_jobs_status ON jobs (status)")
        .execute(pool)
        .await?;
    sqlx::query("CREATE INDEX IF NOT EXISTS ix_jobs_actor_created ON jobs (actor_user_id, created_at)")
        .execute(pool)
        .await?;
    sqlx::query("CREATE INDEX IF NOT EXISTS ix_job_outbox_job_id ON job_outbox (job_id)")
        .execute(pool)
        .await?;
    sqlx::query("CREATE INDEX IF NOT EXISTS ix_artifacts_job_status ON artifacts (job_id, status)")
        .execute(pool)
        .await?;

    Ok(())
}
