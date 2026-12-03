//! Request identity, CSRF, sessions, and response security headers.
//! Mirrors Python `web.middleware.security` for the contracts HTMX/forms need.
//!
//! Rate limiting: memory (dev) or Redis (`REDIS_URL`), matching Python scopes.

use std::collections::HashMap;
use std::task::{Context, Poll};

use axum::body::{Body, Bytes};
use axum::extract::Request;
use axum::http::{header, HeaderMap, HeaderValue, Method, StatusCode};
use axum::response::{IntoResponse, Response};
use http_body_util::BodyExt;
use tower::{Layer, Service};
use uuid::Uuid;

use crate::middleware::body_limit::{payload_too_large_response, BodyLimitCap};
use crate::middleware::multipart_csrf::multipart_csrf_token;
use crate::security::cookies::{clear_session_cookie, cookie_value};
use crate::security::origins::csrf_origin_allowed;
use crate::security::rate_limit::{rate_limit_key, RateLimitResult};
use crate::AppState;

const SECURITY_CSP: &str = "default-src 'self'; script-src 'self'; \
base-uri 'none'; object-src 'none'; frame-ancestors 'none'; \
form-action 'self' https://accounts.google.com";
const PDF_CSP: &str = "default-src 'self'; base-uri 'none'; object-src 'none'; \
frame-ancestors 'self'; form-action 'self'";

const UNSAFE_METHODS: &[&str] = &["POST", "PUT", "PATCH", "DELETE"];
const PREAUTH_MUTATIONS: &[&str] = &["/auth/local-login"];
const PREAUTH_RATE_LIMITED_GETS: &[&str] = &["/auth/login", "/auth/callback"];
const PASSIVE_PATHS: &[&str] = &["/notifications/badge"];
pub const LOGIN_CSRF_COOKIE: &str = "coi_login_csrf";

#[derive(Clone)]
pub struct SecurityLayer {
    state: AppState,
}

impl SecurityLayer {
    pub fn new(state: AppState) -> Self {
        Self { state }
    }
}

impl<S> Layer<S> for SecurityLayer {
    type Service = SecurityMiddleware<S>;

    fn layer(&self, inner: S) -> Self::Service {
        SecurityMiddleware {
            inner,
            state: self.state.clone(),
        }
    }
}

#[derive(Clone)]
pub struct SecurityMiddleware<S> {
    inner: S,
    state: AppState,
}

#[derive(Clone, Default)]
pub struct RequestSecurity {
    pub request_id: String,
    pub correlation_id: String,
}

