//! Core solution registry v1: the operator-owned configuration the gateway
//! loads at startup. Declares identities, operators, hosted addons and the
//! failure-policy tuning. Validated before bind; never reloaded at runtime.

use std::collections::HashSet;
use std::path::{Path, PathBuf};

use serde::Deserialize;

#[derive(Debug, Deserialize)]
#[serde(deny_unknown_fields)]
struct RawConfig {
    version: u32,
    users: Vec<String>,
    #[serde(default)]
    operators: Vec<String>,
    #[serde(default)]
    addons: Vec<RawAddon>,
    decisions: String,
    #[serde(default)]
    tuning: Tuning,
}

#[derive(Debug, Deserialize)]
#[serde(deny_unknown_fields)]
struct RawAddon {
    id: String,
    bundle: String,
    solution: String,
}

/// Failure-policy tuning. Defaults are calm production values; acceptance
/// runs tighten them through the config, never through code paths.
#[derive(Debug, Clone, Deserialize, PartialEq, Eq)]
#[serde(deny_unknown_fields)]
pub struct Tuning {
    #[serde(default = "default_threshold")]
    pub failure_threshold: u32,
    #[serde(default = "default_open_ms")]
    pub open_ms: u64,
    #[serde(default = "default_timeout_ms")]
    pub request_timeout_ms: u64,
    #[serde(default = "default_window_ms")]
    pub readiness_window_ms: u64,
    #[serde(default = "default_ceiling")]
    pub rollback_ceiling: u32,
    #[serde(default = "default_grace_ms")]
    pub shutdown_grace_ms: u64,
}

fn default_threshold() -> u32 {
    3
}
fn default_open_ms() -> u64 {
    5000
}
fn default_timeout_ms() -> u64 {
    2000
}
fn default_window_ms() -> u64 {
    5000
}
fn default_ceiling() -> u32 {
    3
}
fn default_grace_ms() -> u64 {
    2000
}

impl Default for Tuning {
    fn default() -> Self {
        Self {
            failure_threshold: default_threshold(),
            open_ms: default_open_ms(),
            request_timeout_ms: default_timeout_ms(),
            readiness_window_ms: default_window_ms(),
            rollback_ceiling: default_ceiling(),
            shutdown_grace_ms: default_grace_ms(),
        }
    }
}

/// One hosted addon declaration: bundle directory + solution config.
#[derive(Debug, Clone)]
pub struct AddonEntry {
    pub id: String,
    pub bundle: PathBuf,
    pub solution: PathBuf,
}

/// The validated registry, paths resolved against the config directory.
#[derive(Debug)]
pub struct CoreConfig {
    pub users: Vec<String>,
    pub operators: HashSet<String>,
    pub addons: Vec<AddonEntry>,
    pub decisions: PathBuf,
    pub tuning: Tuning,
}

fn valid_id(id: &str) -> bool {
    !id.is_empty()
        && id.len() <= 64
        && id.starts_with(|c: char| c.is_ascii_lowercase())
        && id
            .chars()
            .all(|c| c.is_ascii_lowercase() || c.is_ascii_digit() || c == '-')
}

fn confined(relative: &str) -> bool {
    !relative.is_empty()
        && !relative.starts_with('/')
        && relative
            .split('/')
            .all(|part| !part.is_empty() && part != "." && part != "..")
}

/// Load and validate the registry. Duplicate keys are refused at any depth,
/// mirroring the solution config contract.
pub fn load(path: &Path) -> Result<CoreConfig, String> {
    let raw = std::fs::read_to_string(path).map_err(|error| error.to_string())?;
    mn_core::json::check_unique_keys(&raw)?;
    let raw: RawConfig = serde_json::from_str(&raw).map_err(|error| error.to_string())?;
    if raw.version != 1 {
        return Err("core registry version must be 1".into());
    }
    if raw.users.is_empty() {
        return Err("core registry needs at least one user".into());
    }
    let mut users = HashSet::new();
    for user in &raw.users {
        if user.trim().is_empty() || user.contains(':') || !users.insert(user.clone()) {
            return Err(format!("invalid or duplicate user: {user}"));
        }
    }
    let mut operators = HashSet::new();
    for operator in &raw.operators {
        if !users.contains(operator) || !operators.insert(operator.clone()) {
            return Err(format!(
                "operator must be a unique registered user: {operator}"
            ));
        }
    }
    let base = path.parent().unwrap_or(Path::new("."));
    let mut ids = HashSet::new();
    let mut addons = Vec::new();
    for addon in &raw.addons {
        if !valid_id(&addon.id) || !ids.insert(addon.id.clone()) {
            return Err(format!("invalid or duplicate addon id: {}", addon.id));
        }
        if addon.bundle.trim().is_empty() || addon.solution.trim().is_empty() {
            return Err(format!("addon {} needs a bundle and a solution", addon.id));
        }
        addons.push(AddonEntry {
            id: addon.id.clone(),
            bundle: base.join(&addon.bundle),
            solution: base.join(&addon.solution),
        });
    }
    if !confined(&raw.decisions) {
        return Err(format!("invalid decisions path: {}", raw.decisions));
    }
    if raw.tuning.failure_threshold == 0 || raw.tuning.rollback_ceiling == 0 {
        return Err("failure_threshold and rollback_ceiling must be positive".into());
    }
    Ok(CoreConfig {
        users: raw.users,
        operators,
        addons,
        decisions: base.join(&raw.decisions),
        tuning: raw.tuning,
    })
}

