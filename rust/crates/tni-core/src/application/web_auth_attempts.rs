//! One-time, browser-bound Google OIDC authorization attempts.
//!
//! Mirrors Python `core.application.web_auth_attempts.WebAuthAttemptService`.
//! Stores hashed state/binding; raw secrets returned only to the creating browser.

use chrono::{Duration, NaiveDateTime, Utc};
use sqlx::Row;

use crate::crypto::{constant_time_eq, sha256_hex, token_urlsafe};
use crate::{DbPool, RuntimeError};

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct CreatedAuthAttempt {
    pub state: String,
    pub browser_binding: String,
    pub code_verifier: String,
    pub code_challenge: String,
    pub nonce: String,
    pub return_to: String,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ConsumedAuthAttempt {
    pub code_verifier: String,
    pub nonce: String,
    pub return_to: String,
}

pub struct WebAuthAttemptService<'a> {
    pool: &'a DbPool,
}

impl<'a> WebAuthAttemptService<'a> {
    pub fn new(pool: &'a DbPool) -> Self {
        Self { pool }
    }

    pub async fn create(
        &self,
        return_to: &str,
        ttl_minutes: i64,
    ) -> Result<CreatedAuthAttempt, RuntimeError> {
        let now = Utc::now().naive_utc();
        let expires = now + Duration::minutes(ttl_minutes);
        let state = token_urlsafe();
        let binding = token_urlsafe();
        // Match Python: token_urlsafe(64) ≈ 86 chars; we reuse 32-byte helper twice.
        let code_verifier = format!("{}{}", token_urlsafe(), token_urlsafe());
        let nonce = token_urlsafe();
        let code_challenge = {
            use base64::engine::general_purpose::URL_SAFE_NO_PAD;
            use base64::Engine;
            use sha2::{Digest, Sha256};
            URL_SAFE_NO_PAD.encode(Sha256::digest(code_verifier.as_bytes()))
        };
        let state_hash = sha256_hex(&state);
        let binding_hash = sha256_hex(&binding);

        match self.pool {
            DbPool::Postgres(pool) => {
                sqlx::query(
                    r#"
                    INSERT INTO web_auth_attempts
                      (state_hash, binding_hash, code_verifier, nonce, return_to, created_at, expires_at)
                    VALUES ($1, $2, $3, $4, $5, $6, $7)
                    "#,
                )
                .bind(&state_hash)
                .bind(&binding_hash)
                .bind(&code_verifier)
                .bind(&nonce)
                .bind(return_to)
                .bind(now)
                .bind(expires)
                .execute(pool)
                .await?;
            }
            DbPool::Sqlite(pool) => {
                sqlx::query(
                    r#"
                    INSERT INTO web_auth_attempts
                      (state_hash, binding_hash, code_verifier, nonce, return_to, created_at, expires_at)
                    VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7)
                    "#,
                )
                .bind(&state_hash)
                .bind(&binding_hash)
                .bind(&code_verifier)
                .bind(&nonce)
                .bind(return_to)
                .bind(now.to_string())
                .bind(expires.to_string())
                .execute(pool)
                .await?;
            }
        }

        Ok(CreatedAuthAttempt {
            state,
            browser_binding: binding,
            code_verifier,
            code_challenge,
            nonce,
            return_to: return_to.to_string(),
        })
    }

    pub async fn consume(
        &self,
        state: Option<&str>,
        browser_binding: Option<&str>,
    ) -> Result<Option<ConsumedAuthAttempt>, RuntimeError> {
        let (Some(state), Some(binding)) = (state, browser_binding) else {
            return Ok(None);
        };
        if state.is_empty() || binding.is_empty() {
            return Ok(None);
        }
        let now = Utc::now().naive_utc();
        let state_hash = sha256_hex(state);
        let binding_hash = sha256_hex(binding);

        match self.pool {
            DbPool::Postgres(pool) => {
                let row = sqlx::query(
                    r#"
                    SELECT id, binding_hash, code_verifier, nonce, return_to, expires_at, consumed_at
                    FROM web_auth_attempts
                    WHERE state_hash = $1
                    "#,
                )
                .bind(&state_hash)
                .fetch_optional(pool)
                .await?;
                let Some(row) = row else {
                    return Ok(None);
                };
                let consumed_at: Option<NaiveDateTime> = row.get("consumed_at");
                let expires_at: NaiveDateTime = row.get("expires_at");
                let stored_binding: String = row.get("binding_hash");
                if consumed_at.is_some() || expires_at <= now {
                    return Ok(None);
                }
                if !constant_time_eq(stored_binding.as_bytes(), binding_hash.as_bytes()) {
                    return Ok(None);
                }
                let id: i32 = row.get("id");
                sqlx::query("UPDATE web_auth_attempts SET consumed_at = $1 WHERE id = $2")
                    .bind(now)
                    .bind(id)
                    .execute(pool)
                    .await?;
                Ok(Some(ConsumedAuthAttempt {
                    code_verifier: row.get("code_verifier"),
                    nonce: row.get("nonce"),
                    return_to: row.get("return_to"),
                }))
            }
            DbPool::Sqlite(pool) => {
                let row = sqlx::query(
                    r#"
                    SELECT id, binding_hash, code_verifier, nonce, return_to, expires_at, consumed_at
                    FROM web_auth_attempts
                    WHERE state_hash = ?1
                    "#,
                )
                .bind(&state_hash)
                .fetch_optional(pool)
                .await?;
                let Some(row) = row else {
                    return Ok(None);
                };
                let consumed_at: Option<String> = row.get("consumed_at");
                let expires_at_s: String = row.get("expires_at");
                let expires_at = NaiveDateTime::parse_from_str(&expires_at_s, "%Y-%m-%d %H:%M:%S%.f")
                    .or_else(|_| NaiveDateTime::parse_from_str(&expires_at_s, "%Y-%m-%dT%H:%M:%S%.f"))
                    .or_else(|_| NaiveDateTime::parse_from_str(&expires_at_s, "%Y-%m-%d %H:%M:%S"))
                    .map_err(|err| sqlx::Error::Decode(Box::new(err)))?;
                let stored_binding: String = row.get("binding_hash");
                if consumed_at.is_some() || expires_at <= now {
                    return Ok(None);
                }
                if !constant_time_eq(stored_binding.as_bytes(), binding_hash.as_bytes()) {
                    return Ok(None);
                }
                let id: i64 = row.get("id");
                sqlx::query("UPDATE web_auth_attempts SET consumed_at = ?1 WHERE id = ?2")
                    .bind(now.to_string())
                    .bind(id)
                    .execute(pool)
                    .await?;
                Ok(Some(ConsumedAuthAttempt {
                    code_verifier: row.get("code_verifier"),
                    nonce: row.get("nonce"),
                    return_to: row.get("return_to"),
                }))
            }
        }
    }
}
