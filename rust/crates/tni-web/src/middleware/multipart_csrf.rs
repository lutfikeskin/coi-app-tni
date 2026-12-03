//! Extract `_csrf` from multipart/form-data bodies for CSRF fallback.
//! Mirrors Python middleware reading `form.get("_csrf")` after `request.form(...)`.

use axum::body::Bytes;

/// Bound how much of a multipart body we scan for the CSRF text field.
/// Full upload routes still rely on BodyLimit caps; this only finds `_csrf`.
pub fn multipart_csrf_token(body: &Bytes, content_type: &str) -> Option<String> {
    let boundary = multipart_boundary(content_type)?;
    let marker = format!("name=\"_csrf\"");
    let text = std::str::from_utf8(body).ok()?;
    let delimiter = format!("--{boundary}");
    for part in text.split(&delimiter) {
        let part = part.trim_start_matches("\r\n").trim_start_matches('\n');
        if part.is_empty() || part.starts_with("--") {
            continue;
        }
        let (headers, rest) = split_headers(part)?;
        if !headers.contains(&marker) {
            continue;
        }
        // Skip file parts: CSRF is a text field, not a file upload.
        if headers.to_ascii_lowercase().contains("filename=") {
            continue;
        }
        let value = rest
            .trim_end_matches("--")
            .trim_end_matches("\r\n")
            .trim_end_matches('\n')
            .trim_end_matches('\r');
        if value.is_empty() {
            return None;
        }
        return Some(value.to_string());
    }
    None
}

fn multipart_boundary(content_type: &str) -> Option<String> {
    for param in content_type.split(';').skip(1) {
        let param = param.trim();
        let Some(value) = param
            .strip_prefix("boundary=")
            .or_else(|| param.strip_prefix("Boundary="))
        else {
            continue;
        };
        let value = value.trim().trim_matches('"');
        if !value.is_empty() {
            return Some(value.to_string());
        }
    }
    None
}

fn split_headers(part: &str) -> Option<(&str, &str)> {
    if let Some((headers, body)) = part.split_once("\r\n\r\n") {
        return Some((headers, body));
    }
    part.split_once("\n\n")
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn extracts_csrf_from_multipart() {
        let body = Bytes::from(
            "--bound\r\nContent-Disposition: form-data; name=\"_csrf\"\r\n\r\ntoken-xyz\r\n\
             --bound\r\nContent-Disposition: form-data; name=\"file\"; filename=\"a.pdf\"\r\n\
             Content-Type: application/pdf\r\n\r\n%PDF\r\n--bound--\r\n",
        );
        let token = multipart_csrf_token(&body, "multipart/form-data; boundary=bound");
        assert_eq!(token.as_deref(), Some("token-xyz"));
    }

    #[test]
    fn ignores_filename_named_csrf() {
        let body = Bytes::from(
            "--bound\r\nContent-Disposition: form-data; name=\"_csrf\"; filename=\"x.txt\"\r\n\r\n\
             evil\r\n--bound--\r\n",
        );
        assert!(multipart_csrf_token(&body, "multipart/form-data; boundary=bound").is_none());
    }
}
