//! Solution configuration for the retention block: the version-1 contract
//! (`auditlog.load_solution` semantics) extended with `mode`, `scope`,
//! `operators` and the optional approved `retention` policy, exactly like
//! `upload_recovery._project`. Any contract violation invalidates the whole
//! configuration (CLI exit 2); there are no defaults and no repairs.

use std::collections::{HashMap, HashSet};
use std::path::{Component, Path, PathBuf};

use mn_core::json::check_unique_keys;
use mn_core::solution::py_strip;

pub const MODE: &str = "synthetic-test-only";
pub const GRANT_DISPOSE: &str = "dispose";
pub const CATEGORIES: [&str; 3] = ["analytics", "communications", "financial"];

/// A display/audit-safe identity or name field: 1..=120 characters, no
/// control characters, no leading or trailing whitespace (Python `_text`).
pub fn text(value: &str) -> bool {
    !value.is_empty()
        && value.chars().count() <= 120
        && !value.chars().any(char::is_control)
        && py_strip(value) == value
}

/// A journal-recordable reason: 1..=240 characters, non-blank, printable
/// apart from newline/tab/carriage-return (Python `_reason`).
pub fn reason(value: &str) -> bool {
    !value.is_empty()
        && value.chars().count() <= 240
        && !py_strip(value).is_empty()
        && value
            .chars()
            .all(|c| (!c.is_control() && c != '\u{7f}') || c == '\n' || c == '\r' || c == '\t')
}

pub fn scope_id(value: &str) -> bool {
    let mut chars = value.chars();
    match chars.next() {
        Some(first) if first.is_ascii_lowercase() => {}
        _ => return false,
    }
    value.len() <= 48
        && value
            .chars()
            .all(|c| c.is_ascii_lowercase() || c.is_ascii_digit() || c == '-')
}

fn hex_id(value: &str) -> bool {
    value.len() == 32
        && value
            .bytes()
            .all(|b| b.is_ascii_hexdigit() && !b.is_ascii_uppercase())
}

