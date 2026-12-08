//! Ceremony solution config v1: the activation contract for #130.
//!
//! Exact top-level keys `{version, name, identity_owner, policy_reference,
//! activation_decision, methods, rate_limit, code_ttl_seconds,
//! session_ttl_seconds, handoff_ttl_seconds, role_hint_ttl_seconds,
//! delivery, state, operators, readers, identities, scopes,
//! retired_links}`. Named identity ownership (`identity_owner`) plus an
//! approved sign-in policy reference (`policy_reference`) and an activation
//! decision reference (`activation_decision`) are required before the block
//! activates — references supplied by the operator, never the approval
//! itself. Duplicate and unknown keys are refused at any depth; the outbox
//! and state paths are confined to the configuration directory exactly like
//! the audit snapshot path.

use std::collections::{BTreeMap, HashSet};
use std::path::{Component, Path, PathBuf};

use mn_core::json::check_unique_keys;
use mn_core::solution::py_strip;
use serde_json::Value;

/// A permitted sign-in method (the solution-level hint list).
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord)]
pub enum Method {
    Code,
    Authenticator,
    Recovery,
    Passkey,
}

impl Method {
    pub fn as_str(self) -> &'static str {
        match self {
            Self::Code => "code",
            Self::Authenticator => "authenticator",
            Self::Recovery => "recovery",
            Self::Passkey => "passkey",
        }
    }

    fn parse(value: &str) -> Option<Self> {
        match value {
            "code" => Some(Self::Code),
            "authenticator" => Some(Self::Authenticator),
            "recovery" => Some(Self::Recovery),
            "passkey" => Some(Self::Passkey),
            _ => None,
        }
    }
}

/// The optional second-factor kind an identity must complete after a
/// primary ceremony.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum SecondFactor {
    Authenticator,
    Recovery,
}

/// One synthetic identity with its enrolled factor material.
#[derive(Debug, Clone)]
pub struct Identity {
    pub workspace: String,
    pub role: String,
    /// Decoded TOTP shared secret (base32 in the configuration).
    pub authenticator: Option<Vec<u8>>,
    /// Ed25519 verifying key; the private half never reaches the server.
    pub passkey: Option<[u8; 32]>,
    /// SHA-256 digests (64 lowercase hex) of single-use recovery codes.
    pub recovery_codes: Vec<String>,
    pub second_factor: Option<SecondFactor>,
}

/// One scope with its members and scoped factor material.
#[derive(Debug, Clone)]
pub struct Scope {
    pub members: Vec<String>,
    pub workspace: String,
    /// Scoped authenticator: the member holding it plus the decoded secret.
    pub authenticator: Option<(String, Vec<u8>)>,
    pub recovery_codes: Vec<String>,
}

/// An operator credential for the maintenance fresh-authentication
/// ceremony (`local_auth.py` parity: 32-hex salt, 128-hex scrypt verifier).
#[derive(Debug, Clone)]
pub struct Operator {
    pub salt: Vec<u8>,
    pub verifier: Vec<u8>,
}

#[derive(Debug, Clone, Copy)]
pub struct RateLimit {
    pub window_seconds: i64,
    pub max_attempts: i64,
}

