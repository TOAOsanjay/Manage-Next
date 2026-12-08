//! Solution configuration v1 for the disclosure block: the exact 16-field
//! set, duplicate-key refusal, path confinement and the deep grant,
//! credential and key-map validation — mirroring `disclosure.py`'s use of
//! `auditlog.load_solution` plus its block-level checks.

use std::collections::{HashMap, HashSet};
use std::path::{Component, Path, PathBuf};

use serde_json::Value;

use crate::journal::{read_json_file, resolve_lenient, ReadError};
use crate::text::{is_id, is_text};

pub const MODE: &str = "synthetic-test-only";
pub const KEY_PURPOSES: [&str; 3] = ["custody", "verification", "artifact"];

const REQUIRED: [&str; 16] = [
    "version",
    "name",
    "events",
    "readers",
    "mode",
    "scope",
    "editors",
    "decryptors",
    "publishers",
    "control_owner",
    "credentials",
    "keys",
    "responses",
    "reports",
    "artifact",
    "valid_days",
];

const OPTIONS: [&str; 12] = [
    "mode",
    "scope",
    "editors",
    "decryptors",
    "publishers",
    "control_owner",
    "credentials",
    "keys",
    "responses",
    "reports",
    "artifact",
    "valid_days",
];

#[derive(Debug)]
pub struct Credential {
    pub salt: Vec<u8>,
    pub verifier: Vec<u8>,
}

/// Python `local_auth.valid_verifier`: exactly {salt: 32 hex, verifier: 128 hex}.
fn valid_verifier(value: &Value) -> Option<Credential> {
    let object = value.as_object()?;
    if object.len() != 2 {
        return None;
    }
    let salt = object.get("salt")?.as_str()?;
    let verifier = object.get("verifier")?.as_str()?;
    if salt.len() != 32 || verifier.len() != 128 {
        return None;
    }
    if !salt
        .bytes()
        .all(|b| b.is_ascii_hexdigit() && !b.is_ascii_uppercase())
        || !verifier
            .bytes()
            .all(|b| b.is_ascii_hexdigit() && !b.is_ascii_uppercase())
    {
        return None;
    }
    Some(Credential {
        salt: crate::crypto::from_hex(salt)?,
        verifier: crate::crypto::from_hex(verifier)?,
    })
}

/// The `load_solution` stage: field set, version, name, readers and the
/// events path confinement. Errors here (and any unreadable configuration)
/// are configuration errors — exit 2 before any identity check.
pub struct Raw {
    pub root: PathBuf,
    pub config_path: PathBuf,
    pub name: String,
    pub journal: PathBuf,
    pub options: HashMap<String, Value>,
    pub readers: HashSet<String>,
}

pub fn load_raw(solution: &Path) -> Result<Raw, ()> {
    let config_path = std::fs::canonicalize(solution).map_err(|_| ())?;
    let raw = match read_json_file(&config_path) {
        Ok(value) => value,
        Err(ReadError::NotFound) => return Err(()),
        Err(ReadError::Other) => return Err(()),
    };
    let object = raw.as_object().ok_or(())?;
    if object.len() != REQUIRED.len() || !REQUIRED.iter().all(|field| object.contains_key(*field)) {
        return Err(());
    }
    let version = object.get("version").ok_or(())?;
    if version.as_i64() != Some(1) || !version.is_i64() {
        return Err(());
    }
    let name = object.get("name").and_then(Value::as_str).ok_or(())?;
    if mn_core::solution::py_strip(name).is_empty() {
        return Err(());
    }
    let readers_value = object.get("readers").and_then(Value::as_array).ok_or(())?;
    let mut readers = HashSet::new();
    for reader in readers_value {
        let reader = reader.as_str().ok_or(())?;
        if mn_core::solution::py_strip(reader).is_empty() {
            return Err(());
        }
        readers.insert(reader.to_string());
    }
    let events = object.get("events").and_then(Value::as_str).ok_or(())?;
    if mn_core::solution::py_strip(events).is_empty() {
        return Err(());
    }
    let relative = Path::new(events);
    if relative.is_absolute()
        || relative
            .components()
            .any(|part| part == Component::ParentDir)
    {
        return Err(());
    }
    let root = config_path.parent().ok_or(())?.to_path_buf();
    let joined = root.join(relative);
    let journal = match std::fs::canonicalize(&joined) {
        Ok(journal) => journal,
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => {
            // A missing journal is reported on authorized reads, not at startup.
            resolve_lenient(&joined)
        }
        Err(_) => return Err(()),
    };
    if journal == root || journal == config_path || !journal.starts_with(&root) {
        return Err(());
    }
    let mut options = HashMap::new();
    for option in OPTIONS {
        options.insert(option.to_string(), object.get(option).ok_or(())?.clone());
    }
    Ok(Raw {
        root,
        config_path,
        name: name.to_string(),
        journal,
        options,
        readers,
    })
}

