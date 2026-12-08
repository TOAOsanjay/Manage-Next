//! Journal persistence with `snapshot.py` parity: `flock(LOCK_EX)` on an
//! `O_DIRECTORY` file descriptor, a temporary file in the same directory and
//! an atomic replace. No fsync: the catalog journal mirrors `write_snapshot`,
//! not the ledger's crash-consistency contract (that arrives with gate G2).

use std::fs::File;
use std::io::{Read, Write};
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicU64, Ordering};

use rustix::fs::{flock, FlockOperation};

use crate::json::{check_unique_keys, dumps_indent2};

#[derive(Debug)]
pub enum JournalError {
    /// OSError-class failure (unreadable directory, missing file, IO error).
    Io(String),
    /// ValueError-class failure (symlinked journal, invalid events).
    Invalid(String),
}

impl std::fmt::Display for JournalError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            Self::Io(detail) | Self::Invalid(detail) => f.write_str(detail),
        }
    }
}

impl std::error::Error for JournalError {}

/// Holds `flock(LOCK_EX)` on the directory until dropped (Python
/// `locked_directory`: the lock lives for the whole read-modify-write).
pub struct DirectoryLock {
    _file: File,
}

pub fn lock_directory(directory: &Path) -> Result<DirectoryLock, JournalError> {
    let file = File::open(directory).map_err(|error| JournalError::Io(error.to_string()))?;
    flock(&file, FlockOperation::LockExclusive)
        .map_err(|error| JournalError::Io(error.to_string()))?;
    Ok(DirectoryLock { _file: file })
}

/// Read, amend and atomically rewrite a local journal file.
///
/// Parity with `service_catalog._record` + `snapshot.write_snapshot`:
/// - the directory lock is held for the whole cycle;
/// - a missing journal is an IO error, a symlinked journal is invalid
///   (`path.resolve(strict=True) != path`); neither creates the file;
/// - duplicate JSON keys are refused before `amend` sees the value;
/// - the replacement is written to a temporary file in the same directory
///   and renamed; `replace_eio` is the injected rename fault — the journal
///   stays byte-identical and no temporary file remains.
pub fn locked_rewrite<F>(path: &Path, replace_eio: bool, amend: F) -> Result<(), JournalError>
where
    F: FnOnce(serde_json::Value) -> Result<serde_json::Value, JournalError>,
{
    let parent = path
        .parent()
        .ok_or_else(|| JournalError::Invalid("Expected a local journal".into()))?;
    let _lock = lock_directory(parent)?;
    let resolved =
        std::fs::canonicalize(path).map_err(|error| JournalError::Io(error.to_string()))?;
    if resolved != path || !path.is_file() {
        return Err(JournalError::Invalid("Expected a local journal".into()));
    }
    let raw = std::fs::read_to_string(path).map_err(|error| JournalError::Io(error.to_string()))?;
    check_unique_keys(&raw).map_err(JournalError::Invalid)?;
    let value: serde_json::Value =
        serde_json::from_str(&raw).map_err(|error| JournalError::Invalid(error.to_string()))?;
    let updated = amend(value)?;
    let mut body = dumps_indent2(&updated);
    body.push('\n');

    let temp = unique_temp_path(parent);
    {
        let mut file = std::fs::OpenOptions::new()
            .write(true)
            .create_new(true)
            .open(&temp)
            .map_err(|error| JournalError::Io(error.to_string()))?;
        if let Err(error) = file.write_all(body.as_bytes()) {
            let _ = std::fs::remove_file(&temp);
            return Err(JournalError::Io(error.to_string()));
        }
    }
    let result = if replace_eio {
        Err(JournalError::Io("synthetic write failure".into()))
    } else {
        std::fs::rename(&temp, path).map_err(|error| JournalError::Io(error.to_string()))
    };
    // Python `finally: temporary.unlink(missing_ok=True)`.
    let _ = std::fs::remove_file(&temp);
    result
}

static TEMP_COUNTER: AtomicU64 = AtomicU64::new(0);

