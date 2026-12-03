//! Domain and platform logic mirroring Python `core/`.
//!
//! Must not depend on `tni-web` (no Axum/HTTP types).

pub mod canonical_policy;
pub mod platform;

use sqlx::postgres::PgPoolOptions;
use sqlx::sqlite::SqlitePoolOptions;
use sqlx::{Pool, Postgres, Sqlite};
use thiserror::Error;

pub use canonical_policy::CanonicalPolicyDraft;
pub use platform::config::{ConfigError, WebSettings};
pub use platform::production::{ProductionError, ProductionIssue};

#[derive(Debug, Error)]
pub enum RuntimeError {
    #[error("database is not configured")]
    DatabaseNotConfigured,
    #[error(transparent)]
    Sqlx(#[from] sqlx::Error),
}

#[derive(Clone)]
enum DbPool {
    Postgres(Pool<Postgres>),
    Sqlite(Pool<Sqlite>),
}

/// Minimal stand-in for Python `AppRuntime` during the scaffold phase.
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
                Some(DbPool::Sqlite(
                    SqlitePoolOptions::new()
                        .max_connections(1)
                        .connect(&url)
                        .await?,
                ))
            }
            None => None,
        };
        Ok(Self { settings, pool })
    }

    pub fn for_tests(settings: WebSettings) -> Self {
        Self {
            settings,
            pool: None,
        }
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