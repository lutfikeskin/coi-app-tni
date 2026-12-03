//! Safe post-login return paths. Rejects open redirects.

pub fn safe_return_target(value: Option<&str>, fallback: &str) -> String {
    let target = value.unwrap_or("").trim();
    if !target.starts_with('/') || target.starts_with("//") || target.contains('\\') {
        return fallback.to_string();
    }
    target.to_string()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn rejects_open_redirects() {
        assert_eq!(
            safe_return_target(Some("https://evil.test"), "/dashboard"),
            "/dashboard"
        );
        assert_eq!(
            safe_return_target(Some("//evil.test"), "/dashboard"),
            "/dashboard"
        );
        assert_eq!(
            safe_return_target(Some("/policies"), "/dashboard"),
            "/policies"
        );
    }
}
