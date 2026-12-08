//! The time-limited authentication state store: one JSON file inside the
//! solution directory, mutated in flock-guarded read-modify-write cycles
//! with tmp + fsync + rename crash consistency (the ledger/journal
//! grammar). Every record is typed and carries a canonical-UTC expiry;
//! reads never expose digests or codes to HTTP clients.

use std::path::Path;

use rustix::fs::{FlockOperation, OFlags};
use serde_json::{Map, Value};

use crate::crypto;

#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord)]
pub enum Kind {
    /// An issued sign-in code (stored as a SHA-256 digest only).
    Code,
    /// A single-use passkey challenge.
    Challenge,
    /// A pending second-factor challenge after a successful primary step.
    SecondFactor,
    /// A created session (account session when `scope` is absent).
    Session,
    /// A single-use account-to-scope handoff.
    Handoff,
    /// A consumed recovery code digest; never expires in practice so the
    /// replay stays denied until #107 replaces the codes.
    ConsumedRecovery,
    /// One shared-rate-limit bucket window (`id` is the bucket name).
    Rate,
}

impl Kind {
    pub fn as_str(self) -> &'static str {
        match self {
            Self::Code => "code",
            Self::Challenge => "challenge",
            Self::SecondFactor => "second_factor",
            Self::Session => "session",
            Self::Handoff => "handoff",
            Self::ConsumedRecovery => "consumed_recovery",
            Self::Rate => "rate",
        }
    }

    fn parse(value: &str) -> Option<Self> {
        Some(match value {
            "code" => Self::Code,
            "challenge" => Self::Challenge,
            "second_factor" => Self::SecondFactor,
            "session" => Self::Session,
            "handoff" => Self::Handoff,
            "consumed_recovery" => Self::ConsumedRecovery,
            "rate" => Self::Rate,
            _ => return None,
        })
    }
}

/// One typed state record. Field presence is kind-dependent and validated
/// on every read; `digest` never leaves the store.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Record {
    pub kind: Kind,
    pub id: String,
    pub identity: Option<String>,
    pub scope: Option<String>,
    pub digest: Option<String>,
    /// Expiry instant, epoch seconds.
    pub expires: i64,
    pub window_start: Option<i64>,
    pub attempts: Option<i64>,
}

impl Record {
    pub fn expired(&self, now: i64) -> bool {
        self.expires <= now
    }
}

#[derive(Debug)]
pub enum StoreError {
    Io(String),
    /// The stored file violates the record contract; every request answers
    /// an honest 503, never a silent reset.
    Corrupt(String),
}

impl std::fmt::Display for StoreError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            Self::Io(detail) | Self::Corrupt(detail) => f.write_str(detail),
        }
    }
}

impl std::error::Error for StoreError {}

fn corrupt(detail: &str) -> StoreError {
    StoreError::Corrupt(detail.to_string())
}

fn to_json(record: &Record) -> Map<String, Value> {
    let mut map = Map::new();
    map.insert("kind".into(), Value::String(record.kind.as_str().to_string()));
    map.insert("id".into(), Value::String(record.id.clone()));
    if let Some(identity) = &record.identity {
        map.insert("identity".into(), Value::String(identity.clone()));
    }
    if let Some(scope) = &record.scope {
        map.insert("scope".into(), Value::String(scope.clone()));
    }
    if let Some(digest) = &record.digest {
        map.insert("digest".into(), Value::String(digest.clone()));
    }
    map.insert(
        "expires".into(),
        Value::String(crypto::canonical_utc(record.expires)),
    );
    if let Some(window_start) = record.window_start {
        map.insert("window_start".into(), Value::from(window_start));
    }
    if let Some(attempts) = record.attempts {
        map.insert("attempts".into(), Value::from(attempts));
    }
    map
}

