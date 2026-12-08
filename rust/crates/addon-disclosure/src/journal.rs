//! Disclosure journal: Python-parity JSON reading, replay validation, the
//! `json.dump(indent=2)` writer and the flock + temp-file + fsync + atomic
//! replace append (the crash-consistency contract from `risks.py`/`ledger.py`).

use std::collections::BTreeMap;
use std::path::{Path, PathBuf};

use chrono::{NaiveDate, Utc};
use serde_json::{Map, Value};

use crate::text::{as_int, instant, is_hex, is_id, is_text, report_date};

pub const POLICY_LIMIT: usize = 4000;
pub const RETENTION_DAYS: std::ops::RangeInclusive<i64> = 1..=3650;

pub const ACTION_POLICY: &str = "disclosure.policy.updated";
pub const ACTION_VERIFY: &str = "disclosure.verification.initiated";
pub const ACTION_ACTIVATE: &str = "disclosure.custody.activated";
pub const ACTION_RENEW: &str = "disclosure.artifact.renewed";
pub const ACTION_DECRYPT: &str = "disclosure.report.decrypted";
pub const ACTIONS: [&str; 5] = [
    ACTION_POLICY,
    ACTION_VERIFY,
    ACTION_ACTIVATE,
    ACTION_RENEW,
    ACTION_DECRYPT,
];

// --- Python-parity JSON file reading ----------------------------------------

#[derive(Debug)]
pub enum ReadError {
    NotFound,
    Other,
}

/// Python `_read_json`: regular files only (follows symlinks like `stat`),
/// duplicate keys refused, strict UTF-8.
pub fn read_json_file(path: &Path) -> Result<Value, ReadError> {
    let metadata = std::fs::metadata(path).map_err(|error| {
        if error.kind() == std::io::ErrorKind::NotFound {
            ReadError::NotFound
        } else {
            ReadError::Other
        }
    })?;
    if !metadata.is_file() {
        return Err(ReadError::Other);
    }
    let raw = std::fs::read(path).map_err(|_| ReadError::Other)?;
    let text = std::str::from_utf8(&raw).map_err(|_| ReadError::Other)?;
    mn_core::json::check_unique_keys(text).map_err(|_| ReadError::Other)?;
    serde_json::from_str(text).map_err(|_| ReadError::Other)
}

// --- Python `json.dump(value, ensure_ascii=False, indent=2)` parity ---------

pub fn dumps_pretty(value: &Value) -> Option<String> {
    let mut out = String::new();
    write_pretty(value, 0, &mut out)?;
    Some(out)
}

fn indent_str(level: usize) -> String {
    " ".repeat(level * 2)
}

fn write_pretty(value: &Value, level: usize, out: &mut String) -> Option<()> {
    match value {
        Value::Null => out.push_str("null"),
        Value::Bool(flag) => out.push_str(if *flag { "true" } else { "false" }),
        Value::Number(number) => {
            number.is_i64().then(|| out.push_str(&number.to_string()))?;
        }
        Value::String(text) => out.push_str(&mn_core::json::dumps_string(text)),
        Value::Array(items) => {
            if items.is_empty() {
                out.push_str("[]");
                return Some(());
            }
            out.push_str("[\n");
            for (index, item) in items.iter().enumerate() {
                if index > 0 {
                    out.push_str(",\n");
                }
                out.push_str(&indent_str(level + 1));
                write_pretty(item, level + 1, out)?;
            }
            out.push('\n');
            out.push_str(&indent_str(level));
            out.push(']');
        }
        Value::Object(entries) => {
            if entries.is_empty() {
                out.push_str("{}");
                return Some(());
            }
            out.push_str("{\n");
            for (index, (key, item)) in entries.iter().enumerate() {
                if index > 0 {
                    out.push_str(",\n");
                }
                out.push_str(&indent_str(level + 1));
                out.push_str(&mn_core::json::dumps_string(key));
                out.push_str(": ");
                write_pretty(item, level + 1, out)?;
            }
            out.push('\n');
            out.push_str(&indent_str(level));
            out.push('}');
        }
    }
    Some(())
}

// --- Path confinement ---------------------------------------------------------

