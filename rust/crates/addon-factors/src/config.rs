//! Solution configuration v1 for the personal authentication-factor block.
//!
//! Exact field set `{version, name, factors, events, readers, policy}`;
//! duplicate keys refused; relative storage paths only, no `..`, no symlinks
//! escaping the solution directory; the two storage files must differ from
//! each other and from the configuration. Mirrors the shared Python
//! `load_solution` contract, extended with the block's approved identity
//! policy (a port moves the implementation, not the contract shape).

use std::collections::HashSet;
use std::path::{Component, Path, PathBuf};

use mn_core::json::check_unique_keys;
use mn_core::solution::py_strip;

#[derive(Debug)]
pub enum ConfigError {
    /// OSError-class: unreadable configuration or unresolvable storage path.
    Io(String),
    /// ValueError-class: any contract violation.
    Invalid(String),
}

impl std::fmt::Display for ConfigError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            Self::Io(detail) | Self::Invalid(detail) => f.write_str(detail),
        }
    }
}

impl std::error::Error for ConfigError {}

/// Approved identity policy for one solution (issue #107: removal of the
/// last required factor is refused; the second factor can be mandated).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Policy {
    /// Minimum number of active strong factors (passkeys + authenticator)
    /// an account must keep; 1..=4.
    pub required_strong: u32,
    /// When true, disabling the second factor is refused.
    pub second_factor_required: bool,
}

#[derive(Debug)]
pub struct Config {
    pub name: String,
    pub factors: PathBuf,
    pub events: PathBuf,
    pub readers: HashSet<String>,
    pub policy: Policy,
}

/// Resolve a path following symlinks where they exist; missing tail
/// components are appended lexically (Python `Path.resolve(strict=False)`).
fn resolve_lenient(path: &Path) -> std::io::Result<PathBuf> {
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
                let Some(name) = current.file_name() else {
                    return Err(error);
                };
                tail.push(name.to_os_string());
                if !current.pop() {
                    return Err(error);
                }
            }
            Err(error) => return Err(error),
        }
    }
}

fn relative_storage(value: &serde_json::Value, field: &str) -> Result<PathBuf, ConfigError> {
    let Some(text) = value.as_str() else {
        return Err(ConfigError::Invalid(format!(
            "Expected a relative {field} path"
        )));
    };
    if py_strip(text).is_empty() {
        return Err(ConfigError::Invalid(format!(
            "Expected a relative {field} path"
        )));
    }
    let path = Path::new(text);
    if path.is_absolute() || path.components().any(|part| part == Component::ParentDir) {
        return Err(ConfigError::Invalid(
            "Storage paths must stay in the solution directory".into(),
        ));
    }
    Ok(path.to_path_buf())
}

fn non_blank_string<'v>(value: &'v serde_json::Value, what: &str) -> Result<&'v str, ConfigError> {
    let Some(text) = value.as_str() else {
        return Err(ConfigError::Invalid(what.to_string()));
    };
    if py_strip(text).is_empty() {
        return Err(ConfigError::Invalid(what.to_string()));
    }
    Ok(text)
}

