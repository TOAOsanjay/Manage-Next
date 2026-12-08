//! Solution-local operation exports for UTC calendar periods (`reporting.py`
//! parity): path confinement, coverage validation and period bucketing.
//!
//! The core never touches the filesystem. An adapter reports what a source
//! looked like as a [`Source`], so the counting rules are testable with fixed
//! bytes and fixed dates.

use std::collections::HashSet;
use std::path::{Path, PathBuf};

use chrono::{DateTime, NaiveDate, NaiveDateTime, Utc};
use mn_core::json::check_unique_keys;
use mn_core::solution::resolve_lenient;
use mn_core::time::is_canonical_utc;
use serde_json::Value;

/// The only two outcomes an operation record may carry.
pub const OUTCOMES: [&str; 2] = ["failed", "success"];

/// How a source file presented itself to the core.
#[derive(Debug)]
pub enum Source {
    /// Python `FileNotFoundError`: the `missing` state, never a zero.
    Missing,
    /// Any other `OSError`/`ValueError`/`RuntimeError`: the `failed` state.
    Failed,
    /// A regular file's bytes, still to be validated.
    Bytes(Vec<u8>),
}

/// The four-state source vocabulary shared by analytics and reports.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum State {
    Available,
    Incomplete,
    Missing,
    Failed,
}

impl State {
    /// Catalog key holding this state's operator-facing sentence.
    pub fn key(self) -> &'static str {
        match self {
            Self::Available => "available",
            Self::Incomplete => "incomplete",
            Self::Missing => "missing",
            Self::Failed => "failed",
        }
    }

    /// True only for `available`: every other state publishes no counts.
    pub fn counts(self) -> bool {
        self == Self::Available
    }
}

/// Python `reporting.solution_path`: resolve, then require a separate path
/// inside the solution directory. `None` is the Python `ValueError`.
pub fn solution_path(path: &Path, config: &Path) -> Option<PathBuf> {
    let resolved = resolve_lenient(path).ok()?;
    let root = config.parent()?;
    if resolved == config || resolved == root || !resolved.starts_with(root) {
        return None;
    }
    Some(resolved)
}

/// Read one confined source the way `reporting.operation_counts` does: resolve
/// and confine first, then require a regular file, then read.
pub fn read_source(config: &Path, path: &Path) -> Source {
    let Some(resolved) = solution_path(path, config) else {
        return Source::Failed;
    };
    match std::fs::metadata(&resolved) {
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => Source::Missing,
        Err(_) => Source::Failed,
        Ok(metadata) if !metadata.is_file() => Source::Failed,
        Ok(_) => match std::fs::read(&resolved) {
            Ok(bytes) => Source::Bytes(bytes),
            Err(error) if error.kind() == std::io::ErrorKind::NotFound => Source::Missing,
            Err(_) => Source::Failed,
        },
    }
}

/// Python `reporting._instant`: a canonical `YYYY-MM-DDTHH:MM:SSZ` string.
pub fn instant(value: Option<&Value>) -> Option<DateTime<Utc>> {
    let text = value?.as_str()?;
    if !is_canonical_utc(text) {
        return None;
    }
    Some(
        NaiveDateTime::parse_from_str(&text[..text.len() - 1], "%Y-%m-%dT%H:%M:%S")
            .ok()?
            .and_utc(),
    )
}

struct Export {
    coverage_start: DateTime<Utc>,
    coverage_end: DateTime<Utc>,
    document: Value,
}

fn parse_export(raw: &[u8]) -> Option<Export> {
    let text = std::str::from_utf8(raw).ok()?;
    check_unique_keys(text).ok()?;
    let document: Value = serde_json::from_str(text).ok()?;
    let object = document.as_object()?;
    let keys: HashSet<&str> = object.keys().map(String::as_str).collect();
    let required: HashSet<&str> = ["coverage_start", "coverage_end", "operations"]
        .into_iter()
        .collect();
    if keys != required {
        return None;
    }
    let coverage_start = instant(object.get("coverage_start"))?;
    let coverage_end = instant(object.get("coverage_end"))?;
    if coverage_start >= coverage_end || !object["operations"].is_array() {
        return None;
    }
    Some(Export {
        coverage_start,
        coverage_end,
        document,
    })
}

