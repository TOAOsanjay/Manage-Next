//! Solution configuration v1 with the reporting options (`anchor`,
//! `period_days`, `delivery`), mirroring `auditlog.load_solution` as called
//! by `reports.py`. All failures collapse to the block's single
//! `invalid_solution` exit, so error detail is not part of the contract;
//! validation order and outcomes are.

use std::collections::HashSet;
use std::path::{Component, Path, PathBuf};

use mn_core::json::check_unique_keys;
use mn_core::solution::{py_strip, resolve_lenient};
use serde_json::Value;

#[derive(Debug)]
pub enum SolutionError {
    /// Unreadable configuration or unresolvable storage path (OSError class).
    Io,
    /// Any contract violation (ValueError class).
    Invalid,
}

#[derive(Debug)]
pub struct ReportSolution {
    pub name: String,
    pub source: PathBuf,
    pub readers: HashSet<String>,
    /// Raw option values; `reports.py` validates them after the reader check,
    /// so the CLI keeps them unvalidated until then.
    pub anchor: Value,
    pub period_days: Value,
    pub delivery: Value,
}

/// Load and validate a reporting solution configuration. `config` must
/// already be a resolved, existing path (the CLI canonicalizes first).
pub fn load_report_solution(config: &Path) -> Result<ReportSolution, SolutionError> {
    let raw = std::fs::read(config).map_err(|_| SolutionError::Io)?;
    let text = std::str::from_utf8(&raw).map_err(|_| SolutionError::Invalid)?;
    check_unique_keys(text).map_err(|_| SolutionError::Invalid)?;
    let value: Value = serde_json::from_str(text).map_err(|_| SolutionError::Invalid)?;
    let object = value.as_object().ok_or(SolutionError::Invalid)?;

    let required: HashSet<&str> = [
        "version",
        "name",
        "operations",
        "readers",
        "anchor",
        "period_days",
        "delivery",
    ]
    .into_iter()
    .collect();
    let keys: HashSet<&str> = object.keys().map(String::as_str).collect();
    if keys != required {
        return Err(SolutionError::Invalid);
    }
    // JSON integer 1 exactly: booleans, floats and strings are refused.
    if object["version"].as_i64() != Some(1) {
        return Err(SolutionError::Invalid);
    }

    let name = object["name"].as_str().ok_or(SolutionError::Invalid)?;
    if py_strip(name).is_empty() {
        return Err(SolutionError::Invalid);
    }
    let readers_value = object["readers"].as_array().ok_or(SolutionError::Invalid)?;
    let mut readers = HashSet::new();
    for reader in readers_value {
        let reader = reader.as_str().ok_or(SolutionError::Invalid)?;
        if py_strip(reader).is_empty() {
            return Err(SolutionError::Invalid);
        }
        readers.insert(reader.to_string());
    }

    let snapshot = object["operations"]
        .as_str()
        .ok_or(SolutionError::Invalid)?;
    if py_strip(snapshot).is_empty() {
        return Err(SolutionError::Invalid);
    }
    let relative = Path::new(snapshot);
    if relative.is_absolute()
        || relative
            .components()
            .any(|part| part == Component::ParentDir)
    {
        return Err(SolutionError::Invalid);
    }

    let resolved_config = std::fs::canonicalize(config).map_err(|_| SolutionError::Io)?;
    let root = resolved_config
        .parent()
        .expect("configuration file has a parent")
        .to_path_buf();
    let joined = root.join(relative);
    let source = match std::fs::canonicalize(&joined) {
        Ok(source) => source,
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => {
            // A missing export is reported on authorized reads, not at startup.
            resolve_lenient(&joined).map_err(|_| SolutionError::Io)?
        }
        Err(_) => return Err(SolutionError::Io),
    };
    if source == root || source == resolved_config || !source.starts_with(&root) {
        return Err(SolutionError::Invalid);
    }

    Ok(ReportSolution {
        name: name.to_string(),
        source,
        readers,
        anchor: object["anchor"].clone(),
        period_days: object["period_days"].clone(),
        delivery: object["delivery"].clone(),
    })
}

/// Python `str.isprintable()` for the name checks: categories Cc, Cf, Cs,
/// Zl, Zp and Zs (except ASCII space) are unprintable. The Cf set covers the
/// assigned default-ignorable ranges; Rust `char` cannot hold surrogates (Cs).
pub fn py_isprintable(value: &str) -> bool {
    !value.chars().any(|c| {
        c.is_control()
            || matches!(c as u32,
                0x00AD | 0x0600..=0x0605 | 0x061C | 0x06DD | 0x070F | 0x08E2
                | 0x180E | 0x200B..=0x200F | 0x202A..=0x202E | 0x2060..=0x2064
                | 0x2066..=0x206F | 0xFEFF | 0xFFF9..=0xFFFB | 0x1D173..=0x1D17A
                | 0x2028 | 0x2029 | 0xE0000..=0xE0FFF)
            || matches!(
                c,
                '\u{00A0}' | '\u{1680}' | '\u{2000}'
                    ..='\u{200A}' | '\u{202F}' | '\u{205F}' | '\u{3000}'
            )
    })
}