pub fn load_config(config_path: &Path) -> Result<Config, ConfigError> {
    let raw =
        std::fs::read_to_string(config_path).map_err(|error| ConfigError::Io(error.to_string()))?;
    check_unique_keys(&raw).map_err(ConfigError::Invalid)?;
    let solution: serde_json::Value =
        serde_json::from_str(&raw).map_err(|error| ConfigError::Invalid(error.to_string()))?;
    let Some(object) = solution.as_object() else {
        return Err(ConfigError::Invalid(
            "Invalid solution configuration fields".into(),
        ));
    };
    let required: HashSet<&str> = ["version", "name", "factors", "events", "readers", "policy"]
        .into_iter()
        .collect();
    let keys: HashSet<&str> = object.keys().map(String::as_str).collect();
    if keys != required {
        return Err(ConfigError::Invalid(
            "Invalid solution configuration fields".into(),
        ));
    }

    // Python `type(version) is not int or version != 1`: bools and floats
    // are refused; serde_json keeps i64/u64/f64 distinct from bool.
    let version_ok = match object.get("version").and_then(|value| value.as_i64()) {
        Some(version) => version == 1,
        None => false,
    };
    if !version_ok {
        return Err(ConfigError::Invalid(
            "Unsupported solution contract version; expected 1".into(),
        ));
    }

    let name = non_blank_string(&object["name"], "Expected a non-blank solution name")?.to_string();
    let factors = relative_storage(&object["factors"], "factors")?;
    let events = relative_storage(&object["events"], "events")?;
    if factors == events {
        return Err(ConfigError::Invalid(
            "Storage paths must differ from each other".into(),
        ));
    }

    let Some(reader_values) = object["readers"].as_array() else {
        return Err(ConfigError::Invalid(
            "Expected an array of non-blank reader identities".into(),
        ));
    };
    let mut readers = HashSet::new();
    for value in reader_values {
        let reader = non_blank_string(value, "Expected an array of non-blank reader identities")?;
        // Identity grammar of the family (`member_access.KEY`): account keys
        // in the factor state must be addressable, so readers are keys.
        if !crate::state::is_key(reader) {
            return Err(ConfigError::Invalid(
                "Reader identities must be lowercase keys: [a-z0-9][a-z0-9-]{0,63}".into(),
            ));
        }
        readers.insert(reader.to_string());
    }

    let policy = parse_policy(&object["policy"])?;

    let resolved_config = std::fs::canonicalize(config_path)
        .map_err(|_| ConfigError::Invalid("Cannot resolve solution storage path".into()))?;
    let Some(root) = resolved_config.parent() else {
        return Err(ConfigError::Invalid(
            "Cannot resolve solution storage path".into(),
        ));
    };
    let root = root.to_path_buf();
    let factors_path = storage_path(&root, &resolved_config, &factors, "factors")?;
    let events_path = storage_path(&root, &resolved_config, &events, "events")?;

    Ok(Config {
        name,
        factors: factors_path,
        events: events_path,
        readers,
        policy,
    })
}

fn storage_path(
    root: &Path,
    config: &Path,
    relative: &Path,
    field: &str,
) -> Result<PathBuf, ConfigError> {
    let joined = root.join(relative);
    let source = match resolve_lenient(&joined) {
        Ok(source) => source,
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => {
            // A missing storage file is reported on authorized reads, not at startup.
            resolve_lenient(&joined)
                .map_err(|_| ConfigError::Invalid("Cannot resolve solution storage path".into()))?
        }
        Err(_) => {
            return Err(ConfigError::Invalid(
                "Cannot resolve solution storage path".into(),
            ))
        }
    };
    if source == root || source == config || !source.starts_with(root) {
        return Err(ConfigError::Invalid(format!(
            "The {field} file must be separate from the configuration and inside its directory"
        )));
    }
    Ok(source)
}

fn parse_policy(value: &serde_json::Value) -> Result<Policy, ConfigError> {
    let Some(object) = value.as_object() else {
        return Err(ConfigError::Invalid(
            "Expected an identity policy object".into(),
        ));
    };
    let keys: HashSet<&str> = object.keys().map(String::as_str).collect();
    if keys
        != ["required_strong", "second_factor_required"]
            .into_iter()
            .collect()
    {
        return Err(ConfigError::Invalid(
            "Invalid identity policy fields".into(),
        ));
    }
    let Some(required) = object["required_strong"].as_i64() else {
        return Err(ConfigError::Invalid(
            "required_strong must be an integer from 1 to 4".into(),
        ));
    };
    let Some(second_factor_required) = object["second_factor_required"].as_bool() else {
        return Err(ConfigError::Invalid(
            "second_factor_required must be a boolean".into(),
        ));
    };
    if !(1..=4).contains(&required) {
        return Err(ConfigError::Invalid(
            "required_strong must be an integer from 1 to 4".into(),
        ));
    }
    Ok(Policy {
        required_strong: required as u32,
        second_factor_required,
    })
}

#[cfg(test)]
mod tests {
    use super::{load_config, ConfigError};
    use std::path::{Path, PathBuf};
    use std::sync::atomic::{AtomicU64, Ordering};

    static COUNTER: AtomicU64 = AtomicU64::new(0);

    fn temp_dir() -> PathBuf {
        let dir = std::env::temp_dir().join(format!(
            "mn-factors-config-test-{}-{}",
            std::process::id(),
            COUNTER.fetch_add(1, Ordering::SeqCst)
        ));
        std::fs::create_dir_all(&dir).unwrap();
        dir
    }

