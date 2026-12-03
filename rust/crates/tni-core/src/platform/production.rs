//! Startup validation for production roles (web / worker / scheduler / bitrix-bot).
//! Mirrors Python `core.platform.production` as closely as practical for this phase.
//!
//! Intentional gaps vs Python (still owned by Python process until ported):
//! - optional in-app assistant / agent plugin environment checks
//! - runtime malware scanner client (URL shape is validated; scanning is not)

use std::collections::HashMap;

use thiserror::Error;
use url::Url;

use super::config::{application_environment, WebSettings};

pub const PRIVATE_NETWORK_SUFFIXES: &[&str] = &[".railway.internal", ".internal"];
pub const PLAINTEXT_OVERRIDE_VAR: &str = "ALLOW_PLAINTEXT_PRIVATE_NETWORK";
pub const TELEMETRY_HASH_SALT_MIN_LENGTH: usize = 32;
pub const SERVICE_ROLES: &[&str] = &["web", "worker", "scheduler", "bitrix-bot"];
const POSTGRES_TLS_MODES: &[&str] = &["require", "verify-ca", "verify-full"];
const DEFAULT_CLAMD_PORT: u16 = 3310;

#[derive(Debug, Error, Clone, PartialEq, Eq)]
#[error("{message}")]
pub struct ProductionError {
    pub code: &'static str,
    pub message: String,
}

impl ProductionError {
    fn new(code: &'static str, message: impl Into<String>) -> Self {
        Self {
            code,
            message: message.into(),
        }
    }
}

/// Legacy issue list used by early scaffold callers; prefer [`validate_production_environment`].
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ProductionIssue {
    pub code: &'static str,
    pub message: String,
}

pub fn plaintext_allowed(host: Option<&str>, allow_override: bool) -> bool {
    if allow_override {
        return true;
    }
    let host = host.unwrap_or("").trim().to_ascii_lowercase();
    PRIVATE_NETWORK_SUFFIXES
        .iter()
        .any(|suffix| host.ends_with(suffix))
}

pub fn require_postgres_url(value: &str, allow_plaintext: bool) -> Result<(), ProductionError> {
    let trimmed = value.trim();
    let url = Url::parse(trimmed).map_err(|_| {
        ProductionError::new(
            "DATABASE_URL",
            "DATABASE_URL must be an explicit PostgreSQL URL in production.",
        )
    })?;
    let scheme = url.scheme();
    let is_postgres = scheme == "postgresql"
        || scheme == "postgres"
        || scheme.starts_with("postgresql+")
        || scheme.starts_with("postgres+");
    if !is_postgres || url.host_str().is_none() || url.path().trim_matches('/').is_empty() {
        return Err(ProductionError::new(
            "DATABASE_URL",
            "DATABASE_URL must be an explicit PostgreSQL URL in production.",
        ));
    }
    let sslmode = url
        .query_pairs()
        .find(|(k, _)| k == "sslmode")
        .map(|(_, v)| v.to_ascii_lowercase());
    let tls_ok = sslmode
        .as_deref()
        .is_some_and(|mode| POSTGRES_TLS_MODES.contains(&mode));
    if !tls_ok && !plaintext_allowed(url.host_str(), allow_plaintext) {
        return Err(ProductionError::new(
            "DATABASE_URL",
            format!(
                "DATABASE_URL must set sslmode=require, verify-ca, or verify-full in production \
                 unless the host is on the private network or {PLAINTEXT_OVERRIDE_VAR}=1 is set."
            ),
        ));
    }
    Ok(())
}

pub fn require_redis_url(value: &str, allow_plaintext: bool) -> Result<(), ProductionError> {
    let trimmed = value.trim();
    let url = Url::parse(trimmed).map_err(|_| {
        ProductionError::new(
            "REDIS_URL",
            "REDIS_URL must be an explicit Redis URL in production.",
        )
    })?;
    if !matches!(url.scheme(), "redis" | "rediss") || url.host_str().is_none() {
        return Err(ProductionError::new(
            "REDIS_URL",
            "REDIS_URL must be an explicit Redis URL in production.",
        ));
    }
    // Reject clearly broken ports (url crate already rejects non-u16).
    let _ = url.port();
    if url.scheme() != "rediss" && !plaintext_allowed(url.host_str(), allow_plaintext) {
        return Err(ProductionError::new(
            "REDIS_URL",
            format!(
                "REDIS_URL must use the rediss:// scheme in production unless the host is on the \
                 private network or {PLAINTEXT_OVERRIDE_VAR}=1 is set."
            ),
        ));
    }
    Ok(())
}

