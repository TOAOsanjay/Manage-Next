//! Solution configuration v1: exact field set, duplicate-key refusal,
//! non-blank identities and snapshot path confinement inside the solution
//! directory. Mirrors `auditlog.load_solution` (the shared Python primitive).

use std::collections::HashSet;
use std::path::{Component, Path, PathBuf};

use crate::json::check_unique_keys;

#[derive(Debug)]
pub enum SolutionError {
    /// OSError-class: unreadable configuration or unresolvable storage path.
    Io(String),
    /// ValueError-class: any contract violation.
    Invalid(String),
}

impl std::fmt::Display for SolutionError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            Self::Io(detail) | Self::Invalid(detail) => f.write_str(detail),
        }
    }
}

impl std::error::Error for SolutionError {}

#[derive(Debug)]
pub struct Solution {
    pub name: String,
    pub source: PathBuf,
    pub readers: HashSet<String>,
}

/// A solution plus the block-specific fields, mirroring the Python
/// `load_solution(config, source_field, *options, optional=…)` return tuple.
/// `options` are required extra fields (raw values, in request order);
/// `optional` are fields that may be absent (`None` when missing).
#[derive(Debug)]
pub struct SolutionFields {
    pub solution: Solution,
    pub options: Vec<serde_json::Value>,
    pub optional: Vec<Option<serde_json::Value>>,
}

/// Python `str.strip()` whitespace: Unicode White_Space plus the ASCII
/// information separators U+001C..U+001F that Python also strips.
pub fn py_strip(value: &str) -> &str {
    value.trim_matches(|c: char| c.is_whitespace() || ('\u{1c}'..='\u{1f}').contains(&c))
}

/// Resolve a path following symlinks where they exist; missing tail components
/// are appended lexically (Python `Path.resolve(strict=False)`).
pub fn resolve_lenient(path: &Path) -> std::io::Result<PathBuf> {
    let mut tail: Vec<std::ffi::OsString> = Vec::new();
    let mut current = path.to_path_buf();
    loop {
        match std::fs::canonicalize(&current) {
            Ok(mut resolved) => {
                for part in tail.iter().rev() {
                    resolved.push(part);
                }
                return Ok(resolved);
            }
            Err(error) if error.kind() == std::io::ErrorKind::NotFound => {
                match current.file_name() {
                    Some(name) => {
                        tail.push(name.to_os_string());
                        current.pop();
                    }
                    None => return Err(error),
                }
            }
            Err(error) => return Err(error),
        }
    }
}

/// Load and validate a solution configuration. `source_field` names the
/// snapshot field (`events` for the audit block).
pub fn load_solution(config_path: &Path, source_field: &str) -> Result<Solution, SolutionError> {
    Ok(load_solution_fields(config_path, source_field, &[], &[])?.solution)
}

