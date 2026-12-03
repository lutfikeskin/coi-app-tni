//! Google auth attempts (PKCE + nonce + return_to).
//!
//! Prefers DB-backed `web_auth_attempts` when a pool is configured; falls back to
//! in-memory only for `AppRuntime::for_tests` without a database.

use std::collections::HashMap;
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

use tni_core::AppRuntime;

use crate::security::google_oidc::{new_pkce_verifier, pkce_challenge};
use crate::sessions::token_urlsafe;

const TTL: Duration = Duration::from_secs(600);

#[derive(Debug, Clone)]
pub struct AuthAttempt {
    pub state: String,
    pub browser_binding: String,
    pub code_verifier: String,
    pub code_challenge: String,
    pub nonce: String,
    pub return_to: String,
}

#[derive(Clone)]
enum Backend {
    Database,
    Memory(Arc<Mutex<HashMap<String, (AuthAttempt, Instant)>>>),
}

#[derive(Clone)]
pub struct AuthAttemptStore {
    backend: Backend,
}

impl AuthAttemptStore {
    pub fn from_runtime(runtime: &AppRuntime) -> Self {
        let backend = if runtime.pool().is_some() {
            Backend::Database
        } else {
            Backend::Memory(Arc::new(Mutex::new(HashMap::new())))
        };
        Self { backend }
    }

    pub fn new_memory() -> Self {
        Self {
            backend: Backend::Memory(Arc::new(Mutex::new(HashMap::new()))),
        }
    }

    pub async fn create(
        &self,
        runtime: &AppRuntime,
        return_to: String,
    ) -> Result<AuthAttempt, tni_core::RuntimeError> {
        match &self.backend {
            Backend::Database => {
                let created = runtime.web_auth_attempts()?.create(&return_to, 10).await?;
                Ok(AuthAttempt {
                    state: created.state,
                    browser_binding: created.browser_binding,
                    code_verifier: created.code_verifier,
                    code_challenge: created.code_challenge,
                    nonce: created.nonce,
                    return_to: created.return_to,
                })
            }
            Backend::Memory(store) => {
                let code_verifier = new_pkce_verifier();
                let attempt = AuthAttempt {
                    state: token_urlsafe(),
                    browser_binding: token_urlsafe(),
                    code_challenge: pkce_challenge(&code_verifier),
                    code_verifier,
                    nonce: token_urlsafe(),
                    return_to,
                };
                store
                    .lock()
                    .expect("auth attempt lock")
                    .insert(attempt.state.clone(), (attempt.clone(), Instant::now()));
                Ok(attempt)
            }
        }
    }

    pub async fn consume(
        &self,
        runtime: &AppRuntime,
        state: &str,
        browser_binding: Option<&str>,
    ) -> Result<Option<AuthAttempt>, tni_core::RuntimeError> {
        match &self.backend {
            Backend::Database => {
                let Some(consumed) = runtime
                    .web_auth_attempts()?
                    .consume(Some(state), browser_binding)
                    .await?
                else {
                    return Ok(None);
                };
                Ok(Some(AuthAttempt {
                    state: state.to_string(),
                    browser_binding: browser_binding.unwrap_or("").to_string(),
                    code_verifier: consumed.code_verifier,
                    code_challenge: String::new(),
                    nonce: consumed.nonce,
                    return_to: consumed.return_to,
                }))
            }
            Backend::Memory(store) => {
                let mut guard = store.lock().expect("auth attempt lock");
                let Some((attempt, created_at)) = guard.remove(state) else {
                    return Ok(None);
                };
                if created_at.elapsed() > TTL {
                    return Ok(None);
                }
                if browser_binding != Some(attempt.browser_binding.as_str()) {
                    return Ok(None);
                }
                Ok(Some(attempt))
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[tokio::test]
    async fn memory_consume_requires_binding() {
        let store = AuthAttemptStore::new_memory();
        let runtime = AppRuntime::for_tests(tni_core::WebSettings::default());
        let created = store.create(&runtime, "/dashboard".into()).await.unwrap();
        assert!(store
            .consume(&runtime, &created.state, Some("wrong"))
            .await
            .unwrap()
            .is_none());
        let again = store.create(&runtime, "/dashboard".into()).await.unwrap();
        let got = store
            .consume(&runtime, &again.state, Some(&again.browser_binding))
            .await
            .unwrap()
            .unwrap();
        assert_eq!(got.return_to, "/dashboard");
        assert!(store
            .consume(&runtime, &again.state, Some(&again.browser_binding))
            .await
            .unwrap()
            .is_none());
    }
}
