//! Origin allow-list helpers mirroring Python `web.security.origins`.

use axum::http::HeaderMap;
use tni_core::WebSettings;
use url::Url;

pub fn normalize_origin(origin: &str) -> String {
    origin.trim_end_matches('/').to_string()
}

pub fn allowed_origins(
    request_origin: Option<&str>,
    settings: &WebSettings,
) -> Vec<Option<String>> {
    let mut allowed: Vec<Option<String>> = vec![None, Some(normalize_origin(&settings.public_origin))];
    if settings.is_production() {
        return allowed;
    }
    if let Some(origin) = request_origin {
        allowed.extend(dev_origin_aliases(origin).into_iter().map(Some));
    }
    allowed.extend(
        dev_origin_aliases(&settings.public_origin)
            .into_iter()
            .map(Some),
    );
    allowed
}

pub fn csrf_origin_allowed(
    headers: &HeaderMap,
    request_base_origin: Option<&str>,
    settings: &WebSettings,
) -> bool {
    let Some(origin) = headers.get("origin").and_then(|v| v.to_str().ok()) else {
        return true;
    };
    let normalized = normalize_origin(origin);
    allowed_origins(request_base_origin, settings)
        .into_iter()
        .flatten()
        .any(|allowed| allowed == normalized)
}

fn dev_origin_aliases(origin: &str) -> Vec<String> {
    let Ok(parsed) = Url::parse(origin) else {
        return Vec::new();
    };
    let Some(host) = parsed.host_str() else {
        return Vec::new();
    };
    let port_suffix = match parsed.port() {
        Some(port) => format!(":{port}"),
        None => String::new(),
    };
    let mut aliases = vec![normalize_origin(origin)];
    if host == "localhost" {
        aliases.push(normalize_origin(&format!(
            "{}://127.0.0.1{port_suffix}",
            parsed.scheme()
        )));
    } else if host == "127.0.0.1" {
        aliases.push(normalize_origin(&format!(
            "{}://localhost{port_suffix}",
            parsed.scheme()
        )));
    }
    aliases
}

#[cfg(test)]
mod tests {
    use super::*;
    use axum::http::HeaderValue;

    #[test]
    fn allows_missing_origin() {
        let settings = WebSettings::default();
        let headers = HeaderMap::new();
        assert!(csrf_origin_allowed(&headers, None, &settings));
    }

    #[test]
    fn allows_localhost_alias_in_dev() {
        let settings = WebSettings::default();
        let mut headers = HeaderMap::new();
        headers.insert("origin", HeaderValue::from_static("http://localhost:8081"));
        assert!(csrf_origin_allowed(
            &headers,
            Some("http://127.0.0.1:8081"),
            &settings
        ));
    }
}
