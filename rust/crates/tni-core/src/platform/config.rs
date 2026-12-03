//! Env-backed settings mirroring Python `web.settings.WebSettings` plus
//! runtime keys needed by production validation and local DB probes.

use std::env;
use std::net::{IpAddr, Ipv4Addr, SocketAddr};
use std::path::PathBuf;

use thiserror::Error;
use url::Url;

const ASSET_VERSION_MAX_LEN: usize = 64;

#[derive(Debug, Error, Clone, PartialEq, Eq)]
#[error("{0}")]
pub struct ConfigError(pub String);

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct WebSettings {
    pub environment: String,
    pub service_role: String,
    pub http_bind: SocketAddr,
    pub database_url: Option<String>,
    pub sqlite_db_path: PathBuf,
    pub public_origin: String,
    pub allowed_hosts: Vec<String>,
    pub redis_url: String,
    pub local_password: String,
    pub local_admin_email: String,
    pub admin_emails: Vec<String>,
    pub auto_approved_domains: Vec<String>,
    pub session_absolute_hours: u32,
    pub session_idle_minutes: u32,
    pub recent_auth_minutes: u32,
    pub notification_poll_seconds: u32,
    pub mutation_rate_limit: u32,
    pub auth_rate_limit: u32,
    pub extraction_jobs_inline_enabled: bool,
    pub extraction_jobs_celery_enabled: bool,
    /// Test-only synthetic provider. Forced off in production (`from_map` + validation).
    pub extraction_fake_provider_enabled: bool,
    pub report_jobs_inline_enabled: bool,
    pub report_jobs_celery_enabled: bool,
    pub extraction_upload_max_bytes: u64,
    pub max_request_bytes: u64,
    pub artifact_dir: String,
    pub s3_bucket: String,
    pub s3_endpoint_url: String,
    pub s3_access_key: String,
    pub s3_secret_key: String,
    pub s3_region: String,
    pub s3_prefix: String,
    pub gemini_api_key: String,
    pub openai_api_key: String,
    pub anthropic_api_key: String,
    pub google_client_id: String,
    pub google_client_secret: String,
    pub google_redirect_uri: String,
    pub gmail_redirect_uri: String,
    pub gmail_token_encryption_key: String,
    pub require_google_auth_time: bool,
    pub asset_version: String,
    pub telemetry_hash_salt: String,
    pub forwarded_allow_ips: String,
    pub malware_scanner_url: String,
    pub malware_scan_accept_allow_all: bool,
    pub allow_plaintext_private_network: bool,
}

impl WebSettings {
    pub fn from_env() -> Result<Self, ConfigError> {
        Self::from_map(|key| env::var(key).ok())
    }

