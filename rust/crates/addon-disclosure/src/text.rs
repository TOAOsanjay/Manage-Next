//! Validator parity for the Python block's text, ID, hex and date rules.

use chrono::{NaiveDate, NaiveDateTime};

/// Python `str.isprintable()` for the realistic input space: no control
/// characters, no Unicode separator/format/surrogate characters except the
/// ASCII space. (Python consults the full Unicode database; this covers the
/// categories that make `isprintable()` false for text a CLI can carry.)
fn is_printable(value: &str) -> bool {
    value.chars().all(|c| {
        !c.is_control()
            && !matches!(c as u32,
                0x00a0 | 0x1680 | 0x2000..=0x200f | 0x2028..=0x202f
                | 0x205f..=0x2064 | 0x206a..=0x206f | 0x3000 | 0xfeff)
    })
}

/// Python `_text(value, limit)`: non-empty, at most `limit` characters,
/// printable, and equal to its own strip (mn-core's Python `str.strip`).
pub fn is_text(value: &str, limit: usize) -> bool {
    !value.is_empty()
        && value.chars().count() <= limit
        && is_printable(value)
        && mn_core::solution::py_strip(value) == value
}

/// The block's ID grammar: `[a-z][a-z0-9-]{0,63}`.
pub fn is_id(value: &str) -> bool {
    let bytes = value.as_bytes();
    !bytes.is_empty()
        && bytes.len() <= 64
        && bytes[0].is_ascii_lowercase()
        && bytes[1..]
            .iter()
            .all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || *b == b'-')
}

fn is_lower_hex(value: &str, len: usize) -> bool {
    value.len() == len
        && value
            .bytes()
            .all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b))
}

/// Exactly `len` lowercase hex characters.
pub fn is_hex(value: &str, len: usize) -> bool {
    is_lower_hex(value, len)
}

/// Non-empty even-length lowercase hex (Python `EVEN_HEX` fullmatch).
pub fn is_even_hex(value: &str) -> bool {
    !value.is_empty() && value.len() % 2 == 0 && is_lower_hex(value, value.len())
}

/// Python `report_date`: canonical `YYYY-MM-DD` only (round-trip check).
pub fn report_date(value: &str) -> Option<NaiveDate> {
    let date = NaiveDate::parse_from_str(value, "%Y-%m-%d").ok()?;
    (date.format("%Y-%m-%d").to_string() == value).then_some(date)
}

/// Python `reporting._instant`: canonical UTC timestamp (round-trip checked
/// by mn-core), returned as a naive date-time.
pub fn instant(value: &str) -> Option<NaiveDateTime> {
    mn_core::time::is_canonical_utc(value)
        .then(|| NaiveDateTime::parse_from_str(value, "%Y-%m-%dT%H:%M:%SZ").ok())
        .flatten()
}

/// A JSON value that is an integer in Python's `type(x) is int` sense
/// (bools and floats are not integers).
pub fn as_int(value: &serde_json::Value) -> Option<i64> {
    value.is_i64().then(|| value.as_i64()).flatten()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn text_and_id_parity() {
        assert!(is_text("Synthetic exercise only", 200));
        assert!(!is_text("", 200));
        assert!(!is_text(" padded ", 200));
        assert!(!is_text("tab\tinside", 200));
        assert!(!is_text("control\u{1}", 200));
        assert!(!is_text(&"x".repeat(4001), 4000));
        assert!(is_text(&"x".repeat(4000), 4000));
        assert!(is_id("reporter-one"));
        assert!(is_id("a"));
        assert!(!is_id("REPORTER"));
        assert!(!is_id("1abc"));
        assert!(!is_id("-abc"));
        assert!(!is_id(&"a".repeat(65)));
        assert!(is_id(&"a".repeat(64)));
    }

    #[test]
    fn hex_and_dates() {
        assert!(is_hex("00ff00ff", 8));
        assert!(!is_hex("00FF00FF", 8));
        assert!(!is_hex("00ff", 8));
        assert!(is_even_hex("00ff"));
        assert!(!is_even_hex("0"));
        assert!(!is_even_hex(""));
        assert!(report_date("2026-12-08").is_some());
        assert!(report_date("2026-12-8").is_none());
        assert!(report_date("2026-02-30").is_none());
        assert!(report_date("not-a-date").is_none());
        assert!(instant("2026-12-08T10:00:00Z").is_some());
        assert!(instant("2026-12-08T10:00:00+00:00").is_none());
    }

    #[test]
    fn ints_reject_bools_and_floats() {
        assert_eq!(as_int(&serde_json::json!(30)), Some(30));
        assert_eq!(as_int(&serde_json::json!(-1)), Some(-1));
        assert_eq!(as_int(&serde_json::json!(true)), None);
        assert_eq!(as_int(&serde_json::json!(30.0)), None);
        assert_eq!(as_int(&serde_json::json!("30")), None);
    }
}