pub fn require_s3_endpoint_url(value: &str, allow_plaintext: bool) -> Result<(), ProductionError> {
    let trimmed = value.trim();
    if trimmed.is_empty() {
        return Ok(());
    }
    let parsed = Url::parse(trimmed).map_err(|_| invalid_s3_endpoint())?;
    let scheme_ok = parsed.scheme() == "https"
        || (parsed.scheme() == "http" && plaintext_allowed(parsed.host_str(), allow_plaintext));
    let valid = scheme_ok
        && parsed.host_str().is_some()
        && parsed.username().is_empty()
        && parsed.password().is_none()
        && parsed.query().is_none()
        && parsed.fragment().is_none();
    if !valid {
        return Err(invalid_s3_endpoint());
    }
    Ok(())
}

fn invalid_s3_endpoint() -> ProductionError {
    ProductionError::new(
        "WEB_S3_ENDPOINT_URL",
        format!(
            "WEB_S3_ENDPOINT_URL must be an HTTPS endpoint without credentials or query \
             parameters (HTTP only for a private-network host or with {PLAINTEXT_OVERRIDE_VAR}=1)."
        ),
    )
}

pub fn validate_malware_scanner_settings(
    malware_url: &str,
    accept_allow_all: bool,
    timeout_raw: Option<&str>,
) -> Result<(), ProductionError> {
    let url = malware_url.trim();
    if !url.is_empty() {
        parse_clamd_url(url)?;
        parse_malware_timeout(timeout_raw)?;
        return Ok(());
    }
    if !accept_allow_all {
        return Err(ProductionError::new(
            "MALWARE_SCANNER_URL",
            "MALWARE_SCANNER_URL must point to a clamd service in production, or \
             MALWARE_SCAN_ACCEPT_ALLOW_ALL=1 must explicitly accept promoting uploads unscanned."
                .to_string(),
        ));
    }
    Ok(())
}

fn parse_malware_timeout(raw: Option<&str>) -> Result<(), ProductionError> {
    let Some(raw) = raw.map(str::trim).filter(|v| !v.is_empty()) else {
        return Ok(());
    };
    let value: f64 = raw.parse().map_err(|_| {
        ProductionError::new(
            "MALWARE_SCANNER_TIMEOUT_SECONDS",
            "MALWARE_SCANNER_TIMEOUT_SECONDS must be a positive number.",
        )
    })?;
    if !value.is_finite() || value <= 0.0 {
        return Err(ProductionError::new(
            "MALWARE_SCANNER_TIMEOUT_SECONDS",
            "MALWARE_SCANNER_TIMEOUT_SECONDS must be a positive number.",
        ));
    }
    Ok(())
}

fn parse_clamd_url(url: &str) -> Result<(), ProductionError> {
    let parts = Url::parse(url).map_err(|_| {
        ProductionError::new(
            "MALWARE_SCANNER_URL",
            "MALWARE_SCANNER_URL must look like tcp://host:3310.",
        )
    })?;
    // Invalid ports fail `Url::parse`; missing port defaults like Python.
    let port = parts.port().unwrap_or(DEFAULT_CLAMD_PORT);
    if parts.scheme() != "tcp"
        || parts.host_str().is_none()
        || !(parts.path().is_empty() || parts.path() == "/")
        || parts.query().is_some()
        || parts.fragment().is_some()
        || !parts.username().is_empty()
        || parts.password().is_some()
    {
        return Err(ProductionError::new(
            "MALWARE_SCANNER_URL",
            "MALWARE_SCANNER_URL must look like tcp://host:3310.",
        ));
    }
    if parts.host_str().map(str::trim).unwrap_or("").is_empty() {
        return Err(ProductionError::new(
            "MALWARE_SCANNER_URL",
            "MALWARE_SCANNER_URL must name a scanner host.",
        ));
    }
    if port == 0 {
        return Err(ProductionError::new(
            "MALWARE_SCANNER_URL",
            "MALWARE_SCANNER_URL must use a valid TCP port.",
        ));
    }
    Ok(())
}

