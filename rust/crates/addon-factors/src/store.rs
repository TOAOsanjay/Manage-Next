//! Solution-owned persistence: an exclusive directory lock (flock) held
//! across a read-modify-write transaction, and crash-consistent writes
//! (temporary file in the same directory, fsync(file), atomic rename,
//! fsync(dir)) — the `snapshot.py` + `ledger.py` contract, first used here
//! on the Rust side (gate G2). Pretty-printing follows Python
//! `json.dump(..., ensure_ascii=False, indent=2)` closely enough for the
//! documented file contract; consumers parse, never diff bytes.

use std::path::Path;

use rustix::fd::OwnedFd;
use rustix::fs::{FlockOperation, OFlags};
use rustix::io::Errno;

use crate::state;

#[derive(Debug)]
pub enum StoreError {
    /// The file is missing, unreadable or unparseable: the adapter reports
    /// 503 to an authorized reader, never an empty page.
    Unavailable(String),
    Io(String),
}

/// Exclusive flock on the solution directory (an `O_DIRECTORY` fd), held
/// for the lifetime of the value — the Python `locked_directory` contract.
pub struct DirectoryLock {
    /// Held for the lock's lifetime; `Drop` (close) releases the flock.
    _fd: OwnedFd,
}

impl DirectoryLock {
    pub fn acquire(directory: &Path) -> Result<Self, StoreError> {
        let fd = rustix::fs::open(
            directory,
            OFlags::RDONLY | OFlags::DIRECTORY,
            rustix::fs::Mode::empty(),
        )
        .map_err(|error| StoreError::Io(error.to_string()))?;
        match rustix::fs::flock(&fd, FlockOperation::LockExclusive) {
            Ok(()) => Ok(Self { _fd: fd }),
            Err(Errno::INTR) => {
                rustix::fs::flock(&fd, FlockOperation::LockExclusive)
                    .map_err(|error| StoreError::Io(error.to_string()))?;
                Ok(Self { _fd: fd })
            }
            Err(error) => Err(StoreError::Io(error.to_string())),
        }
    }
}

fn fsync(path: &Path) -> std::io::Result<()> {
    use std::os::fd::AsFd;
    let file = std::fs::File::open(path)?;
    rustix::fs::fsync(file.as_fd()).map_err(std::io::Error::from)
}

/// Crash-consistent replace: tmp in the same directory, fsync(file),
/// rename, fsync(dir). The caller holds the directory lock.
pub fn write_atomic(path: &Path, contents: &str) -> Result<(), StoreError> {
    let mut random = [0u8; 8];
    rustix::rand::getrandom(&mut random, rustix::rand::GetRandomFlags::empty())
        .map_err(|error| StoreError::Io(error.to_string()))?;
    let name = format!(
        ".{}-{}.tmp",
        path.file_name()
            .map(|value| value.to_string_lossy().to_string())
            .unwrap_or_else(|| "state".into()),
        crate::totp::to_hex(&random)
    );
    let temporary = path
        .parent()
        .expect("file inside the solution directory")
        .join(name);
    let result = (|| -> std::io::Result<()> {
        std::fs::write(&temporary, contents)?;
        fsync(&temporary)?;
        std::fs::rename(&temporary, path)?;
        if let Some(directory) = path.parent() {
            fsync(directory)?;
        }
        Ok(())
    })();
    if result.is_err() {
        let _ = std::fs::remove_file(&temporary);
    }
    result.map_err(|error| StoreError::Io(error.to_string()))
}

/// Read and validate the factor state; returns the raw bytes' revision
/// (sha256 hex) alongside the parsed store.
pub fn read_store(path: &Path) -> Result<(String, state::Store), StoreError> {
    let raw = std::fs::read_to_string(path)
        .map_err(|error| StoreError::Unavailable(error.to_string()))?;
    let store = state::parse_store(&raw).map_err(StoreError::Unavailable)?;
    Ok((state::sha256_hex(raw.as_bytes()), store))
}

