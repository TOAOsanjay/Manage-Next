//! Canonical UTC timestamp contract: `YYYY-MM-DDTHH:MM:SSZ`, validated by
//! parse + round-trip exactly like the Python block (strptime then isoformat
//! comparison). Years start at 1; no offsets, fractions or relaxed padding.

use chrono::{Datelike, NaiveDate, NaiveDateTime};

const FORMAT: &str = "%Y-%m-%dT%H:%M:%SZ";
const DATE_FORMAT: &str = "%Y-%m-%d";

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

/// Python `reporting.report_date`: a canonical `YYYY-MM-DD` calendar date,
/// validated by parse + round-trip, so `20260708`, `2026-7-8`, expanded years
/// and year zero are all refused. `None` is the Python `ValueError`.
pub fn report_date(value: &str) -> Option<NaiveDate> {
    if value.len() != 10 {
        return None;
    }
    let parsed = NaiveDate::parse_from_str(value, DATE_FORMAT).ok()?;
    if parsed.year() < 1 || parsed.format(DATE_FORMAT).to_string() != value {
        return None;
    }
    Some(parsed)
}

/// Format a calendar date canonically (Python `str(date)` / `date.isoformat()`).
pub fn date_string(value: NaiveDate) -> String {
    value.format(DATE_FORMAT).to_string()
}

#[cfg(test)]
mod tests {
    use super::{is_canonical_utc, report_date};

    #[test]
    fn accepts_only_canonical_dates() {
        assert_eq!(report_date("2026-07-08").unwrap().to_string(), "2026-07-08");
        assert_eq!(report_date("0001-01-01").unwrap().to_string(), "0001-01-01");
        for value in [
            "20260708",    // basic format
            "2026-7-8",    // unpadded
            "2026-07-8",   // unpadded day
            "0000-01-01",  // year zero is out of range
            "2026-13-01",  // month 13
            "2026-02-30",  // invalid day
            "2026-W28-3",  // week date
            "+2026-07-08", // expanded year
            "2026-07-08 ", // trailing space
            "",
        ] {
            assert!(report_date(value).is_none(), "accepted {value:?}");
        }
    }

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