/// Python `_local_path`: printable relative text, no `..`, not `.` and not
/// the configuration file itself.
fn local_path(root: &Path, config_path: &Path, value: &Value) -> Result<PathBuf, ()> {
    let text = value.as_str().ok_or(())?;
    if !is_text(text, 200) {
        return Err(());
    }
    let path = Path::new(text);
    if path.is_absolute()
        || path.components().any(|part| part == Component::ParentDir)
        || path == Path::new(".")
        || Some(text) == config_path.file_name().and_then(|name| name.to_str())
    {
        return Err(());
    }
    Ok(root.join(path))
}

/// The validated block configuration (the deep-validation stage that runs
/// after the readers/denied check).
pub struct Config {
    pub root: PathBuf,
    pub config_path: PathBuf,
    pub name: String,
    pub journal: PathBuf,
    pub scope: String,
    pub readers: HashSet<String>,
    pub editors: HashSet<String>,
    pub decryptors: HashSet<String>,
    pub publishers: HashSet<String>,
    pub control_owner: String,
    pub credentials: HashMap<String, Credential>,
    pub key_paths: HashMap<String, PathBuf>,
    pub responses: PathBuf,
    pub reports: PathBuf,
    pub artifact: PathBuf,
    pub valid_days: i64,
}

fn grant_list(value: &Value, readers: &HashSet<String>) -> Result<HashSet<String>, ()> {
    let list = value.as_array().ok_or(())?;
    let mut users = HashSet::new();
    for entry in list {
        let user = entry.as_str().ok_or(())?;
        if !readers.contains(user) {
            return Err(());
        }
        users.insert(user.to_string());
    }
    Ok(users)
}

