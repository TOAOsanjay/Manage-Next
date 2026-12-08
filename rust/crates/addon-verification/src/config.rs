//! Solution configuration for the verification register: the version 1
//! access contract plus `mode`, `scope` and `reviewers`. Mirrors
//! `auditlog.load_solution(config, "events", "mode", "scope", "reviewers")`
//! and the semantic checks in `verification.py::_run`. One error class:
//! every violation is the CLI's `invalid_solution` (exit 2).

use std::collections::HashSet;
use std::path::{Component, Path, PathBuf};

use mn_core::json::check_unique_keys;
use mn_core::solution::py_strip;

use crate::register::{is_identifier, is_text, MODE};

/// A validated reviewer credential: 16 raw salt bytes and 64 raw scrypt
/// verifier bytes (`local_auth.valid_verifier` shape, hex-decoded).
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Credential {
    pub salt: [u8; 16],
    pub verifier: [u8; 64],
}

#[derive(Debug)]
pub struct Solution {
    pub name: String,
    pub scope: String,
    pub journal: PathBuf,
    pub readers: HashSet<String>,
    /// Ordered like the Python dict: validation and lookup order are stable.
    pub reviewers: Vec<(String, Credential)>,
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

/// Structural load: config fields, reader identities and journal path
/// confinement. The policy fields (`mode`, `scope`, name text, reviewer
/// credentials) are checked by [`check_policy`] — in the CLI that happens
/// after the access decision, exactly like the Python block.
pub struct Loaded {
    pub name: String,
    pub journal: PathBuf,
    pub readers: HashSet<String>,
    pub mode: serde_json::Value,
    pub scope: serde_json::Value,
    pub reviewers: serde_json::Value,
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
        "reviewers",
    ]
    .into_iter()
    .collect();
    let keys: HashSet<&str> = object.keys().map(String::as_str).collect();
    if keys != required {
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
    let snapshot = object["events"]
        .as_str()
        .filter(|snapshot| !py_strip(snapshot).is_empty())
        .ok_or_else(|| "Expected a relative snapshot path".to_string())?;
    let relative = Path::new(snapshot);
    if relative.is_absolute()
        || relative
            .components()
            .any(|part| part == Component::ParentDir)
    {
        return Err("Snapshot path must stay in the solution directory".into());
    }
    let root = resolved
        .parent()
        .expect("configuration file has a parent")
        .to_path_buf();
    let joined = root.join(relative);
    let journal = match std::fs::canonicalize(&joined) {
        Ok(journal) => journal,
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => resolve_lenient(&joined)
            .map_err(|_| "Cannot resolve solution storage path".to_string())?,
        Err(_) => return Err("Cannot resolve solution storage path".into()),
    };
    if journal == root || journal == resolved || !journal.starts_with(&root) {
        return Err(
            "Snapshot must be separate from the configuration and inside its directory".into(),
        );
    }
    Ok(Loaded {
        name: name.to_string(),
        journal,
        readers,
        mode: object["mode"].clone(),
        scope: object["scope"].clone(),
        reviewers: object["reviewers"].clone(),
    })
}

/// The semantic policy checks the CLI runs after the access decision.
pub fn check_policy(loaded: Loaded) -> Result<Solution, String> {
    if loaded.mode.as_str() != Some(MODE) {
        return Err("Invalid solution scope or reviewers".into());
    }
    let scope = loaded
        .scope
        .as_str()
        .filter(|scope| is_identifier(scope))
        .ok_or_else(|| "Invalid solution scope or reviewers".to_string())?
        .to_string();
    if !is_text(&loaded.name, 200) {
        return Err("Invalid solution scope or reviewers".into());
    }
    let object = loaded
        .reviewers
        .as_object()
        .ok_or_else(|| "Invalid solution scope or reviewers".to_string())?;
    let mut reviewers = Vec::new();
    for (user, credential) in object {
        let Some(credential) = valid_credential(credential) else {
            return Err("Invalid reviewer credential".into());
        };
        if !loaded.readers.contains(user) {
            return Err("Invalid reviewer credential".into());
        }
        reviewers.push((user.clone(), credential));
    }
    Ok(Solution {
        name: loaded.name,
        scope,
        journal: loaded.journal,
        readers: loaded.readers,
        reviewers,
    })
}

#[cfg(test)]
mod tests {
    use super::{check_policy, load};
    use std::path::PathBuf;

