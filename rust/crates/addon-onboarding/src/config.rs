//! Solution configuration for the onboarding block: the version-1 contract
//! (`auditlog.load_solution` semantics) extended with `mode`, `scope`,
//! `operators` and the optional approved `onboarding` plan, exactly like the
//! retention block's approved policy. Any contract violation invalidates the
//! whole configuration (CLI exit 2); there are no defaults and no repairs.

use std::collections::{HashMap, HashSet};
use std::path::{Component, Path, PathBuf};

use mn_core::json::check_unique_keys;
use mn_core::solution::py_strip;

pub const MODE: &str = "synthetic-test-only";
pub const GRANT_ADVANCE: &str = "advance";
pub const MAX_STEPS: usize = 64;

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

pub fn hex_id(value: &str) -> bool {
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

/// One approved onboarding step: identity, presentation name, prerequisite
/// edges and the two governance flags (sensitive, approved-skippable).
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Step {
    pub id: String,
    pub name: String,
    pub requires: Vec<String>,
    pub sensitive: bool,
    pub skippable: bool,
}

/// The approved onboarding plan, in presentation order. The block carries no
/// workflow of its own; every step, prerequisite and skip rule comes from
/// this explicitly approved policy data.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Plan {
    pub steps: Vec<Step>,
}

impl Plan {
    pub fn find(&self, id: &str) -> Option<&Step> {
        self.steps.iter().find(|step| step.id == id)
    }

    pub fn ids(&self) -> HashSet<String> {
        self.steps.iter().map(|step| step.id.clone()).collect()
    }
}

#[derive(Debug, Clone, PartialEq)]
pub struct Config {
    pub name: String,
    pub scope: String,
    pub journal: PathBuf,
    pub readers: HashSet<String>,
    pub operators: HashMap<String, Operator>,
    pub plan: Option<Plan>,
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
            mn_core::solution::resolve_lenient(&joined).ok()?
        }
        Err(_) => return None,
    };
    if resolved == root || resolved == resolved_config || !resolved.starts_with(root) {
        return None;
    }
    // Retention parity: the journal lives directly beside the manifest.
    if resolved.parent() != resolved_config.parent() {
        return None;
    }
    Some(resolved)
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
        if !grants.iter().all(|grant| grant == GRANT_ADVANCE) {
            return None;
        }
        let credential = valid_verifier(entry.get("credential")?)?;
        operators.insert(actor.clone(), Operator { grants, credential });
    }
    Some(operators)
}

fn steps(value: &serde_json::Value) -> Option<Vec<Step>> {
    let array = value.as_array()?;
    if array.is_empty() || array.len() > MAX_STEPS {
        return None;
    }
    let mut parsed = Vec::with_capacity(array.len());
    let mut seen = HashSet::new();
    for item in array {
        let object = item.as_object()?;
        if object.len() != 5 {
            return None;
        }
        for key in ["id", "name", "requires", "sensitive", "skippable"] {
            if !object.contains_key(key) {
                return None;
            }
        }
        let id = object.get("id")?.as_str()?;
        if !hex_id(id) || !seen.insert(id.to_string()) {
            return None;
        }
        let name = object.get("name")?.as_str()?;
        if !text(name) {
            return None;
        }
        // JSON booleans strictly: `as_bool` refuses truthy non-bools.
        let sensitive = object.get("sensitive")?.as_bool()?;
        let skippable = object.get("skippable")?.as_bool()?;
        let mut requires = Vec::new();
        let mut required = HashSet::new();
        for item in object.get("requires")?.as_array()? {
            let dependency = item.as_str()?;
            if !hex_id(dependency) || dependency == id || !required.insert(dependency.to_string()) {
                return None;
            }
            requires.push(dependency.to_string());
        }
        parsed.push(Step {
            id: id.to_string(),
            name: name.to_string(),
            requires,
            sensitive,
            skippable,
        });
    }
    // Prerequisites must name steps of the same plan.
    for step in &parsed {
        if !step.requires.iter().all(|id| seen.contains(id)) {
            return None;
        }
    }
    // The plan is a finite acyclic order: refuse cycles (Kahn's algorithm).
    if has_cycle(&parsed) {
        return None;
    }
    Some(parsed)
}

