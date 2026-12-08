//! The local delivery adapter: issued sign-in codes land in the solution's
//! outbox file (a JSON array) under the same flock + tmp + fsync + rename
//! grammar as the state store. This is the synthetic stand-in for a message
//! boundary; a missing directory, an unwritable file or a corrupt outbox is
//! an honest `Unavailable`, and the ceremony answers 503 without issuing a
//! code — delivery availability is checked before identity resolution, so
//! the outage never reveals which identities exist.

use std::path::Path;

use rustix::fs::{FlockOperation, OFlags};
use serde_json::Value;

use crate::crypto;

#[derive(Debug)]
pub enum DeliveryError {
    Unavailable,
}

/// Append one issued code to the outbox. The outbox is created on first
/// use; an existing file must be a JSON array of objects.
pub fn deliver(outbox: &Path, identity: &str, code: &str, now: i64) -> Result<(), DeliveryError> {
    match std::fs::symlink_metadata(outbox) {
        Ok(metadata) if metadata.file_type().is_symlink() => {
            return Err(DeliveryError::Unavailable)
        }
        Ok(_) => {}
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => {}
        Err(_) => return Err(DeliveryError::Unavailable),
    }
    let parent = outbox
        .parent()
        .filter(|parent| parent.is_dir())
        .ok_or(DeliveryError::Unavailable)?;
    let directory = rustix::fs::open(
        parent,
        OFlags::RDONLY | OFlags::DIRECTORY,
        rustix::fs::Mode::empty(),
    )
    .map_err(|_| DeliveryError::Unavailable)?;
    let result = (|| {
        rustix::fs::flock(&directory, FlockOperation::LockExclusive)
            .map_err(|_| DeliveryError::Unavailable)?;
        deliver_locked(outbox, identity, code, now)
    })();
    let _ = rustix::fs::flock(&directory, FlockOperation::Unlock);
    result
}

/// True when the adapter can currently accept deliveries: the parent
/// directory exists and an existing outbox is a readable JSON array.
pub fn available(outbox: &Path) -> bool {
    match std::fs::symlink_metadata(outbox) {
        Ok(metadata) if metadata.file_type().is_symlink() => return false,
        Ok(metadata) if !metadata.is_file() => return false,
        Ok(_) => {}
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => {
            return outbox.parent().is_some_and(|parent| parent.is_dir())
        }
        Err(_) => return false,
    }
    match std::fs::read(outbox) {
        Ok(raw) => serde_json::from_slice::<Value>(&raw)
            .ok()
            .and_then(|value| value.as_array().map(|entries| entries.len()))
            .is_some(),
        Err(_) => false,
    }
}

fn deliver_locked(outbox: &Path, identity: &str, code: &str, now: i64) -> Result<(), DeliveryError> {
    let mut entries = match std::fs::read(outbox) {
        Ok(raw) => {
            let text = String::from_utf8(raw).map_err(|_| DeliveryError::Unavailable)?;
            if mn_core::json::check_unique_keys(&text).is_err() {
                return Err(DeliveryError::Unavailable);
            }
            let value: Value =
                serde_json::from_str(&text).map_err(|_| DeliveryError::Unavailable)?;
            value
                .as_array()
                .ok_or(DeliveryError::Unavailable)?
                .clone()
        }
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => Vec::new(),
        Err(_) => return Err(DeliveryError::Unavailable),
    };
    entries.push(serde_json::json!({
        "identity": identity,
        "code": code,
        "issued_at": crypto::canonical_utc(now),
    }));
    let mut body = serde_json::to_string(&Value::Array(entries)).expect("serialization");
    body.push('\n');
    atomic_write(outbox, body.as_bytes())
}

fn atomic_write(path: &Path, body: &[u8]) -> Result<(), DeliveryError> {
    let parent = path.parent().ok_or(DeliveryError::Unavailable)?;
    let temp = parent.join(format!(
        ".signin-outbox-{}-{}.tmp",
        std::process::id(),
        std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .map_err(|_| DeliveryError::Unavailable)?
            .as_nanos()
    ));
    let owned = rustix::fs::open(
        &temp,
        OFlags::WRONLY | OFlags::CREATE | OFlags::EXCL,
        rustix::fs::Mode::RUSR | rustix::fs::Mode::WUSR,
    )
    .map_err(|_| {
        let _ = std::fs::remove_file(&temp);
        DeliveryError::Unavailable
    })?;
    let mut file = std::fs::File::from(owned);
    let written = (|| -> Result<(), DeliveryError> {
        use std::io::Write;
        file.write_all(body).map_err(|_| DeliveryError::Unavailable)?;
        file.flush().map_err(|_| DeliveryError::Unavailable)?;
        file.sync_all().map_err(|_| DeliveryError::Unavailable)?;
        Ok(())
    })();
    drop(file);
    if let Err(error) = written {
        let _ = std::fs::remove_file(&temp);
        return Err(error);
    }
    std::fs::rename(&temp, path).map_err(|error| {
        let _ = std::fs::remove_file(&temp);
        let _ = error;
        DeliveryError::Unavailable
    })
}