/// `(total, failed)` buckets for one period.
#[derive(Debug, PartialEq, Eq)]
pub struct Counts {
    pub state: State,
    /// One bucket per UTC day when daily, otherwise a single period bucket.
    /// `None` unless the state is `available`.
    pub buckets: Option<Vec<(u64, u64)>>,
}

/// Python `reporting.operation_counts`: `(total, failed)` buckets only for a
/// fully covered, validated `[start, end)`. Every record is validated even
/// when coverage is incomplete, so an invalid record can never become a zero.
pub fn operation_counts(source: Source, start: NaiveDate, end: NaiveDate, daily: bool) -> Counts {
    let unavailable = |state| Counts {
        state,
        buckets: None,
    };
    let raw = match source {
        Source::Missing => return unavailable(State::Missing),
        Source::Failed => return unavailable(State::Failed),
        Source::Bytes(raw) => raw,
    };
    let Some(export) = parse_export(&raw) else {
        return unavailable(State::Failed);
    };

    let start_utc = midnight(start);
    let end_utc = midnight(end);
    let complete = export.coverage_start <= start_utc && end_utc <= export.coverage_end;
    let days = (end - start).num_days().max(0) as usize;
    let mut buckets = complete.then(|| vec![(0u64, 0u64); if daily { days } else { 1 }]);

    for row in export.document["operations"]
        .as_array()
        .expect("validated array")
    {
        let Some(record) = row.as_object() else {
            return unavailable(State::Failed);
        };
        let outcome = record.get("outcome").and_then(Value::as_str);
        if !outcome.is_some_and(|value| OUTCOMES.contains(&value)) {
            return unavailable(State::Failed);
        }
        let Some(observed) = instant(record.get("time")) else {
            return unavailable(State::Failed);
        };
        if observed < export.coverage_start || observed >= export.coverage_end {
            return unavailable(State::Failed);
        }
        if let Some(buckets) = buckets.as_mut() {
            if observed >= start_utc && observed < end_utc {
                let index = if daily {
                    (observed.date_naive() - start).num_days() as usize
                } else {
                    0
                };
                buckets[index].0 += 1;
                if outcome == Some("failed") {
                    buckets[index].1 += 1;
                }
            }
        }
    }

    match buckets {
        Some(buckets) => Counts {
            state: State::Available,
            buckets: Some(buckets),
        },
        None => unavailable(State::Incomplete),
    }
}

fn midnight(day: NaiveDate) -> DateTime<Utc> {
    day.and_hms_opt(0, 0, 0).expect("midnight exists").and_utc()
}

#[cfg(test)]
mod tests {
    use super::{operation_counts, Source, State};
    use chrono::NaiveDate;
    use mn_core::time::report_date;

    fn day(value: &str) -> NaiveDate {
        report_date(value).expect("fixture date")
    }

    fn export(coverage: (&str, &str), operations: &str) -> Source {
        Source::Bytes(
            format!(
                r#"{{"coverage_start": "{}", "coverage_end": "{}", "operations": {operations}}}"#,
                coverage.0, coverage.1
            )
            .into_bytes(),
        )
    }

