//! Shared family primitives: the bounded synthetic-JSON inventory adapter,
//! the resource-ID grammar and the loopback-destination grammar.
//!
//! Mirrors Python `resources.SyntheticJsonAdapter`, `RESOURCE_ID` and
//! `service_catalog.DESTINATION`. Every read is confined to the solution
//! directory, size-bounded and duplicate-key-refusing; a source that leaves
//! the solution or exceeds its limit is an error the caller turns into an
//! honest `unavailable` / `unknown`, never a disclosure.

use std::collections::HashMap;
use std::io::Read;
use std::path::{Component, Path, PathBuf};

use serde_json::{Map, Value};

pub const SNAPSHOT_LIMIT: usize = 256 * 1024;
pub const KINDS: [&str; 2] = ["service", "storage"];
pub const LIFECYCLES: [&str; 2] = ["active", "inactive"];
pub const HEALTH: [&str; 3] = ["healthy", "degraded", "unhealthy"];
pub const DIAGNOSTICS: [&str; 5] = [
    "probe_failed",
    "capacity_low",
    "dependency_unavailable",
    "restart_observed",
    "ready",
];

/// Python `RESOURCE_ID = re.compile(r"[a-z0-9][a-z0-9-]{0,62}")` fullmatch.
pub fn is_resource_id(value: &str) -> bool {
    let bytes = value.as_bytes();
    if bytes.is_empty() || bytes.len() > 63 {
        return false;
    }
    let first = bytes[0];
    let first_ok = first.is_ascii_lowercase() || first.is_ascii_digit();
    first_ok
        && bytes
            .iter()
            .all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || *b == b'-')
}

/// A loopback destination grammar check. Returns the port when `url` is an
/// exact match of Python `service_catalog.DESTINATION` (literal loopback
/// authority, plain path segments, no DNS/decoding/normalization).
pub fn loopback_destination(url: &str) -> Option<u32> {
    const SEG: fn(u8) -> bool = |b: u8| b.is_ascii_alphanumeric() || b == b'_' || b == b'-';
    let rest = url.strip_prefix("http://127.0.0.1:")?;
    let bytes = rest.as_bytes();
    if bytes.is_empty() || !(b'1'..=b'9').contains(&bytes[0]) {
        return None;
    }
    let mut i = 1;
    while i < bytes.len() && i <= 4 && bytes[i].is_ascii_digit() {
        i += 1;
    }
    let port: u32 = rest[..i].parse().ok()?;
    if bytes.get(i) != Some(&b'/') {
        return None;
    }
    let tail = &rest[i + 1..];
    if !tail.is_empty() {
        let body = tail.strip_suffix('/').unwrap_or(tail);
        if body.is_empty() {
            // The tail was exactly "/": no segment precedes the optional slash.
            return None;
        }
        for segment in body.split('/') {
            if segment.is_empty() || !segment.bytes().all(SEG) {
                return None;
            }
        }
    }
    Some(port)
}

/// True when `url` is an approved destination: a loopback match whose port is
/// in the registered range (Python `1024 <= int(match[1]) <= 65535`).
pub fn is_approved_destination(url: &str) -> bool {
    matches!(loopback_destination(url), Some(port) if (1024..=65535).contains(&port))
}

/// Errors from the bounded inventory read. `Io` is the OSError class,
/// `Invalid` the ValueError class; callers collapse both to "unavailable".
#[derive(Debug)]
pub enum InventoryError {
    Io(String),
    Invalid(String),
}

impl std::fmt::Display for InventoryError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            Self::Io(d) | Self::Invalid(d) => f.write_str(d),
        }
    }
}

/// Python `resources.SyntheticJsonAdapter`: read a local fixture confined to
/// the solution directory, size-bounded, duplicate-key-refusing, object-only.
/// The path is resolved per read, so a source repointed outside the solution
/// after startup is refused on the next read.
pub struct InventorySource {
    pub source: PathBuf,
    pub config: PathBuf,
}

