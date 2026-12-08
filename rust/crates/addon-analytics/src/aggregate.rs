//! Synthetic, solution-local period aggregates (`audience_analytics.py`
//! parity): the release policy over distinct audience members and external
//! visits. Counts are published only when an explicit threshold and retention
//! window allow it; everything else is a named state, never a zero.

use std::collections::HashSet;
use std::path::{Component, Path, PathBuf};

use chrono::NaiveDate;
use mn_core::json::check_unique_keys;
use mn_core::solution::py_strip;
use mn_core::time::date_string;
use serde_json::Value;

use crate::export::Source;

/// Metric order: the page renders them in this sequence.
pub const METRICS: [&str; 2] = ["audience", "visits"];

/// A validated `synthetic_aggregates` policy.
#[derive(Debug)]
pub struct Policy {
    /// Solution-local source per metric, in [`METRICS`] order.
    pub sources: [PathBuf; 2],
    pub minimum: i64,
    pub retention: i64,
}

/// Python `LocalAggregateAdapter.__init__`: an explicit synthetic policy with
/// separate solution-local sources. `None` is the Python `ValueError`.
pub fn parse_policy(root: &Path, scope: &str, policy: &Value) -> Option<Policy> {
    let object = policy.as_object()?;
    let keys: HashSet<&str> = object.keys().map(String::as_str).collect();
    let required: HashSet<&str> = [
        "mode",
        "audience",
        "visits",
        "minimum_group_size",
        "retention_days",
    ]
    .into_iter()
    .collect();
    if keys != required || object["mode"].as_str()? != "synthetic-test-only" {
        return None;
    }
    // `type(x) is not int`: JSON booleans and floats are refused, not coerced.
    let minimum = integer(object.get("minimum_group_size"))?;
    let retention = integer(object.get("retention_days"))?;
    if minimum < 2 || retention < 1 {
        return None;
    }
    let sources = [
        local_source(root, object.get("audience"))?,
        local_source(root, object.get("visits"))?,
    ];
    if sources[0] == sources[1] {
        return None;
    }
    let _ = scope;
    Some(Policy {
        sources,
        minimum,
        retention,
    })
}

fn local_source(root: &Path, value: Option<&Value>) -> Option<PathBuf> {
    let text = value?.as_str()?;
    if py_strip(text).is_empty() {
        return None;
    }
    let relative = Path::new(text);
    let meaningful: Vec<Component<'_>> = relative
        .components()
        .filter(|component| !matches!(component, Component::CurDir))
        .collect();
    if meaningful.is_empty()
        || relative.is_absolute()
        || meaningful
            .iter()
            .any(|component| matches!(component, Component::ParentDir))
    {
        return None;
    }
    // pathlib drops "." components when joining; mirror that so two spellings
    // of one source compare equal.
    let mut joined = root.to_path_buf();
    for component in meaningful {
        joined.push(component.as_os_str());
    }
    Some(joined)
}

/// What one metric may publish for the selected period.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Metric {
    Available(i64),
    Withheld,
    Incomplete,
    Expired,
    Failed,
}

impl Metric {
    /// Catalog key suffix: the page renders `aggregate_<state>` unless the
    /// count is releasable.
    pub fn state_key(self) -> &'static str {
        match self {
            Self::Available(_) => "available",
            Self::Withheld => "withheld",
            Self::Incomplete => "incomplete",
            Self::Expired => "expired",
            Self::Failed => "failed",
        }
    }
}

/// Python `LocalAggregateAdapter.read`: only releasable counts or safe states
/// for the whole UTC period. An expired period reads no source at all.
pub fn read(
    policy: &Policy,
    scope: &str,
    start: NaiveDate,
    end: NaiveDate,
    today: NaiveDate,
    sources: &dyn Fn(usize) -> Source,
) -> [Metric; 2] {
    if (today - start).num_days() > policy.retention {
        return [Metric::Expired, Metric::Expired];
    }
    [
        read_source(policy, scope, 0, start, end, sources(0)),
        read_source(policy, scope, 1, start, end, sources(1)),
    ]
}

