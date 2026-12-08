//! The local content-addressed storage adapter: synthetic intake content
//! lives in the solution's `storage` directory under its sha256 digest, so a
//! duplicate can never claim a second file. Writes go through a temporary
//! file with fsync and an atomic rename (the journal's crash-consistency
//! contract); a directory that cannot be created or written makes the
//! adapter fail closed and nothing is recorded.

use std::io::Write;
use std::path::Path;

fn nanos() -> Result<u128, String> {
    std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map(|elapsed| elapsed.as_nanos())
        .map_err(|error| error.to_string())
}

/// Store `content` as `dir/digest`. The caller has already checked that the
/// digest is new, so an existing file is replaced with identical bytes.
pub fn write(dir: &Path, digest: &str, content: &[u8]) -> Result<(), String> {
    std::fs::create_dir_all(dir).map_err(|error| error.to_string())?;
    let target = dir.join(digest);
    let temp = dir.join(format!(
        ".partner-intake-{}-{}.tmp",
        std::process::id(),
        nanos()?
    ));
    let owned = rustix::fs::open(
        &temp,
        rustix::fs::OFlags::WRONLY | rustix::fs::OFlags::CREATE | rustix::fs::OFlags::EXCL,
        rustix::fs::Mode::RUSR | rustix::fs::Mode::WUSR,
    )
    .map_err(|error| {
        let _ = std::fs::remove_file(&temp);
        error.to_string()
    })?;
    let mut file = std::fs::File::from(owned);
    let written = (|| -> Result<(), String> {
        file.write_all(content).map_err(|error| error.to_string())?;
        file.flush().map_err(|error| error.to_string())?;
        file.sync_all().map_err(|error| error.to_string())?;
        Ok(())
    })();
    drop(file);
    if let Err(error) = written {
        let _ = std::fs::remove_file(&temp);
        return Err(error);
    }
    if let Err(error) = std::fs::rename(&temp, &target) {
        let _ = std::fs::remove_file(&temp);
        return Err(error.to_string());
    }
    Ok(())
}

/// Remove `dir/digest`. A file that is already gone is success: disposal is
/// idempotent. Any other failure is reported so the caller can name the
/// orphaned file instead of pretending the content was removed.
pub fn remove(dir: &Path, digest: &str) -> Result<(), String> {
    match std::fs::remove_file(dir.join(digest)) {
        Ok(()) => Ok(()),
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => Ok(()),
        Err(error) => Err(error.to_string()),
    }
}

#[cfg(test)]
mod tests {
    use super::{remove, write};
    use std::path::PathBuf;

    fn temp_dir(name: &str) -> PathBuf {
        let dir = std::env::temp_dir().join(format!(
            "mn-partner-intake-storage-{}-{}",
            std::process::id(),
            name
        ));
        let _ = std::fs::remove_dir_all(&dir);
        std::fs::create_dir_all(&dir).unwrap();
        dir
    }

    #[test]
    fn stores_content_addressed_and_removes_idempotently() {
        let dir = temp_dir("roundtrip").join("storage");
        let digest = "a".repeat(64);
        write(&dir, &digest, b"Synthetic-01").unwrap();
        assert_eq!(std::fs::read(dir.join(&digest)).unwrap(), b"Synthetic-01");
        // No temporary file survives the atomic rename.
        assert_eq!(std::fs::read_dir(&dir).unwrap().count(), 1);
        remove(&dir, &digest).unwrap();
        assert!(!dir.join(&digest).exists());
        // Removing twice is success; the directory itself stays.
        remove(&dir, &digest).unwrap();
        std::fs::remove_dir_all(dir.parent().unwrap()).unwrap();
    }

    #[test]
    fn unusable_storage_fails_closed() {
        let dir = temp_dir("blocked");
        // A regular file where the storage directory must be: create_dir_all
        // and every write fail, and nothing partial is left behind.
        let blocker = dir.join("storage");
        std::fs::write(&blocker, b"not a directory").unwrap();
        assert!(write(&blocker, &"b".repeat(64), b"content").is_err());
        // A read-only directory refuses removal of a stored digest.
        let readonly = dir.join("readonly");
        std::fs::create_dir(&readonly).unwrap();
        let digest = "c".repeat(64);
        std::fs::write(readonly.join(&digest), b"content").unwrap();
        let mut permissions = std::fs::metadata(&readonly).unwrap().permissions();
        use std::os::unix::fs::PermissionsExt;
        permissions.set_mode(0o500);
        std::fs::set_permissions(&readonly, permissions.clone()).unwrap();
        let result = if rustix::process::getuid().is_root() {
            // Root bypasses directory permissions; the refusal cannot be
            // observed, so only the non-root path asserts.
            Ok(())
        } else {
            remove(&readonly, &digest)
        };
        assert!(result.is_err());
        permissions.set_mode(0o700);
        std::fs::set_permissions(&readonly, permissions.clone()).unwrap();
        std::fs::remove_dir_all(&dir).unwrap();
    }
}