    const VALID: &str = r#"{"version": 1, "name": "Workshop", "factors": "factors.json",
        "events": "security-events.json", "readers": ["alice", "bob"],
        "policy": {"required_strong": 1, "second_factor_required": false}}"#;

    fn write(dir: &Path, contents: &str) -> PathBuf {
        let config = dir.join("solution.json");
        std::fs::write(&config, contents).unwrap();
        std::fs::write(
            dir.join("factors.json"),
            "{\"version\": 1, \"accounts\": {}}",
        )
        .unwrap();
        std::fs::write(dir.join("security-events.json"), "[]").unwrap();
        config
    }

    #[test]
    fn loads_a_valid_configuration() {
        let dir = temp_dir();
        let config = load_config(&write(&dir, VALID)).unwrap();
        assert_eq!(config.name, "Workshop");
        assert_eq!(config.factors, dir.join("factors.json"));
        assert_eq!(config.events, dir.join("security-events.json"));
        assert!(config.readers.contains("alice"));
        assert_eq!(
            config.policy,
            super::Policy {
                required_strong: 1,
                second_factor_required: false
            }
        );
        std::fs::remove_dir_all(&dir).unwrap();
    }

    #[test]
    fn missing_storage_files_still_load() {
        let dir = temp_dir();
        let config = dir.join("solution.json");
        std::fs::write(&config, VALID).unwrap();
        let loaded = load_config(&config).unwrap();
        assert_eq!(loaded.factors, dir.join("factors.json"));
        std::fs::remove_dir_all(&dir).unwrap();
    }

    #[test]
    fn refuses_invalid_configurations() {
        let dir = temp_dir();
        let outside = dir.join("outside.json");
        std::fs::write(&outside, "{}").unwrap();
        let root = dir.join("solution");
        std::fs::create_dir_all(&root).unwrap();
        std::os::unix::fs::symlink(&outside, root.join("escape.json")).unwrap();
        let invalid: Vec<String> = vec![
            VALID.replace(r#""version": 1"#, r#""version": true"#),
            VALID.replace(r#""version": 1"#, r#""version": 2"#),
            VALID.replace(r#""version": 1"#, ""),
            VALID.replace(r#""name": "Workshop""#, r#""name": " ""#),
            VALID.replace(
                r#""readers": ["alice", "bob"]"#,
                r#""readers": ["alice", " "]"#,
            ),
            VALID.replace(r#""readers": ["alice", "bob"]"#, r#""readers": "alice""#),
            VALID.replace(
                r#""factors": "factors.json""#,
                r#""factors": "../outside.json""#,
            ),
            VALID.replace(
                r#""factors": "factors.json""#,
                r#""factors": "/etc/passwd""#,
            ),
            VALID.replace(
                r#""factors": "factors.json""#,
                r#""factors": "escape.json""#,
            ),
            VALID.replace(
                r#""factors": "factors.json""#,
                r#""factors": "solution.json""#,
            ),
            VALID.replace(
                r#""events": "security-events.json""#,
                r#""events": "factors.json""#,
            ),
            VALID.replace(
                r#""policy": {"required_strong": 1, "second_factor_required": false}"#,
                r#""policy": {"required_strong": 0, "second_factor_required": false}"#,
            ),
            VALID.replace(
                r#""policy": {"required_strong": 1, "second_factor_required": false}"#,
                r#""policy": {"required_strong": 5, "second_factor_required": false}"#,
            ),
            VALID.replace(
                r#""policy": {"required_strong": 1, "second_factor_required": false}"#,
                r#""policy": {"required_strong": true, "second_factor_required": false}"#,
            ),
            VALID.replace(
                r#""policy": {"required_strong": 1, "second_factor_required": false}"#,
                r#""policy": {"required_strong": 1}"#,
            ),
            VALID.replace(
                r#""policy": {"required_strong": 1, "second_factor_required": false}"#,
                r#""policy": {"required_strong": 1, "second_factor_required": false, "extra": 1}"#,
            ),
            VALID.replace(
                r#""readers": ["alice", "bob"]"#,
                r#""readers": ["alice"], "reader": ["bob"]"#,
            ),
            "{".to_string(),
        ];
        for contents in invalid {
            let config = write(&root, &contents);
            let result = load_config(&config);
            assert!(
                matches!(result, Err(ConfigError::Invalid(_))),
                "accepted {contents}"
            );
        }
        std::fs::remove_dir_all(&dir).unwrap();
    }
}