enum Parsed {
    Counts { count: i64, people: i64 },
    Incomplete,
    Invalid,
}

fn read_source(
    policy: &Policy,
    scope: &str,
    metric: usize,
    start: NaiveDate,
    end: NaiveDate,
    source: Source,
) -> Metric {
    let raw = match source {
        Source::Bytes(raw) => raw,
        Source::Missing | Source::Failed => return Metric::Failed,
    };
    let (count, people) = match parse_aggregate(&raw, scope, METRICS[metric], start, end) {
        Parsed::Counts { count, people } => (count, people),
        Parsed::Incomplete => return Metric::Incomplete,
        Parsed::Invalid => return Metric::Failed,
    };
    if people > 0 && people < policy.minimum {
        return Metric::Withheld;
    }
    Metric::Available(count)
}

fn parse_aggregate(
    raw: &[u8],
    scope: &str,
    metric: &str,
    start: NaiveDate,
    end: NaiveDate,
) -> Parsed {
    let Ok(text) = std::str::from_utf8(raw) else {
        return Parsed::Invalid;
    };
    if check_unique_keys(text).is_err() {
        return Parsed::Invalid;
    }
    let Ok(document) = serde_json::from_str::<Value>(text) else {
        return Parsed::Invalid;
    };
    let Some(object) = document.as_object() else {
        return Parsed::Invalid;
    };
    let keys: HashSet<&str> = object.keys().map(String::as_str).collect();
    let required: HashSet<&str> = ["mode", "scope", "metric", "periods"].into_iter().collect();
    if keys != required
        || object["mode"].as_str() != Some("synthetic-test-only")
        || object["scope"].as_str() != Some(scope)
        || object["metric"].as_str() != Some(metric)
    {
        return Parsed::Invalid;
    }
    let Some(periods) = object["periods"].as_object() else {
        return Parsed::Invalid;
    };
    // A period the export does not carry is incomplete, not a failure.
    let Some(period) = periods.get(date_string(start).as_str()) else {
        return Parsed::Incomplete;
    };
    let Some(record) = period.as_object() else {
        return Parsed::Invalid;
    };
    let fields: HashSet<&str> = record.keys().map(String::as_str).collect();
    let required: HashSet<&str> = if metric == "audience" {
        ["end", "count"].into_iter().collect()
    } else {
        ["end", "count", "contributors"].into_iter().collect()
    };
    if fields != required || record["end"].as_str() != Some(date_string(end).as_str()) {
        return Parsed::Invalid;
    }
    let Some(count) = integer(record.get("count")) else {
        return Parsed::Invalid;
    };
    let people = if metric == "audience" {
        count
    } else {
        match integer(record.get("contributors")) {
            Some(people) => people,
            None => return Parsed::Invalid,
        }
    };
    if !(0..=count).contains(&people) || (count == 0) != (people == 0) {
        return Parsed::Invalid;
    }
    Parsed::Counts { count, people }
}

/// Python `type(value) is int`: a JSON integer, never a boolean or a float.
fn integer(value: Option<&Value>) -> Option<i64> {
    value?.as_i64()
}

#[cfg(test)]
mod tests {
    use super::{parse_policy, read, Metric, METRICS};
    use crate::export::Source;
    use chrono::NaiveDate;
    use mn_core::time::report_date;
    use serde_json::{json, Value};

    fn day(value: &str) -> NaiveDate {
        report_date(value).expect("fixture date")
    }

    fn policy(minimum: i64, retention: i64) -> super::Policy {
        parse_policy(
            std::path::Path::new("/tmp/solution"),
            "Workshop",
            &json!({
                "mode": "synthetic-test-only",
                "audience": "audience.json",
                "visits": "visits.json",
                "minimum_group_size": minimum,
                "retention_days": retention,
            }),
        )
        .expect("valid policy")
    }

    fn source(document: Value) -> Source {
        Source::Bytes(document.to_string().into_bytes())
    }

