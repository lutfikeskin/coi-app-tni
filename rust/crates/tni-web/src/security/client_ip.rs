//! Client IP resolution behind reverse proxies.
//!
//! Mirrors uvicorn `--proxy-headers --forwarded-allow-ips=...`: forwarded headers
//! are trusted only when the direct peer is in `WEB_FORWARDED_ALLOW_IPS`.

use std::collections::HashSet;
use std::net::IpAddr;
use std::str::FromStr;

use axum::http::HeaderMap;
use ipnet::IpNet;

#[derive(Debug, Clone, Default)]
pub struct ForwardedAllowList {
    allow_any: bool,
    exact: HashSet<IpAddr>,
    cidrs: Vec<IpNet>,
}

impl ForwardedAllowList {
    pub fn parse(raw: &str) -> Self {
        let trimmed = raw.trim();
        if trimmed.is_empty() {
            return Self::default();
        }
        if trimmed == "*" {
            return Self {
                allow_any: true,
                exact: HashSet::new(),
                cidrs: Vec::new(),
            };
        }
        let mut exact = HashSet::new();
        let mut cidrs = Vec::new();
        for part in trimmed.split(',') {
            let item = part.trim();
            if item.is_empty() {
                continue;
            }
            if let Ok(ip) = IpAddr::from_str(item) {
                exact.insert(ip);
                continue;
            }
            if let Ok(net) = item.parse::<IpNet>() {
                cidrs.push(net);
            }
        }
        Self {
            allow_any: false,
            exact,
            cidrs,
        }
    }

    pub fn trusts(&self, peer: IpAddr) -> bool {
        if self.allow_any {
            return true;
        }
        if self.exact.contains(&peer) {
            return true;
        }
        self.cidrs.iter().any(|net| net.contains(&peer))
    }

    pub fn is_configured(&self) -> bool {
        self.allow_any || !self.exact.is_empty() || !self.cidrs.is_empty()
    }
}

/// Resolve the client IP for rate limiting / audit.
///
/// - If the peer is trusted and `X-Forwarded-For` is present, use the left-most hop.
/// - Otherwise use the peer address (never trust spoofed forwarded headers from untrusted peers).
pub fn resolve_client_ip(
    peer: Option<IpAddr>,
    headers: &HeaderMap,
    allow: &ForwardedAllowList,
) -> Option<String> {
    let peer = peer?;
    if allow.trusts(peer) {
        if let Some(forwarded) = header_str(headers, "x-forwarded-for") {
            let first = forwarded
                .split(',')
                .next()
                .map(str::trim)
                .filter(|v| !v.is_empty());
            if let Some(ip) = first {
                return Some(ip.to_string());
            }
        }
    }
    Some(peer.to_string())
}

fn header_str<'a>(headers: &'a HeaderMap, name: &str) -> Option<&'a str> {
    headers.get(name).and_then(|v| v.to_str().ok())
}

#[cfg(test)]
mod tests {
    use super::*;
    use axum::http::HeaderValue;
    use std::net::Ipv4Addr;

    #[test]
    fn rejects_spoofed_forwarded_from_untrusted_peer() {
        let allow = ForwardedAllowList::parse("10.0.0.10");
        let mut headers = HeaderMap::new();
        headers.insert("x-forwarded-for", HeaderValue::from_static("203.0.113.9"));
        let peer = IpAddr::V4(Ipv4Addr::new(203, 0, 113, 50));
        let resolved = resolve_client_ip(Some(peer), &headers, &allow).unwrap();
        assert_eq!(resolved, "203.0.113.50");
    }

    #[test]
    fn trusts_forwarded_from_allowlisted_proxy() {
        let allow = ForwardedAllowList::parse("10.0.0.10, 10.1.0.0/16");
        let mut headers = HeaderMap::new();
        headers.insert(
            "x-forwarded-for",
            HeaderValue::from_static("203.0.113.9, 10.0.0.10"),
        );
        let peer = IpAddr::V4(Ipv4Addr::new(10, 0, 0, 10));
        let resolved = resolve_client_ip(Some(peer), &headers, &allow).unwrap();
        assert_eq!(resolved, "203.0.113.9");
    }

    #[test]
    fn star_allows_any_peer() {
        let allow = ForwardedAllowList::parse("*");
        assert!(allow.trusts(IpAddr::V4(Ipv4Addr::LOCALHOST)));
        let mut headers = HeaderMap::new();
        headers.insert("x-forwarded-for", HeaderValue::from_static("198.51.100.4"));
        let peer = IpAddr::V4(Ipv4Addr::new(127, 0, 0, 1));
        assert_eq!(
            resolve_client_ip(Some(peer), &headers, &allow).unwrap(),
            "198.51.100.4"
        );
    }

    #[test]
    fn cidr_match() {
        let allow = ForwardedAllowList::parse("10.0.0.0/8");
        assert!(allow.trusts(IpAddr::V4(Ipv4Addr::new(10, 9, 8, 7))));
        assert!(!allow.trusts(IpAddr::V4(Ipv4Addr::new(11, 0, 0, 1))));
    }
}
