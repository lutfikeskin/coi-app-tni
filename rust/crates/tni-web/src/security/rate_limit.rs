//! Fixed-window rate limiting mirroring Python `web.security.rate_limit`.
//!
//! Production uses Redis when `REDIS_URL` is set. Local/dev without Redis uses
//! an in-process memory limiter (same split as FastAPI).

use std::collections::HashMap;
use std::sync::Arc;
use std::time::{SystemTime, UNIX_EPOCH};

use sha2::{Digest, Sha256};
use tokio::sync::Mutex;
use tni_core::WebSettings;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct RateLimitResult {
    pub allowed: bool,
    pub limit: u32,
    pub remaining: u32,
    pub retry_after: u64,
}

#[derive(Clone)]
pub struct RateLimiter {
    inner: Arc<LimiterInner>,
}

enum LimiterInner {
    Memory(MemoryRateLimiter),
    Redis(RedisRateLimiter),
}

impl RateLimiter {
    pub fn from_settings(settings: &WebSettings) -> Result<Self, String> {
        if !settings.redis_url.is_empty() {
            return Ok(Self {
                inner: Arc::new(LimiterInner::Redis(RedisRateLimiter::new(
                    &settings.redis_url,
                )?)),
            });
        }
        if settings.is_production() {
            return Err("REDIS_URL is required for production rate limiting.".into());
        }
        Ok(Self {
            inner: Arc::new(LimiterInner::Memory(MemoryRateLimiter::default())),
        })
    }

    pub fn memory_for_tests() -> Self {
        Self {
            inner: Arc::new(LimiterInner::Memory(MemoryRateLimiter::default())),
        }
    }

    pub async fn check(&self, key: &str, limit: u32, window_seconds: u64) -> RateLimitResult {
        match self.inner.as_ref() {
            LimiterInner::Memory(limiter) => limiter.check(key, limit, window_seconds).await,
            LimiterInner::Redis(limiter) => limiter.check(key, limit, window_seconds).await,
        }
    }
}

#[derive(Default)]
struct MemoryRateLimiter {
    counts: Mutex<HashMap<(String, u64), u32>>,
}

impl MemoryRateLimiter {
    async fn check(&self, key: &str, limit: u32, window_seconds: u64) -> RateLimitResult {
        let now = unix_now();
        let window = now / window_seconds.max(1);
        let bucket = (key.to_string(), window);
        let mut guard = self.counts.lock().await;
        let count = guard.get(&bucket).copied().unwrap_or(0).saturating_add(1);
        guard.insert(bucket, count);
        if guard.len() > 10_000 {
            guard.retain(|(_, w), _| *w + 1 >= window);
        }
        let retry_after = ((window + 1) * window_seconds).saturating_sub(now).max(1);
        RateLimitResult {
            allowed: count <= limit,
            limit,
            remaining: limit.saturating_sub(count),
            retry_after,
        }
    }
}

struct RedisRateLimiter {
    client: redis::Client,
}

impl RedisRateLimiter {
    fn new(redis_url: &str) -> Result<Self, String> {
        let client = redis::Client::open(redis_url).map_err(|err| err.to_string())?;
        Ok(Self { client })
    }

    async fn check(&self, key: &str, limit: u32, window_seconds: u64) -> RateLimitResult {
        let now = unix_now();
        let window = now / window_seconds.max(1);
        let redis_key = format!("coi:rate:{window_seconds}:{window}:{key}");
        match self.check_redis(&redis_key, window_seconds).await {
            Ok(count) => {
                let retry_after = ((window + 1) * window_seconds).saturating_sub(now).max(1);
                RateLimitResult {
                    allowed: count <= limit,
                    limit,
                    remaining: limit.saturating_sub(count),
                    retry_after,
                }
            }
            Err(err) => {
                tracing::error!(error = %err, "redis rate limit failed closed");
                RateLimitResult {
                    allowed: false,
                    limit,
                    remaining: 0,
                    retry_after: window_seconds.max(1),
                }
            }
        }
    }

    async fn check_redis(&self, redis_key: &str, window_seconds: u64) -> Result<u32, String> {
        use redis::AsyncCommands;
        let mut conn = self
            .client
            .get_multiplexed_async_connection()
            .await
            .map_err(|err| err.to_string())?;
        let count: u32 = redis::cmd("INCR")
            .arg(redis_key)
            .query_async(&mut conn)
            .await
            .map_err(|err| err.to_string())?;
        let _: () = conn
            .expire(redis_key, (window_seconds as i64) + 1)
            .await
            .map_err(|err| err.to_string())?;
        Ok(count)
    }
}

pub fn rate_limit_key(user_id: Option<i64>, client_host: Option<&str>, scope: &str) -> String {
    let identity = match user_id {
        Some(id) => format!("user:{id}"),
        None => format!("client:{}", client_host.unwrap_or("unknown")),
    };
    let digest = Sha256::digest(identity.as_bytes());
    let hex = digest.iter().map(|b| format!("{b:02x}")).collect::<String>();
    format!("{scope}:{hex}")
}

fn unix_now() -> u64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_secs())
        .unwrap_or(0)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[tokio::test]
    async fn memory_limiter_blocks_after_limit() {
        let limiter = RateLimiter::memory_for_tests();
        let key = rate_limit_key(None, Some("127.0.0.1"), "mutation");
        let first = limiter.check(&key, 2, 60).await;
        let second = limiter.check(&key, 2, 60).await;
        let third = limiter.check(&key, 2, 60).await;
        assert!(first.allowed);
        assert!(second.allowed);
        assert!(!third.allowed);
        assert_eq!(third.remaining, 0);
        assert!(third.retry_after >= 1);
    }

    #[test]
    fn rate_limit_key_is_stable_and_scoped() {
        let a = rate_limit_key(Some(7), None, "mutation");
        let b = rate_limit_key(Some(7), None, "mutation");
        let c = rate_limit_key(Some(7), None, "auth");
        assert_eq!(a, b);
        assert_ne!(a, c);
        assert!(a.starts_with("mutation:"));
    }
}