#[derive(Debug, Clone)]
pub struct Config {
    pub name: String,
    pub identity_owner: String,
    pub policy_reference: String,
    pub activation_decision: String,
    pub methods: Vec<Method>,
    pub rate_limit: RateLimit,
    pub code_ttl: i64,
    pub session_ttl: i64,
    pub handoff_ttl: i64,
    pub role_hint_ttl: i64,
    /// Resolved local delivery adapter outbox path.
    pub outbox: PathBuf,
    /// Resolved time-limited authentication state store path.
    pub state: PathBuf,
    pub operators: BTreeMap<String, Operator>,
    pub readers: HashSet<String>,
    pub identities: BTreeMap<String, Identity>,
    pub scopes: BTreeMap<String, Scope>,
    pub retired_links: Vec<String>,
    /// The solution directory (the configuration's parent).
    pub dir: PathBuf,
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

fn invalid(detail: &str) -> ConfigError {
    ConfigError::Invalid(detail.to_string())
}

/// Identity, scope and retired-link grammar:
/// `[a-z0-9][a-z0-9-]{0,63}` (the register identifier rule).
pub fn valid_id(value: &str) -> bool {
    let bytes = value.as_bytes();
    !bytes.is_empty()
        && bytes.len() <= 64
        && (bytes[0].is_ascii_lowercase() || bytes[0].is_ascii_digit())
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

pub fn valid_hex(value: &str, len: usize) -> bool {
    value.len() == len && value.bytes().all(|b| b.is_ascii_hexdigit() && !b.is_ascii_uppercase())
}

/// RFC 4648 base32 (uppercase alphabet, optional padding); returns the
/// decoded bytes.
pub fn base32_decode(value: &str) -> Option<Vec<u8>> {
    const ALPHABET: &[u8] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZ234567";
    let bytes = value.as_bytes();
    let body = match bytes.iter().position(|b| *b == b'=') {
        Some(start) => {
            if !bytes[start..].iter().all(|b| *b == b'=') || !bytes.len().is_multiple_of(8) {
                return None;
            }
            &bytes[..start]
        }
        None => bytes,
    };
    if body.is_empty() {
        return None;
    }
    let mut bits = 0u32;
    let mut accumulator = 0u32;
    let mut out = Vec::with_capacity(body.len() * 5 / 8);
    for byte in body {
        let index = ALPHABET.iter().position(|c| c == byte)?;
        accumulator = (accumulator << 5) | index as u32;
        bits += 5;
        if bits >= 8 {
            bits -= 8;
            out.push((accumulator >> bits) as u8);
        }
    }
    // Leftover bits must be zero padding, never a truncated character.
    if bits >= 5 || (bits > 0 && accumulator & ((1 << bits) - 1) != 0) {
        return None;
    }
    Some(out)
}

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

/// Confine a solution-relative storage path inside the solution directory
/// (no absolute paths, no `..`, no symlink escape, never the configuration
/// itself). A missing file resolves leniently: the state store and the
/// outbox are created on first use.
fn confined_path(value: &Value, root: &Path, resolved_config: &Path, detail: &str) -> Result<PathBuf, ConfigError> {
    let text = non_blank_str(value, detail)?;
    let relative = Path::new(text);
    if relative.is_absolute()
        || relative
            .components()
            .any(|part| part == Component::ParentDir)
    {
        return Err(invalid(detail));
    }
    let joined = root.join(relative);
    let resolved = match std::fs::canonicalize(&joined) {
        Ok(resolved) => resolved,
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => {
            resolve_lenient(&joined).map_err(|_| invalid("Cannot resolve solution storage path"))?
        }
        Err(_) => return Err(invalid("Cannot resolve solution storage path")),
    };
    if resolved == root || resolved == resolved_config || !resolved.starts_with(root) {
        return Err(invalid(detail));
    }
    Ok(resolved)
}

fn non_blank_str<'a>(value: &'a Value, detail: &str) -> Result<&'a str, ConfigError> {
    let text = value.as_str().ok_or_else(|| invalid(detail))?;
    if py_strip(text).is_empty() {
        return Err(invalid(detail));
    }
    Ok(text)
}

fn positive_int(value: &Value, detail: &str) -> Result<i64, ConfigError> {
    value
        .as_i64()
        .filter(|number| *number >= 1)
        .ok_or_else(|| invalid(detail))
}

fn exact_keys(object: &serde_json::Map<String, Value>, allowed: &[&str]) -> bool {
    let keys: HashSet<&str> = object.keys().map(String::as_str).collect();
    let allowed: HashSet<&str> = allowed.iter().copied().collect();
    keys == allowed
}