fn from_json(value: &Value) -> Result<Record, StoreError> {
    let map = value
        .as_object()
        .ok_or_else(|| corrupt("Invalid state record"))?;
    let text = |key: &str| -> Result<Option<String>, StoreError> {
        match map.get(key) {
            None => Ok(None),
            Some(value) => match value.as_str() {
                Some(text) => Ok(Some(text.to_string())),
                None => Err(corrupt("Invalid state record field")),
            },
        }
    };
    let int = |key: &str| -> Result<Option<i64>, StoreError> {
        match map.get(key) {
            None => Ok(None),
            Some(value) => match value.as_i64() {
                Some(number) => Ok(Some(number)),
                None => Err(corrupt("Invalid state record field")),
            },
        }
    };
    let kind = Kind::parse(
        map.get("kind")
            .and_then(Value::as_str)
            .ok_or_else(|| corrupt("Invalid state record kind"))?,
    )
    .ok_or_else(|| corrupt("Unknown state record kind"))?;
    let id = text("id")?
        .filter(|id| !id.is_empty())
        .ok_or_else(|| corrupt("Invalid state record id"))?;
    let identity = text("identity")?;
    let scope = text("scope")?;
    let digest = text("digest")?;
    let expires = crypto::epoch_of(
        &text("expires")?
            .ok_or_else(|| corrupt("Invalid state record expiry"))?,
    )
    .ok_or_else(|| corrupt("Invalid state record expiry"))?;
    let window_start = int("window_start")?;
    let attempts = int("attempts")?;

    // Per-kind field contract: exact presence, nothing unknown.
    let valid = match kind {
        Kind::Code => {
            identity.is_some() && digest.is_some() && scope.is_none()
                && window_start.is_none() && attempts.is_none()
        }
        Kind::Challenge | Kind::SecondFactor => {
            identity.is_some() && digest.is_none() && scope.is_none()
                && window_start.is_none() && attempts.is_none()
        }
        Kind::Session => {
            identity.is_some() && digest.is_none() && window_start.is_none()
                && attempts.is_none()
        }
        Kind::Handoff => {
            identity.is_some() && scope.is_some() && digest.is_none()
                && window_start.is_none() && attempts.is_none()
        }
        Kind::ConsumedRecovery => {
            identity.is_some() && digest.is_some() && window_start.is_none()
                && attempts.is_none()
        }
        Kind::Rate => {
            identity.is_none() && scope.is_none() && digest.is_none()
                && window_start.is_some() && attempts.is_some()
        }
    };
    let known: std::collections::HashSet<&str> = [
        "kind",
        "id",
        "identity",
        "scope",
        "digest",
        "expires",
        "window_start",
        "attempts",
    ]
    .into_iter()
    .collect();
    if !valid || !map.keys().all(|key| known.contains(key.as_str())) {
        return Err(corrupt("State record fields do not match its kind"));
    }
    Ok(Record {
        kind,
        id,
        identity,
        scope,
        digest,
        expires,
        window_start,
        attempts,
    })
}

fn parse_file(text: &str) -> Result<Vec<Record>, StoreError> {
    mn_core::json::check_unique_keys(text).map_err(|_| corrupt("Duplicate JSON field"))?;
    let value: Value =
        serde_json::from_str(text).map_err(|error| corrupt(&error.to_string()))?;
    let object = value
        .as_object()
        .ok_or_else(|| corrupt("Invalid state store"))?;
    if object.len() != 2
        || object.get("version").and_then(Value::as_i64) != Some(1)
    {
        return Err(corrupt("Invalid state store"));
    }
    let records = object
        .get("records")
        .and_then(Value::as_array)
        .ok_or_else(|| corrupt("Invalid state store"))?;
    records.iter().map(from_json).collect()
}

fn read_path(path: &Path) -> Result<Vec<Record>, StoreError> {
    match std::fs::symlink_metadata(path) {
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => return Ok(Vec::new()),
        Err(error) => return Err(StoreError::Io(error.to_string())),
        Ok(metadata) if metadata.file_type().is_symlink() => {
            return Err(corrupt("State store must not be a symlink"))
        }
        Ok(_) => {}
    }
    let raw = std::fs::read(path).map_err(|error| StoreError::Io(error.to_string()))?;
    let text = std::str::from_utf8(&raw)
        .map_err(|_| corrupt("state store is not valid UTF-8"))?;
    parse_file(text)
}