/// Validate production environment from an env map (Python `validate_production_environment`).
pub fn validate_production_environment(
    env: &HashMap<String, String>,
    expected_role: Option<&str>,
) -> Result<(), ProductionError> {
    let app_env = application_environment(env.get("APP_ENV").map(String::as_str)).map_err(|e| {
        ProductionError::new("APP_ENV", e.0)
    })?;
    if app_env != "production" {
        return Ok(());
    }

    let configured_role = env
        .get("SERVICE_ROLE")
        .map(|v| v.trim().to_string())
        .unwrap_or_default();
    if !SERVICE_ROLES.contains(&configured_role.as_str()) {
        return Err(ProductionError::new(
            "SERVICE_ROLE",
            "SERVICE_ROLE must explicitly be web, worker, scheduler, or bitrix-bot in production.",
        ));
    }
    if let Some(expected) = expected_role {
        if configured_role != expected {
            return Err(ProductionError::new(
                "SERVICE_ROLE",
                "SERVICE_ROLE does not match the process entry point.",
            ));
        }
    }

    let allow_plaintext = env.get(PLAINTEXT_OVERRIDE_VAR).map(String::as_str) == Some("1");
    require_postgres_url(
        env.get("DATABASE_URL").map(String::as_str).unwrap_or(""),
        allow_plaintext,
    )?;
    require_redis_url(
        env.get("REDIS_URL").map(String::as_str).unwrap_or(""),
        allow_plaintext,
    )?;

    if env
        .get("WEB_S3_BUCKET")
        .map(|v| v.trim().is_empty())
        .unwrap_or(true)
    {
        return Err(ProductionError::new(
            "WEB_S3_BUCKET",
            "WEB_S3_BUCKET is required in production; local artifact storage is not durable.",
        ));
    }
    let access = env
        .get("WEB_S3_ACCESS_KEY")
        .map(|v| !v.trim().is_empty())
        .unwrap_or(false);
    let secret = env
        .get("WEB_S3_SECRET_KEY")
        .map(|v| !v.trim().is_empty())
        .unwrap_or(false);
    if access != secret {
        return Err(ProductionError::new(
            "WEB_S3_ACCESS_KEY",
            "WEB_S3_ACCESS_KEY and WEB_S3_SECRET_KEY must be supplied together.",
        ));
    }
    require_s3_endpoint_url(
        env.get("WEB_S3_ENDPOINT_URL")
            .map(String::as_str)
            .unwrap_or(""),
        allow_plaintext,
    )?;

    let salt = env
        .get("TELEMETRY_HASH_SALT")
        .map(|v| v.trim().to_string())
        .unwrap_or_default();
    if salt.len() < TELEMETRY_HASH_SALT_MIN_LENGTH {
        return Err(ProductionError::new(
            "TELEMETRY_HASH_SALT",
            format!(
                "TELEMETRY_HASH_SALT must be set to at least {TELEMETRY_HASH_SALT_MIN_LENGTH} \
                 characters in production."
            ),
        ));
    }

    if matches!(configured_role.as_str(), "web" | "worker") {
        validate_malware_scanner_settings(
            env.get("MALWARE_SCANNER_URL")
                .map(String::as_str)
                .unwrap_or(""),
            env.get("MALWARE_SCAN_ACCEPT_ALLOW_ALL").map(String::as_str) == Some("1"),
            env.get("MALWARE_SCANNER_TIMEOUT_SECONDS")
                .map(String::as_str),
        )?;
    }

    if configured_role == "web"
        && env
            .get("WEB_FORWARDED_ALLOW_IPS")
            .map(|v| v.trim().is_empty())
            .unwrap_or(true)
    {
        return Err(ProductionError::new(
            "WEB_FORWARDED_ALLOW_IPS",
            "WEB_FORWARDED_ALLOW_IPS must explicitly identify trusted proxies in production.",
        ));
    }

    // Agent plugin is not installed in the Rust workspace yet. Mirror Python's
    // fail-closed bitrix-bot requirement without claiming agent env parity.
    if configured_role == "bitrix-bot" {
        return Err(ProductionError::new(
            "SERVICE_ROLE",
            "SERVICE_ROLE=bitrix-bot needs the in-app assistant, which is not installed.",
        ));
    }

    if configured_role == "scheduler"
        && env
            .get("BITRIX_FULL_SYNC_HOUR_UTC")
            .map(|v| !v.trim().is_empty())
            .unwrap_or(false)
    {
        return Err(ProductionError::new(
            "BITRIX_FULL_SYNC_HOUR",
            "BITRIX_FULL_SYNC_HOUR_UTC is no longer read. Set BITRIX_FULL_SYNC_HOUR to the \
             US Eastern hour (0-23) for the nightly Bitrix sync, then remove \
             BITRIX_FULL_SYNC_HOUR_UTC.",
        ));
    }

    Ok(())
}