    pub fn from_map<F>(mut get: F) -> Result<Self, ConfigError>
    where
        F: FnMut(&str) -> Option<String>,
    {
        let environment = application_environment(get("APP_ENV").as_deref())?;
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

        let public_origin = get("WEB_PUBLIC_ORIGIN")
            .unwrap_or_else(|| format!("http://{ip}:{port}"))
            .trim_end_matches('/')
            .to_string();
        validate_public_origin(&public_origin, &environment)?;

        let local_password = get("APP_PASSWORD").unwrap_or_default().trim().to_string();
        if environment == "production" && !local_password.is_empty() {
            return Err(ConfigError(
                "APP_PASSWORD local login is not allowed in production.".to_string(),
            ));
        }

        let origin_host = Url::parse(&public_origin)
            .ok()
            .and_then(|u| u.host_str().map(str::to_string))
            .unwrap_or_else(|| "127.0.0.1".to_string());

        let mut allowed_hosts = parse_csv(get("WEB_ALLOWED_HOSTS").as_deref());
        if allowed_hosts.is_empty() {
            allowed_hosts.push(origin_host);
            if environment != "production" {
                allowed_hosts.push("localhost".to_string());
                allowed_hosts.push("testserver".to_string());
            }
        }

        let asset_version = resolve_asset_version(
            get("WEB_ASSET_VERSION").as_deref(),
            get("RAILWAY_GIT_COMMIT_SHA").as_deref(),
        );
        let is_production = environment == "production";
        let extraction_jobs_inline_enabled =
            !is_production && parse_bool(get("WEB_EXTRACTION_JOBS_INLINE").as_deref());
        let report_jobs_inline_enabled =
            !is_production && parse_bool(get("WEB_REPORT_JOBS_INLINE").as_deref());
        let extraction_fake_provider_enabled = !is_production
            && parse_bool(get("TNI_EXTRACTION_FAKE_PROVIDER").as_deref());

        Ok(Self {
            environment: environment.clone(),
            service_role: get("SERVICE_ROLE").unwrap_or_default().trim().to_string(),
            http_bind: SocketAddr::new(ip, port),
            database_url: get("DATABASE_URL")
                .map(|v| v.trim().to_string())
                .filter(|v| !v.is_empty()),
            sqlite_db_path: PathBuf::from(
                get("SQLITE_DB_PATH").unwrap_or_else(|| "data/local.db".to_string()),
            ),
            public_origin,
            allowed_hosts,
            redis_url: get("REDIS_URL").unwrap_or_default().trim().to_string(),
            local_password,
            local_admin_email: get("WEB_LOCAL_ADMIN_EMAIL")
                .unwrap_or_else(|| "local-admin@localhost".to_string())
                .trim()
                .to_ascii_lowercase(),
            admin_emails: parse_csv(get("ADMIN_EMAILS").as_deref()),
            auto_approved_domains: parse_csv(get("AUTO_APPROVED_DOMAINS").as_deref()),
            session_absolute_hours: bounded_duration(
                get("WEB_SESSION_ABSOLUTE_HOURS").as_deref(),
                8,
                168,
            )?,
            session_idle_minutes: bounded_duration(
                get("WEB_SESSION_IDLE_MINUTES").as_deref(),
                60,
                1440,
            )?,
            recent_auth_minutes: bounded_duration(
                get("WEB_RECENT_AUTH_MINUTES").as_deref(),
                15,
                120,
            )?,
            notification_poll_seconds: notification_poll_seconds(
                get("WEB_NOTIFICATION_POLL_SECONDS").as_deref(),
            )?,
            mutation_rate_limit: bounded_duration(
                get("WEB_MUTATION_RATE_LIMIT").as_deref(),
                60,
                10_000,
            )?,
            auth_rate_limit: bounded_duration(get("WEB_AUTH_RATE_LIMIT").as_deref(), 20, 10_000)?,
            extraction_jobs_inline_enabled,
            extraction_jobs_celery_enabled: parse_bool(
                get("WEB_EXTRACTION_JOBS_CELERY").as_deref(),
            ),
            extraction_fake_provider_enabled,
            report_jobs_inline_enabled,
            report_jobs_celery_enabled: parse_bool(get("WEB_REPORT_JOBS_CELERY").as_deref()),
            extraction_upload_max_bytes: bounded_setting(
                get("WEB_EXTRACTION_UPLOAD_MAX_BYTES").as_deref(),
                25 * 1024 * 1024,
                100 * 1024 * 1024,
                "WEB_EXTRACTION_UPLOAD_MAX_BYTES",
            )?,
            max_request_bytes: bounded_setting(
                get("WEB_MAX_REQUEST_BYTES").as_deref(),
                1024 * 1024,
                100 * 1024 * 1024,
                "WEB_MAX_REQUEST_BYTES",
            )?,
            artifact_dir: get("WEB_ARTIFACT_DIR").unwrap_or_default().trim().to_string(),
            s3_bucket: get("WEB_S3_BUCKET").unwrap_or_default().trim().to_string(),
            s3_endpoint_url: get("WEB_S3_ENDPOINT_URL")
                .unwrap_or_default()
                .trim()
                .to_string(),
            s3_access_key: get("WEB_S3_ACCESS_KEY").unwrap_or_default().trim().to_string(),
            s3_secret_key: get("WEB_S3_SECRET_KEY").unwrap_or_default().trim().to_string(),
            s3_region: {
                let region = get("WEB_S3_REGION")
                    .unwrap_or_else(|| "us-east-1".to_string())
                    .trim()
                    .to_string();
                if region.is_empty() {
                    "us-east-1".to_string()
                } else {
                    region
                }
            },
            s3_prefix: {
                let prefix = get("WEB_S3_PREFIX")
                    .unwrap_or_else(|| "artifacts".to_string())
                    .trim()
                    .to_string();
                if prefix.is_empty() {
                    "artifacts".to_string()
                } else {
                    prefix
                }
            },
            gemini_api_key: get("GEMINI_API_KEY").unwrap_or_default().trim().to_string(),
            openai_api_key: get("OPENAI_API_KEY").unwrap_or_default().trim().to_string(),
            anthropic_api_key: get("ANTHROPIC_API_KEY")
                .unwrap_or_default()
                .trim()
                .to_string(),
            google_client_id: get("GOOGLE_OAUTH_CLIENT_ID")
                .unwrap_or_default()
                .trim()
                .to_string(),
            google_client_secret: get("GOOGLE_OAUTH_CLIENT_SECRET")
                .unwrap_or_default()
                .trim()
                .to_string(),
            google_redirect_uri: get("GOOGLE_OAUTH_REDIRECT_URI")
                .unwrap_or_default()
                .trim()
                .to_string(),
            gmail_redirect_uri: get("GMAIL_OAUTH_REDIRECT_URI")
                .unwrap_or_default()
                .trim()
                .to_string(),
            gmail_token_encryption_key: get("GMAIL_TOKEN_ENCRYPTION_KEY")
                .unwrap_or_default()
                .trim()
                .to_string(),
            require_google_auth_time: parse_bool(get("WEB_REQUIRE_GOOGLE_AUTH_TIME").as_deref()),
            asset_version,
            telemetry_hash_salt: get("TELEMETRY_HASH_SALT")
                .unwrap_or_default()
                .trim()
                .to_string(),
            forwarded_allow_ips: get("WEB_FORWARDED_ALLOW_IPS")
                .unwrap_or_default()
                .trim()
                .to_string(),
            malware_scanner_url: get("MALWARE_SCANNER_URL")
                .unwrap_or_default()
                .trim()
                .to_string(),
            malware_scan_accept_allow_all: get("MALWARE_SCAN_ACCEPT_ALLOW_ALL")
                .as_deref()
                .map(str::trim)
                == Some("1"),
            allow_plaintext_private_network: get("ALLOW_PLAINTEXT_PRIVATE_NETWORK")
                .as_deref()
                .map(str::trim)
                == Some("1"),
        })
    }

