//! Client address and scheme for requests forwarded to PHP.
//!
//! `X-Forwarded-For` and `X-Forwarded-Proto` are client-controlled unless a
//! trusted reverse proxy sets them, so they are ignored by default and PHP sees
//! the TCP peer. With `TRUST_FORWARDED_HEADERS=true` (only behind a proxy that
//! appends to these headers), the right-most `X-Forwarded-For` entry is used:
//! it is the one the proxy added, while earlier entries come from the client.

use std::net::SocketAddr;

use axum::http::HeaderMap;

pub fn client_info(headers: &HeaderMap, peer: Option<SocketAddr>, trust: bool) -> (String, String) {
    let peer_ip = peer
        .map(|addr| addr.ip().to_canonical().to_string())
        .unwrap_or_else(|| "127.0.0.1".to_string());

    if !trust {
        return (peer_ip, "http".to_string());
    }

    let client_ip = last_value(headers, "x-forwarded-for")
        .filter(|value| value.parse::<std::net::IpAddr>().is_ok())
        .unwrap_or(peer_ip);
    let scheme = last_value(headers, "x-forwarded-proto")
        .map(|value| value.to_ascii_lowercase())
        .filter(|value| value == "http" || value == "https")
        .unwrap_or_else(|| "http".to_string());

    (client_ip, scheme)
}

/// The right-most comma-separated value across all instances of a header.
fn last_value(headers: &HeaderMap, name: &str) -> Option<String> {
    headers
        .get_all(name)
        .iter()
        .filter_map(|value| value.to_str().ok())
        .flat_map(|value| value.split(','))
        .map(str::trim)
        .rfind(|value| !value.is_empty())
        .map(str::to_string)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn headers(pairs: &[(&'static str, &'static str)]) -> HeaderMap {
        let mut map = HeaderMap::new();
        for (name, value) in pairs {
            map.append(*name, value.parse().unwrap());
        }
        map
    }

    fn peer() -> Option<SocketAddr> {
        Some("198.51.100.7:55000".parse().unwrap())
    }

    #[test]
    fn ignores_forwarded_headers_unless_trusted() {
        let spoofed = headers(&[
            ("x-forwarded-for", "203.0.113.9"),
            ("x-forwarded-proto", "https"),
        ]);

        assert_eq!(
            client_info(&spoofed, peer(), false),
            ("198.51.100.7".to_string(), "http".to_string())
        );
    }

    #[test]
    fn trusted_proxy_uses_the_entry_it_appended() {
        let forwarded = headers(&[
            ("x-forwarded-for", "10.0.0.1, 203.0.113.9"),
            ("x-forwarded-proto", "https"),
        ]);

        assert_eq!(
            client_info(&forwarded, peer(), true),
            ("203.0.113.9".to_string(), "https".to_string())
        );
    }

    #[test]
    fn trusted_proxy_falls_back_to_peer_for_invalid_values() {
        let invalid = headers(&[
            ("x-forwarded-for", "not-an-ip"),
            ("x-forwarded-proto", "ftp"),
        ]);

        assert_eq!(
            client_info(&invalid, peer(), true),
            ("198.51.100.7".to_string(), "http".to_string())
        );
    }

    #[test]
    fn maps_ipv4_mapped_ipv6_peers_to_ipv4() {
        let peer = Some("[::ffff:192.0.2.4]:1234".parse().unwrap());

        assert_eq!(client_info(&HeaderMap::new(), peer, false).0, "192.0.2.4");
    }
}
