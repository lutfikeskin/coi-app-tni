//! Opaque database-backed browser sessions.
//! Mirrors Python `core.application.web_sessions.WebSessionService`.

use chrono::{Duration, NaiveDateTime, Utc};
use sha2::{Digest, Sha256};
use subtle::ConstantTimeEq;

use crate::{DbPool, RuntimeError};

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct CreatedWebSession {
    pub id: i64,
    pub raw_token: String,
    pub csrf_token: String,
    pub absolute_expires_at: NaiveDateTime,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ResolvedWebSession {
    pub id: i64,
    pub app_user_id: i64,
    pub email: String,
    pub role: String,
    pub csrf_token: String,
    pub absolute_expires_at: NaiveDateTime,
    pub recently_authenticated_at: NaiveDateTime,
}

pub struct WebSessionService<'a> {
    pool: &'a DbPool,
    absolute_hours: u32,
    idle_minutes: u32,
}

impl<'a> WebSessionService<'a> {
    pub fn new(pool: &'a DbPool, absolute_hours: u32, idle_minutes: u32) -> Self {
        Self {
            pool,
            absolute_hours,
            idle_minutes,
        }
    }

    pub fn hash_token(raw_token: &str) -> String {
        let digest = Sha256::digest(raw_token.as_bytes());
        hex_encode(&digest)
    }

    pub async fn create(
        &self,
        app_user_id: i64,
        now: Option<NaiveDateTime>,
        rotated_from_id: Option<i64>,
        authenticated_at: Option<NaiveDateTime>,
    ) -> Result<CreatedWebSession, RuntimeError> {
        let timestamp = now.unwrap_or_else(utc_now);
        let recent_auth = match authenticated_at {
            Some(auth) if auth < timestamp => auth,
            Some(_) => timestamp,
            None => timestamp,
        };
        let raw_token = crate::crypto::token_urlsafe();
        let csrf_token = crate::crypto::token_urlsafe();
        let token_hash = Self::hash_token(&raw_token);
        let idle_expires_at = timestamp + Duration::minutes(i64::from(self.idle_minutes));
        let absolute_expires_at = timestamp + Duration::hours(i64::from(self.absolute_hours));

        let id = match self.pool {
            DbPool::Postgres(pool) => {
                let id = sqlx::query_scalar::<_, i32>(
                    r#"
                    INSERT INTO web_sessions (
                        app_user_id, token_hash, csrf_token, created_at, last_seen_at,
                        idle_expires_at, absolute_expires_at, recently_authenticated_at,
                        rotated_from_id
                    ) VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9)
                    RETURNING id
                    "#,
                )
                .bind(app_user_id as i32)
                .bind(&token_hash)
                .bind(&csrf_token)
                .bind(timestamp)
                .bind(timestamp)
                .bind(idle_expires_at)
                .bind(absolute_expires_at)
                .bind(recent_auth)
                .bind(rotated_from_id.map(|v| v as i32))
                .fetch_one(pool)
                .await?;
                i64::from(id)
            }
            DbPool::Sqlite(pool) => {
                let result = sqlx::query(
                    r#"
                    INSERT INTO web_sessions (
                        app_user_id, token_hash, csrf_token, created_at, last_seen_at,
                        idle_expires_at, absolute_expires_at, recently_authenticated_at,
                        rotated_from_id
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    "#,
                )
                .bind(app_user_id)
                .bind(&token_hash)
                .bind(&csrf_token)
                .bind(timestamp)
                .bind(timestamp)
                .bind(idle_expires_at)
                .bind(absolute_expires_at)
                .bind(recent_auth)
                .bind(rotated_from_id)
                .execute(pool)
                .await?;
                result.last_insert_rowid()
            }
        };

        Ok(CreatedWebSession {
            id,
            raw_token,
            csrf_token,
            absolute_expires_at,
        })
    }