/// `reporting.solution_path`: resolve leniently and require a separate path
/// inside the solution directory (the configuration's parent).
pub fn solution_path(path: &Path, config: &Path) -> Option<PathBuf> {
    let resolved = resolve_lenient(path).ok()?;
    let root = config.parent()?;
    if resolved == config || resolved == root || !resolved.starts_with(root) {
        return None;
    }
    Some(resolved)
}

#[cfg(test)]
mod tests {
    use super::{load_report_solution, py_isprintable, solution_path, SolutionError};
    use std::path::Path;

    const VALID: &str = concat!(
        r#"{"version": 1, "name": "Sample", "operations": "ops.json", "readers": ["me"],"#,
        r#" "anchor": "2026-07-06", "period_days": 1, "delivery": null}"#
    );

    fn temp(name: &str) -> std::path::PathBuf {
        let dir = std::env::temp_dir().join(format!("mn-reports-{}-{}", std::process::id(), name));
        let _ = std::fs::remove_dir_all(&dir);
        std::fs::create_dir_all(&dir).unwrap();
        dir
    }

    #[test]
    fn loads_a_valid_reporting_solution() {
        let dir = temp("valid");
        std::fs::write(dir.join("ops.json"), "{}").unwrap();
        let config = dir.join("report.json");
        std::fs::write(&config, VALID).unwrap();
        let solution = load_report_solution(&config).unwrap();
        assert_eq!(solution.name, "Sample");
        assert!(solution.readers.contains("me"));
        assert_eq!(solution.source, dir.join("ops.json"));
        assert!(solution.delivery.is_null());
        std::fs::remove_dir_all(dir).unwrap();
    }

    #[test]
    fn missing_export_still_loads() {
        let dir = temp("missing-export");
        let config = dir.join("report.json");
        std::fs::write(&config, VALID).unwrap();
        let solution = load_report_solution(&config).unwrap();
        assert_eq!(solution.source, dir.join("ops.json"));
        std::fs::remove_dir_all(dir).unwrap();
    }

    #[test]
    fn refuses_invalid_manifests() {
        let dir = temp("invalid");
        std::fs::write(dir.join("ops.json"), "{}").unwrap();
        let config = dir.join("report.json");
        let invalid: Vec<String> = vec![
            VALID.replace(r#""anchor": "2026-07-06", "#, ""),
            VALID.replace(r#""version": 1"#, r#""version": 2"#),
            VALID.replace(r#""version": 1"#, r#""version": true"#),
            VALID.replace(r#""readers": ["me"]"#, r#""readers": ["me", " "]"#),
            VALID.replace(r#""name": "Sample""#, r#""name": " ""#),
            VALID.replace(r#""operations": "ops.json""#, r#""operations": """#),
            VALID.replace(
                r#""operations": "ops.json""#,
                r#""operations": "../ops.json""#,
            ),
            VALID.replace(
                r#""operations": "ops.json""#,
                r#""operations": "report.json""#,
            ),
            VALID.replace(r#""delivery": null"#, r#""delivery": null, "extra": 1"#),
            VALID.replace(
                r#""name": "Sample""#,
                r#""name": "Sample", "name": "Other""#,
            ),
        ];
        for contents in invalid {
            std::fs::write(&config, &contents).unwrap();
            let result = load_report_solution(&config);
            assert!(
                matches!(result, Err(SolutionError::Invalid)),
                "accepted {contents}"
            );
        }
        std::fs::remove_dir_all(dir).unwrap();
    }

    #[test]
    fn solution_path_confines_to_the_solution_directory() {
        let dir = temp("confine");
        let inner = dir.join("solution");
        std::fs::create_dir_all(&inner).unwrap();
        let config = inner.join("report.json");
        std::fs::write(&config, VALID).unwrap();
        std::fs::write(inner.join("ops.json"), "{}").unwrap();
        std::fs::write(dir.join("outside.json"), "{}").unwrap();
        assert!(solution_path(&inner.join("ops.json"), &config).is_some());
        assert!(solution_path(&inner, &config).is_none());
        assert!(solution_path(&config, &config).is_none());
        assert!(solution_path(&dir.join("outside.json"), &config).is_none());
        std::os::unix::fs::symlink(dir.join("outside.json"), inner.join("link.json")).unwrap();
        assert!(solution_path(&inner.join("link.json"), &config).is_none());
        std::fs::remove_dir_all(dir).unwrap();
    }

    #[test]
    fn printable_matches_the_contract_cases() {
        assert!(py_isprintable("Workshop 123 — ok"));
        assert!(!py_isprintable("a\u{0007}b"));
        assert!(!py_isprintable("a\u{00A0}b"));
        assert!(!py_isprintable("a\u{202E}b"));
        assert!(!py_isprintable("a\u{2028}b"));
        assert!(py_isprintable(Path::new("x").to_str().unwrap()));
    }
}
