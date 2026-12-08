//! Query-string grammar with Python `urllib.parse.parse_qs` semantics:
//! `&`-separated pairs, `+` as space, percent-decoding (lossy UTF-8),
//! duplicate keys collected in order, blank values optionally kept.

/// Ordered multimap of query parameters (insertion order preserved).
pub type Query = Vec<(String, Vec<String>)>;

/// Parse a query string. `keep_blank_values` mirrors `parse_qs`.
pub fn parse_qs(query: &str, keep_blank_values: bool) -> Query {
    let mut out: Query = Vec::new();
    for (name, value) in form_urlencoded::parse(query.as_bytes()) {
        if value.is_empty() && !keep_blank_values {
            continue;
        }
        let name = name.into_owned();
        let value = value.into_owned();
        match out.iter_mut().find(|(key, _)| *key == name) {
            Some((_, values)) => values.push(value),
            None => out.push((name, vec![value])),
        }
    }
    out
}

/// Look up one parameter's value list.
pub fn get<'a>(query: &'a Query, key: &str) -> Option<&'a [String]> {
    query
        .iter()
        .find(|(name, _)| name == key)
        .map(|(_, values)| values.as_slice())
}

/// Remove one parameter, returning its value list (Python `dict.pop`).
pub fn pop(query: &mut Query, key: &str) -> Option<Vec<String>> {
    query
        .iter()
        .position(|(name, _)| name == key)
        .map(|index| query.remove(index).1)
}

/// Python `urllib.parse.quote_plus` (safe='') over UTF-8 bytes.
pub fn quote_plus(value: &str) -> String {
    const HEX: &[u8; 16] = b"0123456789ABCDEF";
    let mut out = String::new();
    for byte in value.as_bytes() {
        match byte {
            b'A'..=b'Z' | b'a'..=b'z' | b'0'..=b'9' | b'_' | b'.' | b'-' | b'~' => {
                out.push(*byte as char)
            }
            b' ' => out.push('+'),
            _ => {
                out.push('%');
                out.push(HEX[(byte >> 4) as usize] as char);
                out.push(HEX[(byte & 0xf) as usize] as char);
            }
        }
    }
    out
}

/// Python `urlencode` over ordered pairs (quote_via=quote_plus).
pub fn urlencode(pairs: &[(String, String)]) -> String {
    pairs
        .iter()
        .map(|(key, value)| format!("{}={}", quote_plus(key), quote_plus(value)))
        .collect::<Vec<_>>()
        .join("&")
}

/// Python `auditlog.page_link`: `lang` first when it is not English, then the
/// non-`None` selection pairs in call order; urlencoded and HTML-escaped.
/// Returns `/` when there is nothing to carry.
pub fn page_link(language: &str, selection: &[(&str, Option<String>)]) -> String {
    let mut pairs: Vec<(String, String)> = Vec::new();
    if language != "en" {
        pairs.push(("lang".to_string(), language.to_string()));
    }
    for (key, value) in selection {
        if let Some(value) = value {
            pairs.push(((*key).to_string(), value.clone()));
        }
    }
    if pairs.is_empty() {
        "/".to_string()
    } else {
        format!("/?{}", crate::escape::html_escape(&urlencode(&pairs)))
    }
}

#[cfg(test)]
mod tests {
    use super::{get, page_link, parse_qs, pop, quote_plus, urlencode};

    #[test]
    fn duplicates_collect_in_order_and_blanks_are_kept() {
        let query = parse_qs("page=1&page=2&snapshot=&lang=nl", true);
        assert_eq!(
            get(&query, "page").unwrap(),
            &["1".to_string(), "2".to_string()]
        );
        assert_eq!(get(&query, "snapshot").unwrap(), &["".to_string()]);
        assert_eq!(get(&query, "lang").unwrap(), &["nl".to_string()]);
    }

    #[test]
    fn blank_values_drop_without_keep_blank() {
        let query = parse_qs("lang=&lang=nl", false);
        assert_eq!(get(&query, "lang").unwrap(), &["nl".to_string()]);
    }

    #[test]
    fn plus_and_percent_decoding_match_python() {
        let query = parse_qs("action=Review+%3CWorkshop%3E&x=a%26b", true);
        assert_eq!(
            get(&query, "action").unwrap(),
            &["Review <Workshop>".to_string()]
        );
        assert_eq!(get(&query, "x").unwrap(), &["a&b".to_string()]);
    }

    #[test]
    fn pop_removes_and_returns() {
        let mut query = parse_qs("lang=nl&outcome=failed", true);
        assert_eq!(pop(&mut query, "lang").unwrap(), vec!["nl".to_string()]);
        assert!(get(&query, "lang").is_none());
        assert_eq!(pop(&mut query, "missing"), None);
    }

    #[test]
    fn page_link_carries_language_and_selection() {
        assert_eq!(page_link("en", &[]), "/");
        assert_eq!(page_link("nl", &[]), "/?lang=nl");
        assert_eq!(
            page_link("en", &[("as_of", Some("2026-07-08".into()))]),
            "/?as_of=2026-07-08"
        );
        assert_eq!(
            page_link("nl", &[("as_of", Some("2026-07-08".into()))]),
            "/?lang=nl&amp;as_of=2026-07-08"
        );
        // A None selection drops out, keeping the call order for the rest.
        assert_eq!(
            page_link(
                "nl",
                &[
                    ("outcome", None),
                    ("group", Some("abc".into())),
                    ("page", Some("2".into())),
                ]
            ),
            "/?lang=nl&amp;group=abc&amp;page=2"
        );
    }

    #[test]
    fn quote_plus_encodes_like_python() {
        assert_eq!(quote_plus("a b/c:d"), "a+b%2Fc%3Ad");
        assert_eq!(quote_plus("café"), "caf%C3%A9");
        assert_eq!(
            urlencode(&[
                ("lang".into(), "nl".into()),
                ("outcome".into(), "failed".into())
            ]),
            "lang=nl&outcome=failed"
        );
    }
}