fn subset_keys(object: &serde_json::Map<String, Value>, mandatory: &[&str], allowed: &[&str]) -> bool {
    let keys: HashSet<&str> = object.keys().map(String::as_str).collect();
    let mandatory_set: HashSet<&str> = mandatory.iter().copied().collect();
    let allowed_set: HashSet<&str> = allowed.iter().copied().collect();
    mandatory_set.is_subset(&keys) && keys.is_subset(&allowed_set)
}

/// Load and validate a ceremony solution configuration. A missing outbox
/// or state file is reported per request (503 / created on first use), not
/// at startup, exactly like the audit snapshot.
pub fn load(config_path: &Path) -> Result<Config, ConfigError> {
    let raw = std::fs::read(config_path).map_err(|error| ConfigError::Io(error.to_string()))?;
    let text = std::str::from_utf8(&raw).map_err(|_| invalid("configuration is not valid UTF-8"))?;
    check_unique_keys(text).map_err(|_| invalid("Duplicate JSON field"))?;
    let value: Value = serde_json::from_str(text).map_err(|error| invalid(&error.to_string()))?;
    let object = value
        .as_object()
        .ok_or_else(|| invalid("Invalid ceremony solution configuration fields"))?;

    if !exact_keys(
        object,
        &[
            "version",
            "name",
            "identity_owner",
            "policy_reference",
            "activation_decision",
            "methods",
            "rate_limit",
            "code_ttl_seconds",
            "session_ttl_seconds",
            "handoff_ttl_seconds",
            "role_hint_ttl_seconds",
            "delivery",
            "state",
            "operators",
            "readers",
            "identities",
            "scopes",
            "retired_links",
        ],
    ) {
        return Err(invalid("Invalid ceremony solution configuration fields"));
    }
    // JSON integer 1 exactly: booleans, floats and strings are refused.
    if object["version"].as_i64() != Some(1) {
        return Err(invalid("Unsupported solution contract version; expected 1"));
    }

    let name = non_blank_str(&object["name"], "Expected a non-blank solution name")?;
    // Activation gate: named identity ownership plus an approved policy and
    // activation decision reference, validated before any prompt or bind.
    let identity_owner =
        non_blank_str(&object["identity_owner"], "Expected a named identity owner")?;
    let policy_reference = object["policy_reference"]
        .as_str()
        .filter(|value| valid_reference(value))
        .ok_or_else(|| invalid("Expected an approved sign-in policy reference"))?;
    let activation_decision = object["activation_decision"]
        .as_str()
        .filter(|value| valid_reference(value))
        .ok_or_else(|| invalid("Expected an activation decision reference"))?;

    let methods_value = object["methods"]
        .as_array()
        .ok_or_else(|| invalid("Expected an array of permitted sign-in methods"))?;
    let mut methods = Vec::with_capacity(methods_value.len());
    for entry in methods_value {
        let text = entry
            .as_str()
            .and_then(Method::parse)
            .ok_or_else(|| invalid("Unknown sign-in method"))?;
        if methods.contains(&text) {
            return Err(invalid("Duplicate sign-in method"));
        }
        methods.push(text);
    }
    if methods.is_empty() {
        return Err(invalid("Expected at least one permitted sign-in method"));
    }
    methods.sort();

    let rate_value = object["rate_limit"]
        .as_object()
        .ok_or_else(|| invalid("Invalid shared rate limit"))?;
    if !exact_keys(rate_value, &["window_seconds", "max_attempts"]) {
        return Err(invalid("Invalid shared rate limit"));
    }
    let rate_limit = RateLimit {
        window_seconds: positive_int(&rate_value["window_seconds"], "Invalid shared rate limit")?,
        max_attempts: positive_int(&rate_value["max_attempts"], "Invalid shared rate limit")?,
    };

    let code_ttl = positive_int(&object["code_ttl_seconds"], "Expected positive TTL seconds")?;
    let session_ttl = positive_int(&object["session_ttl_seconds"], "Expected positive TTL seconds")?;
    let handoff_ttl = positive_int(&object["handoff_ttl_seconds"], "Expected positive TTL seconds")?;
    let role_hint_ttl =
        positive_int(&object["role_hint_ttl_seconds"], "Expected positive TTL seconds")?;

    let resolved_config = std::fs::canonicalize(config_path)
        .map_err(|_| invalid("Cannot resolve solution storage path"))?;
    let root = resolved_config
        .parent()
        .expect("configuration file has a parent")
        .to_path_buf();

    let delivery = object["delivery"]
        .as_object()
        .ok_or_else(|| invalid("Invalid local delivery adapter"))?;
    if !exact_keys(delivery, &["outbox"]) {
        return Err(invalid("Invalid local delivery adapter"));
    }
    let outbox = confined_path(
        &delivery["outbox"],
        &root,
        &resolved_config,
        "Outbox path must stay in the solution directory",
    )?;
    let state = confined_path(
        &object["state"],
        &root,
        &resolved_config,
        "State path must stay in the solution directory",
    )?;

    let operators_value = object["operators"]
        .as_object()
        .ok_or_else(|| invalid("Expected an operator credential map"))?;
    if operators_value.is_empty() {
        return Err(invalid("Expected at least one named operator"));
    }
    let mut operators = BTreeMap::new();
    for (operator, credential) in operators_value {
        let credential = credential
            .as_object()
            .ok_or_else(|| invalid("Invalid operator credential"))?;
        if !exact_keys(credential, &["salt", "verifier"]) {
            return Err(invalid("Invalid operator credential"));
        }
        let salt = credential["salt"]
            .as_str()
            .filter(|value| valid_hex(value, 32))
            .ok_or_else(|| invalid("Invalid operator credential"))?;
        let verifier = credential["verifier"]
            .as_str()
            .filter(|value| valid_hex(value, 128))
            .ok_or_else(|| invalid("Invalid operator credential"))?;
        operators.insert(
            operator.clone(),
            Operator {
                salt: hex_bytes(salt),
                verifier: hex_bytes(verifier),
            },
        );
    }

    let readers_value = object["readers"]
        .as_array()
        .ok_or_else(|| invalid("Expected an array of non-blank reader identities"))?;
    let mut readers = HashSet::new();
    for reader in readers_value {
        let reader = non_blank_str(reader, "Expected an array of non-blank reader identities")?;
        readers.insert(reader.to_string());
    }

    let identities_value = object["identities"]
        .as_object()
        .ok_or_else(|| invalid("Expected an identity map"))?;
    if identities_value.is_empty() {
        return Err(invalid("Expected at least one synthetic identity"));
    }
    let mut identities = BTreeMap::new();
    for (name, entry) in identities_value {
        if !valid_id(name) {
            return Err(invalid("Invalid or duplicate identity name"));
        }
        let entry = entry
            .as_object()
            .ok_or_else(|| invalid("Invalid identity declaration"))?;
        if !subset_keys(
            entry,
            &["workspace", "role"],
            &[
                "workspace",
                "role",
                "authenticator",
                "passkey",
                "recovery_codes",
                "second_factor",
            ],
        ) {
            return Err(invalid("Invalid identity declaration fields"));
        }
        let workspace =
            non_blank_str(&entry["workspace"], "Expected a non-blank workspace name")?;
        let role = non_blank_str(&entry["role"], "Expected a non-blank role name")?;
        let authenticator = match entry.get("authenticator") {
            None | Some(Value::Null) => None,
            Some(value) => Some(
                value
                    .as_str()
                    .and_then(base32_decode)
                    .filter(|secret| !secret.is_empty() && secret.len() <= 128)
                    .ok_or_else(|| invalid("Expected a base32 authenticator secret"))?,
            ),
        };
        let passkey = match entry.get("passkey") {
            None | Some(Value::Null) => None,
            Some(value) => {
                let hex = value
                    .as_str()
                    .filter(|value| valid_hex(value, 64))
                    .ok_or_else(|| invalid("Expected a 64-hex passkey verifying key"))?;
                let bytes = hex_bytes(hex);
                let mut key = [0u8; 32];
                key.copy_from_slice(&bytes);
                // A malformed point is refused at activation, never per request.
                ed25519_dalek::VerifyingKey::from_bytes(&key)
                    .map_err(|_| invalid("Expected a valid passkey verifying key"))?;
                Some(key)
            }
        };
        let recovery_codes = match entry.get("recovery_codes") {
            None | Some(Value::Null) => Vec::new(),
            Some(value) => digest_list(value)?,
        };
        let second_factor = match entry.get("second_factor") {
            None | Some(Value::Null) => None,
            Some(value) => match value.as_str() {
                Some("authenticator") => Some(SecondFactor::Authenticator),
                Some("recovery") => Some(SecondFactor::Recovery),
                _ => return Err(invalid("Unknown second factor kind")),
            },
        };
        // A second factor must have its enrolled credential present.
        match second_factor {
            Some(SecondFactor::Authenticator) if authenticator.is_none() => {
                return Err(invalid("Second factor without an enrolled authenticator"))
            }
            Some(SecondFactor::Recovery) if recovery_codes.is_empty() => {
                return Err(invalid("Second factor without enrolled recovery codes"))
            }
            _ => {}
        }
        identities.insert(
            name.clone(),
            Identity {
                workspace: workspace.to_string(),
                role: role.to_string(),
                authenticator,
                passkey,
                recovery_codes,
                second_factor,
            },
        );
    }

    let scopes_value = object["scopes"]
        .as_object()
        .ok_or_else(|| invalid("Expected a scope map"))?;
    let mut scopes = BTreeMap::new();
    for (name, entry) in scopes_value {
        if !valid_id(name) {
            return Err(invalid("Invalid or duplicate scope id"));
        }
        let entry = entry
            .as_object()
            .ok_or_else(|| invalid("Invalid scope declaration"))?;
        if !subset_keys(
            entry,
            &["members", "workspace"],
            &["members", "workspace", "authenticator", "recovery_codes"],
        ) {
            return Err(invalid("Invalid scope declaration fields"));
        }
        let workspace =
            non_blank_str(&entry["workspace"], "Expected a non-blank workspace name")?;
        let members_value = entry["members"]
            .as_array()
            .ok_or_else(|| invalid("Expected an array of scope members"))?;
        if members_value.is_empty() {
            return Err(invalid("Expected at least one scope member"));
        }
        let mut members = Vec::with_capacity(members_value.len());
        for member in members_value {
            let member = member
                .as_str()
                .filter(|value| valid_id(value))
                .ok_or_else(|| invalid("Invalid scope member"))?;
            if !identities.contains_key(member) {
                return Err(invalid("Scope member is not a known identity"));
            }
            if members.contains(&member.to_string()) {
                return Err(invalid("Duplicate scope member"));
            }
            members.push(member.to_string());
        }
        let authenticator = match entry.get("authenticator") {
            None | Some(Value::Null) => None,
            Some(value) => {
                let entry = value
                    .as_object()
                    .ok_or_else(|| invalid("Invalid scoped authenticator"))?;
                if !exact_keys(entry, &["holder", "secret"]) {
                    return Err(invalid("Invalid scoped authenticator"));
                }
                let holder = entry["holder"]
                    .as_str()
                    .filter(|value| valid_id(value))
                    .ok_or_else(|| invalid("Invalid scoped authenticator"))?;
                if !members.iter().any(|member| member == holder) {
                    return Err(invalid("Scoped authenticator holder is not a scope member"));
                }
                let secret = entry["secret"]
                    .as_str()
                    .and_then(base32_decode)
                    .filter(|secret| !secret.is_empty() && secret.len() <= 128)
                    .ok_or_else(|| invalid("Expected a base32 authenticator secret"))?;
                Some((holder.to_string(), secret))
            }
        };
        let recovery_codes = match entry.get("recovery_codes") {
            None | Some(Value::Null) => Vec::new(),
            Some(value) => digest_list(value)?,
        };
        scopes.insert(
            name.clone(),
            Scope {
                members,
                workspace: workspace.to_string(),
                authenticator,
                recovery_codes,
            },
        );
    }

    let retired_value = object["retired_links"]
        .as_array()
        .ok_or_else(|| invalid("Expected an array of retired sign-in link ids"))?;
    let mut retired_links = Vec::with_capacity(retired_value.len());
    for entry in retired_value {
        let id = entry
            .as_str()
            .filter(|value| valid_id(value))
            .ok_or_else(|| invalid("Invalid retired sign-in link id"))?;
        if retired_links.contains(&id.to_string()) {
            return Err(invalid("Duplicate retired sign-in link id"));
        }
        retired_links.push(id.to_string());
    }

    Ok(Config {
        name: name.to_string(),
        identity_owner: identity_owner.to_string(),
        policy_reference: policy_reference.to_string(),
        activation_decision: activation_decision.to_string(),
        methods,
        rate_limit,
        code_ttl,
        session_ttl,
        handoff_ttl,
        role_hint_ttl,
        outbox,
        state,
        operators,
        readers,
        identities,
        scopes,
        retired_links,
        dir: root,
    })
}