    pub async fn resolve(
        &self,
        raw_token: &str,
        now: Option<NaiveDateTime>,
        touch: bool,
    ) -> Result<Option<ResolvedWebSession>, RuntimeError> {
        if raw_token.is_empty() {
            return Ok(None);
        }
        let timestamp = now.unwrap_or_else(utc_now);
        let token_hash = Self::hash_token(raw_token);

        let row = match self.pool {
            DbPool::Postgres(pool) => {
                sqlx::query_as::<_, SessionRow>(
                    r#"
                    SELECT
                        CAST(s.id AS BIGINT) AS id,
                        CAST(s.app_user_id AS BIGINT) AS app_user_id,
                        s.csrf_token,
                        s.last_seen_at,
                        s.idle_expires_at,
                        s.absolute_expires_at,
                        s.recently_authenticated_at,
                        s.revoked_at,
                        u.email,
                        u.role,
                        u.status
                    FROM web_sessions s
                    JOIN app_users u ON u.id = s.app_user_id
                    WHERE s.token_hash = $1
                    "#,
                )
                .bind(&token_hash)
                .fetch_optional(pool)
                .await?
            }
            DbPool::Sqlite(pool) => {
                sqlx::query_as::<_, SessionRow>(
                    r#"
                    SELECT
                        s.id AS id,
                        s.app_user_id AS app_user_id,
                        s.csrf_token,
                        s.last_seen_at,
                        s.idle_expires_at,
                        s.absolute_expires_at,
                        s.recently_authenticated_at,
                        s.revoked_at,
                        u.email,
                        u.role,
                        u.status
                    FROM web_sessions s
                    JOIN app_users u ON u.id = s.app_user_id
                    WHERE s.token_hash = ?
                    "#,
                )
                .bind(&token_hash)
                .fetch_optional(pool)
                .await?
            }
        };

        let Some(row) = row else {
            return Ok(None);
        };
        if row.revoked_at.is_some() {
            return Ok(None);
        }
        if row.idle_expires_at <= timestamp || row.absolute_expires_at <= timestamp {
            return Ok(None);
        }
        if row.status != "approved" {
            return Ok(None);
        }
        let Some(role) = normalize_role(&row.role) else {
            return Ok(None);
        };
        if role != "operator" && role != "admin" {
            return Ok(None);
        }

        if touch && row.last_seen_at <= timestamp - Duration::minutes(1) {
            let idle_expires_at = std::cmp::min(
                timestamp + Duration::minutes(i64::from(self.idle_minutes)),
                row.absolute_expires_at,
            );
            match self.pool {
                DbPool::Postgres(pool) => {
                    sqlx::query(
                        r#"
                        UPDATE web_sessions
                        SET last_seen_at = $1, idle_expires_at = $2
                        WHERE id = $3
                        "#,
                    )
                    .bind(timestamp)
                    .bind(idle_expires_at)
                    .bind(row.id as i32)
                    .execute(pool)
                    .await?;
                }
                DbPool::Sqlite(pool) => {
                    sqlx::query(
                        r#"
                        UPDATE web_sessions
                        SET last_seen_at = ?, idle_expires_at = ?
                        WHERE id = ?
                        "#,
                    )
                    .bind(timestamp)
                    .bind(idle_expires_at)
                    .bind(row.id)
                    .execute(pool)
                    .await?;
                }
            }
        }

        Ok(Some(ResolvedWebSession {
            id: row.id,
            app_user_id: row.app_user_id,
            email: row.email,
            role,
            csrf_token: row.csrf_token,
            absolute_expires_at: row.absolute_expires_at,
            recently_authenticated_at: row.recently_authenticated_at,
        }))
    }

    pub async fn revoke_by_id(
        &self,
        session_id: i64,
        reason: &str,
        now: Option<NaiveDateTime>,
    ) -> Result<bool, RuntimeError> {
        let timestamp = now.unwrap_or_else(utc_now);
        let reason = truncate(reason, 64);
        let rows = match self.pool {
            DbPool::Postgres(pool) => {
                sqlx::query(
                    r#"
                    UPDATE web_sessions
                    SET revoked_at = $1, revoked_reason = $2
                    WHERE id = $3 AND revoked_at IS NULL
                    "#,
                )
                .bind(timestamp)
                .bind(reason)
                .bind(session_id as i32)
                .execute(pool)
                .await?
                .rows_affected()
            }
            DbPool::Sqlite(pool) => {
                sqlx::query(
                    r#"
                    UPDATE web_sessions
                    SET revoked_at = ?, revoked_reason = ?
                    WHERE id = ? AND revoked_at IS NULL
                    "#,
                )
                .bind(timestamp)
                .bind(reason)
                .bind(session_id)
                .execute(pool)
                .await?
                .rows_affected()
            }
        };
        Ok(rows > 0)
    }