/// Resolve symlinks where they exist; missing tail components are appended
/// lexically (Python `Path.resolve()` non-strict).
pub fn resolve_lenient(path: &Path) -> PathBuf {
    let mut tail: Vec<std::ffi::OsString> = Vec::new();
    let mut current = path.to_path_buf();
    loop {
        match std::fs::canonicalize(&current) {
            Ok(mut resolved) => {
                for part in tail.iter().rev() {
                    resolved.push(part);
                }
                return resolved;
            }
            Err(error) if error.kind() == std::io::ErrorKind::NotFound => match current.file_name()
            {
                Some(name) => {
                    tail.push(name.to_os_string());
                    current.pop();
                }
                None => return current,
            },
            Err(_) => return current,
        }
    }
}

/// Python `reporting.solution_path`: resolved, inside the solution directory,
/// never the configuration file or the directory itself.
pub fn solution_path(path: &Path, config: &Path, root: &Path) -> Option<PathBuf> {
    let resolved = resolve_lenient(path);
    if resolved == config || resolved == root || !resolved.starts_with(root) {
        return None;
    }
    Some(resolved)
}

// --- Replay ----------------------------------------------------------------------

#[derive(Debug, Default)]
pub struct PolicyRecord {
    pub time: String,
    pub actor: String,
    pub text: String,
}

#[derive(Debug, Default)]
pub struct ActivationRecord {
    pub time: String,
    pub actor: String,
    pub days: i64,
    pub decision: String,
    pub reason: String,
}

#[derive(Debug, Default)]
pub struct State {
    pub policy: Option<PolicyRecord>,
    pub activation: Option<ActivationRecord>,
    /// Recipient -> latest open challenge (BTreeMap: the sorted display order).
    pub challenges: BTreeMap<String, String>,
    pub handled: Vec<(String, String, String)>, // (report, time, actor)
}

fn exact_fields<'a>(value: &'a Value, fields: &[&str]) -> Option<&'a Map<String, Value>> {
    let object = value.as_object()?;
    (object.len() == fields.len() && fields.iter().all(|field| object.contains_key(*field)))
        .then_some(object)
}

fn validate(operation: &str, data: &Value, day: NaiveDate, valid_days: i64) -> bool {
    match operation {
        "policy" => match exact_fields(data, &["text"]) {
            Some(fields) => fields["text"]
                .as_str()
                .is_some_and(|t| is_text(t, POLICY_LIMIT)),
            None => false,
        },
        "verify" => match exact_fields(data, &["recipient", "challenge"]) {
            Some(fields) => {
                fields["recipient"].as_str().is_some_and(is_id)
                    && fields["challenge"].as_str().is_some_and(|c| is_hex(c, 32))
            }
            None => false,
        },
        "activate" => match exact_fields(data, &["retention_days", "decision", "reason"]) {
            Some(fields) => {
                as_int(&fields["retention_days"]).is_some_and(|d| RETENTION_DAYS.contains(&d))
                    && fields["decision"].as_str().is_some_and(|t| is_text(t, 200))
                    && fields["reason"].as_str().is_some_and(|t| is_text(t, 200))
            }
            None => false,
        },
        "renew" => match exact_fields(data, &["until"]) {
            Some(fields) => fields["until"]
                .as_str()
                .and_then(report_date)
                .is_some_and(|until| {
                    let age = (until - day).num_days();
                    (0..valid_days).contains(&age)
                }),
            None => false,
        },
        _ => match exact_fields(data, &["report"]) {
            Some(fields) => fields["report"].as_str().is_some_and(is_id),
            None => false,
        },
    }
}