fn digest_list(value: &Value) -> Result<Vec<String>, ConfigError> {
    let entries = value
        .as_array()
        .ok_or_else(|| invalid("Expected an array of recovery code digests"))?;
    let mut digests = Vec::with_capacity(entries.len());
    for entry in entries {
        let digest = entry
            .as_str()
            .filter(|value| valid_hex(value, 64))
            .ok_or_else(|| invalid("Expected 64-hex recovery code digests"))?;
        if digests.contains(&digest.to_string()) {
            return Err(invalid("Duplicate recovery code digest"));
        }
        digests.push(digest.to_string());
    }
    Ok(digests)
}

pub fn hex_bytes(value: &str) -> Vec<u8> {
    (0..value.len())
        .step_by(2)
        .map(|index| u8::from_str_radix(&value[index..index + 2], 16).expect("validated hex"))
        .collect()
}

#[cfg(test)]
mod tests {
    use super::{base32_decode, load, valid_hex, valid_id, ConfigError};
    use std::path::{Path, PathBuf};
    use std::sync::atomic::{AtomicU64, Ordering};

    static COUNTER: AtomicU64 = AtomicU64::new(0);

    fn temp_dir() -> PathBuf {
        let dir = std::env::temp_dir().join(format!(
            "mn-signin-config-test-{}-{}",
            std::process::id(),
            COUNTER.fetch_add(1, Ordering::SeqCst)
        ));
        std::fs::create_dir_all(&dir).unwrap();
        dir
    }