/// Read and validate the personal security-event journal.
pub fn read_journal(path: &Path) -> Result<Vec<state::Event>, StoreError> {
    let raw = std::fs::read_to_string(path)
        .map_err(|error| StoreError::Unavailable(error.to_string()))?;
    state::parse_journal(&raw).map_err(StoreError::Unavailable)
}

/// Serialize like Python `json.dump(value, file, ensure_ascii=False,
/// indent=2)` plus a trailing newline: two-space indent, `": "` keys,
/// empty containers stay `{}` / `[]`, non-ASCII raw.
pub fn pretty_json(value: &serde_json::Value) -> String {
    let mut out = String::new();
    write_json(value, 0, &mut out);
    out.push('\n');
    out
}

fn write_json(value: &serde_json::Value, indent: usize, out: &mut String) {
    let pad = "  ".repeat(indent);
    let inner = "  ".repeat(indent + 1);
    match value {
        serde_json::Value::Object(map) => {
            if map.is_empty() {
                out.push_str("{}");
                return;
            }
            out.push_str("{\n");
            let last = map.len() - 1;
            for (index, (key, item)) in map.iter().enumerate() {
                out.push_str(&inner);
                out.push_str(&mn_core::json::dumps_string(key));
                out.push_str(": ");
                write_json(item, indent + 1, out);
                if index < last {
                    out.push(',');
                }
                out.push('\n');
            }
            out.push_str(&pad);
            out.push('}');
        }
        serde_json::Value::Array(items) => {
            if items.is_empty() {
                out.push_str("[]");
                return;
            }
            out.push_str("[\n");
            let last = items.len() - 1;
            for (index, item) in items.iter().enumerate() {
                out.push_str(&inner);
                write_json(item, indent + 1, out);
                if index < last {
                    out.push(',');
                }
                out.push('\n');
            }
            out.push_str(&pad);
            out.push(']');
        }
        serde_json::Value::String(text) => out.push_str(&mn_core::json::dumps_string(text)),
        // Numbers, booleans and null render identically in Python and serde.
        other => out.push_str(&other.to_string()),
    }
}

#[cfg(test)]
mod tests {
    use super::{pretty_json, write_atomic, DirectoryLock};
    use serde_json::json;

    #[test]
    fn pretty_matches_python_indent_two() {
        let value = json!({
            "version": 1,
            "accounts": {
                "alice": {"passkeys": [], "second_factor": true},
            },
            "empty": {},
            "items": [1, "café", null, true],
        });
        let expected = "{\n  \"version\": 1,\n  \"accounts\": {\n    \"alice\": {\n      \"passkeys\": [],\n      \"second_factor\": true\n    }\n  },\n  \"empty\": {},\n  \"items\": [\n    1,\n    \"café\",\n    null,\n    true\n  ]\n}\n";
        assert_eq!(pretty_json(&value), expected);
        assert_eq!(pretty_json(&json!({})), "{}\n");
        assert_eq!(pretty_json(&json!([])), "[]\n");
    }

    #[test]
    fn atomic_write_replaces_under_the_directory_lock() {
        let dir = std::env::temp_dir().join(format!("mn-factors-store-{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        let path = dir.join("state.json");
        std::fs::write(&path, "before").unwrap();
        let _lock = DirectoryLock::acquire(&dir).unwrap();
        write_atomic(&path, "{\"after\": true}\n").unwrap();
        assert_eq!(
            std::fs::read_to_string(&path).unwrap(),
            "{\"after\": true}\n"
        );
        // No temporary files survive the replace.
        let leftovers: Vec<_> = std::fs::read_dir(&dir)
            .unwrap()
            .filter_map(|entry| entry.ok())
            .filter(|entry| entry.file_name().to_string_lossy().ends_with(".tmp"))
            .collect();
        assert!(leftovers.is_empty());
        std::fs::remove_dir_all(&dir).unwrap();
    }
}
