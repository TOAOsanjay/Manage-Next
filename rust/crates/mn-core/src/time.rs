//! Canonical UTC timestamp contract: `YYYY-MM-DDTHH:MM:SSZ`, validated by
//! parse + round-trip exactly like the Python block (strptime then isoformat
//! comparison). Years start at 1; no offsets, fractions or relaxed padding.

use chrono::NaiveDateTime;

const FORMAT: &str = "%Y-%m-%dT%H:%M:%SZ";

/// True when `value` is a canonical UTC timestamp.
pub fn is_canonical_utc(value: &str) -> bool {
    match NaiveDateTime::parse_from_str(value, FORMAT) {
        Ok(parsed) => {
            parsed.and_utc().timestamp() >= -62135596800 // year 1 minimum
                && parsed.format(FORMAT).to_string() == value
        }
        Err(_) => false,
    }
}

#[cfg(test)]
mod tests {
    use super::is_canonical_utc;

    #[test]
    fn accepts_canonical_timestamps() {
        assert!(is_canonical_utc("2026-03-01T12:00:00Z"));
        assert!(is_canonical_utc("0001-01-01T00:00:00Z"));
        assert!(is_canonical_utc("9999-12-31T23:59:59Z"));
    }

    #[test]
    fn rejects_noncanonical_and_invalid_timestamps() {
        for value in [
            "2026-3-1T12:00:00Z",        // unpadded
            "0000-01-01T00:00:00Z",      // year zero
            "2026-13-01T12:00:00Z",      // month 13
            "2026-02-30T12:00:00Z",      // invalid day
            "2026-03-01T24:00:00Z",      // hour 24
            "2026-03-01T12:00:00.5Z",    // fraction
            "2026-03-01T12:00:00+00:00", // offset
            "2026-03-01T12:00:00Z ",     // trailing space
            "2026-03-01 12:00:00Z",      // space separator
            "2026-03-01T12:00:00",       // missing Z
            "",
        ] {
            assert!(!is_canonical_utc(value), "accepted {value:?}");
        }
    }
}