    fn temp_dir(name: &str) -> PathBuf {
        let dir = std::env::temp_dir().join(format!(
            "mn-verification-config-{}-{}",
            std::process::id(),
            name
        ));
        let _ = std::fs::remove_dir_all(&dir);
        std::fs::create_dir_all(&dir).unwrap();
        dir
    }

    const SALT: &str = "00000000000000000000000000000000";

    fn verifier() -> String {
        "0".repeat(128)
    }

    fn config(reviewer_entry: &str) -> String {
        format!(
            r#"{{"version": 1, "name": "Workshop", "mode": "synthetic-test-only", "scope": "synthetic-workshop", "readers": ["reader"], "reviewers": {{{reviewer_entry}}}, "events": "verification-events.json"}}"#
        )
    }

    #[test]
    fn loads_a_valid_solution_with_reviewers() {
        let dir = temp_dir("valid");
        let path = dir.join("verification.json");
        std::fs::write(
            &path,
            config(&format!(
                r#""reader": {{"salt": "{SALT}", "verifier": "{}"}}"#,
                verifier()
            )),
        )
        .unwrap();
        let solution = check_policy(load(&path).unwrap()).unwrap();
        assert_eq!(solution.name, "Workshop");
        assert_eq!(solution.journal, dir.join("verification-events.json"));
        assert!(solution.readers.contains("reader"));
        assert_eq!(solution.reviewers.len(), 1);
        // A missing journal file is fine until an authorized read.
        assert!(!solution.journal.exists());
        std::fs::remove_dir_all(dir).unwrap();
    }

    #[test]
    fn refuses_invalid_configurations() {
        let valid = config(&format!(
            r#""reader": {{"salt": "{SALT}", "verifier": "{}"}}"#,
            verifier()
        ));
        let invalid = vec![
            valid.replace(r#""version": 1"#, r#""version": "1""#),
            valid.replace(r#""version": 1"#, r#""version": 1.0"#),
            valid.replace(r#""mode": "synthetic-test-only", "#, ""),
            valid.replace(r#""scope": "synthetic-workshop""#, r#""scope": "Bad Scope""#),
            valid.replace(r#""name": "Workshop""#, r#""name": "x".repeat(0)"#),
            valid.replace(r#""events": "verification-events.json""#, r#""events": "../outside.json""#),
            valid.replace(r#""events": "verification-events.json""#, r#""events": "verification.json""#),
            valid.replace(r#""reviewers": {"#, r#""extra": 1, "reviewers": {"#),
            valid.replace(&format!(r#""salt": "{SALT}""#), r#""salt": "00""#),
            valid.replace(&format!(r#""verifier": "{}""#, verifier()), r#""verifier": "FF00""#),
            valid.replace(r#""reader": {"#, r#""stranger": {"#),
            valid.replace(&format!(r#""verifier": "{}""#, verifier()), r#""verifier": "z00000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000""#),
        ];
        for (index, contents) in invalid.into_iter().enumerate() {
            let dir = temp_dir(&format!("invalid-{index}"));
            let path = dir.join("verification.json");
            std::fs::write(&path, &contents).unwrap();
            let result = load(&path).and_then(check_policy);
            assert!(result.is_err(), "case {index} accepted: {contents}");
            std::fs::remove_dir_all(dir).unwrap();
        }
    }

    #[test]
    fn journal_path_must_stay_inside_the_solution_directory() {
        let dir = temp_dir("escape");
        let sibling = dir.join("other.json");
        std::fs::write(&sibling, "[]").unwrap();
        let solution_dir = dir.join("solution");
        std::fs::create_dir_all(&solution_dir).unwrap();
        let path = solution_dir.join("verification.json");
        std::fs::write(&path, config("")).unwrap();
        std::fs::write(solution_dir.join("verification-events.json"), "[]").unwrap();
        std::os::unix::fs::symlink(&sibling, solution_dir.join("outside.json")).unwrap();
        let escaping = config("").replace(
            r#""events": "verification-events.json""#,
            r#""events": "outside.json""#,
        );
        std::fs::write(&path, &escaping).unwrap();
        assert!(load(&path).is_err());
        std::fs::remove_dir_all(dir).unwrap();
    }
}
