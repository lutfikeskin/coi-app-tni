//! Request body ceilings mirroring Python `BodyLimitMiddleware`.
//!
//! Declared `Content-Length` above the path cap is refused without reading.
//! Bodies collected later (CSRF) are also checked against the same caps.

use std::collections::HashMap;
use std::task::{Context, Poll};

use axum::body::Body;
use axum::extract::Request;
use axum::http::{header, HeaderValue, StatusCode};
use axum::response::{IntoResponse, Response};
use tower::{Layer, Service};
use uuid::Uuid;

use crate::middleware::security::apply_security_headers;
use tni_core::WebSettings;

/// Multipart framing overhead budget used by Python upload_request_limits.
const UPLOAD_FORM_OVERHEAD_BYTES: u64 = 1024 * 1024;
const EXTRACTION_UPLOAD_MAX_FILES: u64 = 10;
const CORPUS_UPLOAD_MAX_FILES: u64 = 40;
const DEFAULT_MAX_PDF_BYTES: u64 = 25 * 1024 * 1024;

pub const PAYLOAD_TOO_LARGE_CODE: &str = "payload.too_large";

#[derive(Clone)]
pub struct BodyLimitLayer {
    default_max_bytes: u64,
    path_max_bytes: HashMap<String, u64>,
    is_production: bool,
}

impl BodyLimitLayer {
    pub fn from_settings(settings: &WebSettings) -> Self {
        Self {
            default_max_bytes: settings.max_request_bytes,
            path_max_bytes: upload_request_limits(settings),
            is_production: settings.is_production(),
        }
    }

    pub fn max_bytes_for(&self, path: &str) -> u64 {
        self.path_max_bytes
            .get(path)
            .copied()
            .unwrap_or(self.default_max_bytes)
    }
}

pub fn upload_request_limits(settings: &WebSettings) -> HashMap<String, u64> {
    let per_file = settings.extraction_upload_max_bytes;
    HashMap::from([
        (
            "/policies/process/uploads".to_string(),
            EXTRACTION_UPLOAD_MAX_FILES * per_file + UPLOAD_FORM_OVERHEAD_BYTES,
        ),
        (
            "/admin/evaluation-corpus/uploads".to_string(),
            CORPUS_UPLOAD_MAX_FILES * per_file + UPLOAD_FORM_OVERHEAD_BYTES,
        ),
        (
            "/documents/verify".to_string(),
            DEFAULT_MAX_PDF_BYTES + UPLOAD_FORM_OVERHEAD_BYTES,
        ),
    ])
}

impl<S> Layer<S> for BodyLimitLayer {
    type Service = BodyLimitMiddleware<S>;

    fn layer(&self, inner: S) -> Self::Service {
        BodyLimitMiddleware {
            inner,
            default_max_bytes: self.default_max_bytes,
            path_max_bytes: self.path_max_bytes.clone(),
            is_production: self.is_production,
        }
    }
}

#[derive(Clone)]
pub struct BodyLimitMiddleware<S> {
    inner: S,
    default_max_bytes: u64,
    path_max_bytes: HashMap<String, u64>,
    is_production: bool,
}

impl<S> Service<Request> for BodyLimitMiddleware<S>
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
        let max_bytes = self
            .path_max_bytes
            .get(request.uri().path())
            .copied()
            .unwrap_or(self.default_max_bytes);
        let is_production = self.is_production;
        Box::pin(async move {
            let request_id = header_uuid(request.headers().get("x-request-id"));
            let correlation_id = header_uuid(request.headers().get("x-correlation-id"));
            if let Some(declared) = content_length(request.headers()) {
                if declared > max_bytes {
                    let mut response = payload_too_large_response(&correlation_id);
                    apply_security_headers(
                        &mut response,
                        &request_id,
                        &correlation_id,
                        is_production,
                        false,
                    );
                    return Ok(response);
                }
            }
            // Stash the path cap so CSRF buffering can enforce the same limit.
            let mut request = request;
            request.extensions_mut().insert(BodyLimitCap(max_bytes));
            inner.call(request).await
        })
    }
}

#[derive(Clone, Copy, Debug)]
pub struct BodyLimitCap(pub u64);

pub fn payload_too_large_response(correlation_id: &str) -> Response {
    (
        StatusCode::PAYLOAD_TOO_LARGE,
        [(header::CONTENT_TYPE, "application/json")],
        Body::from(
            serde_json::json!({
                "message": "The request body is too large.",
                "error_code": PAYLOAD_TOO_LARGE_CODE,
                "correlation_id": correlation_id,
                "field_errors": [],
            })
            .to_string(),
        ),
    )
        .into_response()
}

fn content_length(headers: &axum::http::HeaderMap) -> Option<u64> {
    headers
        .get(header::CONTENT_LENGTH)
        .and_then(|v| v.to_str().ok())
        .and_then(|v| v.parse().ok())
}

fn header_uuid(value: Option<&HeaderValue>) -> String {
    if let Some(value) = value.and_then(|v| v.to_str().ok()) {
        if Uuid::parse_str(value).is_ok() {
            return value.to_string();
        }
    }
    Uuid::new_v4().to_string()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn upload_paths_exceed_default_cap() {
        let settings = WebSettings::default();
        let limits = upload_request_limits(&settings);
        assert!(*limits.get("/policies/process/uploads").unwrap() > settings.max_request_bytes);
        assert!(*limits.get("/documents/verify").unwrap() > settings.max_request_bytes);
    }
}