/// Validate already-loaded web settings for the web process entry point.
pub fn validate_web_settings(settings: &WebSettings) -> Result<(), ProductionError> {
    if settings.is_production() && settings.extraction_fake_provider_enabled {
        return Err(ProductionError::new(
            "extraction.fake_provider_forbidden",
            "TNI_EXTRACTION_FAKE_PROVIDER cannot be enabled in production.",
        ));
    }
    if !settings.is_production() {
        return Ok(());
    }
    let mut env = HashMap::new();
    env.insert("APP_ENV".to_string(), settings.environment.clone());
    env.insert("SERVICE_ROLE".to_string(), settings.service_role.clone());
    if let Some(url) = &settings.database_url {
        env.insert("DATABASE_URL".to_string(), url.clone());
    }
    env.insert("REDIS_URL".to_string(), settings.redis_url.clone());
    env.insert("WEB_S3_BUCKET".to_string(), settings.s3_bucket.clone());
    env.insert(
        "WEB_S3_ENDPOINT_URL".to_string(),
        settings.s3_endpoint_url.clone(),
    );
    env.insert(
        "WEB_S3_ACCESS_KEY".to_string(),
        settings.s3_access_key.clone(),
    );
    env.insert(
        "WEB_S3_SECRET_KEY".to_string(),
        settings.s3_secret_key.clone(),
    );
    env.insert(
        "TELEMETRY_HASH_SALT".to_string(),
        settings.telemetry_hash_salt.clone(),
    );
    env.insert(
        "WEB_FORWARDED_ALLOW_IPS".to_string(),
        settings.forwarded_allow_ips.clone(),
    );
    env.insert(
        "MALWARE_SCANNER_URL".to_string(),
        settings.malware_scanner_url.clone(),
    );
    if settings.malware_scan_accept_allow_all {
        env.insert("MALWARE_SCAN_ACCEPT_ALLOW_ALL".to_string(), "1".to_string());
    }
    if settings.allow_plaintext_private_network {
        env.insert(PLAINTEXT_OVERRIDE_VAR.to_string(), "1".to_string());
    }
    validate_production_environment(&env, Some("web"))
}