impl<S> Service<Request> for SecurityMiddleware<S>
where
    S: Service<Request, Response = Response> + Clone + Send + 'static,
    S::Future: Send + 'static,
    S::Error: Send + 'static,
{
    type Response = Response;
    type Error = S::Error;
    type Future = std::pin::Pin<
        Box<dyn std::future::Future<Output = Result<Self::Response, Self::Error>> + Send>,
    >;

    fn poll_ready(&mut self, cx: &mut Context<'_>) -> Poll<Result<(), Self::Error>> {
        self.inner.poll_ready(cx)
    }

    fn call(&mut self, request: Request) -> Self::Future {
        let mut inner = self.inner.clone();
        let state = self.state.clone();
        Box::pin(async move {
            let request_id = safe_identifier(header_str(request.headers(), "x-request-id"));
            let correlation_id =
                safe_identifier(header_str(request.headers(), "x-correlation-id"));
            let path = request.uri().path().to_string();
            let method = request.method().clone();
            let is_static = path.starts_with("/static/");
            let settings = state.runtime.settings.clone();

            let raw_token = if is_static {
                None
            } else {
                cookie_value(request.headers(), settings.session_cookie_name())
                    .map(str::to_string)
            };
            let session = if let Some(token) = raw_token.as_deref() {
                state
                    .sessions
                    .resolve(
                        &state.runtime,
                        token,
                        !PASSIVE_PATHS.contains(&path.as_str()),
                    )
                    .await
            } else {
                None
            };

            let client_host = request
                .extensions()
                .get::<axum::extract::ConnectInfo<std::net::SocketAddr>>()
                .map(|info| info.0.ip().to_string());
            let client_host = client_host
                .or_else(|| header_str(request.headers(), "x-forwarded-for").map(|v| v.split(',').next().unwrap_or(v).trim().to_string()));

            let mut rate_result: Option<RateLimitResult> = None;
            let (request, reject) = if method == Method::GET
                && PREAUTH_RATE_LIMITED_GETS.contains(&path.as_str())
            {
                let key = rate_limit_key(None, client_host.as_deref(), "auth");
                let result = state
                    .rate_limiter
                    .check(&key, settings.auth_rate_limit, 60)
                    .await;
                rate_result = Some(result);
                if !result.allowed {
                    (
                        request,
                        Some(rate_limited_response(
                            "Too many sign-in attempts. Try again later.",
                            &correlation_id,
                            result.retry_after,
                        )),
                    )
                } else {
                    (request, None)
                }
            } else if method_is_unsafe(&method) {
                let key = rate_limit_key(
                    session.as_ref().map(|s| s.user_id),
                    client_host.as_deref(),
                    "mutation",
                );
                let result = state
                    .rate_limiter
                    .check(&key, settings.mutation_rate_limit, 60)
                    .await;
                rate_result = Some(result);
                if !result.allowed {
                    (
                        request,
                        Some(rate_limited_response(
                            "Too many requests. Try again later.",
                            &correlation_id,
                            result.retry_after,
                        )),
                    )
                } else {
                    enforce_mutation(request, &path, session.as_ref(), &settings, &correlation_id)
                        .await
                }
            } else {
                (request, None)
            };

            if let Some(mut response) = reject {
                if raw_token.is_some() && session.is_none() {
                    clear_session_cookie(&mut response, &settings);
                }
                if let Some(rate) = rate_result {
                    apply_rate_limit_headers(&mut response, rate);
                }
                let is_pdf = response_is_pdf(&response);
                apply_security_headers(
                    &mut response,
                    &request_id,
                    &correlation_id,
                    settings.is_production(),
                    is_pdf,
                );
                return Ok(response);
            }

            let mut request = request;
            request.extensions_mut().insert(RequestSecurity {
                request_id: request_id.clone(),
                correlation_id: correlation_id.clone(),
            });
            if let Some(session) = session.clone() {
                request.extensions_mut().insert(session);
            }

            let mut response = inner.call(request).await?;

            if raw_token.is_some() && session.is_none() {
                clear_session_cookie(&mut response, &settings);
            }
            if let Some(rate) = rate_result {
                apply_rate_limit_headers(&mut response, rate);
            }
            if raw_token.is_some() && !response.headers().contains_key(header::CACHE_CONTROL) {
                response.headers_mut().insert(
                    header::CACHE_CONTROL,
                    HeaderValue::from_static("private, no-store"),
                );
            }
            let is_pdf = response_is_pdf(&response);
            apply_security_headers(
                &mut response,
                &request_id,
                &correlation_id,
                settings.is_production(),
                is_pdf,
            );
            Ok(response)
        })
    }
}

fn method_is_unsafe(method: &Method) -> bool {
    UNSAFE_METHODS.iter().any(|m| method.as_str() == *m)
}