fn has_cycle(steps: &[Step]) -> bool {
    let index: HashMap<&str, usize> = steps
        .iter()
        .enumerate()
        .map(|(position, step)| (step.id.as_str(), position))
        .collect();
    let mut unresolved: Vec<usize> = steps.iter().map(|step| step.requires.len()).collect();
    let mut dependents: Vec<Vec<usize>> = vec![Vec::new(); steps.len()];
    for (position, step) in steps.iter().enumerate() {
        for dependency in &step.requires {
            dependents[index[dependency.as_str()]].push(position);
        }
    }
    let mut ready: Vec<usize> = (0..steps.len()).filter(|&p| unresolved[p] == 0).collect();
    let mut ordered = 0;
    while let Some(node) = ready.pop() {
        ordered += 1;
        for dependent in &dependents[node] {
            unresolved[*dependent] -= 1;
            if unresolved[*dependent] == 0 {
                ready.push(*dependent);
            }
        }
    }
    ordered != steps.len()
}

fn plan(value: &serde_json::Value, scope: &str) -> Option<Plan> {
    let object = value.as_object()?;
    if object.len() != 3 || object.get("scope")?.as_str()? != scope {
        return None;
    }
    if object.get("approval")?.as_str()? != MODE {
        return None;
    }
    Some(Plan {
        steps: steps(object.get("steps")?)?,
    })
}

/// Load and validate the solution configuration. `Err` means the whole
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
        "mode",
        "scope",
        "readers",
        "operators",
    ]
    .into_iter()
    .collect();
    let keys: HashSet<&str> = object.keys().map(String::as_str).collect();
    let mut allowed = required.clone();
    allowed.insert("onboarding");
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
    let readers = readers(object.get("readers").ok_or("shape")?).ok_or("shape")?;
    let operators = operators(object.get("operators").ok_or("shape")?, &readers).ok_or("shape")?;
    let plan = match object.get("onboarding") {
        None => None,
        Some(value) => Some(plan(value, scope).ok_or("shape")?),
    };
    Ok(Config {
        name: name.to_string(),
        scope: scope.to_string(),
        journal,
        readers,
        operators,
        plan,
    })
}

#[cfg(test)]
mod tests {
    use super::{load, reason, scope_id, text, valid_verifier, MAX_STEPS};
    use std::path::Path;

