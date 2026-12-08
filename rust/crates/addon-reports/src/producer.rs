//! Approved reporting producers: read complete solution-local operation
//! exports for UTC calendar periods. Mirrors `reporting.py`; a period yields
//! counts only when the validated export fully covers it, so missing data is
//! never a zero.

use std::path::Path;

use chrono::{NaiveDate, NaiveDateTime, NaiveTime};
use serde_json::Value;

use crate::solution::solution_path;

/// Outcome vocabulary shared with the audit contract.
pub const OUTCOMES: [&str; 2] = ["failed", "success"];

/// Source status, rendered through the catalog keys of the same name.
#[derive(Debug, PartialEq, Eq, Clone, Copy)]
pub enum SourceState {
    Available,
    Incomplete,
    Missing,
    Failed,
}

impl SourceState {
    pub fn catalog_key(self) -> &'static str {
        match self {
            Self::Available => "available",
            Self::Incomplete => "incomplete",
            Self::Missing => "missing",
            Self::Failed => "failed",
        }
    }
}

/// `reporting.report_date`: strict `YYYY-MM-DD`, validated by round-trip.
pub fn report_date(value: &str) -> Option<NaiveDate> {
    let parsed = NaiveDate::parse_from_str(value, "%Y-%m-%d").ok()?;
    if parsed.format("%Y-%m-%d").to_string() != value {
        return None;
    }
    Some(parsed)
}

/// `reporting._instant`: canonical `YYYY-MM-DDTHH:MM:SSZ`, round-trip checked
/// exactly like the Python parse + isoformat comparison.
fn instant(value: &Value) -> Result<NaiveDateTime, ()> {
    let text = value.as_str().ok_or(())?;
    if !mn_core::time::is_canonical_utc(text) {
        return Err(());
    }
    NaiveDateTime::parse_from_str(text, "%Y-%m-%dT%H:%M:%SZ").map_err(|_| ())
}

/// `reporting.operation_counts` for one whole period (`daily=False`): return
/// `(total, failed)` only for a fully covered, validated `[start, end)`.
/// Every record is validated even when coverage is incomplete, so an invalid
/// export can never degrade into "no operations".
pub fn operation_counts(
    config: &Path,
    source: &Path,
    start: NaiveDate,
    end: NaiveDate,
) -> (SourceState, Option<(u64, u64)>) {
    let Some(resolved) = solution_path(source, config) else {
        return (SourceState::Failed, None);
    };
    let metadata = match std::fs::metadata(&resolved) {
        Ok(metadata) => metadata,
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => {
            return (SourceState::Missing, None)
        }
        Err(_) => return (SourceState::Failed, None),
    };
    if !metadata.is_file() {
        return (SourceState::Failed, None);
    }
    let raw = match std::fs::read_to_string(&resolved) {
        Ok(raw) => raw,
        Err(_) => return (SourceState::Failed, None),
    };
    if mn_core::json::check_unique_keys(&raw).is_err() {
        return (SourceState::Failed, None);
    }
    let export: Value = match serde_json::from_str(&raw) {
        Ok(Value::Object(object)) => Value::Object(object),
        _ => return (SourceState::Failed, None),
    };
    let object = export.as_object().expect("checked object");
    let keys: Vec<&String> = object.keys().collect();
    if keys.len() != 3
        || !object.contains_key("coverage_start")
        || !object.contains_key("coverage_end")
        || !object.contains_key("operations")
    {
        return (SourceState::Failed, None);
    }
    let (Ok(coverage_start), Ok(coverage_end)) = (
        instant(&object["coverage_start"]),
        instant(&object["coverage_end"]),
    ) else {
        return (SourceState::Failed, None);
    };
    let Some(operations) = object["operations"].as_array() else {
        return (SourceState::Failed, None);
    };
    if coverage_start >= coverage_end {
        return (SourceState::Failed, None);
    }

    let start_utc = start.and_time(NaiveTime::MIN);
    let end_utc = end.and_time(NaiveTime::MIN);
    let complete = coverage_start <= start_utc && end_utc <= coverage_end;
    let (mut total, mut failed) = (0u64, 0u64);
    for row in operations {
        let Some(row) = row.as_object() else {
            return (SourceState::Failed, None);
        };
        match row.get("outcome").and_then(Value::as_str) {
            Some(outcome) if OUTCOMES.contains(&outcome) => {}
            _ => return (SourceState::Failed, None),
        }
        let Ok(observed) = instant(row.get("time").unwrap_or(&Value::Null)) else {
            return (SourceState::Failed, None);
        };
        if observed < coverage_start || observed >= coverage_end {
            return (SourceState::Failed, None);
        }
        if complete && observed >= start_utc && observed < end_utc {
            total += 1;
            if row["outcome"].as_str() == Some("failed") {
                failed += 1;
            }
        }
    }
    if complete {
        (SourceState::Available, Some((total, failed)))
    } else {
        (SourceState::Incomplete, None)
    }
}

#[cfg(test)]
mod tests {
    use super::{operation_counts, report_date, SourceState};
    use chrono::NaiveDate;
    use std::path::PathBuf;

    fn temp(name: &str) -> PathBuf {
        let dir = std::env::temp_dir().join(format!("mn-producer-{}-{}", std::process::id(), name));
        let _ = std::fs::remove_dir_all(&dir);
        std::fs::create_dir_all(&dir).unwrap();
        dir
    }

    fn day(value: &str) -> NaiveDate {
        report_date(value).unwrap()
    }

