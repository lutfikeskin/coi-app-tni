//! In-process Google auth attempts (PKCE + nonce + return_to).
//!
//! Python stores these in `web_auth_attempts` for multi-worker web. Single-process
//! Rust strangler keeps them in memory; document DB/Redis parity as a follow-up.

use std::collections::HashMap;
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

use crate::security::google_oidc::{new_pkce_verifier, pkce_challenge};
use crate::sessions::token_urlsafe;

#[derive(Debug, Clone)]
pub struct AuthAttempt {
    pub state: String,
    pub browser_binding: String,
    pub code_verifier: String,
    pub code_challenge: String,
    pub nonce: String,
    pub return_to: String,
}

#[derive(Clone, Default)]
pub struct AuthAttemptStore {
    inner: Arc<Mutex<HashMap<String, (AuthAttempt, Instant)>>>,
}

impl AuthAttemptStore {
    pub fn new() -> Self {
        Self::default()
    }

    pub fn create(&self, return_to: String) -> AuthAttempt {
        let code_verifier = new_pkce_verifier();
        let attempt = AuthAttempt {
            state: token_urlsafe(),
            browser_binding: token_urlsafe(),
            code_challenge: pkce_challenge(&code_verifier),
            code_verifier,
            nonce: token_urlsafe(),
            return_to,
        };
        self.inner
            .lock()
            .expect("auth attempt lock")
            .insert(attempt.state.clone(), (attempt.clone(), Instant::now()));
        attempt
    }

    pub fn consume(&self, state: &str, browser_binding: Option<&str>) -> Option<AuthAttempt> {
        let mut guard = self.inner.lock().expect("auth attempt lock");
        let (attempt, created_at) = guard.remove(state)?;
        if created_at.elapsed() > Duration::from_secs(600) {
            return None;
        }
        if browser_binding != Some(attempt.browser_binding.as_str()) {
            return None;
        }
        Some(attempt)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn consume_requires_binding() {
        let store = AuthAttemptStore::new();
        let created = store.create("/dashboard".into());
        assert!(store.consume(&created.state, Some("wrong")).is_none());
        let again = store.create("/dashboard".into());
        let got = store
            .consume(&again.state, Some(&again.browser_binding))
            .unwrap();
        assert_eq!(got.return_to, "/dashboard");
        assert!(store
            .consume(&again.state, Some(&again.browser_binding))
            .is_none());
    }
}
