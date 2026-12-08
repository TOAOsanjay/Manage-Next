//! Solution configuration loading for the analytics block
//! (`analytics.create_app`'s configuration phase), including the validation
//! order that decides whether an operator sees a usable page or an error.

use std::path::{Path, PathBuf};

use chrono::NaiveDate;
use mn_core::escape::html_escape;
use mn_core::solution::{load_solution_fields, Solution};
use mn_core::time::report_date;
use serde_json::Value;

use crate::aggregate::{self, Policy};

/// A validated analytics configuration, ready to serve requests.
pub struct Analytics {
    pub solution: Solution,
    /// The resolved configuration path: the confinement root for every source.
    pub config: PathBuf,
    /// HTML-escaped, solution-relative export path for display.
    pub source_label: String,
    pub anchor: NaiveDate,
    pub period_days: i64,
    pub minimum: i64,
    pub policy: Option<Policy>,
    pub template: String,
}

/// Python `type(value) is not int or value < minimum`: a JSON integer at or
/// above `minimum`, never a coerced boolean, float or string.
fn bounded_int(value: &Value, minimum: i64) -> Option<i64> {
    let number = value.as_i64()?;
    (number >= minimum).then_some(number)
}

/// A path rendered the way Python `PurePath.as_posix()` renders it.
fn posix(path: &Path) -> String {
    path.to_string_lossy().replace('\\', "/")
}

/// Python `analytics.create_app`'s configuration phase. `None` is the
/// `OSError`/`ValueError` the launcher reports as an unusable configuration;
/// every failure maps to the same catalog message, so no detail is carried.
pub fn load_analytics(config_path: &Path, root: &Path) -> Option<Analytics> {
    let fields = load_solution_fields(
        config_path,
        "operations",
        &["anchor", "period_days", "minimum_group_size"],
        &["synthetic_aggregates"],
    )
    .ok()?;
    // Python `create_app` resolves the configuration path itself, strictly.
    let config = std::fs::canonicalize(config_path).ok()?;
    let directory = config.parent()?;
    let anchor = fields.options[0].as_str().and_then(report_date)?;
    let period_days = bounded_int(&fields.options[1], 1)?;
    let minimum = bounded_int(&fields.options[2], 1)?;
    let policy = match &fields.optional[0] {
        None => None,
        Some(value) => Some(aggregate::parse_policy(
            directory,
            &fields.solution.name,
            value,
        )?),
    };
    let template = std::fs::read_to_string(root.join("analytics.html")).ok()?;
    let relative = fields.solution.source.strip_prefix(directory).ok()?;
    Some(Analytics {
        source_label: html_escape(&posix(relative)),
        solution: fields.solution,
        config,
        anchor,
        period_days,
        minimum,
        policy,
        template,
    })
}

#[cfg(test)]
mod tests {
    use super::{load_analytics, posix};
    use mn_core::catalog;
    use mn_core::time::report_date;
    use serde_json::Value;
    use std::path::{Path, PathBuf};
    use std::sync::atomic::{AtomicU64, Ordering};

    fn root() -> PathBuf {
        catalog::project_root().expect("project root")
    }

    fn workspace() -> PathBuf {
        Path::new(env!("CARGO_MANIFEST_DIR"))
            .ancestors()
            .nth(3)
            .expect("repository root above rust/crates/addon-analytics")
            .to_path_buf()
    }

    /// Copy one example solution into a private directory so a test never
    /// writes into the repository.
    fn private_solution(files: &[&str]) -> PathBuf {
        static SEQUENCE: AtomicU64 = AtomicU64::new(0);
        let target = std::env::temp_dir().join(format!(
            "mn-analytics-config-{}-{}",
            std::process::id(),
            SEQUENCE.fetch_add(1, Ordering::SeqCst)
        ));
        std::fs::create_dir_all(&target).unwrap();
        for file in files {
            std::fs::copy(
                workspace().join("examples").join("workshop").join(file),
                target.join(file),
            )
            .unwrap();
        }
        target.join(files[0])
    }

    const FIXTURES: &[&str] = &[
        "analytics.test.json",
        "trend-operations.json",
        "workshop-audience.test.json",
        "workshop-visits.test.json",
    ];

