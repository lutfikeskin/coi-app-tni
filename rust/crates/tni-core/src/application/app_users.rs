//! AppUser helpers for local-development login.
//! Aligns with Python `AppUser` rows created by `web.routes.auth.local_login`.

use chrono::{NaiveDateTime, Utc};
use sqlx::Row;

use crate::{DbPool, RuntimeError};

pub struct AppUserService<'a> {
    pool: &'a DbPool,
}

impl<'a> AppUserService<'a> {
    pub fn new(pool: &'a DbPool) -> Self {
        Self { pool }
    }

    /// Upsert the local admin user used by `APP_PASSWORD` login.
    pub async fn upsert_local_admin(&self, email: &str) -> Result<i64, RuntimeError> {
        let email = email.trim().to_ascii_lowercase();
        let domain = email
            .rsplit_once('@')
            .map(|(_, domain)| domain.to_string())
            .unwrap_or_default();
        let now = Utc::now().naive_utc();

        if let Some(existing_id) = self.find_id_by_email(&email).await? {
            self.mark_local_admin_login(existing_id, now).await?;
            return Ok(existing_id);
        }

        match self.pool {
            DbPool::Postgres(pool) => {
                let id = sqlx::query_scalar::<_, i32>(
                    r#"
                    INSERT INTO app_users (
                        email, name, domain, role, status, approved_by, approved_at,
                        created_at, updated_at, last_login_at, last_seen_at
                    ) VALUES ($1, $2, $3, 'admin', 'approved', 'LOCAL_DEVELOPMENT', $4, $5, $6, $7, $8)
                    RETURNING id
                    "#,
                )
                .bind(&email)
                .bind("Local administrator")
                .bind(&domain)
                .bind(now)
                .bind(now)
                .bind(now)
                .bind(now)
                .bind(now)
                .fetch_one(pool)
                .await?;
                Ok(i64::from(id))
            }
            DbPool::Sqlite(pool) => {
                let result = sqlx::query(
                    r#"
                    INSERT INTO app_users (
                        email, name, domain, role, status, approved_by, approved_at,
                        created_at, updated_at, last_login_at, last_seen_at
                    ) VALUES (?, ?, ?, 'admin', 'approved', 'LOCAL_DEVELOPMENT', ?, ?, ?, ?, ?)
                    "#,
                )
                .bind(&email)
                .bind("Local administrator")
                .bind(&domain)
                .bind(now)
                .bind(now)
                .bind(now)
                .bind(now)
                .bind(now)
                .execute(pool)
                .await?;
                Ok(result.last_insert_rowid())
            }
        }
    }

    async fn find_id_by_email(&self, email: &str) -> Result<Option<i64>, RuntimeError> {
        match self.pool {
            DbPool::Postgres(pool) => {
                let id = sqlx::query_scalar::<_, i32>("SELECT id FROM app_users WHERE email = $1")
                    .bind(email)
                    .fetch_optional(pool)
                    .await?;
                Ok(id.map(i64::from))
            }
            DbPool::Sqlite(pool) => {
                let row = sqlx::query("SELECT id FROM app_users WHERE email = ?")
                    .bind(email)
                    .fetch_optional(pool)
                    .await?;
                Ok(row.map(|r| r.get::<i64, _>("id")))
            }
        }
    }

    async fn mark_local_admin_login(
        &self,
        user_id: i64,
        now: NaiveDateTime,
    ) -> Result<(), RuntimeError> {
        match self.pool {
            DbPool::Postgres(pool) => {
                sqlx::query(
                    r#"
                    UPDATE app_users
                    SET role = 'admin',
                        status = 'approved',
                        last_login_at = $1,
                        last_seen_at = $2,
                        updated_at = $3
                    WHERE id = $4
                    "#,
                )
                .bind(now)
                .bind(now)
                .bind(now)
                .bind(user_id as i32)
                .execute(pool)
                .await?;
            }
            DbPool::Sqlite(pool) => {
                sqlx::query(
                    r#"
                    UPDATE app_users
                    SET role = 'admin',
                        status = 'approved',
                        last_login_at = ?,
                        last_seen_at = ?,
                        updated_at = ?
                    WHERE id = ?
                    "#,
                )
                .bind(now)
                .bind(now)
                .bind(now)
                .bind(user_id)
                .execute(pool)
                .await?;
            }
        }
        Ok(())
    }

    pub async fn count_sessions_for_user(&self, user_id: i64) -> Result<i64, RuntimeError> {
        match self.pool {
            DbPool::Postgres(pool) => {
                let count = sqlx::query_scalar::<_, i64>(
                    "SELECT COUNT(*) FROM web_sessions WHERE app_user_id = $1 AND revoked_at IS NULL",
                )
                .bind(user_id as i32)
                .fetch_one(pool)
                .await?;
                Ok(count)
            }
            DbPool::Sqlite(pool) => {
                let count = sqlx::query_scalar::<_, i64>(
                    "SELECT COUNT(*) FROM web_sessions WHERE app_user_id = ? AND revoked_at IS NULL",
                )
                .bind(user_id)
                .fetch_one(pool)
                .await?;
                Ok(count)
            }
        }
    }
}
