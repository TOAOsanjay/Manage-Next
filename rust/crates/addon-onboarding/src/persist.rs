//! Crash-consistent persistence: exclusive directory lock, atomic replace
//! with fsync of file and directory, and file-mode preservation. Mirrors the
//! Python contract (`snapshot.locked_directory` + `ledger._write`): writers
//! serialize on the solution directory, readers never see a partial file.

use std::path::Path;

use rustix::fd::OwnedFd;
use rustix::fs::{FlockOperation, Mode, OFlags};

/// Exclusive `flock` on the solution directory, held for one read-modify-write
/// cycle. The lock is released when the guard is dropped.
pub struct DirectoryLock {
    fd: OwnedFd,
}

impl DirectoryLock {
    pub fn acquire(dir: &Path) -> std::io::Result<Self> {
        let fd = rustix::fs::open(
            dir,
            OFlags::RDONLY | OFlags::DIRECTORY | OFlags::CLOEXEC,
            Mode::empty(),
        )?;
        rustix::fs::flock(&fd, FlockOperation::LockExclusive)?;
        Ok(Self { fd })
    }
}

impl Drop for DirectoryLock {
    fn drop(&mut self) {
        let _ = rustix::fs::flock(&self.fd, FlockOperation::Unlock);
    }
}

fn counter() -> u64 {
    use std::sync::atomic::{AtomicU64, Ordering};
    static COUNTER: AtomicU64 = AtomicU64::new(0);
    COUNTER.fetch_add(1, Ordering::SeqCst)
}

/// Serialize `value` exactly like Python `json.dumps(value, ensure_ascii=False,
/// indent=2)` plus a trailing newline, then replace `path` atomically while
/// preserving its mode. `path` must exist (its mode is carried over).
pub fn write_atomic(path: &Path, value: &serde_json::Value) -> std::io::Result<()> {
    use std::io::Write;

    let mode = std::fs::metadata(path)?.permissions();
    let mut body = serde_json::to_string_pretty(value)
        .map_err(|error| std::io::Error::new(std::io::ErrorKind::InvalidData, error))?;
    body.push('\n');

    let parent = path
        .parent()
        .ok_or_else(|| std::io::Error::new(std::io::ErrorKind::InvalidInput, "no parent"))?;
    let name = path
        .file_name()
        .ok_or_else(|| std::io::Error::new(std::io::ErrorKind::InvalidInput, "no file name"))?
        .to_string_lossy();
    let tmp = parent.join(format!(".{name}.{}-{}.tmp", std::process::id(), counter()));

    let result = (|| -> std::io::Result<()> {
        let mut file = std::fs::File::create(&tmp)?;
        file.write_all(body.as_bytes())?;
        file.flush()?;
        rustix::fs::fsync(&file)?;
        drop(file);
        std::fs::set_permissions(&tmp, mode)?;
        std::fs::rename(&tmp, path)?;
        let dir = rustix::fs::open(
            parent,
            OFlags::RDONLY | OFlags::DIRECTORY | OFlags::CLOEXEC,
            Mode::empty(),
        )?;
        rustix::fs::fsync(&dir)?;
        Ok(())
    })();
    if result.is_err() {
        let _ = std::fs::remove_file(&tmp);
    }
    result
}

#[cfg(test)]
mod tests {
    use super::{write_atomic, DirectoryLock};
    use std::os::unix::fs::PermissionsExt;

    #[test]
    fn replaces_atomically_preserving_mode_and_format() {
        let dir = std::env::temp_dir().join(format!("mn-onboarding-persist-{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        let path = dir.join("journal.json");
        std::fs::write(&path, "[]\n").unwrap();
        std::fs::set_permissions(&path, std::fs::Permissions::from_mode(0o660)).unwrap();

        let lock = DirectoryLock::acquire(&dir).unwrap();
        let value = serde_json::json!({"scope": "workshop", "progress": {}});
        write_atomic(&path, &value).unwrap();
        drop(lock);

        let text = std::fs::read_to_string(&path).unwrap();
        assert!(text.ends_with("}\n"), "{text:?}");
        assert!(text.contains("\n  \"scope\": \"workshop\""), "{text:?}");
        assert_eq!(
            std::fs::metadata(&path).unwrap().permissions().mode() & 0o777,
            0o660
        );
        assert!(!dir.read_dir().unwrap().any(|entry| entry
            .unwrap()
            .file_name()
            .to_string_lossy()
            .contains(".tmp")));
        std::fs::remove_dir_all(&dir).unwrap();
    }

    #[test]
    fn write_failure_leaves_the_original_in_place() {
        let dir = std::env::temp_dir().join(format!("mn-onboarding-fail-{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        let path = dir.join("journal.json");
        std::fs::write(&path, "{}\n").unwrap();
        // A directory in place of the target makes rename fail.
        let blocked = dir.join("blocked.json");
        std::fs::create_dir_all(&blocked).unwrap();
        assert!(write_atomic(&blocked, &serde_json::json!({"x": 1})).is_err());
        assert_eq!(std::fs::read_to_string(&path).unwrap(), "{}\n");
        std::fs::remove_dir_all(&dir).unwrap();
    }
}