/// A `tmpXXXXXXXX`-style path in `parent` that does not exist yet.
fn unique_temp_path(parent: &Path) -> PathBuf {
    loop {
        let mut bytes = [0u8; 4];
        if let Ok(mut file) = File::open("/dev/urandom") {
            let _ = file.read_exact(&mut bytes);
        }
        let counter = TEMP_COUNTER.fetch_add(1, Ordering::SeqCst);
        let random = u32::from_ne_bytes(bytes);
        let name = format!("tmp{:08x}{:x}{}", random, std::process::id(), counter);
        let candidate = parent.join(name);
        if !candidate.exists() {
            return candidate;
        }
    }
}

#[cfg(test)]
mod tests {
    use super::{locked_rewrite, JournalError};
    use serde_json::json;
    use std::path::PathBuf;
    use std::sync::atomic::{AtomicU64, Ordering};

    static COUNTER: AtomicU64 = AtomicU64::new(0);

    fn temp_dir() -> PathBuf {
        let dir = std::env::temp_dir().join(format!(
            "mn-journal-test-{}-{}",
            std::process::id(),
            COUNTER.fetch_add(1, Ordering::SeqCst)
        ));
        std::fs::create_dir_all(&dir).unwrap();
        dir
    }

    fn append_event(value: serde_json::Value) -> Result<serde_json::Value, JournalError> {
        let mut events = value.as_array().cloned().unwrap_or_default();
        events.push(json!({"time": "t", "actor": "a", "action": "x", "outcome": "success"}));
        Ok(json!(events))
    }

    #[test]
    fn appends_atomically_and_keeps_format() {
        let dir = temp_dir();
        let journal = dir.join("journal.json");
        std::fs::write(&journal, "[]").unwrap();
        locked_rewrite(&journal, false, append_event).unwrap();
        let text = std::fs::read_to_string(&journal).unwrap();
        assert!(text.ends_with('\n'));
        let parsed: serde_json::Value = serde_json::from_str(&text).unwrap();
        assert_eq!(parsed.as_array().unwrap().len(), 1);
        // No temporary residue.
        assert_eq!(std::fs::read_dir(&dir).unwrap().count(), 1);
        std::fs::remove_dir_all(&dir).unwrap();
    }

    #[test]
    fn injected_replace_fault_leaves_journal_untouched() {
        let dir = temp_dir();
        let journal = dir.join("journal.json");
        std::fs::write(&journal, "[]").unwrap();
        let result = locked_rewrite(&journal, true, append_event);
        assert!(matches!(result, Err(JournalError::Io(_))));
        assert_eq!(std::fs::read_to_string(&journal).unwrap(), "[]");
        assert_eq!(std::fs::read_dir(&dir).unwrap().count(), 1);
        std::fs::remove_dir_all(&dir).unwrap();
    }

    #[test]
    fn missing_symlinked_or_invalid_journals_fail_closed() {
        let dir = temp_dir();
        let journal = dir.join("journal.json");
        // Missing: IO error, nothing created.
        assert!(matches!(
            locked_rewrite(&journal, false, append_event),
            Err(JournalError::Io(_))
        ));
        assert!(!journal.exists());
        // Symlink: invalid, target untouched.
        let target = dir.join("target.json");
        std::fs::write(&target, "[]").unwrap();
        std::os::unix::fs::symlink(&target, &journal).unwrap();
        assert!(matches!(
            locked_rewrite(&journal, false, append_event),
            Err(JournalError::Invalid(_))
        ));
        assert_eq!(std::fs::read_to_string(&target).unwrap(), "[]");
        std::fs::remove_file(&journal).unwrap();
        // A non-list is refused by the amend callback; duplicate keys are
        // refused by the journal reader before amend sees them. Either way the
        // file is left byte-identical. (Per-event validation is the block's
        // own amend callback; see the catalog journal.)
        for raw in ["{}", "{\"a\":1,\"a\":2}"] {
            std::fs::write(&journal, raw).unwrap();
            let amend = |value: serde_json::Value| {
                if !value.is_array() {
                    return Err(JournalError::Invalid("Expected a catalog journal".into()));
                }
                Ok(value)
            };
            assert!(matches!(
                locked_rewrite(&journal, false, amend),
                Err(JournalError::Invalid(_))
            ));
            assert_eq!(std::fs::read_to_string(&journal).unwrap(), raw);
        }
        std::fs::remove_dir_all(&dir).unwrap();
    }
}
