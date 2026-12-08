//! Solution configuration for the partner intake workspace: the version 1
//! access contract plus `mode`, `scope`, `operators`, `organizations` and
//! the local `storage` directory. Mirrors `auditlog.load_solution(config,
//! "events", "mode", "scope", "operators", "organizations", "storage")` and
//! the semantic checks the sibling write blocks run. One error class: every
//! violation is the CLI's `invalid_solution` (exit 2).

use std::collections::HashSet;
use std::path::{Component, Path, PathBuf};

use mn_core::json::check_unique_keys;
use mn_core::solution::{py_strip, resolve_lenient};

use crate::intake::{is_identifier, is_text, MODE};

/// A validated operator credential: 16 raw salt bytes and 64 raw scrypt
/// verifier bytes (`local_auth.valid_verifier` shape, hex-decoded).
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Credential {
    pub salt: [u8; 16],
    pub verifier: [u8; 64],
}

/// One configured partner organization: its source allowlist and the number
/// of intake items it may keep stored at once.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Organization {
    pub sources: Vec<String>,
    pub capacity: u64,
}

#[derive(Debug)]
pub struct Solution {
    pub name: String,
    pub scope: String,
    pub journal: PathBuf,
    pub storage: PathBuf,
    pub readers: HashSet<String>,
    /// Ordered like the Python dict: validation and lookup order are stable.
    pub operators: Vec<(String, Credential)>,
    pub organizations: Vec<(String, Organization)>,
}

impl Solution {
    pub fn organization(&self, key: &str) -> Option<&Organization> {
        self.organizations
            .iter()
            .find(|(existing, _)| existing == key)
            .map(|(_, row)| row)
    }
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

fn valid_organization(value: &serde_json::Value) -> Option<Organization> {
    let object = value.as_object()?;
    let keys: HashSet<&str> = object.keys().map(String::as_str).collect();
    if keys != ["sources", "capacity"].into_iter().collect() {
        return None;
    }
    let sources_value = object.get("sources")?.as_array()?;
    if sources_value.is_empty() || sources_value.len() > 64 {
        return None;
    }
    let mut sources = Vec::with_capacity(sources_value.len());
    for source in sources_value {
        let source = source.as_str().filter(|source| is_identifier(source))?;
        if sources.iter().any(|existing: &String| existing == source) {
            return None;
        }
        sources.push(source.to_string());
    }
    // JSON integer in 1..=1_000_000 exactly: booleans, floats and strings
    // are refused (`as_u64` is None for them).
    let capacity = object.get("capacity")?.as_u64()?;
    if !(1..=1_000_000).contains(&capacity) {
        return None;
    }
    Some(Organization { sources, capacity })
}

/// A solution-local relative path that stays inside the solution directory,
/// distinct from the configuration and from every other declared path.
fn confined_path(
    root: &Path,
    resolved_config: &Path,
    value: &serde_json::Value,
    taken: &[&Path],
) -> Result<PathBuf, String> {
    let relative = value
        .as_str()
        .filter(|path| !py_strip(path).is_empty())
        .ok_or_else(|| "Expected a relative solution-local path".to_string())?;
    let relative = Path::new(relative);
    if relative.is_absolute()
        || relative
            .components()
            .any(|part| part == Component::ParentDir)
    {
        return Err("Solution paths must stay in the solution directory".into());
    }
    let joined = root.join(relative);
    let resolved = match std::fs::canonicalize(&joined) {
        Ok(resolved) => resolved,
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => resolve_lenient(&joined)
            .map_err(|_| "Cannot resolve solution storage path".to_string())?,
        Err(_) => return Err("Cannot resolve solution storage path".into()),
    };
    if resolved == root || resolved == resolved_config || !resolved.starts_with(root) {
        return Err(
            "Solution paths must be separate from the configuration and inside its directory"
                .into(),
        );
    }
    if taken.iter().any(|existing| *existing == resolved) {
        return Err("Solution paths must be distinct".into());
    }
    Ok(resolved)
}

/// Structural load: config fields, reader identities, journal and storage
/// path confinement. The policy fields (`mode`, `scope`, name text, operator
/// credentials, organizations) are checked by [`check_policy`] — in the CLI
/// that happens after the access decision, exactly like the sibling blocks.
pub struct Loaded {
    pub name: String,
    pub journal: PathBuf,
    pub storage: PathBuf,
    pub readers: HashSet<String>,
    pub mode: serde_json::Value,
    pub scope: serde_json::Value,
    pub operators: serde_json::Value,
    pub organizations: serde_json::Value,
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
        "organizations",
        "storage",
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
    let root = resolved
        .parent()
        .expect("configuration file has a parent")
        .to_path_buf();
    let journal = confined_path(&root, &resolved, &object["events"], &[])?;
    let storage = confined_path(&root, &resolved, &object["storage"], &[&journal])?;
    Ok(Loaded {
        name: name.to_string(),
        journal,
        storage,
        readers,
        mode: object["mode"].clone(),
        scope: object["scope"].clone(),
        operators: object["operators"].clone(),
        organizations: object["organizations"].clone(),
    })
}

/// The semantic policy checks the CLI runs after the access decision.
pub fn check_policy(loaded: Loaded) -> Result<Solution, String> {
    if loaded.mode.as_str() != Some(MODE) {
        return Err("Invalid solution scope or grants".into());
    }
    let scope = loaded
        .scope
        .as_str()
        .filter(|scope| is_identifier(scope))
        .ok_or_else(|| "Invalid solution scope or grants".to_string())?
        .to_string();
    if !is_text(&loaded.name, 200) {
        return Err("Invalid solution scope or grants".into());
    }
    let object = loaded
        .operators
        .as_object()
        .ok_or_else(|| "Invalid operator credential".to_string())?;
    let mut operators = Vec::new();
    for (user, credential) in object {
        let Some(credential) = valid_credential(credential) else {
            return Err("Invalid operator credential".into());
        };
        if !loaded.readers.contains(user) {
            return Err("Invalid operator credential".into());
        }
        operators.push((user.clone(), credential));
    }
    let object = loaded
        .organizations
        .as_object()
        .filter(|organizations| !organizations.is_empty())
        .ok_or_else(|| "Invalid partner organizations".to_string())?;
    let mut organizations = Vec::new();
    for (key, value) in object {
        if !is_identifier(key) {
            return Err("Invalid partner organizations".into());
        }
        let Some(organization) = valid_organization(value) else {
            return Err("Invalid partner organizations".into());
        };
        organizations.push((key.clone(), organization));
    }
    Ok(Solution {
        name: loaded.name,
        scope,
        journal: loaded.journal,
        storage: loaded.storage,
        readers: loaded.readers,
        operators,
        organizations,
    })
}

#[cfg(test)]
mod tests {
    use super::{check_policy, load};
    use std::path::PathBuf;