    fn setup(name: &str, export: &str) -> (PathBuf, PathBuf) {
        let dir = temp(name);
        std::fs::write(dir.join("report.json"), "{}").unwrap();
        std::fs::write(dir.join("ops.json"), export).unwrap();
        (dir.join("report.json"), dir.join("ops.json"))
    }

    #[test]
    fn report_date_is_strict_round_trip() {
        assert!(report_date("2026-07-06").is_some());
        for value in [
            "20260706",
            "2026-7-6",
            "2026-07-06T00:00:00Z",
            "2026-02-30",
            "",
            "2026-07-06 ",
        ] {
            assert!(report_date(value).is_none(), "accepted {value:?}");
        }
    }

    #[test]
    fn complete_coverage_counts_the_period_only() {
        let (config, source) = setup(
            "complete",
            r#"{"coverage_start": "2026-07-05T00:00:00Z", "coverage_end": "2026-07-08T00:00:00Z",
               "operations": [
                 {"time": "2026-07-05T23:59:59Z", "outcome": "failed"},
                 {"time": "2026-07-06T00:00:00Z", "outcome": "success"},
                 {"time": "2026-07-06T23:59:59Z", "outcome": "failed", "actor": "extra"},
                 {"time": "2026-07-07T00:00:00Z", "outcome": "success"}]}"#,
        );
        let (state, counts) =
            operation_counts(&config, &source, day("2026-07-06"), day("2026-07-07"));
        assert_eq!(state, SourceState::Available);
        assert_eq!(counts, Some((2, 1)));
        // Exact known zero for an empty covered period.
        let (state, counts) =
            operation_counts(&config, &source, day("2026-07-07"), day("2026-07-08"));
        assert_eq!(state, SourceState::Available);
        assert_eq!(counts, Some((1, 0)));
        std::fs::remove_dir_all(config.parent().unwrap()).unwrap();
    }

    #[test]
    fn partial_coverage_is_incomplete_and_never_zero() {
        let (config, source) = setup(
            "partial",
            r#"{"coverage_start": "2026-07-06T00:00:00Z", "coverage_end": "2026-07-13T00:00:00Z",
               "operations": []}"#,
        );
        let (state, counts) =
            operation_counts(&config, &source, day("2026-07-13"), day("2026-07-20"));
        assert_eq!(state, SourceState::Incomplete);
        assert_eq!(counts, None);
        std::fs::remove_dir_all(config.parent().unwrap()).unwrap();
    }

    #[test]
    fn missing_export_is_missing() {
        let dir = temp("missing");
        std::fs::write(dir.join("report.json"), "{}").unwrap();
        let (state, counts) = operation_counts(
            &dir.join("report.json"),
            &dir.join("ops.json"),
            day("2026-07-06"),
            day("2026-07-07"),
        );
        assert_eq!(state, SourceState::Missing);
        assert_eq!(counts, None);
        std::fs::remove_dir_all(dir).unwrap();
    }

    #[test]
    fn invalid_exports_fail_closed_even_when_partly_readable() {
        let cases: Vec<&str> = vec![
            r#"{"operations": []}"#, // missing coverage keys
            r#"{"coverage_start": "2026-07-06T00:00:00Z", "coverage_end": "2026-07-06T00:00:00Z", "operations": []}"#, // empty span
            r#"{"coverage_start": "2026-07-06T00:00:00Z", "coverage_end": "2026-07-13T00:00:00Z", "operations": {}}"#, // not a list
            r#"{"coverage_start": "2026-07-06T00:00:00Z", "coverage_end": "2026-07-13T00:00:00Z", "operations": [{"time": "2026-07-13T00:00:00Z", "outcome": "success"}]}"#, // outside coverage
            r#"{"coverage_start": "2026-07-06T00:00:00Z", "coverage_end": "2026-07-13T00:00:00Z", "operations": [{"time": "2026-07-07T00:00:00Z", "outcome": "maybe"}]}"#, // unknown outcome
            r#"{"coverage_start": "2026-07-06T00:00:00Z", "coverage_end": "2026-07-13T00:00:00Z", "operations": [{"outcome": "success"}]}"#, // missing time
            r#"{"coverage_start": "2026-07-06T00:00:00Z", "coverage_end": "2026-07-13T00:00:00Z", "operations": ["x"]}"#, // not an object
            r#"{"coverage_start": "2026-07-06T00:00:00Z", "coverage_start": "2026-07-06T00:00:00Z", "coverage_end": "2026-07-13T00:00:00Z", "operations": []}"#, // duplicate key
            "not json",
        ];
        for (index, export) in cases.iter().enumerate() {
            let (config, source) = setup(&format!("invalid-{index}"), export);
            let (state, counts) =
                operation_counts(&config, &source, day("2026-07-06"), day("2026-07-13"));
            assert_eq!(state, SourceState::Failed, "case {index} did not fail");
            assert_eq!(counts, None);
            std::fs::remove_dir_all(config.parent().unwrap()).unwrap();
        }
    }

    #[test]
    fn a_directory_source_is_a_failure_not_a_missing_export() {
        let dir = temp("directory-source");
        std::fs::write(dir.join("report.json"), "{}").unwrap();
        std::fs::create_dir(dir.join("ops.json")).unwrap();
        let (state, _) = operation_counts(
            &dir.join("report.json"),
            &dir.join("ops.json"),
            day("2026-07-06"),
            day("2026-07-13"),
        );
        assert_eq!(state, SourceState::Failed);
        std::fs::remove_dir_all(dir).unwrap();
    }
}
