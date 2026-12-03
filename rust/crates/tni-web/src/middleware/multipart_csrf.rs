//! Extract `_csrf` from multipart/form-data bodies for CSRF fallback.
//! Mirrors Python middleware reading `form.get("_csrf")` after `request.form(...)`.
//!
//! Scans raw bytes so a binary file part (PDF) does not invalidate CSRF extraction.

use axum::body::Bytes;

/// Bound how much of a multipart body we scan for the CSRF text field.
/// Full upload routes still rely on BodyLimit caps; this only finds `_csrf`.
pub fn multipart_csrf_token(body: &Bytes, content_type: &str) -> Option<String> {
    let boundary = multipart_boundary(content_type)?;
    let delimiter = format!("--{boundary}").into_bytes();
    let marker = b"name=\"_csrf\"";
    let mut start = 0usize;
    while let Some(rel) = find_subslice(&body[start..], &delimiter) {
        let part_start = start + rel + delimiter.len();
        // Skip leading CRLF after boundary.
        let mut cursor = part_start;
        if body.get(cursor..cursor + 2) == Some(b"\r\n") {
            cursor += 2;
        } else if body.get(cursor..cursor + 1) == Some(b"\n") {
            cursor += 1;
        }
        if body.get(cursor..cursor + 2) == Some(b"--") {
            break;
        }
        let next = find_subslice(&body[cursor..], &delimiter)
            .map(|n| cursor + n)
            .unwrap_or(body.len());
        let part = &body[cursor..next];
        if let Some(token) = csrf_from_part(part, marker) {
            return Some(token);
        }
        start = next;
    }
    None
}

fn csrf_from_part(part: &[u8], marker: &[u8]) -> Option<String> {
    let header_end = find_subslice(part, b"\r\n\r\n")
        .map(|i| i + 4)
        .or_else(|| find_subslice(part, b"\n\n").map(|i| i + 2))?;
    let headers = std::str::from_utf8(&part[..header_end.saturating_sub(2)]).ok()?;
    if !headers.contains(std::str::from_utf8(marker).ok()?) {
        return None;
    }
    if headers.to_ascii_lowercase().contains("filename=") {
        return None;
    }
    let mut value = &part[header_end..];
    while value.ends_with(b"\r") || value.ends_with(b"\n") || value.ends_with(b"-") {
        if value.ends_with(b"--") {
            value = &value[..value.len() - 2];
            continue;
        }
        if value.ends_with(b"\r\n") {
            value = &value[..value.len() - 2];
            continue;
        }
        if value.ends_with(b"\n") || value.ends_with(b"\r") {
            value = &value[..value.len() - 1];
            continue;
        }
        break;
    }
    let text = std::str::from_utf8(value).ok()?.trim();
    if text.is_empty() {
        None
    } else {
        Some(text.to_string())
    }
}

fn find_subslice(haystack: &[u8], needle: &[u8]) -> Option<usize> {
    haystack.windows(needle.len()).position(|w| w == needle)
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
    fn extracts_csrf_when_file_part_is_binary() {
        let mut body = b"--bound\r\nContent-Disposition: form-data; name=\"_csrf\"\r\n\r\ntoken-bin\r\n\
             --bound\r\nContent-Disposition: form-data; name=\"file\"; filename=\"a.pdf\"\r\n\
             Content-Type: application/pdf\r\n\r\n"
            .to_vec();
        body.extend_from_slice(b"%PDF-\xe2\xe3\xcf\xd3");
        body.extend_from_slice(b"\r\n--bound--\r\n");
        let token = multipart_csrf_token(
            &Bytes::from(body),
            "multipart/form-data; boundary=bound",
        );
        assert_eq!(token.as_deref(), Some("token-bin"));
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