    fn aggregate(metric: &str, period: Option<Value>) -> Source {
        let mut periods = serde_json::Map::new();
        if let Some(period) = period {
            periods.insert("2026-07-06".to_string(), period);
        }
        source(json!({
            "mode": "synthetic-test-only",
            "scope": "Workshop",
            "metric": metric,
            "periods": Value::Object(periods),
        }))
    }

    /// The second metric's failure shape; `Source` is consumed by `read`, so
    /// the closure rebuilds it from a borrowable description.
    #[derive(Clone)]
    enum Bad {
        Missing,
        Failed,
        Bytes(Vec<u8>),
    }

    impl Bad {
        fn source(&self) -> Source {
            match self {
                Self::Missing => Source::Missing,
                Self::Failed => Source::Failed,
                Self::Bytes(bytes) => Source::Bytes(bytes.clone()),
            }
        }

        fn document(value: Value) -> Self {
            match source(value) {
                Source::Bytes(bytes) => Self::Bytes(bytes),
                _ => unreachable!(),
            }
        }
    }

    fn evaluate(bad: &Bad) -> [Metric; 2] {
        let policy = policy(3, 7);
        let first = aggregate("audience", Some(json!({"end": "2026-07-08", "count": 4})));
        let first = match first {
            Source::Bytes(bytes) => bytes,
            _ => unreachable!(),
        };
        read(
            &policy,
            "Workshop",
            day("2026-07-06"),
            day("2026-07-08"),
            day("2026-07-08"),
            &|slot| {
                if slot == 0 {
                    Source::Bytes(first.clone())
                } else {
                    bad.source()
                }
            },
        )
    }

    #[test]
    fn only_an_explicit_synthetic_policy_is_accepted() {
        let base = json!({
            "mode": "synthetic-test-only",
            "audience": "audience.json",
            "visits": "visits.json",
            "minimum_group_size": 3,
            "retention_days": 7,
        });
        let root = std::path::Path::new("/tmp/solution");
        let patches = [
            json!({"mode": "live"}),
            json!({"minimum_group_size": true}),
            json!({"minimum_group_size": 1}),
            json!({"minimum_group_size": "3"}),
            json!({"minimum_group_size": 3.0}),
            json!({"retention_days": 0}),
            json!({"visits": "../library/visits.json"}),
            json!({"visits": "/etc/passwd"}),
            json!({"visits": ""}),
            json!({"visits": "   "}),
            json!({"visits": "."}),
            json!({"visits": "audience.json"}),
            json!({"visits": "./audience.json"}),
            json!({"extra": 1}),
        ];
        for patch in patches {
            let mut candidate = base.as_object().expect("object").clone();
            for (key, value) in patch.as_object().expect("object") {
                candidate.insert(key.clone(), value.clone());
            }
            assert!(
                parse_policy(root, "Workshop", &Value::Object(candidate)).is_none(),
                "accepted {patch}"
            );
        }
        let mut incomplete = base.as_object().expect("object").clone();
        incomplete.remove("visits");
        assert!(parse_policy(root, "Workshop", &Value::Object(incomplete)).is_none());
    }

    #[test]
    fn retention_is_measured_from_today_and_reads_nothing() {
        let policy = policy(3, 7);
        let expired = read(
            &policy,
            "Workshop",
            day("2026-07-06"),
            day("2026-07-08"),
            day("2026-07-14"),
            &|_| panic!("an expired period must not read a source"),
        );
        assert_eq!(expired, [Metric::Expired, Metric::Expired]);

        // One day younger is inside the window and does read.
        let inside = read(
            &policy,
            "Workshop",
            day("2026-07-06"),
            day("2026-07-08"),
            day("2026-07-13"),
            &|_| Source::Missing,
        );
        assert_eq!(inside, [Metric::Failed, Metric::Failed]);
    }

