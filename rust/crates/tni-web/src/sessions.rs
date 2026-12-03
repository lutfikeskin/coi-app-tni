//! Session facade for HTTP handlers.
//!
//! Default path is DB-backed via `tni_core::WebSessionService`. An in-memory
//! backend remains only for tests that construct `AppRuntime::for_tests`
//! without a database.

use std::collections::HashMap;
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

use chrono::Utc;
use tni_core::{AppRuntime, CreatedWebSession, ResolvedWebSession};

pub use tni_core::crypto::{constant_time_eq, token_urlsafe};

#[derive(Debug, Clone)]
pub struct ResolvedSession {
    pub id: i64,
    pub raw_token: String,
    pub csrf_token: String,
    pub email: String,
    pub role: String,
    pub user_id: i64,
}

impl From<ResolvedWebSession> for ResolvedSession {
    fn from(value: ResolvedWebSession) -> Self {
        Self {
            id: value.id,
            raw_token: String::new(),
            csrf_token: value.csrf_token,
            email: value.email,
            role: value.role,
            user_id: value.app_user_id,
        }
    }
}

#[derive(Clone)]
enum Backend {
    Database,
    Memory(Arc<Mutex<HashMap<String, MemorySession>>>),
}

#[derive(Debug, Clone)]
struct MemorySession {
    id: i64,
    csrf_token: String,
    email: String,
    role: String,
    user_id: i64,
    created_at: Instant,
    last_seen_at: Instant,
    absolute: Duration,
    idle: Duration,
}

#[derive(Clone)]
pub struct SessionStore {
    backend: Backend,
    absolute_hours: u32,
    idle_minutes: u32,
}

impl SessionStore {
    pub fn from_runtime(runtime: &AppRuntime) -> Self {
        let backend = if runtime.pool().is_some() {
            Backend::Database
        } else {
            Backend::Memory(Arc::new(Mutex::new(HashMap::new())))
        };
        Self {
            backend,
            absolute_hours: runtime.settings.session_absolute_hours,
            idle_minutes: runtime.settings.session_idle_minutes,
        }
    }

    pub async fn create_for_user(
        &self,
        runtime: &AppRuntime,
        user_id: i64,
        email: String,
        role: String,
    ) -> Result<CreatedWebSession, tni_core::RuntimeError> {
        match &self.backend {
            Backend::Database => runtime.web_sessions()?.create(user_id, None, None, None).await,
            Backend::Memory(store) => {
                let raw_token = token_urlsafe();
                let csrf_token = token_urlsafe();
                let id = store.lock().expect("session lock").len() as i64 + 1;
                let now = Instant::now();
                store.lock().expect("session lock").insert(
                    raw_token.clone(),
                    MemorySession {
                        id,
                        csrf_token: csrf_token.clone(),
                        email,
                        role,
                        user_id,
                        created_at: now,
                        last_seen_at: now,
                        absolute: Duration::from_secs(u64::from(self.absolute_hours) * 3600),
                        idle: Duration::from_secs(u64::from(self.idle_minutes) * 60),
                    },
                );
                Ok(CreatedWebSession {
                    id,
                    raw_token,
                    csrf_token,
                    absolute_expires_at: Utc::now().naive_utc(),
                })
            }
        }
    }

        pub async fn create_for_local_login(
        &self,
        runtime: &AppRuntime,
        email: &str,
    ) -> Result<CreatedWebSession, tni_core::RuntimeError> {
        match &self.backend {
            Backend::Database => {
                let user_id = runtime.app_users()?.upsert_local_admin(email).await?;
                runtime
                    .web_sessions()?
                    .create(user_id, None, None, None)
                    .await
            }
            Backend::Memory(store) => {
                let raw_token = token_urlsafe();
                let csrf_token = token_urlsafe();
                let id = store.lock().expect("session lock").len() as i64 + 1;
                let now = Instant::now();
                store.lock().expect("session lock").insert(
                    raw_token.clone(),
                    MemorySession {
                        id,
                        csrf_token: csrf_token.clone(),
                        email: email.to_string(),
                        role: "admin".into(),
                        user_id: 1,
                        created_at: now,
                        last_seen_at: now,
                        absolute: Duration::from_secs(u64::from(self.absolute_hours) * 3600),
                        idle: Duration::from_secs(u64::from(self.idle_minutes) * 60),
                    },
                );
                Ok(CreatedWebSession {
                    id,
                    raw_token,
                    csrf_token,
                    absolute_expires_at: Utc::now().naive_utc(),
                })
            }
        }
    }

    pub async fn resolve(
        &self,
        runtime: &AppRuntime,
        raw_token: &str,
        touch: bool,
    ) -> Option<ResolvedSession> {
        match &self.backend {
            Backend::Database => {
                let Ok(service) = runtime.web_sessions() else {
                    return None;
                };
                match service.resolve(raw_token, None, touch).await {
                    Ok(Some(resolved)) => {
                        let mut session = ResolvedSession::from(resolved);
                        session.raw_token = raw_token.to_string();
                        Some(session)
                    }
                    _ => None,
                }
            }
            Backend::Memory(store) => {
                let mut guard = store.lock().expect("session lock");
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
                    id: session.id,
                    raw_token: raw_token.to_string(),
                    csrf_token: session.csrf_token.clone(),
                    email: session.email.clone(),
                    role: session.role.clone(),
                    user_id: session.user_id,
                })
            }
        }
    }

    pub async fn revoke(&self, runtime: &AppRuntime, raw_token: &str) {
        match &self.backend {
            Backend::Database => {
                if let Ok(service) = runtime.web_sessions() {
                    let _ = service.revoke_by_token(raw_token, "logout", None).await;
                }
            }
            Backend::Memory(store) => {
                store.lock().expect("session lock").remove(raw_token);
            }
        }
    }

    pub fn validate_csrf(session: &ResolvedSession, supplied: Option<&str>) -> bool {
        let Some(supplied) = supplied.filter(|v| !v.is_empty()) else {
            return false;
        };
        constant_time_eq(session.csrf_token.as_bytes(), supplied.as_bytes())
    }

    pub fn is_database_backed(&self) -> bool {
        matches!(self.backend, Backend::Database)
    }
}

