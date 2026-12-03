//! Domain and platform logic mirroring Python `core/`.
//!
//! Must not depend on `tni-web` (no Axum/HTTP types).

pub mod application;
pub mod canonical_policy;
pub mod crypto;
pub mod platform;

use sqlx::postgres::PgPoolOptions;
use sqlx::sqlite::SqlitePoolOptions;
use sqlx::{Pool, Postgres, Sqlite};
use thiserror::Error;

pub use application::app_users::{AppUserService, GoogleLoginError, GoogleLoginResolution};
pub use application::extraction_executor::{
    ExecuteError, ExecuteOutcome, ExtractionJobExecutor,
};
pub use application::extraction_jobs::{
    CreatedExtractionJob, ExtractionJobError, ExtractionJobRow, ExtractionJobService,
};
pub use application::web_auth_attempts::{ConsumedAuthAttempt, CreatedAuthAttempt, WebAuthAttemptService};
pub use application::web_sessions::{CreatedWebSession, ResolvedWebSession, WebSessionService};
pub use canonical_policy::CanonicalPolicyDraft;
pub use platform::config::{ConfigError, WebSettings};
pub use platform::production::{ProductionError, ProductionIssue};
// `DbPool` is public for integration tests that inspect dialect-specific state.

#[derive(Debug, Error)]
pub enum RuntimeError {
    #[error("database is not configured")]
    DatabaseNotConfigured,
    #[error("invalid role")]
    InvalidRole,
    #[error(transparent)]
    Sqlx(#[from] sqlx::Error),
}

#[derive(Clone)]
pub enum DbPool {
    Postgres(Pool<Postgres>),
    Sqlite(Pool<Sqlite>),
}

/// Minimal stand-in for Python `AppRuntime` during the strangler phase.
#[derive(Clone)]
pub struct AppRuntime {
    pub settings: WebSettings,
    pool: Option<DbPool>,
}

impl AppRuntime {
    pub async fn from_settings(settings: WebSettings) -> Result<Self, RuntimeError> {
        let pool = match settings.database_url.as_ref() {
            Some(url) => Some(DbPool::Postgres(
                PgPoolOptions::new()
                    .max_connections(5)
                    .connect(url)
                    .await?,
            )),
            None if !settings.is_production() => {
                if let Some(parent) = settings.sqlite_db_path.parent() {
                    let _ = std::fs::create_dir_all(parent);
                }
                let path = settings.sqlite_db_path.display().to_string().replace('\\', "/");
                let url = format!("sqlite://{path}?mode=rwc");
                let pool = SqlitePoolOptions::new()
                    .max_connections(1)
                    .connect(&url)
                    .await?;
                platform::schema::ensure_sqlite_auth_tables(&pool).await?;
                Some(DbPool::Sqlite(pool))
            }
            None => None,
        };
        Ok(Self { settings, pool })
    }

    /// Test helper with no database (health-only paths).
    pub fn for_tests(settings: WebSettings) -> Self {
        Self {
            settings,
            pool: None,
        }
    }

    /// Open a temporary SQLite database with auth tables for integration tests.
    pub async fn for_sqlite_tests(
        settings: WebSettings,
        db_path: &std::path::Path,
    ) -> Result<Self, RuntimeError> {
        let mut settings = settings;
        settings.sqlite_db_path = db_path.to_path_buf();
        settings.database_url = None;
        Self::from_settings(settings).await
    }

    pub fn pool(&self) -> Option<&DbPool> {
        self.pool.as_ref()
    }

    pub fn web_sessions(&self) -> Result<WebSessionService<'_>, RuntimeError> {
        let pool = self.pool.as_ref().ok_or(RuntimeError::DatabaseNotConfigured)?;
        Ok(WebSessionService::new(
            pool,
            self.settings.session_absolute_hours,
            self.settings.session_idle_minutes,
        ))
    }

    pub fn app_users(&self) -> Result<AppUserService<'_>, RuntimeError> {
        let pool = self.pool.as_ref().ok_or(RuntimeError::DatabaseNotConfigured)?;
        Ok(AppUserService::new(pool))
    }

    pub fn web_auth_attempts(&self) -> Result<WebAuthAttemptService<'_>, RuntimeError> {
        let pool = self.pool.as_ref().ok_or(RuntimeError::DatabaseNotConfigured)?;
        Ok(WebAuthAttemptService::new(pool))
    }


    pub fn extraction_jobs(&self) -> Result<ExtractionJobService<'_>, RuntimeError> {
        let pool = self.pool.as_ref().ok_or(RuntimeError::DatabaseNotConfigured)?;
        Ok(ExtractionJobService::new(pool, &self.settings))
    }

    pub fn extraction_executor(&self) -> Result<ExtractionJobExecutor<'_>, RuntimeError> {
        let pool = self.pool.as_ref().ok_or(RuntimeError::DatabaseNotConfigured)?;
        Ok(ExtractionJobExecutor::new(pool, &self.settings))
    }

    /// Inline/Celery-equivalent dispatch: claim + stub/fake execute (no Gemini).
    ///
    /// Pass `actor_user_id` for web/inline calls so claim stays actor-scoped.
    pub async fn dispatch_job(
        &self,
        job_uuid: &str,
        actor_user_id: Option<i64>,
    ) -> Result<ExecuteOutcome, ExecuteError> {
        self.extraction_executor()?
            .execute(job_uuid, actor_user_id)
            .await
    }

    /// Mirrors Python `GET /health/ready` DB probe.
    pub async fn database_ready(&self) -> Result<(), RuntimeError> {
        match &self.pool {
            Some(DbPool::Postgres(pool)) => {
                sqlx::query("SELECT 1").execute(pool).await?;
                Ok(())
            }
            Some(DbPool::Sqlite(pool)) => {
                sqlx::query("SELECT 1").execute(pool).await?;
                Ok(())
            }
            None => Err(RuntimeError::DatabaseNotConfigured),
        }
    }
}
