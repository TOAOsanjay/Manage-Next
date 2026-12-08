//! Producer solution config v1: the activation contract for #127.
//!
//! Exact top-level keys `{version, name, audit_owner, producers, readers}`;
//! each producer is `{id, source, contract, decision}` plus an optional
//! `retained_from`. Named audit ownership (`audit_owner`) and a non-blank
//! approved producer contract reference (`contract`) plus activation decision
//! reference (`decision`) are required for every producer before the block
//! activates — references supplied by the operator, never the approval
//! itself. Duplicate and unknown keys are refused at any depth; source paths
//! are confined to the configuration directory exactly like the audit
//! snapshot path.

use std::collections::HashSet;
use std::path::{Component, Path, PathBuf};

use mn_core::json::check_unique_keys;
use mn_core::solution::py_strip;
use mn_core::time::is_canonical_utc;
use serde_json::Value;

/// One approved producer declaration with its resolved source path.
#[derive(Debug, Clone)]
pub struct Producer {
    pub id: String,
    pub source: PathBuf,
    pub contract: String,
    pub decision: String,
    /// Connect-time retention boundary (canonical UTC); events strictly
    /// before it are not connected. Not a retention policy: policy stays in
    /// the audit-retention issue (#50).
    pub retained_from: Option<String>,
}

#[derive(Debug)]
pub struct ProducerSolution {
    pub name: String,
    pub audit_owner: String,
    pub producers: Vec<Producer>,
    pub readers: HashSet<String>,
}

#[derive(Debug)]
pub enum ConfigError {
    /// OSError-class: unreadable configuration or unresolvable storage path.
    Io(String),
    /// ValueError-class: any contract violation; the CLI maps both to exit 2.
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

/// Resolve a path following symlinks where they exist; missing tail
/// components are appended lexically (Python `Path.resolve(strict=False)`;
/// a symlink loop stays an error).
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

fn invalid(detail: &str) -> ConfigError {
    ConfigError::Invalid(detail.to_string())
}

/// Producer id grammar, shared with the risk register's identifier rule.
pub fn valid_id(value: &str) -> bool {
    let bytes = value.as_bytes();
    !bytes.is_empty()
        && bytes.len() <= 64
        && bytes[0].is_ascii_lowercase()
        && bytes
            .iter()
            .all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || *b == b'-')
}

/// Non-blank printable reference text, at most 200 characters, no
/// surrounding whitespace (the risk register's `_text` discipline).
fn valid_reference(value: &str) -> bool {
    !value.is_empty()
        && value.chars().count() <= 200
        && value.chars().all(|c| !c.is_control())
        && py_strip(value) == value
}

