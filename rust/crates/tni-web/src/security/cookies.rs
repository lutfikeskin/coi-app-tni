//! Session cookie issuance matching Python `web.security.cookies`.

use axum::http::{header, HeaderValue};
use axum::response::Response;
use tni_core::WebSettings;

pub fn set_session_cookie(response: &mut Response, raw_token: &str, settings: &WebSettings) {
    let max_age = settings.session_absolute_hours * 3600;
    let value = format_cookie(
        settings.session_cookie_name(),
        raw_token,
        max_age,
        settings.session_cookie_secure(),
        false,
    );
    append_set_cookie(response, &value);
}

pub fn clear_session_cookie(response: &mut Response, settings: &WebSettings) {
    let value = format_cookie(
        settings.session_cookie_name(),
        "",
        0,
        settings.session_cookie_secure(),
        true,
    );
    append_set_cookie(response, &value);
}

pub fn set_login_csrf_cookie(response: &mut Response, token: &str, settings: &WebSettings) {
    let value = format_named_cookie(
        "coi_login_csrf",
        token,
        None,
        settings.session_cookie_secure(),
        false,
    );
    append_set_cookie(response, &value);
}

pub fn clear_login_csrf_cookie(response: &mut Response, settings: &WebSettings) {
    let value = format_named_cookie(
        "coi_login_csrf",
        "",
        Some(0),
        settings.session_cookie_secure(),
        true,
    );
    append_set_cookie(response, &value);
}

fn format_cookie(name: &str, value: &str, max_age: u32, secure: bool, clear: bool) -> String {
    format_named_cookie(name, value, Some(max_age), secure, clear)
}

fn format_named_cookie(
    name: &str,
    value: &str,
    max_age: Option<u32>,
    secure: bool,
    clear: bool,
) -> String {
    let mut parts = vec![format!("{name}={value}"), "Path=/".to_string(), "HttpOnly".to_string()];
    parts.push("SameSite=Lax".to_string());
    if let Some(age) = max_age {
        if clear {
            parts.push("Max-Age=0".to_string());
        } else {
            parts.push(format!("Max-Age={age}"));
        }
    } else if clear {
        parts.push("Max-Age=0".to_string());
    }
    if secure {
        parts.push("Secure".to_string());
    }
    parts.join("; ")
}

fn append_set_cookie(response: &mut Response, value: &str) {
    if let Ok(header) = HeaderValue::from_str(value) {
        response.headers_mut().append(header::SET_COOKIE, header);
    }
}

pub fn cookie_value<'a>(headers: &'a axum::http::HeaderMap, name: &str) -> Option<&'a str> {
    let cookie_header = headers.get(header::COOKIE)?.to_str().ok()?;
    for part in cookie_header.split(';') {
        let part = part.trim();
        if let Some((k, v)) = part.split_once('=') {
            if k.trim() == name {
                return Some(v.trim());
            }
        }
    }
    None
}


pub const AUTH_ATTEMPT_COOKIE: &str = "coi_auth_attempt";

pub fn set_auth_attempt_cookie(response: &mut Response, binding: &str, settings: &WebSettings) {
    let value = format_named_cookie(
        AUTH_ATTEMPT_COOKIE,
        binding,
        Some(600),
        settings.session_cookie_secure(),
        false,
    );
    // Path limited to callback like Python.
    let value = value.replace("Path=/", "Path=/auth/callback");
    append_set_cookie(response, &value);
}

pub fn clear_auth_attempt_cookie(response: &mut Response, settings: &WebSettings) {
    let value = format_named_cookie(
        AUTH_ATTEMPT_COOKIE,
        "",
        Some(0),
        settings.session_cookie_secure(),
        true,
    );
    let value = value.replace("Path=/", "Path=/auth/callback");
    append_set_cookie(response, &value);
}
