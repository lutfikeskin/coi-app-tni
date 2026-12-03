//! Startup validation for production roles (web / worker).
//! Expand toward full parity with Python `core/platform/production.py`.

use super::config::WebSettings;

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ProductionIssue {
    pub code: &'static str,
    pub message: String,
}

/// Lightweight production checks for the scaffold phase (not full Python parity).
pub fn validate_web_settings(settings: &WebSettings) -> Vec<ProductionIssue> {
    let mut issues = Vec::new();
    if !settings.is_production() {
        return issues;
    }
    if settings.public_origin.starts_with("http://") {
        issues.push(ProductionIssue {
            code: "insecure_public_origin",
            message: "WEB_PUBLIC_ORIGIN must use https in production".to_string(),
        });
    }
    issues.push(ProductionIssue {
        code: "incomplete_production_validation",
        message: "Rust production validation is still a subset of Python; do not cut over yet"
            .to_string(),
    });
    issues
}