/// Load and validate a producer solution configuration. A missing producer
/// source file is reported on authorized reads (503), not at startup,
/// exactly like the audit snapshot.
pub fn load(config_path: &Path) -> Result<ProducerSolution, ConfigError> {
    let raw = std::fs::read(config_path).map_err(|error| ConfigError::Io(error.to_string()))?;
    let text =
        std::str::from_utf8(&raw).map_err(|_| invalid("configuration is not valid UTF-8"))?;
    check_unique_keys(text).map_err(|_| invalid("Duplicate JSON field"))?;
    let value: Value = serde_json::from_str(text).map_err(|error| invalid(&error.to_string()))?;
    let object = value
        .as_object()
        .ok_or_else(|| invalid("Invalid producer solution configuration fields"))?;

    let required: HashSet<&str> = ["version", "name", "audit_owner", "producers", "readers"]
        .into_iter()
        .collect();
    let keys: HashSet<&str> = object.keys().map(String::as_str).collect();
    if keys != required {
        return Err(invalid("Invalid producer solution configuration fields"));
    }
    // JSON integer 1 exactly: booleans, floats and strings are refused.
    if object["version"].as_i64() != Some(1) {
        return Err(invalid("Unsupported solution contract version; expected 1"));
    }

    let name = non_blank_str(&object["name"], "Expected a non-blank solution name")?;
    let audit_owner = non_blank_str(&object["audit_owner"], "Expected a named audit owner")?;

    let readers_value = object["readers"]
        .as_array()
        .ok_or_else(|| invalid("Expected an array of non-blank reader identities"))?;
    let mut readers = HashSet::new();
    for reader in readers_value {
        let reader = non_blank_str(reader, "Expected an array of non-blank reader identities")?;
        readers.insert(reader.to_string());
    }

    let producers_value = object["producers"]
        .as_array()
        .ok_or_else(|| invalid("Expected an array of approved producers"))?;
    if producers_value.is_empty() {
        return Err(invalid("Expected at least one approved producer"));
    }

    let resolved_config = std::fs::canonicalize(config_path)
        .map_err(|_| invalid("Cannot resolve solution storage path"))?;
    let root = resolved_config
        .parent()
        .expect("configuration file has a parent")
        .to_path_buf();

    let mut producers = Vec::with_capacity(producers_value.len());
    let mut seen_ids = HashSet::new();
    for entry in producers_value {
        let entry = entry
            .as_object()
            .ok_or_else(|| invalid("Invalid producer declaration"))?;
        let entry_keys: HashSet<&str> = entry.keys().map(String::as_str).collect();
        let allowed: HashSet<&str> = ["id", "source", "contract", "decision", "retained_from"]
            .into_iter()
            .collect();
        let mandatory: HashSet<&str> = ["id", "source", "contract", "decision"]
            .into_iter()
            .collect();
        if !mandatory.is_subset(&entry_keys) || !entry_keys.is_subset(&allowed) {
            return Err(invalid("Invalid producer declaration fields"));
        }
        let id = non_blank_str(&entry["id"], "Invalid producer declaration fields")?;
        if !valid_id(id) || !seen_ids.insert(id.to_string()) {
            return Err(invalid("Invalid or duplicate producer id"));
        }
        let contract = entry["contract"]
            .as_str()
            .filter(|value| valid_reference(value))
            .ok_or_else(|| invalid("Expected an approved producer contract reference"))?;
        let decision = entry["decision"]
            .as_str()
            .filter(|value| valid_reference(value))
            .ok_or_else(|| invalid("Expected an activation decision reference"))?;
        let retained_from = match entry.get("retained_from") {
            None | Some(Value::Null) => None,
            Some(value) => {
                let text = value
                    .as_str()
                    .filter(|text| is_canonical_utc(text))
                    .ok_or_else(|| invalid("Expected canonical UTC timestamp"))?;
                Some(text.to_string())
            }
        };

        let source = non_blank_str(&entry["source"], "Expected a relative source path")?;
        let relative = Path::new(source);
        if relative.is_absolute()
            || relative
                .components()
                .any(|part| part == Component::ParentDir)
        {
            return Err(invalid("Source path must stay in the solution directory"));
        }
        let joined = root.join(relative);
        let resolved = match std::fs::canonicalize(&joined) {
            Ok(resolved) => resolved,
            Err(error) if error.kind() == std::io::ErrorKind::NotFound => {
                // A missing source is reported on authorized reads, not at startup.
                resolve_lenient(&joined)
                    .map_err(|_| invalid("Cannot resolve solution storage path"))?
            }
            Err(_) => return Err(invalid("Cannot resolve solution storage path")),
        };
        if resolved == root || resolved == resolved_config || !resolved.starts_with(&root) {
            return Err(invalid(
                "Source must be separate from the configuration and inside its directory",
            ));
        }

        producers.push(Producer {
            id: id.to_string(),
            source: resolved,
            contract: contract.to_string(),
            decision: decision.to_string(),
            retained_from,
        });
    }

    Ok(ProducerSolution {
        name: name.to_string(),
        audit_owner: audit_owner.to_string(),
        producers,
        readers,
    })
}

