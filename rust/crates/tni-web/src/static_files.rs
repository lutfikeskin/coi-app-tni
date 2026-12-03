//! Serve the shared Python web/static tree (no duplicated assets).

use std::path::{Path, PathBuf};

use axum::http::{header, HeaderValue};
use axum::Router;
use tower::ServiceBuilder;
use tower_http::services::ServeDir;
use tower_http::set_header::SetResponseHeaderLayer;

/// Resolve web/static without copying into the Rust crate.
///
/// Order:
/// 1. TNI_STATIC_DIR
/// 2. Walk up from CARGO_MANIFEST_DIR looking for web/static
/// 3. Walk up from the process cwd looking for web/static
pub fn resolve_static_dir() -> Option<PathBuf> {
    if let Ok(raw) = std::env::var("TNI_STATIC_DIR") {
        let path = PathBuf::from(raw);
        if path.is_dir() {
            return Some(path);
        }
    }
    let mut candidates = Vec::new();
    candidates.push(PathBuf::from(env!("CARGO_MANIFEST_DIR")));
    if let Ok(cwd) = std::env::current_dir() {
        candidates.push(cwd);
    }
    for start in candidates {
        let mut dir = start;
        for _ in 0..6 {
            let candidate = dir.join("web").join("static");
            if candidate.is_dir() {
                return Some(candidate);
            }
            if !dir.pop() {
                break;
            }
        }
    }
    None
}

pub fn static_router(static_dir: &Path) -> Router {
    let service = ServiceBuilder::new()
        .layer(SetResponseHeaderLayer::overriding(
            header::CACHE_CONTROL,
            HeaderValue::from_static("no-cache"),
        ))
        .service(ServeDir::new(static_dir));
    Router::new().fallback_service(service)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn resolves_repo_web_static() {
        let path = resolve_static_dir().expect("web/static should exist in this worktree");
        assert!(path.join("css").join("tokens.css").is_file());
        assert!(path
            .join("vendor")
            .join("htmx")
            .join("htmx-4.0.0.min.js")
            .is_file());
    }
}