fn write_records(path: &Path, records: &[Record]) -> Result<(), StoreError> {
    let array: Vec<Value> = records.iter().map(to_json).map(Value::Object).collect();
    let document = serde_json::json!({"version": 1, "records": array});
    let mut body = serde_json::to_string(&document).expect("serialization cannot fail");
    body.push('\n');
    let parent = path
        .parent()
        .ok_or_else(|| corrupt("state store has no parent directory"))?;
    let temp = parent.join(format!(
        ".signin-{}-{}.tmp",
        std::process::id(),
        std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .map_err(|error| StoreError::Io(error.to_string()))?
            .as_nanos()
    ));
    let owned = rustix::fs::open(
        &temp,
        OFlags::WRONLY | OFlags::CREATE | OFlags::EXCL,
        rustix::fs::Mode::RUSR | rustix::fs::Mode::WUSR,
    )
    .map_err(|error| {
        let _ = std::fs::remove_file(&temp);
        StoreError::Io(error.to_string())
    })?;
    let mut file = std::fs::File::from(owned);
    let written = (|| -> Result<(), StoreError> {
        use std::io::Write;
        file.write_all(body.as_bytes())
            .map_err(|error| StoreError::Io(error.to_string()))?;
        file.flush()
            .map_err(|error| StoreError::Io(error.to_string()))?;
        file.sync_all()
            .map_err(|error| StoreError::Io(error.to_string()))?;
        Ok(())
    })();
    drop(file);
    if let Err(error) = written {
        let _ = std::fs::remove_file(&temp);
        return Err(error);
    }
    if let Err(error) = std::fs::rename(&temp, path) {
        let _ = std::fs::remove_file(&temp);
        return Err(StoreError::Io(error.to_string()));
    }
    Ok(())
}

/// Read the store without mutating it.
pub fn read(path: &Path) -> Result<Vec<Record>, StoreError> {
    match std::fs::symlink_metadata(path) {
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => return Ok(Vec::new()),
        Err(error) => return Err(StoreError::Io(error.to_string())),
        Ok(_) => {}
    }
    let parent = path
        .parent()
        .ok_or_else(|| corrupt("state store has no parent directory"))?;
    let directory = open_parent(parent)?;
    let result = read_path(path);
    let _ = rustix::fs::flock(&directory, FlockOperation::Unlock);
    result
}

/// One lock-read-modify-write cycle: `f` sees the current records and
/// returns the new records plus its own result.
pub fn update<T>(
    path: &Path,
    f: impl FnOnce(Vec<Record>) -> (Vec<Record>, T),
) -> Result<T, StoreError> {
    let parent = path
        .parent()
        .ok_or_else(|| corrupt("state store has no parent directory"))?;
    std::fs::create_dir_all(parent).map_err(|error| StoreError::Io(error.to_string()))?;
    let directory = open_parent(parent)?;
    let result = (|| -> Result<T, StoreError> {
        rustix::fs::flock(&directory, FlockOperation::LockExclusive)
            .map_err(|error| StoreError::Io(error.to_string()))?;
        let records = read_path(path)?;
        let (records, value) = f(records);
        write_records(path, &records)?;
        Ok(value)
    })();
    let _ = rustix::fs::flock(&directory, FlockOperation::Unlock);
    result
}

fn open_parent(parent: &Path) -> Result<rustix::fd::OwnedFd, StoreError> {
    rustix::fs::open(
        parent,
        OFlags::RDONLY | OFlags::DIRECTORY,
        rustix::fs::Mode::empty(),
    )
    .map_err(|error| StoreError::Io(error.to_string()))
}