fn non_blank_str<'a>(value: &'a Value, detail: &str) -> Result<&'a str, ConfigError> {
    let text = value.as_str().ok_or_else(|| invalid(detail))?;
    if py_strip(text).is_empty() {
        return Err(invalid(detail));
    }
    Ok(text)
}

#[cfg(test)]
mod tests {
    use super::{load, valid_id, ConfigError};
    use std::path::{Path, PathBuf};
    use std::sync::atomic::{AtomicU64, Ordering};

    static COUNTER: AtomicU64 = AtomicU64::new(0);

    fn temp_dir() -> PathBuf {
        let dir = std::env::temp_dir().join(format!(
            "mn-producers-config-test-{}-{}",
            std::process::id(),
            COUNTER.fetch_add(1, Ordering::SeqCst)
        ));
        std::fs::create_dir_all(&dir).unwrap();
        dir
    }

    fn producer(id: &str, source: &str) -> String {
        format!(
            r#"{{"id": "{id}", "source": "{source}", "contract": "producer-contract-{id}-v1", "decision": "synthetic-decision-{id}"}}"#
        )
    }

    fn config(producers: &[String]) -> String {
        format!(
            r#"{{"version": 1, "name": "Sample", "audit_owner": "Sanjay", "producers": [{}], "readers": ["reader"]}}"#,
            producers.join(", ")
        )
    }

    fn write(dir: &Path, contents: &str) -> PathBuf {
        let config = dir.join("producers.json");
        std::fs::write(&config, contents).unwrap();
        config
    }

    #[test]
    fn loads_two_approved_producers() {
        let dir = temp_dir();
        std::fs::write(dir.join("a.json"), "[]").unwrap();
        std::fs::write(dir.join("b.json"), "[]").unwrap();
        let path = write(
            &dir,
            &config(&[
                producer("orders", "a.json"),
                producer("risks", "b.json")
                    .replace("}", ", \"retained_from\": \"2026-01-01T00:00:00Z\"}"),
            ]),
        );
        let solution = load(&path).unwrap();
        assert_eq!(solution.name, "Sample");
        assert_eq!(solution.audit_owner, "Sanjay");
        assert_eq!(solution.producers.len(), 2);
        assert_eq!(solution.producers[0].id, "orders");
        assert_eq!(solution.producers[0].retained_from, None);
        assert_eq!(
            solution.producers[1].retained_from.as_deref(),
            Some("2026-01-01T00:00:00Z")
        );
        assert!(solution.readers.contains("reader"));
        std::fs::remove_dir_all(dir).unwrap();
    }

    #[test]
    fn missing_source_still_loads() {
        let dir = temp_dir();
        let path = write(&dir, &config(&[producer("orders", "absent.json")]));
        let solution = load(&path).unwrap();
        assert_eq!(solution.producers[0].source, dir.join("absent.json"));
        std::fs::remove_dir_all(dir).unwrap();
    }