    pub async fn revoke_by_token(
        &self,
        raw_token: &str,
        reason: &str,
        now: Option<NaiveDateTime>,
    ) -> Result<bool, RuntimeError> {
        self.revoke_hash(&Self::hash_token(raw_token), reason, now)
            .await
    }

    async fn revoke_hash(
        &self,
        token_hash: &str,
        reason: &str,
        now: Option<NaiveDateTime>,
    ) -> Result<bool, RuntimeError> {
        let timestamp = now.unwrap_or_else(utc_now);
        let reason = truncate(reason, 64);
        let rows = match self.pool {
            DbPool::Postgres(pool) => {
                sqlx::query(
                    r#"
                    UPDATE web_sessions
                    SET revoked_at = $1, revoked_reason = $2
                    WHERE token_hash = $3 AND revoked_at IS NULL
                    "#,
                )
                .bind(timestamp)
                .bind(reason)
                .bind(token_hash)
                .execute(pool)
                .await?
                .rows_affected()
            }
            DbPool::Sqlite(pool) => {
                sqlx::query(
                    r#"
                    UPDATE web_sessions
                    SET revoked_at = ?, revoked_reason = ?
                    WHERE token_hash = ? AND revoked_at IS NULL
                    "#,
                )
                .bind(timestamp)
                .bind(reason)
                .bind(token_hash)
                .execute(pool)
                .await?
                .rows_affected()
            }
        };
        Ok(rows > 0)
    }

    pub fn validate_csrf(session: &ResolvedWebSession, supplied: Option<&str>) -> bool {
        let Some(supplied) = supplied.filter(|v| !v.is_empty()) else {
            return false;
        };
        if session.csrf_token.as_bytes().len() != supplied.as_bytes().len() {
            return false;
        }
        bool::from(session.csrf_token.as_bytes().ct_eq(supplied.as_bytes()))
    }
}

#[derive(Debug, sqlx::FromRow)]
struct SessionRow {
    id: i64,
    app_user_id: i64,
    csrf_token: String,
    last_seen_at: NaiveDateTime,
    idle_expires_at: NaiveDateTime,
    absolute_expires_at: NaiveDateTime,
    recently_authenticated_at: NaiveDateTime,
    revoked_at: Option<NaiveDateTime>,
    email: String,
    role: String,
    status: String,
}

fn utc_now() -> NaiveDateTime {
    Utc::now().naive_utc()
}

fn normalize_role(role: &str) -> Option<String> {
    let normalized = role.trim().to_ascii_lowercase();
    match normalized.as_str() {
        "admin" | "operator" | "user" => Some(normalized),
        _ => None,
    }
}

fn truncate(value: &str, max: usize) -> String {
    value.chars().take(max).collect()
}

fn hex_encode(bytes: &[u8]) -> String {
    const HEX: &[u8; 16] = b"0123456789abcdef";
    let mut out = String::with_capacity(bytes.len() * 2);
    for byte in bytes {
        out.push(HEX[(byte >> 4) as usize] as char);
        out.push(HEX[(byte & 0xf) as usize] as char);
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn hash_token_is_sha256_hex() {
        let hash = WebSessionService::hash_token("abc");
        assert_eq!(hash.len(), 64);
        assert!(!hash.contains("abc"));
    }

    #[test]
    fn csrf_compare_rejects_mismatch() {
        let session = ResolvedWebSession {
            id: 1,
            app_user_id: 1,
            email: "a@b.c".into(),
            role: "admin".into(),
            csrf_token: "token-one".into(),
            absolute_expires_at: utc_now(),
            recently_authenticated_at: utc_now(),
        };
        assert!(WebSessionService::validate_csrf(&session, Some("token-one")));
        assert!(!WebSessionService::validate_csrf(&session, Some("token-two")));
        assert!(!WebSessionService::validate_csrf(&session, None));
    }
}
