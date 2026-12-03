//! Host allow-list mirroring Starlette `TrustedHostMiddleware`.

use std::task::{Context, Poll};

use axum::body::Body;
use axum::extract::Request;
use axum::http::{header, StatusCode};
use axum::response::{IntoResponse, Response};
use tower::{Layer, Service};

#[derive(Clone)]
pub struct TrustedHostLayer {
    allowed_hosts: Vec<String>,
    allow_any: bool,
}

impl TrustedHostLayer {
    pub fn new(allowed_hosts: Vec<String>) -> Self {
        let allow_any = allowed_hosts.iter().any(|h| h == "*");
        Self {
            allowed_hosts,
            allow_any,
        }
    }
}

impl<S> Layer<S> for TrustedHostLayer {
    type Service = TrustedHostMiddleware<S>;

    fn layer(&self, inner: S) -> Self::Service {
        TrustedHostMiddleware {
            inner,
            allowed_hosts: self.allowed_hosts.clone(),
            allow_any: self.allow_any,
        }
    }
}

#[derive(Clone)]
pub struct TrustedHostMiddleware<S> {
    inner: S,
    allowed_hosts: Vec<String>,
    allow_any: bool,
}

impl<S> Service<Request> for TrustedHostMiddleware<S>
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
        let allowed = self.allowed_hosts.clone();
        let allow_any = self.allow_any;
        Box::pin(async move {
            if !allow_any && !host_allowed(request.headers().get(header::HOST), &allowed) {
                return Ok(invalid_host_response());
            }
            inner.call(request).await
        })
    }
}

pub fn host_allowed(host_header: Option<&axum::http::HeaderValue>, allowed: &[String]) -> bool {
    let host = host_header
        .and_then(|v| v.to_str().ok())
        .unwrap_or("")
        .split(':')
        .next()
        .unwrap_or("")
        .to_ascii_lowercase();
    if host.is_empty() {
        return false;
    }
    for pattern in allowed {
        let pattern = pattern.to_ascii_lowercase();
        if pattern == "*" {
            return true;
        }
        if host == pattern {
            return true;
        }
        // Starlette: pattern.startswith("*") and host.endswith(pattern[1:])
        if pattern.starts_with('*') && pattern.len() > 1 && host.ends_with(&pattern[1..]) {
            return true;
        }
    }
    false
}

fn invalid_host_response() -> Response {
    (StatusCode::BAD_REQUEST, Body::from("Invalid host header")).into_response()
}

#[cfg(test)]
mod tests {
    use super::*;
    use axum::http::HeaderValue;

    #[test]
    fn accepts_exact_and_wildcard_hosts() {
        let allowed = vec!["127.0.0.1".into(), "*.example.test".into()];
        assert!(host_allowed(
            Some(&HeaderValue::from_static("127.0.0.1:8081")),
            &allowed
        ));
        assert!(host_allowed(
            Some(&HeaderValue::from_static("api.example.test")),
            &allowed
        ));
        assert!(!host_allowed(
            Some(&HeaderValue::from_static("evil.test")),
            &allowed
        ));
    }
}