    #[test]
    fn refuses_contract_violations_without_touching_files() {
        let dir = temp_dir();
        let sibling = dir.join("other.json");
        std::fs::write(&sibling, "[]").unwrap();
        std::fs::write(dir.join("a.json"), "[]").unwrap();
        let inside = dir.join("solution");
        std::fs::create_dir_all(&inside).unwrap();
        std::os::unix::fs::symlink(&sibling, inside.join("outside.json")).unwrap();
        std::os::unix::fs::symlink("loop.json", inside.join("loop.json")).unwrap();
        std::fs::write(inside.join("a.json"), "[]").unwrap();
        let base = config(&[producer("orders", "a.json")]);
        let path = inside.join("producers.json");

        let invalid: Vec<String> = vec![
            // Activation gate: named ownership + approved contract + decision.
            base.replace(r#""audit_owner": "Sanjay", "#, ""),
            base.replace(r#""audit_owner": "Sanjay""#, r#""audit_owner": " ""#),
            base.replace(
                r#""contract": "producer-contract-orders-v1""#,
                r#""contract": """#,
            ),
            base.replace(
                r#""contract": "producer-contract-orders-v1""#,
                r#""contract": " has space ""#,
            ),
            base.replace(
                r#""decision": "synthetic-decision-orders""#,
                r#""decision": """#,
            ),
            // Shape.
            base.replace(r#""version": 1"#, r#""version": 2"#),
            base.replace(r#""version": 1"#, r#""version": true"#),
            base.replace(r#""version": 1"#, r#""version": 1.0"#),
            base.replace(r#""name": "Sample""#, r#""name": " ""#),
            base.replace(&producer("orders", "a.json"), ""),
            base.replace(r#""readers": ["reader"]"#, r#""readers": ["reader", " "]""#),
            base.replace(r#""readers": ["reader"]"#, r#""readers": "reader""#),
            base.replace(
                r#""readers": ["reader"]"#,
                r#""readers": ["reader"], "extra": 1"#,
            ),
            // Producer identity.
            base.replace(r#""id": "orders""#, r#""id": "Orders""#),
            base.replace(r#""id": "orders""#, r#""id": "1orders""#),
            base.replace(r#""id": "orders""#, r#""id": "or_ders""#),
            base.replace(
                &producer("orders", "a.json"),
                &format!(
                    "{}, {}",
                    producer("orders", "a.json"),
                    producer("orders", "a.json")
                ),
            ),
            base.replace(
                r#""decision": "synthetic-decision-orders""#,
                r#""decision": "synthetic-decision-orders", "surprise": 1"#,
            ),
            base.replace(r#""decision": "synthetic-decision-orders""#, ""),
            // Source confinement.
            base.replace(r#""source": "a.json""#, r#""source": """#),
            base.replace(
                r#""source": "a.json""#,
                &format!(r#""source": "{}""#, sibling.display()),
            ),
            base.replace(r#""source": "a.json""#, r#""source": "../other.json""#),
            base.replace(r#""source": "a.json""#, r#""source": "outside.json""#),
            base.replace(r#""source": "a.json""#, r#""source": "loop.json""#),
            base.replace(r#""source": "a.json""#, r#""source": "producers.json""#),
            "{".to_string(),
            // Duplicate keys anywhere.
            base.replace(
                r#""readers": ["reader"]"#,
                r#""readers": ["reader"], "readers": ["other"]"#,
            ),
        ];
        // retained_from validation needs the key present.
        let with_boundary = base.replace(
            r#""decision": "synthetic-decision-orders""#,
            r#""decision": "synthetic-decision-orders", "retained_from": "2026-01-01T00:00:00Z""#,
        );
        let invalid2: Vec<String> = vec![
            with_boundary.replace("2026-01-01T00:00:00Z", "2026-1-1T00:00:00Z"),
            with_boundary.replace("2026-01-01T00:00:00Z", "2026-01-01"),
            with_boundary.replace(
                r#""retained_from": "2026-01-01T00:00:00Z""#,
                r#""retained_from": 5"#,
            ),
        ];
        let path2 = write(&dir, &base);
        for contents in invalid {
            std::fs::write(&path, &contents).unwrap();
            let result = load(&path);
            assert!(
                matches!(result, Err(ConfigError::Invalid(_))),
                "accepted {contents}"
            );
        }
        for contents in invalid2 {
            std::fs::write(&path2, &contents).unwrap();
            assert!(
                matches!(load(&path2), Err(ConfigError::Invalid(_))),
                "accepted {contents}"
            );
        }
        assert_eq!(std::fs::read_to_string(&sibling).unwrap(), "[]");
        std::fs::remove_dir_all(dir).unwrap();
    }

    #[test]
    fn id_grammar_matches_the_register_rule() {
        assert!(valid_id("a"));
        assert!(valid_id("work-orders-2"));
        assert!(!valid_id("A"));
        assert!(!valid_id("-a"));
        assert!(!valid_id("a_b"));
        assert!(!valid_id(""));
        assert!(!valid_id(&"a".repeat(65)));
    }
}