/// Python `_history`: replay the append-only journal into custody state.
/// Any contract violation makes the whole journal unavailable.
pub fn history(raw: &Value, scope: &str, valid_days: i64) -> Option<State> {
    let events = raw.as_array()?;
    let mut state = State::default();
    for event in events {
        let fields = exact_fields(
            event,
            &["scope", "time", "actor", "action", "outcome", "data"],
        )?;
        if fields["scope"].as_str()? != scope {
            return None;
        }
        if fields["outcome"].as_str()? != "success" {
            return None;
        }
        let time = fields["time"].as_str()?;
        let moment = instant(time)?;
        if !fields["actor"].as_str().is_some_and(|a| is_text(a, 200)) {
            return None;
        }
        let action = fields["action"].as_str()?;
        let operation = match ACTIONS.iter().position(|known| *known == action) {
            Some(index) => ["policy", "verify", "activate", "renew", "decrypt"][index],
            None => return None,
        };
        if !validate(operation, &fields["data"], moment.date(), valid_days) {
            return None;
        }
        let data = &fields["data"];
        match operation {
            "policy" => {
                state.policy = Some(PolicyRecord {
                    time: time.to_string(),
                    actor: fields["actor"].as_str().unwrap_or_default().to_string(),
                    text: data["text"].as_str().unwrap_or_default().to_string(),
                })
            }
            "verify" => {
                state.challenges.insert(
                    data["recipient"].as_str().unwrap_or_default().to_string(),
                    data["challenge"].as_str().unwrap_or_default().to_string(),
                );
            }
            "activate" => {
                state.activation = Some(ActivationRecord {
                    time: time.to_string(),
                    actor: fields["actor"].as_str().unwrap_or_default().to_string(),
                    days: as_int(&data["retention_days"]).unwrap_or_default(),
                    decision: data["decision"].as_str().unwrap_or_default().to_string(),
                    reason: data["reason"].as_str().unwrap_or_default().to_string(),
                })
            }
            "renew" => {}
            _ => state.handled.push((
                data["report"].as_str().unwrap_or_default().to_string(),
                time.to_string(),
                fields["actor"].as_str().unwrap_or_default().to_string(),
            )),
        }
    }
    Some(state)
}

// --- Append ------------------------------------------------------------------------

#[derive(Debug, PartialEq, Eq)]
pub enum Failure {
    Conflict,
    DateWindow,
}

/// The `renew` write that runs under the journal lock after the event was
/// appended (event first, then the artifact: publication is never unaudited).
pub struct Publication {
    pub scope: String,
    pub key_id: String,
    pub key_secret: Vec<u8>,
    pub policy: String,
    pub until: String,
    pub path: PathBuf,
}

/// Python `_append`: exclusive flock on the solution directory, replay and
/// conflict check under the lock, atomic journal replace with fsync, then the
/// optional publication write.
pub fn append(
    journal: &Path,
    scope: &str,
    valid_days: i64,
    expected: usize,
    action: &str,
    actor: &str,
    data: Value,
    publication: Option<&Publication>,
) -> Result<Option<Failure>, std::io::Error> {
    use rustix::fs::{FlockOperation, OFlags};
    let directory = std::fs::File::from(rustix::fs::open(
        journal.parent().expect("journal has a parent"),
        OFlags::RDONLY | OFlags::DIRECTORY,
        rustix::fs::Mode::empty(),
    )?);
    rustix::fs::flock(&directory, FlockOperation::LockExclusive)?;

    let (events_len, raw) = match read_json_file(journal) {
        Ok(raw) => match raw.as_array() {
            Some(events) => (events.len(), raw),
            None => {
                return Err(std::io::Error::other("journal is not an array"));
            }
        },
        Err(ReadError::NotFound) => {
            return Err(std::io::Error::new(
                std::io::ErrorKind::NotFound,
                "journal is missing",
            ))
        }
        Err(ReadError::Other) => {
            return Err(std::io::Error::other("journal is unreadable"));
        }
    };
    if events_len != expected {
        return Ok(Some(Failure::Conflict));
    }
    // Full replay under the lock validates the foreign-scope and shape rules.
    let mut events = match history(&raw, scope, valid_days).and_then(|_| raw.as_array().cloned()) {
        Some(events) => events,
        None => return Err(std::io::Error::other("journal failed replay")),
    };

    let now = Utc::now();
    if let Some(publication) = publication {
        let age = (report_date(&publication.until).unwrap_or_else(|| now.date_naive())
            - now.date_naive())
        .num_days();
        if !(0..valid_days).contains(&age) {
            return Ok(Some(Failure::DateWindow));
        }
    }

    let time = now.format("%Y-%m-%dT%H:%M:%SZ").to_string();
    let mut event = Map::new();
    event.insert("action".into(), Value::String(action.to_string()));
    event.insert("actor".into(), Value::String(actor.to_string()));
    event.insert("data".into(), data);
    event.insert("scope".into(), Value::String(scope.to_string()));
    event.insert("outcome".into(), Value::String("success".into()));
    event.insert("time".into(), Value::String(time));
    events.push(Value::Object(event));

    let serialized = match dumps_pretty(&Value::Array(events)) {
        Some(text) => text + "\n",
        None => return Err(std::io::Error::other("journal is not serializable")),
    };
    write_atomic(journal, serialized.as_bytes(), true)?;

    if let Some(publication) = publication {
        let published = Utc::now().format("%Y-%m-%dT%H:%M:%SZ").to_string();
        let payload = crate::crypto::artifact_payload(
            &publication.scope,
            &publication.key_id,
            &publication.policy,
            &published,
            &publication.until,
        );
        let mut artifact = Map::new();
        artifact.insert("version".into(), Value::from(1));
        artifact.insert("scope".into(), Value::String(publication.scope.clone()));
        artifact.insert("key_id".into(), Value::String(publication.key_id.clone()));
        artifact.insert("policy".into(), Value::String(publication.policy.clone()));
        artifact.insert("published".into(), Value::String(published));
        artifact.insert("until".into(), Value::String(publication.until.clone()));
        artifact.insert(
            "signature".into(),
            Value::String(crate::crypto::artifact_signature(
                &publication.key_secret,
                &payload,
            )),
        );
        let serialized = match dumps_pretty(&Value::Object(artifact)) {
            Some(text) => text + "\n",
            None => return Err(std::io::Error::other("artifact is not serializable")),
        };
        write_atomic(&publication.path, serialized.as_bytes(), false)?;
    }
    Ok(None)
}