    pub fn is_production(&self) -> bool {
        self.environment == "production"
    }

    pub fn local_login_enabled(&self) -> bool {
        !self.local_password.is_empty() && !self.is_production()
    }

    pub fn google_login_enabled(&self) -> bool {
        !self.google_client_id.is_empty()
            && !self.google_client_secret.is_empty()
            && !self.google_redirect_uri.is_empty()
    }

    pub fn session_cookie_name(&self) -> &'static str {
        if self.is_production() {
            "__Host-coi_session"
        } else {
            "coi_session"
        }
    }

    pub fn session_cookie_secure(&self) -> bool {
        self.is_production()
    }

    pub fn extraction_jobs_enabled(&self) -> bool {
        self.extraction_jobs_inline_enabled || self.extraction_jobs_celery_enabled
    }

    pub fn report_jobs_enabled(&self) -> bool {
        self.report_jobs_inline_enabled || self.report_jobs_celery_enabled
    }
}

impl Default for WebSettings {
    fn default() -> Self {
        Self {
            environment: "development".to_string(),
            service_role: String::new(),
            http_bind: SocketAddr::new(IpAddr::V4(Ipv4Addr::LOCALHOST), 8081),
            database_url: None,
            sqlite_db_path: PathBuf::from("data/local.db"),
            public_origin: "http://127.0.0.1:8081".to_string(),
            allowed_hosts: vec![
                "127.0.0.1".to_string(),
                "localhost".to_string(),
                "testserver".to_string(),
            ],
            redis_url: String::new(),
            local_password: String::new(),
            local_admin_email: "local-admin@localhost".to_string(),
            admin_emails: Vec::new(),
            auto_approved_domains: Vec::new(),
            session_absolute_hours: 8,
            session_idle_minutes: 60,
            recent_auth_minutes: 15,
            notification_poll_seconds: 120,
            mutation_rate_limit: 60,
            auth_rate_limit: 20,
            extraction_jobs_inline_enabled: false,
            extraction_jobs_celery_enabled: false,
            extraction_fake_provider_enabled: false,
            report_jobs_inline_enabled: false,
            report_jobs_celery_enabled: false,
            extraction_upload_max_bytes: 25 * 1024 * 1024,
            max_request_bytes: 1024 * 1024,
            artifact_dir: String::new(),
            s3_bucket: String::new(),
            s3_endpoint_url: String::new(),
            s3_access_key: String::new(),
            s3_secret_key: String::new(),
            s3_region: "us-east-1".to_string(),
            s3_prefix: "artifacts".to_string(),
            gemini_api_key: String::new(),
            openai_api_key: String::new(),
            anthropic_api_key: String::new(),
            google_client_id: String::new(),
            google_client_secret: String::new(),
            google_redirect_uri: String::new(),
            gmail_redirect_uri: String::new(),
            gmail_token_encryption_key: String::new(),
            require_google_auth_time: false,
            asset_version: "dev".to_string(),
            telemetry_hash_salt: String::new(),
            forwarded_allow_ips: String::new(),
            malware_scanner_url: String::new(),
            malware_scan_accept_allow_all: false,
            allow_plaintext_private_network: false,
        }
    }
}