    /// A minimal valid configuration; `String::replace` derives the cases.
    pub fn base() -> String {
        r#"{"version": 1, "name": "Sample", "identity_owner": "Sanjay", "policy_reference": "signin-policy-v1", "activation_decision": "synthetic-decision-signin-1", "methods": ["code", "authenticator"], "rate_limit": {"window_seconds": 60, "max_attempts": 5}, "code_ttl_seconds": 300, "session_ttl_seconds": 900, "handoff_ttl_seconds": 120, "role_hint_ttl_seconds": 300, "delivery": {"outbox": "delivery/outbox.json"}, "state": "signin-state.json", "operators": {"sanjay": {"salt": "00000000000000000000000000000000", "verifier": "00000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000"}}, "readers": ["reader"], "identities": {"ada": {"workspace": "Ada workspace", "role": "owner", "authenticator": "JBSWY3DPEHPK3PXP"}}, "scopes": {}, "retired_links": []}"#.to_string()
    }

    fn write(dir: &Path, contents: &str) -> PathBuf {
        let config = dir.join("signin.json");
        std::fs::write(&config, contents).unwrap();
        config
    }

    #[test]
    fn loads_a_valid_ceremony_solution() {
        let dir = temp_dir();
        let path = write(&dir, &base());
        let config = load(&path).unwrap();
        assert_eq!(config.name, "Sample");
        assert_eq!(config.identity_owner, "Sanjay");
        assert_eq!(config.methods.len(), 2);
        assert_eq!(config.outbox, dir.join("delivery/outbox.json"));
        assert_eq!(config.state, dir.join("signin-state.json"));
        assert_eq!(config.readers.len(), 1);
        let ada = &config.identities["ada"];
        assert_eq!(ada.authenticator.as_ref().unwrap().len(), 10);
        assert!(ada.passkey.is_none());
        assert!(config.scopes.is_empty());
        std::fs::remove_dir_all(dir).unwrap();
    }