fn lower_hex(value: &str) -> bool {
    value
        .bytes()
        .all(|b| matches!(b, b'0'..=b'9' | b'a'..=b'f'))
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Credential {
    pub salt: Vec<u8>,
    pub verifier: Vec<u8>,
}

/// `local_auth.valid_verifier`: salt is 32 lowercase hex chars, verifier 128.
pub fn valid_verifier(value: &serde_json::Value) -> Option<Credential> {
    let object = value.as_object()?;
    if object.len() != 2 {
        return None;
    }
    let salt = object.get("salt")?.as_str()?;
    let verifier = object.get("verifier")?.as_str()?;
    if salt.len() != 32 || verifier.len() != 128 || !lower_hex(salt) || !lower_hex(verifier) {
        return None;
    }
    fn decode(value: &str) -> Option<Vec<u8>> {
        (0..value.len())
            .step_by(2)
            .map(|index| u8::from_str_radix(&value[index..index + 2], 16).ok())
            .collect()
    }
    Some(Credential {
        salt: decode(salt)?,
        verifier: decode(verifier)?,
    })
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Operator {
    pub grants: Vec<String>,
    pub credential: Credential,
}

/// The approved retention policy: per-category schedules in days plus the
/// legal-hold list. The block carries no built-in periods; a policy that is
/// present but invalid invalidates the whole configuration.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Policy {
    pub days: HashMap<&'static str, i64>,
    pub holds: Vec<String>,
}

impl Policy {
    pub fn holds(&self) -> HashSet<&str> {
        self.holds.iter().map(String::as_str).collect()
    }
}

#[derive(Debug, Clone, PartialEq)]
pub struct Config {
    pub name: String,
    pub scope: String,
    pub journal: PathBuf,
    pub store: PathBuf,
    pub readers: HashSet<String>,
    pub operators: HashMap<String, Operator>,
    pub policy: Option<Policy>,
}

impl Config {
    pub fn granted(&self, actor: &str, grant: &str) -> bool {
        self.operators
            .get(actor)
            .is_some_and(|operator| operator.grants.iter().any(|item| item == grant))
    }
}

/// Resolve a relative data path beside the configuration, confined to the
/// solution directory (no `..`, no symlink escape, no self-reference).
fn sibling(resolved_config: &Path, value: &serde_json::Value) -> Option<PathBuf> {
    let relative = value.as_str()?;
    if py_strip(relative).is_empty() {
        return None;
    }
    let path = Path::new(relative);
    if path.is_absolute() || path.components().any(|part| part == Component::ParentDir) {
        return None;
    }
    let root = resolved_config.parent()?;
    let joined = root.join(path);
    let resolved = match std::fs::canonicalize(&joined) {
        Ok(resolved) => resolved,
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => {
            mn_core_solution_lenient_resolve(&joined).ok()?
        }
        Err(_) => return None,
    };
    if resolved == root || resolved == resolved_config || !resolved.starts_with(root) {
        return None;
    }
    // upload_recovery parity: journal/store live directly beside the manifest.
    if resolved.parent() != resolved_config.parent() {
        return None;
    }
    Some(resolved)
}

/// Python `Path.resolve(strict=False)` for a path whose tail may be missing.
fn mn_core_solution_lenient_resolve(path: &Path) -> std::io::Result<PathBuf> {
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

fn readers(value: &serde_json::Value) -> Option<HashSet<String>> {
    let array = value.as_array()?;
    array
        .iter()
        .map(|item| {
            let reader = item.as_str()?;
            if !text(reader) {
                return None;
            }
            Some(reader.to_string())
        })
        .collect()
}

fn operators(
    value: &serde_json::Value,
    readers: &HashSet<String>,
) -> Option<HashMap<String, Operator>> {
    let object = value.as_object()?;
    let mut operators = HashMap::new();
    for (actor, entry) in object {
        if !text(actor) || !readers.contains(actor) {
            return None;
        }
        let entry = entry.as_object()?;
        if entry.len() != 2 {
            return None;
        }
        let grants = entry
            .get("grants")?
            .as_array()?
            .iter()
            .map(|grant| grant.as_str().map(str::to_string))
            .collect::<Option<Vec<String>>>()?;
        if !grants.iter().all(|grant| grant == GRANT_DISPOSE) {
            return None;
        }
        let credential = valid_verifier(entry.get("credential")?)?;
        operators.insert(actor.clone(), Operator { grants, credential });
    }
    Some(operators)
}

fn policy(value: &serde_json::Value, scope: &str) -> Option<Policy> {
    let object = value.as_object()?;
    if object.len() != 4 || object.get("scope")?.as_str()? != scope {
        return None;
    }
    if object.get("approval")?.as_str()? != MODE {
        return None;
    }
    let schedule = object.get("schedule")?.as_object()?;
    if schedule.len() != CATEGORIES.len() {
        return None;
    }
    let mut days = HashMap::new();
    for category in CATEGORIES {
        let value = schedule.get(category)?;
        // JSON integer strictly: bools and floats are refused (Python `type(x) is int`).
        let number = value.as_i64()?;
        if number <= 0 || value.as_u64().is_none() {
            return None;
        }
        days.insert(category, number);
    }
    let holds = value_holds(object.get("holds")?)?;
    Some(Policy { days, holds })
}

fn value_holds(value: &serde_json::Value) -> Option<Vec<String>> {
    let array = value.as_array()?;
    let mut holds = Vec::new();
    let mut seen = HashSet::new();
    for item in array {
        let id = item.as_str()?;
        if !hex_id(id) || !seen.insert(id.to_string()) {
            return None;
        }
        holds.push(id.to_string());
    }
    Some(holds)
}

/// Load and validate the solution configuration. `Err(())` means the whole
/// configuration is invalid or unreadable (exit 2 / register unavailable at
/// reload time); no partial configuration is ever returned.
pub fn load(config_path: &Path) -> Result<Config, &'static str> {
    let resolved_config = std::fs::canonicalize(config_path).map_err(|_| "io")?;
    let raw = std::fs::read(&resolved_config).map_err(|_| "io")?;
    let raw_text = std::str::from_utf8(&raw).map_err(|_| "io")?;
    check_unique_keys(raw_text).map_err(|_| "io")?;
    let value: serde_json::Value = serde_json::from_str(raw_text).map_err(|_| "io")?;
    let object = value.as_object().ok_or("shape")?;

    let required: HashSet<&str> = [
        "version",
        "name",
        "journal",
        "store",
        "mode",
        "scope",
        "readers",
        "operators",
    ]
    .into_iter()
    .collect();
    let keys: HashSet<&str> = object.keys().map(String::as_str).collect();
    let mut allowed = required.clone();
    allowed.insert("retention");
    if !required.is_subset(&keys) || !keys.is_subset(&allowed) {
        return Err("invalid");
    }
    if object["version"].as_i64() != Some(1) {
        return Err("invalid");
    }
    let name = object
        .get("name")
        .and_then(serde_json::Value::as_str)
        .ok_or("shape")?;
    if !text(name) {
        return Err("invalid");
    }
    if object.get("mode").and_then(serde_json::Value::as_str) != Some(MODE) {
        return Err("invalid");
    }
    let scope = object
        .get("scope")
        .and_then(serde_json::Value::as_str)
        .ok_or("shape")?;
    if !scope_id(scope) {
        return Err("invalid");
    }
    let journal =
        sibling(&resolved_config, object.get("journal").ok_or("shape")?).ok_or("shape")?;
    let store = sibling(&resolved_config, object.get("store").ok_or("shape")?).ok_or("shape")?;
    if journal == store {
        return Err("invalid");
    }
    let readers = readers(object.get("readers").ok_or("shape")?).ok_or("shape")?;
    let operators = operators(object.get("operators").ok_or("shape")?, &readers).ok_or("shape")?;
    let policy = match object.get("retention") {
        None => None,
        Some(value) => Some(policy(value, scope).ok_or("shape")?),
    };
    Ok(Config {
        name: name.to_string(),
        scope: scope.to_string(),
        journal,
        store,
        readers,
        operators,
        policy,
    })
}

#[cfg(test)]
mod tests {
    use super::{load, reason, scope_id, text, valid_verifier};
    use std::path::Path;

    const CREDENTIAL: &str = r#"{"salt": "00112233445566778899aabbccddeeff",
        "verifier": "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"}"#;

    fn solution(dir: &Path, overrides: &[(&str, serde_json::Value)]) -> std::path::PathBuf {
        let mut value = serde_json::json!({
            "version": 1,
            "name": "Workshop",
            "journal": "retention-journal.json",
            "store": "retention-store.json",
            "mode": "synthetic-test-only",
            "scope": "workshop",
            "readers": ["keeper"],
            "operators": {"keeper": {"grants": ["dispose"], "credential": serde_json::Value::Null}}
        });
        let credential: serde_json::Value = serde_json::from_str(CREDENTIAL).unwrap();
        value["operators"]["keeper"]["credential"] = credential;
        for (pointer, replacement) in overrides {
            let (parent_path, key) = pointer.rsplit_once('/').expect("pointer has a parent");
            let parent = if parent_path.is_empty() {
                &mut value
            } else {
                value
                    .pointer_mut(parent_path)
                    .expect("override parent exists")
            };
            let object = parent
                .as_object_mut()
                .expect("override parent is an object");
            if replacement.is_null() {
                object.remove(key);
            } else {
                object.insert(key.to_string(), replacement.clone());
            }
        }
        let config = dir.join("data-retention.json");
        std::fs::write(&config, serde_json::to_string_pretty(&value).unwrap()).unwrap();
        config
    }

    fn temp(name: &str) -> std::path::PathBuf {
        let dir =
            std::env::temp_dir().join(format!("mn-retention-config-{name}-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&dir);
        std::fs::create_dir_all(&dir).unwrap();
        dir
    }

    #[test]
    fn loads_the_full_contract() {
        let dir = temp("valid");
        let config = solution(&dir, &[]);
        let loaded = load(&config).unwrap();
        assert_eq!(loaded.scope, "workshop");
        assert!(loaded.granted("keeper", "dispose"));
        assert!(!loaded.granted("keeper", "recover"));
        assert!(loaded.policy.is_none());
        std::fs::remove_dir_all(&dir).unwrap();
    }

    #[test]
    fn accepts_a_valid_policy_and_refuses_every_defect() {
        let dir = temp("policy");
        let approved = serde_json::json!({
            "scope": "workshop", "approval": "synthetic-test-only",
            "schedule": {"analytics": 30, "communications": 60, "financial": 90},
            "holds": []
        });
        let config = solution(&dir, &[("/retention", approved.clone())]);
        let loaded = load(&config).unwrap();
        assert_eq!(loaded.policy.unwrap().days["financial"], 90);

        let defects = vec![
            serde_json::json!({"scope": "library", "approval": "synthetic-test-only",
                "schedule": {"analytics": 30, "communications": 60, "financial": 90}, "holds": []}),
            serde_json::json!({"scope": "workshop", "approval": "production",
                "schedule": {"analytics": 30, "communications": 60, "financial": 90}, "holds": []}),
            serde_json::json!({"scope": "workshop", "approval": "synthetic-test-only",
                "schedule": {"analytics": 30, "communications": 60}, "holds": []}),
            serde_json::json!({"scope": "workshop", "approval": "synthetic-test-only",
                "schedule": {"analytics": 0, "communications": 60, "financial": 90}, "holds": []}),
            serde_json::json!({"scope": "workshop", "approval": "synthetic-test-only",
                "schedule": {"analytics": 30.5, "communications": 60, "financial": 90}, "holds": []}),
            serde_json::json!({"scope": "workshop", "approval": "synthetic-test-only",
                "schedule": {"analytics": 30, "communications": 60, "financial": 90},
                "holds": ["nothex"]}),
        ];
        for defect in defects {
            let config = solution(&dir, &[("/retention", defect)]);
            assert!(load(&config).is_err());
        }
        std::fs::remove_dir_all(&dir).unwrap();
    }

    #[test]
    fn refuses_contract_violations() {
        let dir = temp("invalid");
        let invalid: Vec<Vec<(&str, serde_json::Value)>> = vec![
            vec![("/version", serde_json::json!(2))],
            vec![("/version", serde_json::json!(true))],
            vec![("/mode", serde_json::json!("live"))],
            vec![("/scope", serde_json::json!("Workshop"))],
            vec![("/journal", serde_json::json!("../elsewhere.json"))],
            vec![("/journal", serde_json::json!("retention-store.json"))],
            vec![("/readers", serde_json::json!(["  padded  "]))],
            vec![("/operators/keeper/grants", serde_json::json!(["recover"]))],
            vec![(
                "/operators/stranger",
                serde_json::json!({"grants": [], "credential": null}),
            )],
            vec![(
                "/operators/keeper/credential/salt",
                serde_json::json!("0011"),
            )],
            vec![("/extra", serde_json::json!(1))],
        ];
        for overrides in invalid {
            let config = solution(&dir, &overrides);
            assert!(load(&config).is_err(), "accepted {overrides:?}");
        }
        std::fs::remove_dir_all(&dir).unwrap();
    }

    #[test]
    fn field_predicates_match_the_python_originals() {
        assert!(text("batch.bin") && !text(" padded") && !text("") && !text("\u{7f}"));
        assert!(reason("Retention elapsed.\nSecond line.") && !reason("   ") && !reason("\u{1}"));
        assert!(
            scope_id("workshop") && scope_id("a-9") && !scope_id("Workshop") && !scope_id("-x")
        );
        let credential: serde_json::Value = serde_json::from_str(CREDENTIAL).unwrap();
        assert!(valid_verifier(&credential).is_some());
        let upper = serde_json::json!({"salt": "00112233445566778899AABBCCDDEEFF",
            "verifier": "ab".repeat(64)});
        assert!(valid_verifier(&upper).is_none());
    }
}