pub fn application_environment(raw: Option<&str>) -> Result<String, ConfigError> {
    let value = raw.unwrap_or("development").trim().to_ascii_lowercase();
    match value.as_str() {
        "development" | "test" | "production" => Ok(value),
        _ => Err(ConfigError(
            "APP_ENV must be development, test, or production.".to_string(),
        )),
    }
}

pub fn parse_csv(value: Option<&str>) -> Vec<String> {
    value
        .unwrap_or("")
        .split(',')
        .map(str::trim)
        .filter(|item| !item.is_empty())
        .map(str::to_string)
        .collect()
}

pub fn parse_bool(raw: Option<&str>) -> bool {
    matches!(
        raw.map(|v| v.trim().to_ascii_lowercase()).as_deref(),
        Some("1" | "true" | "yes" | "on")
    )
}

fn parse_u16(raw: Option<&str>, default: u16) -> u16 {
    raw.and_then(|v| v.trim().parse().ok()).unwrap_or(default)
}

fn validate_public_origin(public_origin: &str, environment: &str) -> Result<(), ConfigError> {
    let origin = Url::parse(public_origin).map_err(|_| {
        ConfigError("WEB_PUBLIC_ORIGIN must be an absolute HTTP(S) origin.".to_string())
    })?;
    let scheme_ok = origin.scheme() == "http" || origin.scheme() == "https";
    if !scheme_ok || origin.host_str().is_none() {
        return Err(ConfigError(
            "WEB_PUBLIC_ORIGIN must be an absolute HTTP(S) origin.".to_string(),
        ));
    }
    // `Url::parse` normalizes an empty path to "/"; only the origin root is allowed.
    let path_ok = origin.path().is_empty() || origin.path() == "/";
    if !path_ok || origin.query().is_some() || origin.fragment().is_some() {
        return Err(ConfigError(
            "WEB_PUBLIC_ORIGIN must not contain a path, query, or fragment.".to_string(),
        ));
    }
    if environment == "production" && origin.scheme() != "https" {
        return Err(ConfigError(
            "WEB_PUBLIC_ORIGIN must use HTTPS in production.".to_string(),
        ));
    }
    Ok(())
}

fn asset_version_token(value: &str) -> String {
    let token = value.trim();
    if token.is_empty() || token.len() > ASSET_VERSION_MAX_LEN {
        return String::new();
    }
    if token
        .chars()
        .all(|ch| ch.is_ascii_alphanumeric() || matches!(ch, '.' | '_' | '-'))
    {
        token.to_string()
    } else {
        String::new()
    }
}

fn resolve_asset_version(explicit: Option<&str>, railway_sha: Option<&str>) -> String {
    if let Some(raw) = explicit {
        let token = asset_version_token(raw);
        if !token.is_empty() {
            return token;
        }
        return "dev".to_string();
    }
    let sha = railway_sha.unwrap_or("").trim();
    let clipped: String = sha.chars().take(12).collect();
    let token = asset_version_token(&clipped);
    if token.is_empty() {
        "dev".to_string()
    } else {
        token
    }
}

fn bounded_duration(value: Option<&str>, default: u32, maximum: u32) -> Result<u32, ConfigError> {
    let Some(raw) = value.map(str::trim).filter(|v| !v.is_empty()) else {
        return Ok(default);
    };
    let parsed: u32 = raw.parse().map_err(|_| {
        ConfigError("Web session durations must be integers.".to_string())
    })?;
    if parsed == 0 || parsed > maximum {
        return Err(ConfigError(format!(
            "Web session duration must be between 1 and {maximum}."
        )));
    }
    Ok(parsed)
}