/// NamedTemporaryFile + replace parity; the journal additionally fsyncs the
/// file before the rename (the crash-consistency contract).
fn write_atomic(path: &Path, contents: &[u8], fsync: bool) -> std::io::Result<()> {
    let directory = path.parent().expect("file has a parent");
    let temporary = directory.join(format!(
        ".tmp-disclosure-{}-{}",
        std::process::id(),
        std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .map(|elapsed| elapsed.as_nanos())
            .unwrap_or_default()
    ));
    match write_atomic_inner(&temporary, path, contents, fsync) {
        Ok(()) => Ok(()),
        Err(error) => {
            let _ = std::fs::remove_file(&temporary);
            Err(error)
        }
    }
}

fn write_atomic_inner(
    temporary: &Path,
    path: &Path,
    contents: &[u8],
    fsync: bool,
) -> std::io::Result<()> {
    use std::io::Write;
    let mut file = std::fs::File::options()
        .write(true)
        .create_new(true)
        .open(temporary)?;
    file.write_all(contents)?;
    if fsync {
        file.sync_all()?;
    }
    drop(file);
    std::fs::rename(temporary, path)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn pretty_printer_matches_python_indent_two() {
        // Generated with Python: json.dump(value, indent=2, ensure_ascii=False) + "\n"
        let value = serde_json::json!([
            {"action": "disclosure.policy.updated",
             "actor": "sanjay",
             "data": {"text": "café policy"},
             "scope": "synthetic-workshop",
             "outcome": "success",
             "time": "2026-12-08T10:00:00Z"}
        ]);
        // json! reorders? preserve_order keeps insertion order for Map.
        let expected = r#"[
  {
    "action": "disclosure.policy.updated",
    "actor": "sanjay",
    "data": {
      "text": "café policy"
    },
    "scope": "synthetic-workshop",
    "outcome": "success",
    "time": "2026-12-08T10:00:00Z"
  }
]"#;
        assert_eq!(dumps_pretty(&value).unwrap(), expected);
        assert_eq!(dumps_pretty(&serde_json::json!([])).unwrap(), "[]");
        assert_eq!(dumps_pretty(&serde_json::json!({})).unwrap(), "{}");
    }
}