/// The operator-facing metadata projection: never digests, never codes.
pub fn metadata(records: &[Record]) -> Vec<Map<String, Value>> {
    records
        .iter()
        .map(|record| {
            let mut map = Map::new();
            map.insert("kind".into(), Value::String(record.kind.as_str().to_string()));
            map.insert("id".into(), Value::String(record.id.clone()));
            if let Some(identity) = &record.identity {
                map.insert("identity".into(), Value::String(identity.clone()));
            }
            if let Some(scope) = &record.scope {
                map.insert("scope".into(), Value::String(scope.clone()));
            }
            map.insert(
                "expires".into(),
                Value::String(crypto::canonical_utc(record.expires)),
            );
            if let Some(window_start) = record.window_start {
                map.insert(
                    "window_start".into(),
                    Value::String(crypto::canonical_utc(window_start)),
                );
            }
            if let Some(attempts) = record.attempts {
                map.insert("attempts".into(), Value::from(attempts));
            }
            map
        })
        .collect()
}

#[cfg(test)]
mod tests {
    use super::{metadata, read, update, Kind, Record};
    use std::path::PathBuf;
    use std::sync::atomic::{AtomicU64, Ordering};

    static COUNTER: AtomicU64 = AtomicU64::new(0);

    fn temp_path() -> PathBuf {
        let dir = std::env::temp_dir().join(format!(
            "mn-signin-store-test-{}-{}",
            std::process::id(),
            COUNTER.fetch_add(1, Ordering::SeqCst)
        ));
        std::fs::create_dir_all(&dir).unwrap();
        dir.join("nested").join("signin-state.json")
    }

    fn code(id: &str, expires: i64) -> Record {
        Record {
            kind: Kind::Code,
            id: id.to_string(),
            identity: Some("ada".into()),
            scope: None,
            digest: Some("ab".repeat(32)),
            expires,
            window_start: None,
            attempts: None,
        }
    }

    #[test]
    fn missing_store_reads_empty_and_update_creates_it() {
        let path = temp_path();
        assert!(read(&path).unwrap().is_empty());
        let stored = update(&path, |records| {
            let mut next = records;
            next.push(code("c1", 2_000_000_000));
            let count = next.len();
            (next, count)
        })
        .unwrap();
        assert_eq!(stored, 1);
        let records = read(&path).unwrap();
        assert_eq!(records.len(), 1);
        assert_eq!(records[0].kind, Kind::Code);
        assert_eq!(records[0].digest.as_deref(), Some("ab".repeat(32).as_str()));
        // Metadata never exposes the digest.
        let meta = metadata(&records);
        assert!(!meta[0].contains_key("digest"));
        assert_eq!(
            meta[0].get("expires").and_then(|value| value.as_str()),
            Some("2033-05-18T03:33:20Z")
        );
        std::fs::remove_dir_all(path.parent().unwrap().parent().unwrap()).unwrap();
    }

    #[test]
    fn corrupt_state_fails_closed() {
        let path = temp_path();
        std::fs::create_dir_all(path.parent().unwrap()).unwrap();
        for contents in [
            "{}",
            r#"{"version": 2, "records": []}"#,
            r#"{"version": 1, "records": {}}"#,
            r#"{"version": 1, "records": [{"kind": "code", "id": "x"}]}"#,
            r#"{"version": 1, "records": [{"kind": "nope", "id": "x", "expires": "2026-01-01T00:00:00Z"}]}"#,
            r#"{"version": 1, "records": [{"kind": "rate", "id": "*", "expires": "2026-01-01T00:00:00Z", "window_start": 1, "attempts": 1, "surprise": 1}]}"#,
            "not json",
        ] {
            std::fs::write(&path, contents).unwrap();
            assert!(read(&path).is_err(), "accepted {contents}");
        }
        std::fs::remove_dir_all(path.parent().unwrap().parent().unwrap()).unwrap();
    }

    #[test]
    fn symlinked_store_is_refused() {
        let path = temp_path();
        std::fs::create_dir_all(path.parent().unwrap()).unwrap();
        let outside = path.with_file_name("outside.json");
        std::fs::write(&outside, r#"{"version": 1, "records": []}"#).unwrap();
        std::os::unix::fs::symlink(&outside, &path).unwrap();
        assert!(read(&path).is_err());
        std::fs::remove_dir_all(path.parent().unwrap().parent().unwrap()).unwrap();
    }
}