    #[test]
    fn posix_renders_forward_slashes() {
        assert_eq!(posix(Path::new("a/b.json")), "a/b.json");
        assert_eq!(posix(Path::new("a.json")), "a.json");
    }

    #[test]
    fn loads_the_example_solution_with_its_own_calendar_and_thresholds() {
        let config = private_solution(FIXTURES);
        let loaded = load_analytics(&config, &root()).expect("analytics configuration");
        assert_eq!(loaded.solution.name, "Workshop");
        assert_eq!(loaded.source_label, "trend-operations.json");
        assert_eq!(loaded.anchor, report_date("2026-07-06").unwrap());
        assert_eq!(loaded.period_days, 2);
        assert_eq!(loaded.minimum, 3);
        assert!(loaded.solution.readers.contains("workshop-analyst"));
        let policy = loaded.policy.as_ref().expect("workshop aggregates");
        assert_eq!(policy.minimum, 3);
        assert_eq!(policy.retention, 7);
        // The two aggregate sources stay separate and inside the solution.
        assert_ne!(policy.sources[0], policy.sources[1]);
        let directory = loaded.config.parent().expect("solution directory");
        assert!(policy
            .sources
            .iter()
            .all(|path| path.starts_with(directory)));
    }

    #[test]
    fn refuses_a_configuration_without_an_explicit_threshold() {
        let base = private_solution(FIXTURES);
        let manifest: Value =
            serde_json::from_str(&std::fs::read_to_string(&base).unwrap()).unwrap();
        for variant in [
            serde_json::json!({"minimum_group_size": false}),
            serde_json::json!({"minimum_group_size": 0}),
            serde_json::json!({"minimum_group_size": "3"}),
            serde_json::json!({"minimum_group_size": 3.0}),
            serde_json::json!({"period_days": 0}),
            serde_json::json!({"anchor": "20260706"}),
            serde_json::json!({"extra": 1}),
        ] {
            let mut candidate = manifest.as_object().unwrap().clone();
            for (key, value) in variant.as_object().unwrap() {
                candidate.insert(key.clone(), value.clone());
            }
            std::fs::write(&base, Value::Object(candidate).to_string()).unwrap();
            assert!(
                load_analytics(&base, &root()).is_none(),
                "accepted {variant}"
            );
        }
        // Dropping the required threshold entirely is refused too.
        let mut without = manifest.as_object().unwrap().clone();
        without.remove("minimum_group_size");
        std::fs::write(&base, Value::Object(without).to_string()).unwrap();
        assert!(load_analytics(&base, &root()).is_none());
    }

    #[test]
    fn an_invalid_aggregate_policy_is_refused_and_operations_only_stays_available() {
        let base = private_solution(FIXTURES);
        let manifest: Value =
            serde_json::from_str(&std::fs::read_to_string(&base).unwrap()).unwrap();
        let policy = manifest["synthetic_aggregates"].clone();
        for override_ in [
            serde_json::json!({"mode": "live"}),
            serde_json::json!({"minimum_group_size": true}),
            serde_json::json!({"retention_days": 0}),
            serde_json::json!({"visits": "../library/library-visits.test.json"}),
        ] {
            let mut candidate = policy.as_object().unwrap().clone();
            for (key, value) in override_.as_object().unwrap() {
                candidate.insert(key.clone(), value.clone());
            }
            let mut manifest = manifest.as_object().unwrap().clone();
            manifest.insert("synthetic_aggregates".to_string(), Value::Object(candidate));
            std::fs::write(&base, Value::Object(manifest).to_string()).unwrap();
            assert!(
                load_analytics(&base, &root()).is_none(),
                "accepted {override_}"
            );
        }
        // Without the policy the operation trend stays available.
        let mut operations_only = manifest.as_object().unwrap().clone();
        operations_only.remove("synthetic_aggregates");
        std::fs::write(&base, Value::Object(operations_only).to_string()).unwrap();
        let loaded = load_analytics(&base, &root()).expect("operations-only configuration");
        assert!(loaded.policy.is_none());
    }
}