/// Load and validate a solution configuration with block-specific fields.
/// The key set must contain every required field (`version`, `name`,
/// `source_field`, `readers`, plus `options`) and nothing beyond the
/// `optional` fields — Python `required <= keys <= required | optional`.
pub fn load_solution_fields(
    config_path: &Path,
    source_field: &str,
    options: &[&str],
    optional: &[&str],
) -> Result<SolutionFields, SolutionError> {
    let raw = std::fs::read(config_path).map_err(|error| SolutionError::Io(error.to_string()))?;
    let text = std::str::from_utf8(&raw)
        .map_err(|_| SolutionError::Invalid("configuration is not valid UTF-8".into()))?;
    check_unique_keys(text).map_err(SolutionError::Invalid)?;
    let value: serde_json::Value =
        serde_json::from_str(text).map_err(|error| SolutionError::Invalid(error.to_string()))?;
    let object = value
        .as_object()
        .ok_or_else(|| SolutionError::Invalid("Invalid solution configuration fields".into()))?;

    let required: HashSet<&str> = ["version", "name", source_field, "readers"]
        .into_iter()
        .chain(options.iter().copied())
        .collect();
    let mut allowed = required.clone();
    allowed.extend(optional.iter().copied());
    let keys: HashSet<&str> = object.keys().map(String::as_str).collect();
    if !required.is_subset(&keys) || !keys.is_subset(&allowed) {
        return Err(SolutionError::Invalid(
            "Invalid solution configuration fields".into(),
        ));
    }

    // JSON integer 1 exactly: booleans, floats and strings are refused.
    if object["version"].as_i64() != Some(1) {
        return Err(SolutionError::Invalid(
            "Unsupported solution contract version; expected 1".into(),
        ));
    }

    let name = object["name"]
        .as_str()
        .ok_or_else(|| SolutionError::Invalid("Expected a non-blank solution name".into()))?;
    if py_strip(name).is_empty() {
        return Err(SolutionError::Invalid(
            "Expected a non-blank solution name".into(),
        ));
    }

    let readers_value = object["readers"].as_array().ok_or_else(|| {
        SolutionError::Invalid("Expected an array of non-blank reader identities".into())
    })?;
    let mut readers = HashSet::new();
    for reader in readers_value {
        let reader = reader.as_str().ok_or_else(|| {
            SolutionError::Invalid("Expected an array of non-blank reader identities".into())
        })?;
        if py_strip(reader).is_empty() {
            return Err(SolutionError::Invalid(
                "Expected an array of non-blank reader identities".into(),
            ));
        }
        readers.insert(reader.to_string());
    }

    let snapshot = object[source_field]
        .as_str()
        .ok_or_else(|| SolutionError::Invalid("Expected a relative snapshot path".into()))?;
    if py_strip(snapshot).is_empty() {
        return Err(SolutionError::Invalid(
            "Expected a relative snapshot path".into(),
        ));
    }
    let relative = Path::new(snapshot);
    if relative.is_absolute()
        || relative
            .components()
            .any(|part| part == Component::ParentDir)
    {
        return Err(SolutionError::Invalid(
            "Snapshot path must stay in the solution directory".into(),
        ));
    }

    let resolved_config = std::fs::canonicalize(config_path)
        .map_err(|_| SolutionError::Invalid("Cannot resolve solution storage path".into()))?;
    let root = resolved_config
        .parent()
        .expect("configuration file has a parent")
        .to_path_buf();
    let joined = root.join(relative);
    let source = match std::fs::canonicalize(&joined) {
        Ok(source) => source,
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => {
            // A missing snapshot is reported on authorized reads, not at startup.
            resolve_lenient(&joined).map_err(|_| {
                SolutionError::Invalid("Cannot resolve solution storage path".into())
            })?
        }
        Err(_) => {
            return Err(SolutionError::Invalid(
                "Cannot resolve solution storage path".into(),
            ))
        }
    };
    if source == root || source == resolved_config || !source.starts_with(&root) {
        return Err(SolutionError::Invalid(
            "Snapshot must be separate from the configuration and inside its directory".into(),
        ));
    }

    Ok(SolutionFields {
        solution: Solution {
            name: name.to_string(),
            source,
            readers,
        },
        options: options.iter().map(|key| object[*key].clone()).collect(),
        optional: optional
            .iter()
            .map(|key| object.get(*key).cloned())
            .collect(),
    })
}

#[cfg(test)]
mod tests {
    use super::{load_solution, py_strip, SolutionError};
    use std::path::{Path, PathBuf};
    use std::sync::atomic::{AtomicU64, Ordering};

    static COUNTER: AtomicU64 = AtomicU64::new(0);

    fn temp_dir() -> PathBuf {
        let dir = std::env::temp_dir().join(format!(
            "mn-solution-test-{}-{}",
            std::process::id(),
            COUNTER.fetch_add(1, Ordering::SeqCst)
        ));
        std::fs::create_dir_all(&dir).unwrap();
        dir
    }

    fn write_config(dir: &Path, contents: &str) -> PathBuf {
        let config = dir.join("solution.json");
        std::fs::write(&config, contents).unwrap();
        config
    }