    fn temp_dir(name: &str) -> PathBuf {
        let dir = std::env::temp_dir().join(format!(
            "mn-partner-intake-config-{}-{}",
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

    fn config(operator_entry: &str) -> String {
        format!(
            r#"{{"version": 1, "name": "Workshop", "mode": "synthetic-test-only", "scope": "synthetic-workshop", "readers": ["reader"], "operators": {{{operator_entry}}}, "organizations": {{"org-a": {{"sources": ["studio"], "capacity": 3}}}}, "events": "partner-intake-events.json", "storage": "partner-intake-storage"}}"#
        )
    }

    fn valid() -> String {
        config(&format!(
            r#""reader": {{"salt": "{SALT}", "verifier": "{}"}}"#,
            verifier()
        ))
    }

    #[test]
    fn loads_a_valid_solution_with_operators_and_organizations() {
        let dir = temp_dir("valid");
        let path = dir.join("partner-intake.json");
        std::fs::write(&path, valid()).unwrap();
        let solution = check_policy(load(&path).unwrap()).unwrap();
        assert_eq!(solution.name, "Workshop");
        assert_eq!(solution.journal, dir.join("partner-intake-events.json"));
        assert_eq!(solution.storage, dir.join("partner-intake-storage"));
        assert!(solution.readers.contains("reader"));
        assert_eq!(solution.operators.len(), 1);
        let organization = solution.organization("org-a").unwrap();
        assert_eq!(organization.sources, vec!["studio".to_string()]);
        assert_eq!(organization.capacity, 3);
        // Missing journal and storage paths are fine until an authorized use.
        assert!(!solution.journal.exists());
        assert!(!solution.storage.exists());
        std::fs::remove_dir_all(dir).unwrap();
    }

    #[test]
    fn refuses_invalid_configurations() {
        let invalid = vec![
            valid().replace(r#""version": 1"#, r#""version": "1""#),
            valid().replace(r#""version": 1"#, r#""version": 1.0"#),
            valid().replace(r#""mode": "synthetic-test-only", "#, ""),
            valid().replace(
                r#""scope": "synthetic-workshop""#,
                r#""scope": "Bad Scope""#,
            ),
            valid().replace(r#""name": "Workshop""#, r#""name": "  ""#),
            valid().replace(
                r#""events": "partner-intake-events.json""#,
                r#""events": "../outside.json""#,
            ),
            valid().replace(
                r#""storage": "partner-intake-storage""#,
                r#""storage": "partner-intake-events.json""#,
            ),
            valid().replace(r#""operators": {"#, r#""extra": 1, "operators": {"#),
            valid().replace(&format!(r#""salt": "{SALT}""#), r#""salt": "00""#),
            valid().replace(
                &format!(r#""verifier": "{}""#, verifier()),
                r#""verifier": "FF00""#,
            ),
            valid().replace(r#""reader": {"#, r#""stranger": {"#),
            valid().replace(r#""sources": ["studio"]"#, r#""sources": []"#),
            valid().replace(r#""sources": ["studio"]"#, r#""sources": ["Studio"]"#),
            valid().replace(
                r#""sources": ["studio"]"#,
                r#""sources": ["studio", "studio"]"#,
            ),
            valid().replace(r#""capacity": 3"#, r#""capacity": 0"#),
            valid().replace(r#""capacity": 3"#, r#""capacity": "3""#),
            valid().replace(r#""capacity": 3"#, r#""capacity": 3.0"#),
            valid().replace(r#""org-a": {"#, r#""Org-A": {"#),
            valid().replace(
                r#""organizations": {"org-a""#,
                r#""organizations": {"org-a": 1, "org-b""#,
            ),
        ];
        for (index, contents) in invalid.into_iter().enumerate() {
            let dir = temp_dir(&format!("invalid-{index}"));
            let path = dir.join("partner-intake.json");
            std::fs::write(&path, &contents).unwrap();
            let result = load(&path).and_then(check_policy);
            assert!(result.is_err(), "case {index} accepted: {contents}");
            std::fs::remove_dir_all(dir).unwrap();
        }
    }

    #[test]
    fn refuses_empty_organizations() {
        let dir = temp_dir("empty-orgs");
        let path = dir.join("partner-intake.json");
        std::fs::write(
            &path,
            valid().replace(
                r#""organizations": {"org-a": {"sources": ["studio"], "capacity": 3}}"#,
                r#""organizations": {}"#,
            ),
        )
        .unwrap();
        assert!(load(&path).and_then(check_policy).is_err());
        std::fs::remove_dir_all(dir).unwrap();
    }
}