#[cfg(test)]
mod tests {
    use super::{load, Tuning};

    const VALID: &str = r#"{
        "version": 1,
        "users": ["reader", "operator"],
        "operators": ["operator"],
        "addons": [{"id": "audit", "bundle": "bundles/audit", "solution": "solutions/audit.json"}],
        "decisions": "state/decisions.json"
    }"#;

    fn write_temp(name: &str, content: &str) -> std::path::PathBuf {
        let dir = std::env::temp_dir().join(format!("mn-registry-{}-{}", std::process::id(), name));
        std::fs::create_dir_all(&dir).unwrap();
        let path = dir.join("core.json");
        std::fs::write(&path, content).unwrap();
        path
    }

    #[test]
    fn loads_and_resolves_paths_against_the_config_directory() {
        let path = write_temp("valid", VALID);
        let config = load(&path).unwrap();
        assert_eq!(config.users, vec!["reader", "operator"]);
        assert!(config.operators.contains("operator"));
        assert_eq!(config.tuning, Tuning::default());
        let base = path.parent().unwrap();
        assert_eq!(config.addons[0].bundle, base.join("bundles/audit"));
        assert_eq!(config.decisions, base.join("state/decisions.json"));
        std::fs::remove_dir_all(base).unwrap();
    }

    #[test]
    fn refuses_duplicate_keys_unknown_fields_and_bad_version() {
        for (name, raw) in [
            (
                "dup",
                VALID.replace("\"version\": 1", "\"version\": 1, \"version\": 1"),
            ),
            (
                "unknown",
                VALID.replace(
                    "\"decisions\": \"state/decisions.json\"",
                    "\"decisions\": \"state/decisions.json\", \"surprise\": 1",
                ),
            ),
            ("version", VALID.replace("\"version\": 1", "\"version\": 2")),
        ] {
            let path = write_temp(name, &raw);
            assert!(load(&path).is_err(), "accepted {name}");
            std::fs::remove_dir_all(path.parent().unwrap()).unwrap();
        }
    }

    #[test]
    fn refuses_bad_users_operators_and_addons() {
        for (name, raw) in [
            ("nouser", VALID.replace("[\"reader\", \"operator\"]", "[]")),
            ("colon", VALID.replace("\"reader\"", "\"a:b\"")),
            ("dupuser", VALID.replace("[\"reader\", \"operator\"]", "[\"reader\", \"reader\"]")),
            ("foreignop", VALID.replace("\"operators\": [\"operator\"]", "\"operators\": [\"stranger\"]")),
            ("dupaddon", VALID.replace(
                "\"addons\": [{\"id\": \"audit\", \"bundle\": \"bundles/audit\", \"solution\": \"solutions/audit.json\"}]",
                "\"addons\": [{\"id\": \"audit\", \"bundle\": \"b\", \"solution\": \"s\"}, {\"id\": \"audit\", \"bundle\": \"b\", \"solution\": \"s\"}]")),
            ("badid", VALID.replace("\"id\": \"audit\"", "\"id\": \"Audit\"")),
        ] {
            let path = write_temp(name, &raw);
            assert!(load(&path).is_err(), "accepted {name}");
            std::fs::remove_dir_all(path.parent().unwrap()).unwrap();
        }
    }

    #[test]
    fn refuses_escaping_decisions_path_and_zero_policy() {
        for (name, raw) in [
            ("escape", VALID.replace("\"state/decisions.json\"", "\"../outside.json\"")),
            ("absolute", VALID.replace("\"state/decisions.json\"", "\"/tmp/decisions.json\"")),
            ("zero", VALID.replace("\"decisions\": \"state/decisions.json\"", "\"decisions\": \"state/decisions.json\", \"tuning\": {\"rollback_ceiling\": 0}")),
        ] {
            let path = write_temp(name, &raw);
            assert!(load(&path).is_err(), "accepted {name}");
            std::fs::remove_dir_all(path.parent().unwrap()).unwrap();
        }
    }
}