    #[test]
    fn refuses_contract_violations() {
        let dir = temp_dir();
        let sibling = dir.join("other.json");
        std::fs::write(&sibling, "[]").unwrap();
        let inside = dir.join("solution");
        std::fs::create_dir_all(&inside).unwrap();
        std::os::unix::fs::symlink(&sibling, inside.join("outside.json")).unwrap();
        std::os::unix::fs::symlink("loop.json", inside.join("loop.json")).unwrap();
        let path = inside.join("signin.json");
        let b = base();
        let invalid: Vec<String> = vec![
            // Activation gate.
            b.replace(r#""identity_owner": "Sanjay", "#, ""),
            b.replace(r#""identity_owner": "Sanjay""#, r#""identity_owner": " ""#),
            b.replace(r#""policy_reference": "signin-policy-v1""#, r#""policy_reference": """#),
            b.replace(r#""policy_reference": "signin-policy-v1""#, r#""policy_reference": " padded ""#),
            b.replace(r#""activation_decision": "synthetic-decision-signin-1""#, ""),
            // Shape.
            b.replace(r#""version": 1"#, r#""version": 2"#),
            b.replace(r#""version": 1"#, r#""version": true"#),
            b.replace(r#""name": "Sample""#, r#""name": " ""#),
            b.replace(r#""readers": ["reader"]"#, r#""readers": ["reader"], "extra": 1"#),
            // Methods.
            b.replace(r#""methods": ["code", "authenticator"]"#, r#""methods": []"#),
            b.replace(r#""methods": ["code", "authenticator"]"#, r#""methods": ["code", "code"]"#),
            b.replace(r#""methods": ["code", "authenticator"]"#, r#""methods": ["password"]"#),
            // Rate limit and TTLs.
            b.replace(r#""window_seconds": 60"#, r#""window_seconds": 0"#),
            b.replace(r#""max_attempts": 5"#, r#""max_attempts": true"#),
            b.replace(r#""rate_limit": {"#, r#""rate_limit": {"surprise": 1, "#),
            b.replace(r#""code_ttl_seconds": 300"#, r#""code_ttl_seconds": -1"#),
            b.replace(r#""session_ttl_seconds": 900"#, r#""session_ttl_seconds": 1.5"#),
            // Operators.
            b.replace(r#""salt": "00000000000000000000000000000000""#, r#""salt": "00""#),
            b.replace(r#""salt": "00000000000000000000000000000000""#, r#""salt": "gggggggggggggggggggggggggggggggg""#),
            b.replace(&format!(r#""operators": {{"sanjay": {{"salt": "{}", "verifier": "{}"}}}}"#, "0".repeat(32), "0".repeat(128)), r#""operators": {}"#),
            // Identities.
            b.replace(r#""identities": {"ada""#, r#""identities": {"Ada""#),
            b.replace(
                r#""identities": {"ada": {"workspace": "Ada workspace", "role": "owner", "authenticator": "JBSWY3DPEHPK3PXP"}}"#,
                r#""identities": {}"#,
            ),
            b.replace(r#""authenticator": "JBSWY3DPEHPK3PXP""#, r#""authenticator": "not base32!""#),
            b.replace(r#""role": "owner""#, r#""role": "owner", "surprise": 1"#),
            // Paths.
            b.replace(r#""state": "signin-state.json""#, r#""state": "../other.json""#),
            b.replace(r#""outbox": "delivery/outbox.json""#, r#""outbox": "outside.json""#),
            b.replace(r#""outbox": "delivery/outbox.json""#, r#""outbox": "loop.json""#),
            b.replace(r#""state": "signin-state.json""#, r#""state": "signin.json""#),
            b.replace(r#""state": "signin-state.json""#, &format!(r#""state": "{}""#, sibling.display())),
            "{".to_string(),
            // Duplicate keys anywhere.
            b.replace(r#""readers": ["reader"]"#, r#""readers": ["reader"], "readers": ["other"]"#),
        ];
        for contents in invalid {
            std::fs::write(&path, &contents).unwrap();
            assert!(
                matches!(load(&path), Err(ConfigError::Invalid(_))),
                "accepted {contents}"
            );
        }
        assert_eq!(std::fs::read_to_string(&sibling).unwrap(), "[]");
        std::fs::remove_dir_all(dir).unwrap();
    }

    #[test]
    fn second_factor_needs_its_credential() {
        let dir = temp_dir();
        let b = base();
        let without = b.replace(
            r#""authenticator": "JBSWY3DPEHPK3PXP""#,
            r#""authenticator": "JBSWY3DPEHPK3PXP", "second_factor": "recovery""#,
        );
        std::fs::write(dir.join("signin.json"), &without).unwrap();
        assert!(matches!(
            load(&dir.join("signin.json")),
            Err(ConfigError::Invalid(_))
        ));
        let with = b.replace(
            r#""authenticator": "JBSWY3DPEHPK3PXP""#,
            r#""authenticator": "JBSWY3DPEHPK3PXP", "second_factor": "authenticator""#,
        );
        std::fs::write(dir.join("signin.json"), &with).unwrap();
        assert!(load(&dir.join("signin.json")).is_ok());
        std::fs::remove_dir_all(dir).unwrap();
    }

    #[test]
    fn grammars_match_the_contract() {
        assert!(valid_id("a"));
        assert!(valid_id("9lives"));
        assert!(valid_id("work-orders-2"));
        assert!(!valid_id("A"));
        assert!(!valid_id("-a"));
        assert!(!valid_id("a_b"));
        assert!(!valid_id(""));
        assert!(!valid_id(&"a".repeat(65)));
        assert!(valid_hex(&"0a".repeat(32), 64));
        assert!(!valid_hex(&"0A".repeat(32), 64));
        assert!(!valid_hex("0a", 64));
        assert_eq!(base32_decode("MFRGG===").unwrap(), b"abc");
        assert_eq!(base32_decode("MFRGG").unwrap(), b"abc");
        assert!(base32_decode("MFRGG====").is_none()); // length not a multiple of 8
        assert!(base32_decode("MZ======").is_none()); // nonzero padding bits
        assert!(base32_decode("MZ").is_none());
        assert!(base32_decode("MY======").unwrap() == vec![b'f']);
        assert!(base32_decode("MY==").is_none()); // incorrect padding length
        assert!(base32_decode("jbswy3dpehpk3pxp").is_none()); // lowercase refused
        assert!(base32_decode("").is_none());
    }
}