async fn enforce_mutation(
    request: Request,
    path: &str,
    session: Option<&crate::sessions::ResolvedSession>,
    settings: &tni_core::WebSettings,
    correlation_id: &str,
) -> (Request, Option<Response>) {
    if PREAUTH_MUTATIONS.contains(&path) {
        return (request, None);
    }
    let Some(session) = session else {
        let response = unauthorized_response(&request, correlation_id);
        return (request, Some(response));
    };

    let request_base = request_base_origin(&request);
    if !csrf_origin_allowed(request.headers(), request_base.as_deref(), settings) {
        return (
            request,
            Some(safe_error(
                StatusCode::FORBIDDEN,
                "The request origin is not allowed.",
                "csrf.invalid_origin",
                correlation_id,
            )),
        );
    }
    if header_str(request.headers(), "sec-fetch-site")
        .map(|v| v.eq_ignore_ascii_case("cross-site"))
        .unwrap_or(false)
    {
        return (
            request,
            Some(safe_error(
                StatusCode::FORBIDDEN,
                "Cross-site requests are not allowed.",
                "csrf.cross_site",
                correlation_id,
            )),
        );
    }

    let header_token = header_str(request.headers(), "x-csrf-token").map(str::to_string);
    let content_type = header_str(request.headers(), "content-type")
        .unwrap_or("")
        .split(';')
        .next()
        .unwrap_or("")
        .trim()
        .to_ascii_lowercase();

    if let Some(token) = header_token {
        if crate::sessions::SessionStore::validate_csrf(session, Some(&token)) {
            return (request, None);
        }
        return (
            request,
            Some(safe_error(
                StatusCode::FORBIDDEN,
                "The security token is invalid or expired.",
                "csrf.invalid",
                correlation_id,
            )),
        );
    }

    if content_type == "application/x-www-form-urlencoded"
        || content_type == "multipart/form-data"
    {
        let max_bytes = request
            .extensions()
            .get::<BodyLimitCap>()
            .map(|cap| cap.0)
            .unwrap_or(settings.max_request_bytes);
        let content_type_full = header_str(request.headers(), "content-type")
            .unwrap_or("")
            .to_string();
        let (parts, body) = request.into_parts();
        let bytes = match body.collect().await {
            Ok(collected) => collected.to_bytes(),
            Err(_) => {
                let request = Request::from_parts(parts, Body::empty());
                return (
                    request,
                    Some(safe_error(
                        StatusCode::FORBIDDEN,
                        "The security token is invalid or expired.",
                        "csrf.invalid",
                        correlation_id,
                    )),
                );
            }
        };
        if bytes.len() as u64 > max_bytes {
            let request = Request::from_parts(parts, Body::from(bytes));
            return (request, Some(payload_too_large_response(correlation_id)));
        }
        let form_token = if content_type == "multipart/form-data" {
            multipart_csrf_token(&bytes, &content_type_full)
        } else {
            form_field(&bytes, "_csrf")
        };
        let request = Request::from_parts(parts, Body::from(bytes));
        if crate::sessions::SessionStore::validate_csrf(session, form_token.as_deref()) {
            return (request, None);
        }
        return (
            request,
            Some(safe_error(
                StatusCode::FORBIDDEN,
                "The security token is invalid or expired.",
                "csrf.invalid",
                correlation_id,
            )),
        );
    }

    (
        request,
        Some(safe_error(
            StatusCode::FORBIDDEN,
            "The security token is invalid or expired.",
            "csrf.invalid",
            correlation_id,
        )),
    )
}

fn unauthorized_response(request: &Request, correlation_id: &str) -> Response {
    let accepts_html = header_str(request.headers(), "accept")
        .map(|v| v.contains("text/html"))
        .unwrap_or(false)
        || header_str(request.headers(), "sec-fetch-mode")
            .map(|v| v.eq_ignore_ascii_case("navigate"))
            .unwrap_or(false);
    let is_htmx = header_str(request.headers(), "hx-request")
        .map(|v| v.eq_ignore_ascii_case("true"))
        .unwrap_or(false);
    let location = "/?error=session_expired&next=%2Fdashboard";
    if is_htmx {
        let mut response = StatusCode::UNAUTHORIZED.into_response();
        response
            .headers_mut()
            .insert("hx-redirect", HeaderValue::from_static(location));
        return response;
    }
    if accepts_html {
        return (
            StatusCode::SEE_OTHER,
            [(header::LOCATION, location)],
            Body::empty(),
        )
            .into_response();
    }
    safe_error(
        StatusCode::UNAUTHORIZED,
        "Authentication is required.",
        "auth.unauthorized",
        correlation_id,
    )
}

fn safe_error(status: StatusCode, message: &str, error_code: &str, correlation_id: &str) -> Response {
    (
        status,
        [(header::CONTENT_TYPE, "application/json")],
        Body::from(
            serde_json::json!({
                "message": message,
                "error_code": error_code,
                "correlation_id": correlation_id,
                "field_errors": [],
            })
            .to_string(),
        ),
    )
        .into_response()
}