    #[test]
    fn repeat_visits_cannot_lift_a_small_group_above_the_threshold() {
        let policy = policy(3, 7);
        let metrics = read(
            &policy,
            "Workshop",
            day("2026-07-06"),
            day("2026-07-08"),
            day("2026-07-08"),
            &|slot| {
                if slot == 0 {
                    aggregate("audience", Some(json!({"end": "2026-07-08", "count": 4})))
                } else {
                    aggregate(
                        "visits",
                        Some(json!({"end": "2026-07-08", "count": 12, "contributors": 2})),
                    )
                }
            },
        );
        // Twelve visits from two people stay withheld; four audience members
        // reach the threshold of three.
        assert_eq!(metrics, [Metric::Available(4), Metric::Withheld]);

        let releasable = read(
            &policy,
            "Workshop",
            day("2026-07-06"),
            day("2026-07-08"),
            day("2026-07-08"),
            &|slot| {
                if slot == 0 {
                    aggregate("audience", Some(json!({"end": "2026-07-08", "count": 0})))
                } else {
                    aggregate(
                        "visits",
                        Some(json!({"end": "2026-07-08", "count": 12, "contributors": 3})),
                    )
                }
            },
        );
        assert_eq!(releasable, [Metric::Available(0), Metric::Available(12)]);
    }

    #[test]
    fn one_unavailable_metric_does_not_hide_the_other() {
        let visits = |period: Value| {
            Bad::document(json!({
                "mode": "synthetic-test-only",
                "scope": "Workshop",
                "metric": "visits",
                "periods": {"2026-07-06": period},
            }))
        };
        let cases: Vec<(Bad, Metric)> = vec![
            (Bad::Missing, Metric::Failed),
            (Bad::Failed, Metric::Failed),
            (Bad::Bytes(b"{".to_vec()), Metric::Failed),
            // A foreign scope is a failure, not data.
            (
                Bad::document(json!({
                    "mode": "synthetic-test-only",
                    "scope": "Library",
                    "metric": "visits",
                    "periods": {"2026-07-06": {"end": "2026-07-08", "count": 9, "contributors": 9}},
                })),
                Metric::Failed,
            ),
            // A wrong period end is a failure.
            (
                visits(json!({"end": "2026-07-09", "count": 9, "contributors": 9})),
                Metric::Failed,
            ),
            // Twelve visits from nobody is inconsistent.
            (
                visits(json!({"end": "2026-07-08", "count": 9, "contributors": 0})),
                Metric::Failed,
            ),
            // A visits export without contributors is invalid.
            (
                visits(json!({"end": "2026-07-08", "count": 9})),
                Metric::Failed,
            ),
            // A boolean is never coerced into a count.
            (
                visits(json!({"end": "2026-07-08", "count": true, "contributors": true})),
                Metric::Failed,
            ),
            // A period the export does not carry is incomplete.
            (
                Bad::document(json!({
                    "mode": "synthetic-test-only",
                    "scope": "Workshop",
                    "metric": "visits",
                    "periods": {},
                })),
                Metric::Incomplete,
            ),
        ];
        for (bad, expected) in cases {
            let metrics = evaluate(&bad);
            assert_eq!(
                metrics[0],
                Metric::Available(4),
                "{} stays available",
                METRICS[0]
            );
            assert_eq!(metrics[1], expected);
        }
    }

    #[test]
    fn a_zero_count_is_published_as_zero() {
        let policy = policy(5, 14);
        let metrics = read(
            &policy,
            "Library",
            day("2026-07-06"),
            day("2026-07-13"),
            day("2026-07-13"),
            &|slot| {
                // The audience export carries no `contributors` field.
                let period = if slot == 0 {
                    json!({"end": "2026-07-13", "count": 0})
                } else {
                    json!({"end": "2026-07-13", "count": 0, "contributors": 0})
                };
                source(json!({
                    "mode": "synthetic-test-only",
                    "scope": "Library",
                    "metric": METRICS[slot],
                    "periods": {"2026-07-06": period},
                }))
            },
        );
        assert_eq!(metrics, [Metric::Available(0), Metric::Available(0)]);
    }
}