impl InventorySource {
    pub fn read(&self) -> Result<Map<String, Value>, InventoryError> {
        let resolved = std::fs::canonicalize(&self.source)
            .map_err(|error| InventoryError::Io(error.to_string()))?;
        let root = self
            .config
            .parent()
            .ok_or_else(|| InventoryError::Invalid("Invalid inventory source".into()))?;
        if resolved == self.config || !resolved.starts_with(root) || !resolved.is_file() {
            return Err(InventoryError::Invalid("Invalid inventory source".into()));
        }
        let file = std::fs::File::open(&resolved).map_err(|e| InventoryError::Io(e.to_string()))?;
        let mut data = Vec::new();
        file.take((SNAPSHOT_LIMIT + 1) as u64)
            .read_to_end(&mut data)
            .map_err(|e| InventoryError::Io(e.to_string()))?;
        if data.len() > SNAPSHOT_LIMIT {
            return Err(InventoryError::Invalid(
                "Inventory snapshot exceeds its size limit".into(),
            ));
        }
        let text = std::str::from_utf8(&data)
            .map_err(|_| InventoryError::Invalid("inventory is not valid UTF-8".into()))?;
        mn_core::json::check_unique_keys(text).map_err(InventoryError::Invalid)?;
        let value: Value =
            serde_json::from_str(text).map_err(|e| InventoryError::Invalid(e.to_string()))?;
        match value {
            Value::Object(map) => Ok(map),
            _ => Err(InventoryError::Invalid(
                "Expected an inventory keyed by resource ID".into(),
            )),
        }
    }
}

/// Normalize a relative source path the way Python `Path(source)` does, then
/// apply the confinement checks. Returns `None` when the path is absolute,
/// contains `..`, or is `.` (all refused by `_approved_observers`).
pub fn confined_relative(source: &str) -> Option<PathBuf> {
    let path = Path::new(source);
    if path.is_absolute() {
        return None;
    }
    let mut normalized = PathBuf::new();
    let mut saw_component = false;
    for component in path.components() {
        match component {
            Component::CurDir => {}
            Component::ParentDir => return None,
            Component::Normal(part) => {
                normalized.push(part);
                saw_component = true;
            }
            _ => return None,
        }
    }
    if !saw_component {
        // Python `relative == Path(".")`: an empty/`.` path is refused.
        return None;
    }
    Some(normalized)
}

/// A small ordered string set used for scope membership and dedup.
pub type IdSet = HashMap<String, ()>;

#[cfg(test)]
mod tests {
    use super::{confined_relative, is_approved_destination, is_resource_id, loopback_destination};

    #[test]
    fn resource_id_grammar_matches_python() {
        assert!(is_resource_id("a"));
        assert!(is_resource_id("resource-0"));
        assert!(is_resource_id(&"a".repeat(63)));
        assert!(!is_resource_id(&"a".repeat(64)));
        assert!(!is_resource_id(""));
        assert!(!is_resource_id("-abc"));
        assert!(!is_resource_id("Abc"));
        assert!(!is_resource_id("a_b"));
        assert!(!is_resource_id("a.b"));
    }

    #[test]
    fn destination_grammar_accepts_only_exact_loopback() {
        assert_eq!(loopback_destination("http://127.0.0.1:8080/"), Some(8080));
        assert_eq!(
            loopback_destination("http://127.0.0.1:8080/console"),
            Some(8080)
        );
        assert_eq!(
            loopback_destination("http://127.0.0.1:8080/a/b/"),
            Some(8080)
        );
        assert!(is_approved_destination("http://127.0.0.1:1024/"));
        assert!(is_approved_destination("http://127.0.0.1:65535/x"));
        for bad in [
            "https://example.invalid/",
            "//127.0.0.1:8080/",
            "http://localhost:8080/",
            "javascript:noop",
            "http://127.0.0.1@other:8080/",
            "http://127.0.0.1:65536/",
            "http://127.0.0.1:80/",
            "http://127.0.0.1:8080//other",
            "http://127.0.0.1:8080/../admin",
            "http://127.0.0.1:8080/%2f",
            "http://127.0.0.1:8080/?next=other",
            "http://127.0.0.1:8080/#other",
            "http://127.0.0.1:8080/\r\n",
            "http://127.0.0.1:8080",
        ] {
            assert!(!is_approved_destination(bad), "accepted {bad:?}");
        }
    }

    #[test]
    fn relative_confinement_matches_python() {
        assert_eq!(
            confined_relative("resource-metrics.json"),
            Some(std::path::PathBuf::from("resource-metrics.json"))
        );
        assert_eq!(
            confined_relative("sub/dir.json"),
            Some(std::path::PathBuf::from("sub/dir.json"))
        );
        assert!(confined_relative("../escape.json").is_none());
        assert!(confined_relative("/abs.json").is_none());
        assert!(confined_relative(".").is_none());
        assert!(confined_relative("./a.json").is_some());
    }
}