pub fn apply_security_headers(
    response: &mut Response,
    request_id: &str,
    correlation_id: &str,
    is_production: bool,
    is_pdf: bool,
) {
    if let Ok(v) = HeaderValue::from_str(request_id) {
        response.headers_mut().insert("x-request-id", v);
    }
    if let Ok(v) = HeaderValue::from_str(correlation_id) {
        response.headers_mut().insert("x-correlation-id", v);
    }
    let csp = if is_pdf { PDF_CSP } else { SECURITY_CSP };
    response
        .headers_mut()
        .insert(header::CONTENT_SECURITY_POLICY, HeaderValue::from_static(csp));
    response.headers_mut().insert(
        header::X_CONTENT_TYPE_OPTIONS,
        HeaderValue::from_static("nosniff"),
    );
    response.headers_mut().insert(
        header::REFERRER_POLICY,
        HeaderValue::from_static("same-origin"),
    );
    response.headers_mut().insert(
        "permissions-policy",
        HeaderValue::from_static("camera=(), microphone=(), geolocation=(), payment=()"),
    );
    response.headers_mut().insert(
        "cross-origin-opener-policy",
        HeaderValue::from_static("same-origin-allow-popups"),
    );
    response.headers_mut().insert(
        "cross-origin-resource-policy",
        HeaderValue::from_static("same-origin"),
    );
    if is_production {
        response.headers_mut().insert(
            header::STRICT_TRANSPORT_SECURITY,
            HeaderValue::from_static("max-age=31536000; includeSubDomains"),
        );
    }
}

fn response_is_pdf(response: &Response) -> bool {
    response
        .headers()
        .get(header::CONTENT_TYPE)
        .and_then(|v| v.to_str().ok())
        .map(|v| {
            v.split(';')
                .next()
                .unwrap_or("")
                .trim()
                .eq_ignore_ascii_case("application/pdf")
        })
        .unwrap_or(false)
}


fn rate_limited_response(message: &str, correlation_id: &str, retry_after: u64) -> Response {
    let mut response = safe_error(
        StatusCode::TOO_MANY_REQUESTS,
        message,
        "rate_limit.exceeded",
        correlation_id,
    );
    response.headers_mut().insert(
        header::RETRY_AFTER,
        HeaderValue::from_str(&retry_after.to_string()).unwrap_or(HeaderValue::from_static("1")),
    );
    response
}

fn apply_rate_limit_headers(response: &mut Response, rate: RateLimitResult) {
    if let Ok(v) = HeaderValue::from_str(&rate.limit.to_string()) {
        response.headers_mut().insert("x-ratelimit-limit", v);
    }
    if let Ok(v) = HeaderValue::from_str(&rate.remaining.to_string()) {
        response.headers_mut().insert("x-ratelimit-remaining", v);
    }
}

fn safe_identifier(value: Option<&str>) -> String {
    if let Some(value) = value {
        if Uuid::parse_str(value).is_ok() {
            return value.to_string();
        }
    }
    Uuid::new_v4().to_string()
}

fn header_str<'a>(headers: &'a HeaderMap, name: &str) -> Option<&'a str> {
    headers.get(name).and_then(|v| v.to_str().ok())
}

fn request_base_origin(request: &Request) -> Option<String> {
    let host = header_str(request.headers(), "host")?;
    let scheme = if header_str(request.headers(), "x-forwarded-proto")
        .map(|v| v.eq_ignore_ascii_case("https"))
        .unwrap_or(false)
    {
        "https"
    } else {
        "http"
    };
    Some(format!("{scheme}://{host}"))
}

pub fn form_field(body: &Bytes, name: &str) -> Option<String> {
    let text = std::str::from_utf8(body).ok()?;
    let mut map = HashMap::new();
    for pair in text.split('&') {
        let mut parts = pair.splitn(2, '=');
        let Some(key) = parts.next() else {
            continue;
        };
        let value = parts.next().unwrap_or("");
        map.insert(percent_decode(key), percent_decode(value));
    }
    map.remove(name)
}

fn percent_decode(input: &str) -> String {
    let mut out = Vec::with_capacity(input.len());
    let bytes = input.as_bytes();
    let mut i = 0;
    while i < bytes.len() {
        match bytes[i] {
            b'+' => {
                out.push(b' ');
                i += 1;
            }
            b'%' if i + 2 < bytes.len() => {
                let hex = &input[i + 1..i + 3];
                if let Ok(v) = u8::from_str_radix(hex, 16) {
                    out.push(v);
                    i += 3;
                } else {
                    out.push(bytes[i]);
                    i += 1;
                }
            }
            b => {
                out.push(b);
                i += 1;
            }
        }
    }
    String::from_utf8_lossy(&out).into_owned()
}