    const CREDENTIAL: &str = r#"{"salt": "00112233445566778899aabbccddeeff",
        "verifier": "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"}"#;

    fn step(id: &str, requires: &[&str]) -> serde_json::Value {
        serde_json::json!({"id": id, "name": format!("Step {id}"), "requires": requires,
                           "sensitive": false, "skippable": false})
    }

    fn solution(dir: &Path, overrides: &[(&str, serde_json::Value)]) -> std::path::PathBuf {
        let a = "0a1b2c3d4e5f60718293a4b5c6d7e8f0";
        let b = "1b2c3d4e5f60718293a4b5c6d7e8f0a1";
        let mut value = serde_json::json!({
            "version": 1,
            "name": "Workshop",
            "journal": "onboarding-journal.json",
            "mode": "synthetic-test-only",
            "scope": "workshop",
            "readers": ["guide"],
            "operators": {"guide": {"grants": ["advance"], "credential": serde_json::Value::Null}},
            "onboarding": {
                "scope": "workshop",
                "approval": "synthetic-test-only",
                "steps": [step(a, &[]), step(b, &[a])]
            }
        });
        let credential: serde_json::Value = serde_json::from_str(CREDENTIAL).unwrap();
        value["operators"]["guide"]["credential"] = credential;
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
        let config = dir.join("solution-onboarding.json");
        std::fs::write(&config, serde_json::to_string_pretty(&value).unwrap()).unwrap();
        config
    }

    fn temp(name: &str) -> std::path::PathBuf {
        let dir =
            std::env::temp_dir().join(format!("mn-onboarding-config-{name}-{}", std::process::id()));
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
        assert!(loaded.granted("guide", "advance"));
        assert!(!loaded.granted("guide", "dispose"));
        let plan = loaded.plan.expect("plan present");
        assert_eq!(plan.steps.len(), 2);
        assert_eq!(plan.steps[1].requires, vec![plan.steps[0].id.clone()]);
        assert!(plan.find(&plan.steps[0].id).is_some());
        assert_eq!(plan.ids().len(), 2);
        std::fs::remove_dir_all(&dir).unwrap();
    }

    #[test]
    fn plan_is_optional_and_scope_bound() {
        let dir = temp("optional");
        let config = solution(&dir, &[("/onboarding", serde_json::Value::Null)]);
        assert!(load(&config).unwrap().plan.is_none());
        let foreign = solution(
            &dir,
            &[(
                "/onboarding/scope",
                serde_json::json!("library"),
            )],
        );
        assert!(load(&foreign).is_err());
        let unapproved = solution(
            &dir,
            &[("/onboarding/approval", serde_json::json!("production"))],
        );
        assert!(load(&unapproved).is_err());
        std::fs::remove_dir_all(&dir).unwrap();
    }

    #[test]
    fn refuses_every_plan_defect() {
        let dir = temp("plan");
        let a = "0a1b2c3d4e5f60718293a4b5c6d7e8f0";
        let b = "1b2c3d4e5f60718293a4b5c6d7e8f0a1";
        let c = "2c3d4e5f60718293a4b5c6d7e8f0a1b2";
        let defects = vec![
            // empty plan
            serde_json::json!([]),
            // duplicate ids
            serde_json::json!([step(a, &[]), step(a, &[])]),
            // self-requirement
            serde_json::json!([step(a, &[a])]),
            // unknown prerequisite
            serde_json::json!([step(a, &[c])]),
            // duplicate prerequisite
            serde_json::json!([step(a, &[]), step(b, &[a, a])]),
            // cycle a -> b -> a
            serde_json::json!([step(a, &[b]), step(b, &[a])]),
            // longer cycle a -> b -> c -> a
            serde_json::json!([step(a, &[c]), step(b, &[a]), step(c, &[b])]),
            // non-hex id
            serde_json::json!([serde_json::json!({"id": "nothex", "name": "x", "requires": [],
                                                  "sensitive": false, "skippable": false})]),
            // padded name
            serde_json::json!([serde_json::json!({"id": a, "name": " padded ", "requires": [],
                                                  "sensitive": false, "skippable": false})]),
            // sensitive must be a JSON boolean
            serde_json::json!([serde_json::json!({"id": a, "name": "x", "requires": [],
                                                  "sensitive": "yes", "skippable": false})]),
            // extra key
            serde_json::json!([serde_json::json!({"id": a, "name": "x", "requires": [],
                                                  "sensitive": false, "skippable": false,
                                                  "verified": true})]),
            // missing key
            serde_json::json!([serde_json::json!({"id": a, "name": "x", "requires": [],
                                                  "sensitive": false})]),
        ];
        for (index, defect) in defects.into_iter().enumerate() {
            let config = solution(&dir, &[("/onboarding/steps", defect)]);
            assert!(load(&config).is_err(), "accepted defect {index}");
        }
        // Too many steps.
        let many: Vec<serde_json::Value> = (0..=MAX_STEPS)
            .map(|index| step(&format!("{index:032x}"), &[]))
            .collect();
        let config = solution(&dir, &[("/onboarding/steps", serde_json::json!(many))]);
        assert!(load(&config).is_err());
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
            vec![("/journal", serde_json::json!("solution-onboarding.json"))],
            vec![("/readers", serde_json::json!(["  padded  "]))],
            vec![("/operators/guide/grants", serde_json::json!(["dispose"]))],
            vec![(
                "/operators/stranger",
                serde_json::json!({"grants": [], "credential": null}),
            )],
            vec![("/operators/guide/credential/salt", serde_json::json!("0011"))],
            vec![("/extra", serde_json::json!(1))],
            vec![("/journal", serde_json::Value::Null)],
        ];
        for overrides in invalid {
            let config = solution(&dir, &overrides);
            assert!(load(&config).is_err(), "accepted {overrides:?}");
        }
        std::fs::remove_dir_all(&dir).unwrap();
    }

    #[test]
    fn field_predicates_match_the_python_originals() {
        assert!(text("accounts") && !text(" padded") && !text("") && !text("\u{7f}"));
        assert!(reason("Retry with a fresh batch.\nSecond line.") && !reason("   ") && !reason("\u{1}"));
        assert!(scope_id("workshop") && scope_id("a-9") && !scope_id("Workshop") && !scope_id("-x"));
        let credential: serde_json::Value = serde_json::from_str(CREDENTIAL).unwrap();
        assert!(valid_verifier(&credential).is_some());
        let upper = serde_json::json!({"salt": "00112233445566778899AABBCCDDEEFF",
            "verifier": "ab".repeat(64)});
        assert!(valid_verifier(&upper).is_none());
    }
}