    const ACTIVE: &str =
        r#"{"version": 1, "name": "Sample", "events": "events.json", "readers": ["reader"]}"#;

    #[test]
    fn loads_a_valid_solution() {
        let dir = temp_dir();
        let config = write_config(&dir, ACTIVE);
        std::fs::write(dir.join("events.json"), "[]").unwrap();
        let solution = load_solution(&config, "events").unwrap();
        assert_eq!(solution.name, "Sample");
        assert!(solution.readers.contains("reader"));
        assert_eq!(solution.source, dir.join("events.json"));
        std::fs::remove_dir_all(dir).unwrap();
    }

    #[test]
    fn missing_snapshot_still_loads() {
        let dir = temp_dir();
        let config = write_config(&dir, ACTIVE);
        let solution = load_solution(&config, "events").unwrap();
        assert_eq!(solution.source, dir.join("events.json"));
        std::fs::remove_dir_all(dir).unwrap();
    }

    #[test]
    fn refuses_invalid_manifests_without_touching_files() {
        let dir = temp_dir();
        let sibling = dir.join("other.json");
        std::fs::write(&sibling, "[]").unwrap();
        let root = dir.join("solution");
        std::fs::create_dir_all(&root).unwrap();
        std::os::unix::fs::symlink(&sibling, root.join("outside.json")).unwrap();
        std::os::unix::fs::symlink("loop.json", root.join("loop.json")).unwrap();
        let config = root.join("solution.json");
        std::fs::write(&config, ACTIVE).unwrap();
        std::fs::write(root.join("events.json"), "[]").unwrap();

        let candidate =
            r#"{"version": 1, "name": "Candidate", "events": "events.json", "readers": ["other"]}"#;
        let invalid: Vec<String> = vec![
            candidate.replace(r#""version": 1, "#, ""),
            candidate.replace(r#""version": 1"#, r#""version": 0"#),
            candidate.replace(r#""version": 1"#, r#""version": 2"#),
            candidate.replace(r#""version": 1"#, r#""version": true"#),
            candidate.replace(r#""version": 1"#, r#""version": 1.0"#),
            candidate.replace(r#""version": 1"#, r#""version": "1""#),
            candidate.replace(
                r#""readers": ["other"]"#,
                r#""readers": ["other"], "reader": ["other"]"#,
            ),
            candidate.replace(r#""readers": ["other"]"#, r#""readers": ["other", " "]"#),
            candidate.replace(r#""name": "Candidate""#, r#""name": " ""#),
            candidate.replace(r#""events": "events.json""#, r#""events": """#),
            candidate.replace(
                r#""events": "events.json""#,
                &format!(r#""events": "{}""#, sibling.display()),
            ),
            candidate.replace(r#""events": "events.json""#, r#""events": "../other.json""#),
            candidate.replace(r#""events": "events.json""#, r#""events": "outside.json""#),
            candidate.replace(r#""events": "events.json""#, r#""events": "loop.json""#),
            candidate.replace(r#""events": "events.json""#, r#""events": "solution.json""#),
            candidate[..candidate.len() - 1].to_string() + r#", "readers": ["reader"]}"#,
            "{".to_string(),
        ];
        for contents in invalid {
            std::fs::write(&config, &contents).unwrap();
            let result = load_solution(&config, "events");
            assert!(
                matches!(result, Err(SolutionError::Invalid(_))),
                "accepted {contents}"
            );
            assert_eq!(std::fs::read_to_string(&config).unwrap(), contents);
        }
        assert_eq!(std::fs::read_to_string(&sibling).unwrap(), "[]");
        std::fs::remove_dir_all(dir).unwrap();
    }

    #[test]
    fn strip_matches_python_whitespace() {
        assert_eq!(py_strip(" \u{1c}x\u{1f} "), "x");
        assert!(py_strip("\u{1c}\u{1d}").is_empty());
        assert_eq!(py_strip("a b"), "a b");
    }
}