/// Convert validation result into the scaffold issue list shape (tests / logging).
pub fn production_issues(settings: &WebSettings) -> Vec<ProductionIssue> {
    match validate_web_settings(settings) {
        Ok(()) => Vec::new(),
        Err(err) => vec![ProductionIssue {
            code: err.code,
            message: err.message,
        }],
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn production_env() -> HashMap<String, String> {
        HashMap::from([
            ("APP_ENV".into(), "production".into()),
            ("SERVICE_ROLE".into(), "web".into()),
            (
                "DATABASE_URL".into(),
                "postgresql+psycopg2://app:secret@database/app?sslmode=require".into(),
            ),
            ("REDIS_URL".into(), "rediss://redis:6379/0".into()),
            ("WEB_S3_BUCKET".into(), "private-artifacts".into()),
            (
                "WEB_S3_ENDPOINT_URL".into(),
                "https://storage.example.test".into(),
            ),
            ("WEB_FORWARDED_ALLOW_IPS".into(), "127.0.0.1".into()),
            (
                "TELEMETRY_HASH_SALT".into(),
                "unit-test-salt-0123456789abcdef0123456789".into(),
            ),
            (
                "MALWARE_SCANNER_URL".into(),
                "tcp://clamd.internal:3310".into(),
            ),
        ])
    }

    #[test]
    fn valid_production_roles() {
        for role in ["web", "worker", "scheduler"] {
            let mut env = production_env();
            env.insert("SERVICE_ROLE".into(), role.into());
            validate_production_environment(&env, Some(role)).unwrap();
        }
    }

    #[test]
    fn local_environments_skip_checks() {
        for environment in ["development", "test"] {
            let env = HashMap::from([("APP_ENV".into(), environment.into())]);
            validate_production_environment(&env, None).unwrap();
        }
    }

    #[test]
    fn rejects_missing_service_role() {
        let mut env = production_env();
        env.insert("SERVICE_ROLE".into(), "".into());
        let err = validate_production_environment(&env, None).unwrap_err();
        assert_eq!(err.code, "SERVICE_ROLE");
    }

    #[test]
    fn rejects_sqlite_database_url() {
        let mut env = production_env();
        env.insert("DATABASE_URL".into(), "sqlite:///local.db".into());
        let err = validate_production_environment(&env, None).unwrap_err();
        assert_eq!(err.code, "DATABASE_URL");
        assert!(!err.message.contains("secret"));
    }

    #[test]
    fn rejects_public_redis_without_tls() {
        let mut env = production_env();
        env.insert(
            "REDIS_URL".into(),
            "redis://user:secret@redis.example.test:6379/0".into(),
        );
        let err = validate_production_environment(&env, None).unwrap_err();
        assert_eq!(err.code, "REDIS_URL");
        assert!(!err.message.contains("secret"));
    }

    #[test]
    fn private_network_hosts_may_use_plaintext() {
        let mut env = production_env();
        env.insert(
            "DATABASE_URL".into(),
            "postgresql+psycopg2://app:secret@postgres.railway.internal:5432/railway".into(),
        );
        env.insert(
            "REDIS_URL".into(),
            "redis://default:secret@redis.railway.internal:6379/0".into(),
        );
        validate_production_environment(&env, Some("web")).unwrap();
    }

    #[test]
    fn plaintext_override_must_be_exact_one() {
        let mut env = production_env();
        env.insert(
            "DATABASE_URL".into(),
            "postgresql+psycopg2://app:secret@db.example.test/app".into(),
        );
        env.insert(
            "REDIS_URL".into(),
            "redis://redis.example.test:6379/0".into(),
        );
        assert!(validate_production_environment(&env, None).is_err());
        env.insert(PLAINTEXT_OVERRIDE_VAR.into(), "true".into());
        assert!(validate_production_environment(&env, None).is_err());
        env.insert(PLAINTEXT_OVERRIDE_VAR.into(), "1".into());
        validate_production_environment(&env, None).unwrap();
    }

    #[test]
    fn s3_partial_credentials_rejected() {
        let mut env = production_env();
        env.remove("WEB_S3_ENDPOINT_URL");
        validate_production_environment(&env, None).unwrap();
        env.insert("WEB_S3_ACCESS_KEY".into(), "access-only".into());
        let err = validate_production_environment(&env, None).unwrap_err();
        assert!(err.message.contains("together"));
    }

    #[test]
    fn bitrix_bot_fails_closed_without_agent() {
        let mut env = production_env();
        env.insert("SERVICE_ROLE".into(), "bitrix-bot".into());
        let err = validate_production_environment(&env, Some("bitrix-bot")).unwrap_err();
        assert!(err.message.contains("assistant"));
    }

    #[test]
    fn scheduler_refuses_retired_utc_hour() {
        let mut env = production_env();
        env.insert("BITRIX_FULL_SYNC_HOUR_UTC".into(), "8".into());
        validate_production_environment(&env, Some("web")).unwrap();
        env.insert("SERVICE_ROLE".into(), "scheduler".into());
        let err = validate_production_environment(&env, Some("scheduler")).unwrap_err();
        assert!(err.message.contains("BITRIX_FULL_SYNC_HOUR"));
    }

    #[test]
    fn validate_web_settings_dev_ok() {
        validate_web_settings(&WebSettings::default()).unwrap();
    }

    #[test]
    fn validate_web_settings_prod_matrix() {
        let mut settings = WebSettings::default();
        settings.environment = "production".into();
        settings.service_role = "web".into();
        settings.public_origin = "https://coi.example.test".into();
        settings.database_url = Some(
            "postgresql+psycopg2://app:secret@database/app?sslmode=require".into(),
        );
        settings.redis_url = "rediss://redis:6379/0".into();
        settings.s3_bucket = "private-artifacts".into();
        settings.s3_endpoint_url = "https://storage.example.test".into();
        settings.forwarded_allow_ips = "127.0.0.1".into();
        settings.telemetry_hash_salt = "unit-test-salt-0123456789abcdef0123456789".into();
        settings.malware_scanner_url = "tcp://clamd.internal:3310".into();
        validate_web_settings(&settings).unwrap();
        settings.forwarded_allow_ips.clear();
        assert!(validate_web_settings(&settings).is_err());
    }

    #[test]
    fn production_rejects_fake_extraction_provider() {
        let mut settings = WebSettings::default();
        settings.environment = "production".into();
        settings.service_role = "web".into();
        settings.public_origin = "https://coi.example.test".into();
        settings.database_url = Some(
            "postgresql+psycopg2://app:secret@database/app?sslmode=require".into(),
        );
        settings.redis_url = "rediss://redis:6379/0".into();
        settings.s3_bucket = "private-artifacts".into();
        settings.s3_endpoint_url = "https://storage.example.test".into();
        settings.forwarded_allow_ips = "127.0.0.1".into();
        settings.telemetry_hash_salt = "unit-test-salt-0123456789abcdef0123456789".into();
        settings.malware_scanner_url = "tcp://clamd.internal:3310".into();
        settings.extraction_fake_provider_enabled = true;
        let err = validate_web_settings(&settings).unwrap_err();
        assert_eq!(err.code, "extraction.fake_provider_forbidden");
    }
}
