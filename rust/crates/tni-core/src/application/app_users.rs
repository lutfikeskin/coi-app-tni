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


#[derive(Debug, Clone, PartialEq, Eq)]
pub struct GoogleLoginResolution {
    pub user_id: i64,
    pub email: String,
    pub role: String,
    pub status: String,
}

#[derive(Debug, thiserror::Error)]
pub enum GoogleLoginError {
    #[error("subject_mismatch")]
    SubjectMismatch,
    #[error(transparent)]
    Runtime(#[from] RuntimeError),
}

impl<'a> AppUserService<'a> {
    /// Resolve/create an AppUser for a verified Google identity.
    pub async fn resolve_google_login(
        &self,
        email: &str,
        name: &str,
        google_subject: &str,
        google_issuer: &str,
        admin_emails: &[String],
        auto_approved_domains: &[String],
    ) -> Result<GoogleLoginResolution, GoogleLoginError> {
        let email = email.trim().to_ascii_lowercase();
        let domain = email
            .rsplit_once('@')
            .map(|(_, d)| d.to_string())
            .unwrap_or_default();
        let now = Utc::now().naive_utc();

        if let Some(existing) = self.find_google_row(&email).await? {
            if let Some(existing_subject) = existing.2.as_ref() {
                if existing_subject != google_subject {
                    return Err(GoogleLoginError::SubjectMismatch);
                }
            }
            let user_id = existing.0;
            let role = existing.1;
            let status = existing.3;
            self.touch_google_login(user_id, google_subject, google_issuer, now)
                .await?;
            return Ok(GoogleLoginResolution {
                user_id,
                email,
                role,
                status,
            });
        }

        let is_admin = admin_emails
            .iter()
            .any(|item| item.trim().eq_ignore_ascii_case(&email));
        let auto = auto_approved_domains
            .iter()
            .any(|item| item.trim().eq_ignore_ascii_case(&domain));
        let (role, status, approved_by) = if is_admin {
            ("admin", "approved", Some("ADMIN_EMAILS"))
        } else if auto {
            ("user", "approved", Some("AUTO_APPROVED_DOMAINS"))
        } else {
            ("user", "pending", None)
        };

        let user_id = self
            .insert_google_user(
                &email,
                name,
                &domain,
                role,
                status,
                approved_by,
                google_subject,
                google_issuer,
                now,
            )
            .await?;
        Ok(GoogleLoginResolution {
            user_id,
            email,
            role: role.into(),
            status: status.into(),
        })
    }

    async fn find_google_row(
        &self,
        email: &str,
    ) -> Result<Option<(i64, String, Option<String>, String)>, RuntimeError> {
        match self.pool {
            DbPool::Postgres(pool) => {
                let row = sqlx::query(
                    "SELECT id, role, google_subject, status FROM app_users WHERE email = $1",
                )
                .bind(email)
                .fetch_optional(pool)
                .await?;
                Ok(row.map(|r| {
                    (
                        i64::from(r.get::<i32, _>("id")),
                        r.get::<String, _>("role"),
                        r.get::<Option<String>, _>("google_subject"),
                        r.get::<String, _>("status"),
                    )
                }))
            }
            DbPool::Sqlite(pool) => {
                let row = sqlx::query(
                    "SELECT id, role, google_subject, status FROM app_users WHERE email = ?",
                )
                .bind(email)
                .fetch_optional(pool)
                .await?;
                Ok(row.map(|r| {
                    (
                        r.get::<i64, _>("id"),
                        r.get::<String, _>("role"),
                        r.get::<Option<String>, _>("google_subject"),
                        r.get::<String, _>("status"),
                    )
                }))
            }
        }
    }

    async fn touch_google_login(
        &self,
        user_id: i64,
        google_subject: &str,
        google_issuer: &str,
        now: NaiveDateTime,
    ) -> Result<(), RuntimeError> {
        match self.pool {
            DbPool::Postgres(pool) => {
                sqlx::query(
                    r#"
                    UPDATE app_users
                    SET google_subject = $1,
                        google_issuer = $2,
                        last_login_at = $3,
                        last_seen_at = $4,
                        updated_at = $5
                    WHERE id = $6
                    "#,
                )
                .bind(google_subject)
                .bind(google_issuer)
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
                    SET google_subject = ?,
                        google_issuer = ?,
                        last_login_at = ?,
                        last_seen_at = ?,
                        updated_at = ?
                    WHERE id = ?
                    "#,
                )
                .bind(google_subject)
                .bind(google_issuer)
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

    async fn insert_google_user(
        &self,
        email: &str,
        name: &str,
        domain: &str,
        role: &str,
        status: &str,
        approved_by: Option<&str>,
        google_subject: &str,
        google_issuer: &str,
        now: NaiveDateTime,
    ) -> Result<i64, RuntimeError> {
        let display = if name.trim().is_empty() { email } else { name };
        match self.pool {
            DbPool::Postgres(pool) => {
                let id = sqlx::query_scalar::<_, i32>(
                    r#"
                    INSERT INTO app_users (
                        email, name, domain, role, status, approved_by, approved_at,
                        created_at, updated_at, last_login_at, last_seen_at,
                        google_subject, google_issuer
                    ) VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13)
                    RETURNING id
                    "#,
                )
                .bind(email)
                .bind(display)
                .bind(domain)
                .bind(role)
                .bind(status)
                .bind(approved_by)
                .bind(if approved_by.is_some() { Some(now) } else { None })
                .bind(now)
                .bind(now)
                .bind(now)
                .bind(now)
                .bind(google_subject)
                .bind(google_issuer)
                .fetch_one(pool)
                .await?;
                Ok(i64::from(id))
            }
            DbPool::Sqlite(pool) => {
                let result = sqlx::query(
                    r#"
                    INSERT INTO app_users (
                        email, name, domain, role, status, approved_by, approved_at,
                        created_at, updated_at, last_login_at, last_seen_at,
                        google_subject, google_issuer
                    ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)
                    "#,
                )
                .bind(email)
                .bind(display)
                .bind(domain)
                .bind(role)
                .bind(status)
                .bind(approved_by)
                .bind(if approved_by.is_some() { Some(now) } else { None })
                .bind(now)
                .bind(now)
                .bind(now)
                .bind(now)
                .bind(google_subject)
                .bind(google_issuer)
                .execute(pool)
                .await?;
                Ok(result.last_insert_rowid())
            }
        }
    }
}
