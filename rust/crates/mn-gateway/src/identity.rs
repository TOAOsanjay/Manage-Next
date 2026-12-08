//! Gateway identity primitives: Basic-auth check (constant-time, exact
//! parity with the block launchers), the 401 challenge language rule, and the
//! forwarding header discipline — browser-supplied identity never reaches an
//! addon; only the gateway's injected identity does.

use axum::http::HeaderMap;
use base64::Engine;
use subtle::ConstantTimeEq;

/// Headers a browser must never be able to supply to an addon.
const STRIPPED: &[&str] = &[
    "x-remote-user",
    "remote-user",
    "authorization",
    "host",
    "content-length",
    // Hop-by-hop headers belong to one connection, not the proxy chain.
    "connection",
    "keep-alive",
    "proxy-authenticate",
    "proxy-authorization",
    "te",
    "trailer",
    "transfer-encoding",
    "upgrade",
];

/// Basic scheme, strict base64, constant-time compare (parity contract).
pub fn basic_auth_matches(authorization: &str, expected: &[u8]) -> bool {
    let (scheme, value) = authorization.split_once(' ').unwrap_or((authorization, ""));
    let supplied = if scheme.eq_ignore_ascii_case("basic") {
        base64::engine::general_purpose::STANDARD
            .decode(value)
            .unwrap_or_default()
    } else {
        Vec::new()
    };
    supplied.ct_eq(expected).into()
}

/// Language of the 401 challenge: `lang=nl` alone selects Dutch
/// (parse_qs without keep_blank_values, like `local_login`).
pub fn challenge_language(query_string: &str) -> &'static str {
    if mn_core::query::get(&mn_core::query::parse_qs(query_string, false), "lang")
        .is_some_and(|values| values == ["nl"])
    {
        "nl"
    } else {
        "en"
    }
}

/// Headers to forward upstream: everything except identity/hop-by-hop,
/// plus the gateway-injected identity and the per-spawn host token.
pub fn forward_headers(source: &HeaderMap, user: &str, token: &str) -> HeaderMap {
    let mut headers = HeaderMap::new();
    for (name, value) in source {
        let lower = name.as_str().to_ascii_lowercase();
        if STRIPPED.contains(&lower.as_str()) {
            continue;
        }
        headers.append(name.clone(), value.clone());
    }
    headers.insert(
        mn_addon::hosted::REMOTE_USER_HEADER,
        user.parse().expect("valid identity header"),
    );
    headers.insert(
        mn_addon::hosted::HOST_TOKEN_HEADER,
        token.parse().expect("valid host token header"),
    );
    headers
}

#[cfg(test)]
mod tests {
    use super::{basic_auth_matches, challenge_language, forward_headers};
    use axum::http::HeaderMap;
    use base64::Engine;

    #[test]
    fn basic_auth_is_exact_and_constant_time() {
        let expected = b"reader:synthetic-only";
        let token = base64::engine::general_purpose::STANDARD.encode(expected);
        assert!(basic_auth_matches(&format!("Basic {token}"), expected));
        assert!(basic_auth_matches(&format!("basic {token}"), expected));
        assert!(!basic_auth_matches(&format!("Basic {token}x"), expected));
        assert!(!basic_auth_matches("Bearer x", expected));
        assert!(!basic_auth_matches("", expected));
        assert!(!basic_auth_matches("Basic !!!!", expected));
    }

    #[test]
    fn challenge_language_matches_the_parity_rule() {
        assert_eq!(challenge_language("lang=nl"), "nl");
        assert_eq!(challenge_language("lang=nl&lang=en"), "en");
        assert_eq!(challenge_language("lang="), "en");
        assert_eq!(challenge_language("lang=en"), "en");
        assert_eq!(challenge_language(""), "en");
    }

    #[test]
    fn forwarding_strips_forged_identity_and_injects_the_real_one() {
        let mut source = HeaderMap::new();
        source.insert("x-remote-user", "attacker".parse().unwrap());
        source.insert("remote-user", "attacker".parse().unwrap());
        source.insert("authorization", "Basic forged".parse().unwrap());
        source.insert("accept", "text/html".parse().unwrap());
        source.insert("connection", "keep-alive".parse().unwrap());
        let forwarded = forward_headers(&source, "reader", "token");
        assert_eq!(forwarded.get("x-remote-user").unwrap(), "reader");
        assert_eq!(forwarded.get("x-mn-host-token").unwrap(), "token");
        assert!(forwarded.get("remote-user").is_none());
        assert!(forwarded.get("authorization").is_none());
        assert!(forwarded.get("connection").is_none());
        assert_eq!(forwarded.get("accept").unwrap(), "text/html");
    }
}