pub fn validate(raw: Raw) -> Result<Config, ()> {
    let option = |name: &str| raw.options.get(name).ok_or(()).cloned();
    if option("mode")?.as_str() != Some(MODE) {
        return Err(());
    }
    let scope = option("scope")?.as_str().ok_or(())?.to_string();
    if !is_id(&scope) || !is_text(&raw.name, 200) {
        return Err(());
    }
    let valid_days = option("valid_days")?;
    let valid_days = valid_days
        .as_i64()
        .filter(|_| valid_days.is_i64())
        .ok_or(())?;
    if valid_days < 1 {
        return Err(());
    }
    let control_owner = option("control_owner")?.as_str().ok_or(())?.to_string();
    if !raw.readers.contains(&control_owner) {
        return Err(());
    }
    let editors = grant_list(&option("editors")?, &raw.readers)?;
    let decryptors = grant_list(&option("decryptors")?, &raw.readers)?;
    let publishers = grant_list(&option("publishers")?, &raw.readers)?;
    let credentials_value = option("credentials")?;
    let credentials_object = credentials_value.as_object().ok_or(())?;
    let mut credentials = HashMap::new();
    for (user, credential) in credentials_object {
        if !raw.readers.contains(user) {
            return Err(());
        }
        credentials.insert(user.clone(), valid_verifier(credential).ok_or(())?);
    }
    for user in std::iter::once(&control_owner)
        .chain(decryptors.iter())
        .chain(publishers.iter())
    {
        if !credentials.contains_key(user) {
            return Err(());
        }
    }
    let keys_value = option("keys")?;
    let keys = keys_value.as_object().ok_or(())?;
    if keys.len() != KEY_PURPOSES.len()
        || !KEY_PURPOSES
            .iter()
            .all(|purpose| keys.contains_key(*purpose))
    {
        return Err(());
    }
    let mut key_paths = HashMap::new();
    for purpose in KEY_PURPOSES {
        let path = local_path(&raw.root, &raw.config_path, keys.get(purpose).ok_or(())?)?;
        key_paths.insert(purpose.to_string(), path);
    }
    let responses = local_path(&raw.root, &raw.config_path, &option("responses")?)?;
    let reports = local_path(&raw.root, &raw.config_path, &option("reports")?)?;
    let artifact = local_path(&raw.root, &raw.config_path, &option("artifact")?)?;
    Ok(Config {
        root: raw.root,
        config_path: raw.config_path,
        name: raw.name,
        journal: raw.journal,
        scope,
        readers: raw.readers,
        editors,
        decryptors,
        publishers,
        control_owner,
        credentials,
        key_paths,
        responses,
        reports,
        artifact,
        valid_days,
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    fn base_config(dir: &Path, edits: Value) -> PathBuf {
        let mut value = json!({
            "version": 1,
            "name": "Workshop",
            "mode": "synthetic-test-only",
            "scope": "synthetic-workshop",
            "events": "disclosure-events.json",
            "readers": ["reader"],
            "editors": ["reader"],
            "decryptors": ["reader"],
            "publishers": ["reader"],
            "control_owner": "reader",
            "credentials": {"reader": {"salt": "00".repeat(16), "verifier": "00".repeat(64)}},
            "keys": {"custody": "key-custody.json", "verification": "key-verification.json",
                      "artifact": "key-artifact.json"},
            "responses": "disclosure-responses",
            "reports": "disclosure-reports",
            "artifact": "disclosure-artifact.json",
            "valid_days": 7
        });
        if let Some(edits) = edits.as_object() {
            for (key, edit) in edits {
                value[key] = edit.clone();
            }
        }
        let path = dir.join("disclosure.json");
        std::fs::write(&path, value.to_string()).unwrap();
        std::fs::write(dir.join("disclosure-events.json"), "[]\n").unwrap();
        path
    }

    fn temp_dir(tag: &str) -> PathBuf {
        let dir = std::env::temp_dir().join(format!(
            "mn-disclosure-config-{}-{}",
            tag,
            std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .unwrap()
                .as_nanos()
        ));
        std::fs::create_dir_all(&dir).unwrap();
        dir
    }

    #[test]
    fn loads_a_valid_solution() {
        let dir = temp_dir("valid");
        let path = base_config(&dir, json!({}));
        let config = validate(load_raw(&path).unwrap()).unwrap();
        assert_eq!(config.scope, "synthetic-workshop");
        assert_eq!(config.valid_days, 7);
        assert!(config.readers.contains("reader"));
        assert_eq!(config.journal, dir.join("disclosure-events.json"));
        std::fs::remove_dir_all(&dir).unwrap();
    }

    #[test]
    fn refuses_invalid_configurations() {
        let dir = temp_dir("invalid");
        let invalid: Vec<Value> = vec![
            json!({"version": 2}),
            json!({"version": true}),
            json!({"mode": "live"}),
            json!({"scope": "Not-An-Id"}),
            json!({"name": " "}),
            json!({"valid_days": 0}),
            json!({"valid_days": true}),
            json!({"valid_days": 7.5}),
            json!({"control_owner": "outsider"}),
            json!({"editors": ["outsider"]}),
            json!({"credentials": {}}),
            json!({"credentials": {"reader": {"salt": "00".repeat(16), "verifier": "00".repeat(63)}}}),
            json!({"keys": {"custody": "key-custody.json", "verification": "key-verification.json"}}),
            json!({"events": "../outside.json"}),
            json!({"events": "disclosure.json"}),
            json!({"responses": "."}),
            json!({"reports": "/absolute/path"}),
            json!({"readers": ["reader"], "extra": 1}),
        ];
        for edits in invalid {
            let path = base_config(&dir, edits.clone());
            let result = load_raw(&path).and_then(validate);
            assert!(result.is_err(), "accepted {edits}");
        }
        // A duplicate key anywhere is refused.
        let path = base_config(&dir, json!({}));
        let raw = std::fs::read_to_string(&path).unwrap();
        std::fs::write(
            &path,
            raw.replacen("\"version\":1", "\"version\":1,\"version\":1", 1),
        )
        .unwrap();
        assert!(load_raw(&path).is_err());
        // A missing journal still loads (reported on authorized reads).
        let path = base_config(&dir, json!({}));
        std::fs::remove_file(dir.join("disclosure-events.json")).unwrap();
        assert!(load_raw(&path).is_ok());
        std::fs::remove_dir_all(&dir).unwrap();
    }
}