    #[test]
    fn buckets_a_fully_covered_period_by_day() {
        let source = export(
            ("2026-07-06T00:00:00Z", "2026-07-13T00:00:00Z"),
            r#"[{"time": "2026-07-06T09:00:00Z", "outcome": "success"},
                {"time": "2026-07-07T09:00:00Z", "outcome": "failed"},
                {"time": "2026-07-07T10:00:00Z", "outcome": "success"},
                {"time": "2026-07-09T10:00:00Z", "outcome": "failed"}]"#,
        );
        // Three daily buckets for [2026-07-06, 2026-07-09); the fourth
        // record falls outside the period and is not counted there.
        let daily = operation_counts(source, day("2026-07-06"), day("2026-07-09"), true);
        assert_eq!(daily.state, State::Available);
        assert_eq!(daily.buckets.unwrap(), vec![(1, 0), (2, 1), (0, 0)]);
    }

    #[test]
    fn period_boundaries_include_the_start_and_exclude_the_end() {
        let source = export(
            ("2026-07-06T00:00:00Z", "2026-07-08T00:00:00Z"),
            r#"[{"time": "2026-07-06T00:00:00Z", "outcome": "success"},
                {"time": "2026-07-07T23:59:59Z", "outcome": "failed"},
                {"time": "2026-07-08T00:00:00Z", "outcome": "success"}]"#,
        );
        // The third record sits on the coverage end, so the export is invalid.
        assert_eq!(
            operation_counts(source, day("2026-07-06"), day("2026-07-08"), false).state,
            State::Failed
        );

        let inside = export(
            ("2026-07-06T00:00:00Z", "2026-07-09T00:00:00Z"),
            r#"[{"time": "2026-07-06T00:00:00Z", "outcome": "success"},
                {"time": "2026-07-07T23:59:59Z", "outcome": "failed"},
                {"time": "2026-07-08T00:00:00Z", "outcome": "success"}]"#,
        );
        let counts = operation_counts(inside, day("2026-07-06"), day("2026-07-08"), false);
        assert_eq!(counts.state, State::Available);
        assert_eq!(counts.buckets.unwrap(), vec![(2, 1)]);
    }

    #[test]
    fn incomplete_coverage_still_validates_every_record() {
        let partial = export(
            ("2026-07-06T00:00:01Z", "2026-07-13T00:00:00Z"),
            r#"[{"time": "2026-07-07T00:00:00Z", "outcome": "success"}]"#,
        );
        let counts = operation_counts(partial, day("2026-07-06"), day("2026-07-13"), false);
        assert_eq!(counts.state, State::Incomplete);
        assert_eq!(counts.buckets, None);

        // An invalid record inside an incomplete export is a failure, not a
        // silent zero: the record sits on the coverage end.
        let invalid = export(
            ("2026-07-06T00:00:01Z", "2026-07-13T00:00:00Z"),
            r#"[{"time": "2026-07-13T00:00:00Z", "outcome": "success"}]"#,
        );
        assert_eq!(
            operation_counts(invalid, day("2026-07-06"), day("2026-07-13"), false).state,
            State::Failed
        );
    }

    #[test]
    fn invalid_exports_fail_instead_of_counting_zero() {
        let invalid = vec![
            Source::Missing,
            Source::Failed,
            Source::Bytes(b"{".to_vec()),
            Source::Bytes(b"[]".to_vec()),
            Source::Bytes(br#"{"operations": []}"#.to_vec()),
            Source::Bytes(
                br#"{"coverage_start": "2026-07-06T00:00:00Z", "coverage_end": "2026-07-08T00:00:00Z",
                    "operations": [], "operations": []}"#
                    .to_vec(),
            ),
            Source::Bytes(
                br#"{"coverage_start": "2026-07-08T00:00:00Z", "coverage_end": "2026-07-06T00:00:00Z",
                    "operations": []}"#
                    .to_vec(),
            ),
            Source::Bytes(
                br#"{"coverage_start": "2026-07-06 00:00:00", "coverage_end": "2026-07-08T00:00:00Z",
                    "operations": []}"#
                    .to_vec(),
            ),
            Source::Bytes(
                br#"{"coverage_start": "2026-07-06T00:00:00Z", "coverage_end": "2026-07-08T00:00:00Z",
                    "operations": {}}"#
                    .to_vec(),
            ),
            Source::Bytes(
                br#"{"coverage_start": "2026-07-06T00:00:00Z", "coverage_end": "2026-07-08T00:00:00Z",
                    "operations": [{"time": "2026-07-06T00:00:00Z", "outcome": "maybe"}]}"#
                    .to_vec(),
            ),
            Source::Bytes(
                br#"{"coverage_start": "2026-07-06T00:00:00Z", "coverage_end": "2026-07-08T00:00:00Z",
                    "operations": [{"time": "2026-07-06T00:00:00Z"}]}"#
                    .to_vec(),
            ),
            Source::Bytes(
                br#"{"coverage_start": "2026-07-06T00:00:00Z", "coverage_end": "2026-07-08T00:00:00Z",
                    "operations": ["success"]}"#
                    .to_vec(),
            ),
        ];
        for source in invalid {
            let counts = operation_counts(source, day("2026-07-06"), day("2026-07-08"), false);
            assert!(
                matches!(counts.state, State::Missing | State::Failed) && counts.buckets.is_none(),
                "expected no counts"
            );
        }
    }

    #[test]
    fn a_known_zero_is_a_count() {
        let empty = export(("2026-07-06T00:00:00Z", "2026-07-13T00:00:00Z"), "[]");
        let counts = operation_counts(empty, day("2026-07-06"), day("2026-07-13"), true);
        assert_eq!(counts.state, State::Available);
        assert_eq!(counts.buckets.unwrap(), vec![(0, 0); 7]);
    }

    #[test]
    fn source_shapes_map_onto_the_python_states() {
        use super::{read_source, solution_path};
        use std::path::PathBuf;

        let base = std::env::temp_dir().join(format!("mn-export-source-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&base);
        let solution = base.join("library");
        let sibling = base.join("workshop");
        std::fs::create_dir_all(&solution).unwrap();
        std::fs::create_dir_all(&sibling).unwrap();
        let config = solution.join("analytics.test.json");
        std::fs::write(&config, "{}").unwrap();

        // A regular file inside the solution reads as bytes.
        let regular = solution.join("catalog-operations.json");
        std::fs::write(&regular, "[]").unwrap();
        match read_source(&config, &regular) {
            Source::Bytes(bytes) => assert_eq!(bytes, b"[]"),
            other => panic!("expected bytes, got {other:?}"),
        }

        // A missing export is `missing`, never a zero.
        match read_source(&config, &solution.join("absent.json")) {
            Source::Missing => {}
            other => panic!("expected missing, got {other:?}"),
        }

        // A directory is not a regular file: `failed`.
        let directory = solution.join("directory.json");
        std::fs::create_dir_all(&directory).unwrap();
        match read_source(&config, &directory) {
            Source::Failed => {}
            other => panic!("expected failed, got {other:?}"),
        }

        // A symlink resolving outside the solution directory is refused
        // before any read, so a foreign export is never counted.
        let outside = sibling.join("trend-operations.json");
        std::fs::write(&outside, "[1]").unwrap();
        let escaping = solution.join("escaping.json");
        std::os::unix::fs::symlink(&outside, &escaping).unwrap();
        assert!(solution_path(&escaping, &config).is_none());
        match read_source(&config, &escaping) {
            Source::Failed => {}
            other => panic!("expected failed for an escaping symlink, got {other:?}"),
        }
        assert_eq!(std::fs::read_to_string(&outside).unwrap(), "[1]");

        // A symlink to a missing target is `missing`, matching Python's
        // FileNotFoundError on the resolved path.
        let broken = solution.join("broken.json");
        std::os::unix::fs::symlink(solution.join("nowhere.json"), &broken).unwrap();
        match read_source(&config, &broken) {
            Source::Missing => {}
            other => panic!("expected missing for a broken symlink, got {other:?}"),
        }

        // The configuration itself is never a valid source.
        assert!(solution_path(&config, &config).is_none());
        assert!(solution_path(&solution, &config).is_none());
        let inside: PathBuf = solution.join("nested").join("export.json");
        assert_eq!(
            solution_path(&inside, &config),
            Some(inside.clone()),
            "a nested relative path stays inside the solution"
        );

        std::fs::remove_dir_all(&base).unwrap();
    }
}
