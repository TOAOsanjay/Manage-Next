//! Solution configuration for scoped content ingestion: the version 1 access
//! contract plus `mode`, `scope`, `operators`, `custodians`, `destinations`,
//! `targets`, `limits`, `storage` and the optional `integration_policy`.
//! Mirrors `auditlog.load_solution(config, "events", …)` and the semantic
//! checks in `ingestion.py::_load`. One error class: every violation is the
//! CLI's `invalid_solution` (exit 2).

use std::collections::HashSet;
use std::path::{Component, Path, PathBuf};

use mn_core::json::check_unique_keys;
use mn_core::solution::{py_strip, resolve_lenient};

use crate::ingest::{is_destination, is_identifier, is_target, is_text, MODE};

/// A validated custodian credential: 16 raw salt bytes and 64 raw scrypt
/// verifier bytes (`local_auth.valid_verifier` shape, hex-decoded).
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Credential {
    pub salt: [u8; 16],
    pub verifier: [u8; 64],
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Limits {
    pub max_chunks: u64,
    pub max_chunk_bytes: u64,
}

#[derive(Debug)]
pub struct Solution {
    pub name: String,
    pub scope: String,
    pub root: PathBuf,
    pub config: PathBuf,
    pub journal: PathBuf,
    pub storage: PathBuf,
    pub readers: HashSet<String>,
    /// Ordered like the Python dict: validation and lookup order are stable.
    pub operators: Vec<(String, String)>,
    pub custodians: Vec<(String, Credential)>,
    pub destinations: Vec<String>,
    pub targets: Vec<String>,
    pub limits: Limits,
    pub integration_policy: Option<String>,
}

fn hex_bytes(value: &str, length: usize) -> Option<Vec<u8>> {
    if value.len() != length
        || !value
            .bytes()
            .all(|b| b.is_ascii_hexdigit() && !b.is_ascii_uppercase())
    {
        return None;
    }
    (0..length)
        .step_by(2)
        .map(|index| u8::from_str_radix(&value[index..index + 2], 16).ok())
        .collect()
}

fn valid_credential(value: &serde_json::Value) -> Option<Credential> {
    let object = value.as_object()?;
    if object.len() != 2 {
        return None;
    }
    let salt = hex_bytes(object.get("salt")?.as_str()?, 32)?;
    let verifier = hex_bytes(object.get("verifier")?.as_str()?, 128)?;
    Some(Credential {
        salt: salt.try_into().expect("16 salt bytes"),
        verifier: verifier.try_into().expect("64 verifier bytes"),
    })
}

/// Structural load: config fields, reader identities and journal/storage path
/// confinement. The policy fields (`mode`, `scope`, roles, credentials,
/// allowlists, limits) are checked by [`check_policy`] — in the CLI that
/// happens after the access decision, exactly like the Python block.
pub struct Loaded {
    pub name: String,
    pub root: PathBuf,
    pub config: PathBuf,
    pub journal: PathBuf,
    pub storage: PathBuf,
    pub readers: HashSet<String>,
    pub mode: serde_json::Value,
    pub scope: serde_json::Value,
    pub operators: serde_json::Value,
    pub custodians: serde_json::Value,
    pub destinations: serde_json::Value,
    pub targets: serde_json::Value,
    pub limits: serde_json::Value,
    pub integration_policy: serde_json::Value,
}

/// A confined solution-relative path (the `reporting.solution_path` contract):
/// resolved, inside the solution directory, and neither the directory itself
/// nor the configuration file.
fn confined(root: &Path, config: &Path, relative: &Path) -> Result<PathBuf, String> {
    if relative.is_absolute()
        || relative
            .components()
            .any(|part| part == Component::ParentDir)
    {
        return Err("Path must stay in the solution directory".into());
    }
    let joined = root.join(relative);
    let resolved = match std::fs::canonicalize(&joined) {
        Ok(resolved) => resolved,
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => resolve_lenient(&joined)
            .map_err(|_| "Cannot resolve solution storage path".to_string())?,
        Err(_) => return Err("Cannot resolve solution storage path".into()),
    };
    if resolved == root || resolved == config || !resolved.starts_with(root) {
        return Err("Expected a separate path inside the solution directory".into());
    }
    Ok(resolved)
}

pub fn load(config_path: &Path) -> Result<Loaded, String> {
    let resolved = std::fs::canonicalize(config_path)
        .map_err(|_| "Cannot resolve solution storage path".to_string())?;
    let raw = std::fs::read(&resolved).map_err(|error| error.to_string())?;
    let text =
        std::str::from_utf8(&raw).map_err(|_| "configuration is not valid UTF-8".to_string())?;
    check_unique_keys(text)?;
    let value: serde_json::Value = serde_json::from_str(text).map_err(|error| error.to_string())?;
    let object = value
        .as_object()
        .ok_or_else(|| "Invalid solution configuration fields".to_string())?;
    let required: HashSet<&str> = [
        "version",
        "name",
        "events",
        "readers",
        "mode",
        "scope",
        "operators",
        "custodians",
        "destinations",
        "targets",
        "limits",
        "storage",
    ]
    .into_iter()
    .collect();
    let keys: HashSet<&str> = object.keys().map(String::as_str).collect();
    let allowed: HashSet<&str> = required
        .iter()
        .copied()
        .chain(["integration_policy"])
        .collect();
    if !(required.is_subset(&keys) && keys.is_subset(&allowed)) {
        return Err("Invalid solution configuration fields".into());
    }
    // JSON integer 1 exactly: booleans, floats and strings are refused.
    if object["version"].as_i64() != Some(1) {
        return Err("Unsupported solution contract version; expected 1".into());
    }
    let name = object["name"]
        .as_str()
        .filter(|name| !py_strip(name).is_empty())
        .ok_or_else(|| "Expected a non-blank solution name".to_string())?;
    let readers_value = object["readers"]
        .as_array()
        .ok_or_else(|| "Expected an array of non-blank reader identities".to_string())?;
    let mut readers = HashSet::new();
    for reader in readers_value {
        let reader = reader
            .as_str()
            .filter(|reader| !py_strip(reader).is_empty())
            .ok_or_else(|| "Expected an array of non-blank reader identities".to_string())?;
        readers.insert(reader.to_string());
    }
    let root = resolved
        .parent()
        .expect("configuration file has a parent")
        .to_path_buf();
    let snapshot = object["events"]
        .as_str()
        .filter(|snapshot| !py_strip(snapshot).is_empty())
        .ok_or_else(|| "Expected a relative snapshot path".to_string())?;
    let journal = confined(&root, &resolved, Path::new(snapshot))?;
    let storage = object["storage"]
        .as_str()
        .ok_or_else(|| "Invalid storage path".to_string())?;
    let storage = confined(&root, &resolved, Path::new(storage))?;
    if storage == journal {
        return Err("Storage must be separate from the journal".into());
    }
    Ok(Loaded {
        name: name.to_string(),
        root,
        config: resolved,
        journal,
        storage,
        readers,
        mode: object["mode"].clone(),
        scope: object["scope"].clone(),
        operators: object["operators"].clone(),
        custodians: object["custodians"].clone(),
        destinations: object["destinations"].clone(),
        targets: object["targets"].clone(),
        limits: object["limits"].clone(),
        integration_policy: object
            .get("integration_policy")
            .cloned()
            .unwrap_or(serde_json::Value::Null),
    })
}

/// The semantic policy checks the CLI runs after the access decision.
pub fn check_policy(loaded: Loaded) -> Result<Solution, String> {
    if loaded.mode.as_str() != Some(MODE) {
        return Err("Invalid solution scope or operators".into());
    }
    let scope = loaded
        .scope
        .as_str()
        .filter(|scope| is_identifier(scope))
        .ok_or_else(|| "Invalid solution scope or operators".to_string())?
        .to_string();
    if !is_text(&loaded.name, 200) {
        return Err("Invalid solution scope or operators".into());
    }
    let object = loaded
        .operators
        .as_object()
        .ok_or_else(|| "Invalid solution scope or operators".to_string())?;
    let mut operators = Vec::new();
    for (user, role) in object {
        let role = role
            .as_str()
            .filter(|role| *role == "ingester" || *role == "custodian")
            .ok_or_else(|| "Invalid operator role".to_string())?;
        if !loaded.readers.contains(user) {
            return Err("Invalid operator role".into());
        }
        operators.push((user.clone(), role.to_string()));
    }
    let object = loaded
        .custodians
        .as_object()
        .ok_or_else(|| "Invalid custodian credential".to_string())?;
    let mut custodians = Vec::new();
    for (user, credential) in object {
        let Some(credential) = valid_credential(credential) else {
            return Err("Invalid custodian credential".into());
        };
        if !loaded.readers.contains(user) {
            return Err("Invalid custodian credential".into());
        }
        custodians.push((user.clone(), credential));
    }
    let array = loaded
        .destinations
        .as_array()
        .ok_or_else(|| "Invalid destinations".to_string())?;
    if array.is_empty() {
        return Err("Invalid destinations".into());
    }
    let mut destinations = Vec::new();
    for destination in array {
        let destination = destination
            .as_str()
            .filter(|destination| is_destination(destination))
            .ok_or_else(|| "Invalid destinations".to_string())?;
        if destinations.contains(&destination.to_string()) {
            return Err("Invalid destinations".into());
        }
        destinations.push(destination.to_string());
    }
    let array = loaded
        .targets
        .as_array()
        .ok_or_else(|| "Invalid targets".to_string())?;
    let mut targets = Vec::new();
    for target in array {
        let target = target
            .as_str()
            .filter(|target| is_target(target))
            .ok_or_else(|| "Invalid targets".to_string())?;
        if targets.contains(&target.to_string()) {
            return Err("Invalid targets".into());
        }
        targets.push(target.to_string());
    }
    let limits_value = loaded
        .limits
        .as_object()
        .filter(|limits| limits.len() == 2)
        .ok_or_else(|| "Invalid limits".to_string())?;
    // Python `type(x) is int`: JSON booleans are not integers.
    let limit = |key: &str, bound: u64| -> Result<u64, String> {
        let value = limits_value
            .get(key)
            .and_then(serde_json::Value::as_u64)
            .filter(|value| (1..=bound).contains(value))
            .ok_or_else(|| "Invalid limits".to_string())?;
        Ok(value)
    };
    let limits = Limits {
        max_chunks: limit("max_chunks", crate::ingest::MAX_CHUNKS_LIMIT)?,
        max_chunk_bytes: limit("max_chunk_bytes", crate::ingest::MAX_CHUNK_BYTES_LIMIT)?,
    };
    let integration_policy = match &loaded.integration_policy {
        serde_json::Value::Null => None,
        value => Some(
            value
                .as_str()
                .filter(|policy| is_text(policy, 200))
                .ok_or_else(|| "Invalid integration policy".to_string())?
                .to_string(),
        ),
    };
    Ok(Solution {
        name: loaded.name,
        scope,
        root: loaded.root,
        config: loaded.config,
        journal: loaded.journal,
        storage: loaded.storage,
        readers: loaded.readers,
        operators,
        custodians,
        destinations,
        targets,
        limits,
        integration_policy,
    })
}

#[cfg(test)]
mod tests {
    use super::{check_policy, load};
    use std::path::PathBuf;

    fn temp_dir(name: &str) -> PathBuf {
        let dir = std::env::temp_dir().join(format!(
            "mn-ingestion-config-{}-{}",
            std::process::id(),
            name
        ));
        let _ = std::fs::remove_dir_all(&dir);
        std::fs::create_dir_all(&dir).unwrap();
        dir
    }

    const SALT: &str = "00000000000000000000000000000000";

    fn config(custodian_entry: &str) -> String {
        format!(
            r#"{{"version": 1, "name": "Workshop", "mode": "synthetic-test-only", "scope": "synthetic-workshop", "readers": ["reader"], "operators": {{"reader": "custodian"}}, "custodians": {{{custodian_entry}}}, "destinations": ["imports/2026"], "targets": ["https://synthetic.example/imports"], "limits": {{"max_chunks": 4, "max_chunk_bytes": 64}}, "storage": "storage", "events": "ingestion-events.json"}}"#
        )
    }

    #[test]
    fn loads_a_valid_solution() {
        let dir = temp_dir("valid");
        let path = dir.join("ingestion.json");
        std::fs::write(
            &path,
            config(&format!(
                r#""reader": {{"salt": "{SALT}", "verifier": "{}"}}"#,
                "0".repeat(128)
            )),
        )
        .unwrap();
        let solution = check_policy(load(&path).unwrap()).unwrap();
        assert_eq!(solution.name, "Workshop");
        assert_eq!(solution.journal, dir.join("ingestion-events.json"));
        assert_eq!(solution.storage, dir.join("storage"));
        assert_eq!(solution.limits.max_chunks, 4);
        assert_eq!(solution.integration_policy, None);
        std::fs::remove_dir_all(dir).unwrap();
    }

    #[test]
    fn refuses_invalid_configurations() {
        let valid = config(&format!(
            r#""reader": {{"salt": "{SALT}", "verifier": "{}"}}"#,
            "0".repeat(128)
        ));
        let invalid = vec![
            valid.replace(r#""version": 1"#, r#""version": true"#),
            valid.replace(r#""mode": "synthetic-test-only", "#, ""),
            valid.replace(
                r#""scope": "synthetic-workshop""#,
                r#""scope": "Bad Scope""#,
            ),
            valid.replace(
                r#""events": "ingestion-events.json""#,
                r#""events": "../outside.json""#,
            ),
            valid.replace(
                r#""storage": "storage""#,
                r#""storage": "ingestion-events.json""#,
            ),
            valid.replace(r#""storage": "storage""#, r#""storage": "../storage""#),
            valid.replace(
                r#""operators": {"reader": "custodian"}"#,
                r#""operators": {"reader": "admin"}"#,
            ),
            valid.replace(
                r#""operators": {"reader": "custodian"}"#,
                r#""operators": {"stranger": "custodian"}"#,
            ),
            valid.replace(
                r#""destinations": ["imports/2026"]"#,
                r#""destinations": []"#,
            ),
            valid.replace(
                r#""destinations": ["imports/2026"]"#,
                r#""destinations": ["imports/2026", "imports/2026"]"#,
            ),
            valid.replace(
                r#""destinations": ["imports/2026"]"#,
                r#""destinations": ["../escape"]"#,
            ),
            valid.replace(
                r#""destinations": ["imports/2026"]"#,
                r#""destinations": ["clients/x"]"#,
            ),
            valid.replace(
                r#""targets": ["https://synthetic.example/imports"]"#,
                r#""targets": ["ftp://synthetic.example"]"#,
            ),
            valid.replace(
                r#""limits": {"max_chunks": 4, "max_chunk_bytes": 64}"#,
                r#""limits": {"max_chunks": 0, "max_chunk_bytes": 64}"#,
            ),
            valid.replace(
                r#""limits": {"max_chunks": 4, "max_chunk_bytes": 64}"#,
                r#""limits": {"max_chunks": 4.5, "max_chunk_bytes": 64}"#,
            ),
            valid.replace(r#""custodians": {"#, r#""extra": 1, "custodians": {"#),
            valid.replace(&format!(r#""salt": "{SALT}""#), r#""salt": "00""#),
            valid.replace(r#""reader": {"#, r#""stranger": {"#),
        ];
        for (index, contents) in invalid.into_iter().enumerate() {
            let dir = temp_dir(&format!("invalid-{index}"));
            let path = dir.join("ingestion.json");
            std::fs::write(&path, &contents).unwrap();
            let result = load(&path).and_then(check_policy);
            assert!(result.is_err(), "case {index} accepted: {contents}");
            std::fs::remove_dir_all(dir).unwrap();
        }
    }

    #[test]
    fn storage_escape_by_symlink_is_refused() {
        let dir = temp_dir("escape");
        let outside = dir.join("outside");
        std::fs::create_dir_all(&outside).unwrap();
        let solution_dir = dir.join("solution");
        std::fs::create_dir_all(&solution_dir).unwrap();
        std::fs::write(solution_dir.join("ingestion-events.json"), "[]").unwrap();
        std::os::unix::fs::symlink(&outside, solution_dir.join("storage")).unwrap();
        let path = solution_dir.join("ingestion.json");
        std::fs::write(&path, config("")).unwrap();
        assert!(load(&path).is_err());
        std::fs::remove_dir_all(dir).unwrap();
    }
}
