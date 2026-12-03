//! Env-backed settings used by `AppRuntime` (subset of Python WebSettings).

use std::env;
use std::net::{IpAddr, Ipv4Addr, SocketAddr};
use std::path::PathBuf;

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct WebSettings {
    pub environment: String,
    pub http_bind: SocketAddr,
    pub database_url: Option<String>,
    pub sqlite_db_path: PathBuf,
    pub public_origin: String,
    pub local_password: String,
    pub extraction_jobs_inline_enabled: bool,
    pub report_jobs_inline_enabled: bool,
    pub gemini_api_key: String,
}

impl WebSettings {
    pub fn from_env() -> Self {
        Self::from_map(|key| env::var(key).ok())
    }

    pub fn from_map<F>(mut get: F) -> Self
    where
        F: FnMut(&str) -> Option<String>,
    {
        let environment = get("APP_ENV")
            .unwrap_or_else(|| "development".to_string())
            .trim()
            .to_ascii_lowercase();
        let host = get("TNI_HTTP_HOST")
            .or_else(|| get("WEB_HOST"))
            .unwrap_or_else(|| "127.0.0.1".to_string());
        let port = parse_u16(
            get("TNI_HTTP_PORT")
                .or_else(|| get("WEB_PORT"))
                .as_deref(),
            8081,
        );
        let ip: IpAddr = host.parse().unwrap_or(IpAddr::V4(Ipv4Addr::LOCALHOST));
        let database_url = get("DATABASE_URL")
            .map(|v| v.trim().to_string())
            .filter(|v| !v.is_empty());
        let sqlite_db_path = PathBuf::from(
            get("SQLITE_DB_PATH").unwrap_or_else(|| "data/local.db".to_string()),
        );
        let public_origin = get("WEB_PUBLIC_ORIGIN")
            .unwrap_or_else(|| format!("http://{ip}:{port}"))
            .trim_end_matches('/')
            .to_string();

        Self {
            environment,
            http_bind: SocketAddr::new(ip, port),
            database_url,
            sqlite_db_path,
            public_origin,
            local_password: get("APP_PASSWORD").unwrap_or_default(),
            extraction_jobs_inline_enabled: parse_bool(get("WEB_EXTRACTION_JOBS_INLINE").as_deref()),
            report_jobs_inline_enabled: parse_bool(get("WEB_REPORT_JOBS_INLINE").as_deref()),
            gemini_api_key: get("GEMINI_API_KEY").unwrap_or_default().trim().to_string(),
        }
    }

    pub fn is_production(&self) -> bool {
        self.environment == "production"
    }
}

impl Default for WebSettings {
    fn default() -> Self {
        Self {
            environment: "development".to_string(),
            http_bind: SocketAddr::new(IpAddr::V4(Ipv4Addr::LOCALHOST), 8081),
            database_url: None,
            sqlite_db_path: PathBuf::from("data/local.db"),
            public_origin: "http://127.0.0.1:8081".to_string(),
            local_password: String::new(),
            extraction_jobs_inline_enabled: false,
            report_jobs_inline_enabled: false,
            gemini_api_key: String::new(),
        }
    }
}

fn parse_bool(raw: Option<&str>) -> bool {
    matches!(
        raw.map(|v| v.trim().to_ascii_lowercase()).as_deref(),
        Some("1" | "true" | "yes" | "on")
    )
}

fn parse_u16(raw: Option<&str>, default: u16) -> u16 {
    raw.and_then(|v| v.trim().parse().ok()).unwrap_or(default)
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::collections::HashMap;

    #[test]
    fn loads_bind_and_inline_flags() {
        let mut env = HashMap::new();
        env.insert("TNI_HTTP_HOST", "127.0.0.1");
        env.insert("TNI_HTTP_PORT", "8099");
        env.insert("WEB_EXTRACTION_JOBS_INLINE", "true");
        let settings = WebSettings::from_map(|k| env.get(k).map(|v| (*v).to_string()));
        assert_eq!(settings.http_bind.port(), 8099);
        assert!(settings.extraction_jobs_inline_enabled);
    }
}