fn bounded_setting(
    value: Option<&str>,
    default: u64,
    maximum: u64,
    name: &str,
) -> Result<u64, ConfigError> {
    let Some(raw) = value.map(str::trim).filter(|v| !v.is_empty()) else {
        return Ok(default);
    };
    let parsed: u64 = raw
        .parse()
        .map_err(|_| ConfigError(format!("{name} must be an integer.")))?;
    if parsed == 0 || parsed > maximum {
        return Err(ConfigError(format!(
            "{name} must be between 1 and {maximum}."
        )));
    }
    Ok(parsed)
}

fn notification_poll_seconds(value: Option<&str>) -> Result<u32, ConfigError> {
    let parsed = bounded_setting(value, 120, 3600, "WEB_NOTIFICATION_POLL_SECONDS")?;
    if parsed < 30 {
        return Err(ConfigError(
            "WEB_NOTIFICATION_POLL_SECONDS must be between 30 and 3600.".to_string(),
        ));
    }
    Ok(parsed as u32)
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::collections::HashMap;

    fn from_pairs(pairs: &[(&str, &str)]) -> Result<WebSettings, ConfigError> {
        let env: HashMap<&str, &str> = pairs.iter().copied().collect();
        WebSettings::from_map(|k| env.get(k).map(|v| (*v).to_string()))
    }

    #[test]
    fn loads_bind_and_inline_flags() {
        let settings = from_pairs(&[
            ("TNI_HTTP_HOST", "127.0.0.1"),
            ("TNI_HTTP_PORT", "8099"),
            ("WEB_EXTRACTION_JOBS_INLINE", "true"),
            ("APP_PASSWORD", "dev-secret"),
        ])
        .unwrap();
        assert_eq!(settings.http_bind.port(), 8099);
        assert!(settings.extraction_jobs_inline_enabled);
        assert!(settings.local_login_enabled());
        assert_eq!(settings.session_cookie_name(), "coi_session");
    }

    #[test]
    fn production_disables_inline_jobs_even_when_set() {
        let settings = from_pairs(&[
            ("APP_ENV", "production"),
            ("WEB_PUBLIC_ORIGIN", "https://coi.example.test"),
            ("WEB_EXTRACTION_JOBS_INLINE", "true"),
            ("WEB_REPORT_JOBS_INLINE", "true"),
            ("TNI_EXTRACTION_FAKE_PROVIDER", "1"),
        ])
        .unwrap();
        assert!(!settings.extraction_jobs_inline_enabled);
        assert!(!settings.extraction_fake_provider_enabled);
        assert!(!settings.report_jobs_inline_enabled);
        assert_eq!(settings.session_cookie_name(), "__Host-coi_session");
    }

    #[test]
    fn fake_provider_enabled_only_outside_production() {
        let settings = from_pairs(&[
            ("APP_ENV", "development"),
            ("TNI_EXTRACTION_FAKE_PROVIDER", "true"),
        ])
        .unwrap();
        assert!(settings.extraction_fake_provider_enabled);
    }

    #[test]
    fn rejects_app_password_in_production() {
        let err = from_pairs(&[
            ("APP_ENV", "production"),
            ("WEB_PUBLIC_ORIGIN", "https://coi.example.test"),
            ("APP_PASSWORD", "nope"),
        ])
        .unwrap_err();
        assert!(err.0.contains("APP_PASSWORD"));
    }

    #[test]
    fn rejects_http_public_origin_in_production() {
        let err = from_pairs(&[
            ("APP_ENV", "production"),
            ("WEB_PUBLIC_ORIGIN", "http://coi.example.test"),
        ])
        .unwrap_err();
        assert!(err.0.contains("WEB_PUBLIC_ORIGIN"));
    }

    #[test]
    fn rejects_invalid_app_env() {
        let err = from_pairs(&[("APP_ENV", "prodution")]).unwrap_err();
        assert!(err.0.contains("APP_ENV"));
    }

    #[test]
    fn loads_s3_and_redis_keys() {
        let settings = from_pairs(&[
            ("REDIS_URL", "redis://127.0.0.1:6379/0"),
            ("WEB_S3_BUCKET", "artifacts"),
            ("WEB_S3_ACCESS_KEY", "ak"),
            ("WEB_S3_SECRET_KEY", "sk"),
            ("GEMINI_API_KEY", "g-key"),
        ])
        .unwrap();
        assert_eq!(settings.redis_url, "redis://127.0.0.1:6379/0");
        assert_eq!(settings.s3_bucket, "artifacts");
        assert_eq!(settings.gemini_api_key, "g-key");
    }
}
