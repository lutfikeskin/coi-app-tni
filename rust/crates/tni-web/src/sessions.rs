//! In-memory web sessions for the strangler MVP.
//!
//! Cookie names, CSRF token shape, and idle/absolute timeouts mirror Python
//! `core.application.web_sessions`. Durable DB-backed sessions remain deferred.

use std::collections::HashMap;
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

use base64::engine::general_purpose::URL_SAFE_NO_PAD;
use base64::Engine;
use rand::RngCore;
use subtle::ConstantTimeEq;

#[derive(Debug, Clone)]
pub struct ResolvedSession {
    pub id: String,
    pub raw_token: String,
    pub csrf_token: String,
    pub email: String,
    pub role: String,
    pub user_id: i64,
}

#[derive(Debug, Clone)]
struct StoredSession {
    csrf_token: String,
    email: String,
    role: String,
    user_id: i64,
    created_at: Instant,
    last_seen_at: Instant,
    absolute: Duration,
    idle: Duration,
}

#[derive(Clone, Default)]
pub struct SessionStore {
    inner: Arc<Mutex<HashMap<String, StoredSession>>>,
}

impl SessionStore {
    pub fn new() -> Self {
        Self::default()
    }

    pub fn create(
        &self,
        email: String,
        role: String,
        user_id: i64,
        absolute_hours: u32,
        idle_minutes: u32,
    ) -> ResolvedSession {
        let raw_token = token_urlsafe();
        let csrf_token = token_urlsafe();
        let id = token_urlsafe();
        let now = Instant::now();
        let stored = StoredSession {
            csrf_token: csrf_token.clone(),
            email: email.clone(),
            role: role.clone(),
            user_id,
            created_at: now,
            last_seen_at: now,
            absolute: Duration::from_secs(u64::from(absolute_hours) * 3600),
            idle: Duration::from_secs(u64::from(idle_minutes) * 60),
        };
        self.inner
            .lock()
            .expect("session store lock")
            .insert(raw_token.clone(), stored);
        ResolvedSession {
            id,
            raw_token,
            csrf_token,
            email,
            role,
            user_id,
        }
    }

    pub fn resolve(&self, raw_token: &str, touch: bool) -> Option<ResolvedSession> {
        let mut guard = self.inner.lock().expect("session store lock");
        let Some(session) = guard.get_mut(raw_token) else {
            return None;
        };
        let now = Instant::now();
        if now.duration_since(session.created_at) > session.absolute
            || now.duration_since(session.last_seen_at) > session.idle
        {
            guard.remove(raw_token);
            return None;
        }
        if touch {
            session.last_seen_at = now;
        }
        Some(ResolvedSession {
            id: String::new(),
            raw_token: raw_token.to_string(),
            csrf_token: session.csrf_token.clone(),
            email: session.email.clone(),
            role: session.role.clone(),
            user_id: session.user_id,
        })
    }

    pub fn revoke(&self, raw_token: &str) {
        self.inner
            .lock()
            .expect("session store lock")
            .remove(raw_token);
    }

    pub fn validate_csrf(session: &ResolvedSession, supplied: Option<&str>) -> bool {
        let Some(supplied) = supplied.filter(|v| !v.is_empty()) else {
            return false;
        };
        constant_time_eq(session.csrf_token.as_bytes(), supplied.as_bytes())
    }
}

pub fn token_urlsafe() -> String {
    let mut bytes = [0u8; 32];
    rand::rng().fill_bytes(&mut bytes);
    URL_SAFE_NO_PAD.encode(bytes)
}

pub fn constant_time_eq(left: &[u8], right: &[u8]) -> bool {
    if left.len() != right.len() {
        return false;
    }
    bool::from(left.ct_eq(right))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn create_resolve_and_csrf() {
        let store = SessionStore::new();
        let created = store.create("local-admin@localhost".into(), "admin".into(), 1, 8, 60);
        let resolved = store.resolve(&created.raw_token, true).unwrap();
        assert!(SessionStore::validate_csrf(&resolved, Some(&created.csrf_token)));
        assert!(!SessionStore::validate_csrf(&resolved, Some("wrong")));
        store.revoke(&created.raw_token);
        assert!(store.resolve(&created.raw_token, true).is_none());
    }
}
