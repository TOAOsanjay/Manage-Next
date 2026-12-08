//! Participation journal: Python-parity JSON reading, replay validation,
//! the `json.dump(indent=2)` writer and the flock + temp-file + fsync +
//! atomic replace append (the crash-consistency contract from
//! `risks.py`/`ledger.py`), including the post-append participant content
//! writes (content is never unaudited) and the erasure directory removal.

use std::collections::{BTreeMap, HashMap, HashSet};
use std::path::{Path, PathBuf};

use chrono::{NaiveDate, Utc};
use serde_json::{Map, Value};

use crate::text::{as_int, instant, is_hex, is_id, is_text, report_date};

pub const GREETING_LIMIT: usize = 2000;
pub const CONTENT_LIMIT: i64 = 4000;
pub const REMINDER_DAYS: std::ops::RangeInclusive<i64> = 1..=30;
pub const RETENTION_DAYS: std::ops::RangeInclusive<i64> = 1..=365;
pub const IMPORT_LIMIT: usize = 50;

pub const ACTION_DESIGN: &str = "participation.design.updated";
pub const ACTION_ISSUED: &str = "participation.invitation.issued";
pub const ACTION_EXPORTED: &str = "participation.register.exported";
pub const ACTION_REMINDED: &str = "participation.reminder.sent";
pub const ACTION_RESPONDED: &str = "participation.response.recorded";
pub const ACTION_SUBMITTED: &str = "participation.content.submitted";
pub const ACTION_CALENDAR: &str = "participation.calendar.accessed";
pub const ACTION_REVOKED: &str = "participation.capability.revoked";
pub const ACTION_ERASED: &str = "participation.data.erased";
pub const ACTIONS: [&str; 9] = [
    ACTION_DESIGN,
    ACTION_ISSUED,
    ACTION_EXPORTED,
    ACTION_REMINDED,
    ACTION_RESPONDED,
    ACTION_SUBMITTED,
    ACTION_CALENDAR,
    ACTION_REVOKED,
    ACTION_ERASED,
];
const OPERATIONS: [&str; 9] = [
    "design",
    "invite",
    "export",
    "remind",
    "respond",
    "submit",
    "calendar",
    "revoke",
    "erase",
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
            Err(error) if error.kind() == std::io::ErrorKind::NotFound => match current.file_name() {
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

#[derive(Debug, Clone)]
pub struct Design {
    pub time: String,
    pub actor: String,
    pub greeting: String,
    pub feedback: bool,
    pub calendar: bool,
    pub reminder_days: i64,
    pub retention_days: i64,
}

#[derive(Debug, Clone)]
pub struct Invitation {
    pub issued: String,
    pub days: i64,
    pub expires: String,
    pub expires_date: NaiveDate,
    pub token_digest: String,
    pub origin: String,
}

#[derive(Debug, Clone)]
pub struct Response {
    pub time: String,
    pub consent: bool,
    pub has_message: bool,
    pub has_feedback: bool,
}

#[derive(Debug, Clone)]
pub struct Submission {
    pub time: String,
    pub digest: String,
    pub size: i64,
}

#[derive(Debug, Default)]
pub struct State {
    pub design: Option<Design>,
    /// BTreeMap: deterministic lookup order for the capability match.
    pub invitations: BTreeMap<String, Invitation>,
    pub responses: HashMap<String, Response>,
    pub reminders: HashMap<String, Vec<NaiveDate>>,
    pub submissions: HashMap<String, Vec<Submission>>,
    pub revoked: HashSet<String>,
    pub erased: HashSet<String>,
    /// First-seen order, like the Python list.
    pub participants: Vec<String>,
}

fn exact_fields<'a>(value: &'a Value, fields: &[&str]) -> Option<&'a Map<String, Value>> {
    let object = value.as_object()?;
    (object.len() == fields.len() && fields.iter().all(|field| object.contains_key(*field)))
        .then_some(object)
}

fn is_bool(value: &Value) -> bool {
    value.is_boolean()
}

fn validate(operation: &str, data: &Value, day: NaiveDate, valid_days: i64) -> bool {
    match operation {
        "design" => match exact_fields(
            data,
            &["greeting", "feedback", "calendar", "reminder_days", "retention_days"],
        ) {
            Some(fields) => {
                fields["greeting"].as_str().is_some_and(|t| is_text(t, GREETING_LIMIT))
                    && is_bool(&fields["feedback"])
                    && is_bool(&fields["calendar"])
                    && as_int(&fields["reminder_days"]).is_some_and(|d| REMINDER_DAYS.contains(&d))
                    && as_int(&fields["retention_days"]).is_some_and(|d| RETENTION_DAYS.contains(&d))
            }
            None => false,
        },
        "invite" => match exact_fields(
            data,
            &["participant", "days", "expires", "token_digest", "origin"],
        ) {
            Some(fields) => {
                fields["participant"].as_str().is_some_and(is_id)
                    && as_int(&fields["days"]).is_some_and(|days| {
                        (1..=valid_days).contains(&days)
                            && fields["expires"]
                                .as_str()
                                .and_then(report_date)
                                .is_some_and(|expires| (expires - day).num_days() == days)
                    })
                    && fields["token_digest"].as_str().is_some_and(|d| is_hex(d, 64))
                    && matches!(fields["origin"].as_str(), Some("invite") | Some("import"))
            }
            None => false,
        },
        "export" => match exact_fields(data, &["content"]) {
            Some(fields) => is_bool(&fields["content"]),
            None => false,
        },
        "remind" => match exact_fields(data, &["participant", "idempotency_key"]) {
            Some(fields) => {
                fields["participant"].as_str().is_some_and(is_id)
                    && fields["idempotency_key"].as_str().is_some_and(|k| is_hex(k, 64))
            }
            None => false,
        },
        "respond" => match exact_fields(data, &["participant", "consent", "has_message", "has_feedback"]) {
            Some(fields) => {
                fields["participant"].as_str().is_some_and(is_id)
                    && is_bool(&fields["consent"])
                    && is_bool(&fields["has_message"])
                    && is_bool(&fields["has_feedback"])
            }
            None => false,
        },
        "submit" => match exact_fields(data, &["participant", "digest", "size"]) {
            Some(fields) => {
                fields["participant"].as_str().is_some_and(is_id)
                    && fields["digest"].as_str().is_some_and(|d| is_hex(d, 64))
                    && as_int(&fields["size"]).is_some_and(|size| (1..=CONTENT_LIMIT).contains(&size))
            }
            None => false,
        },
        _ => match exact_fields(data, &["participant"]) {
            Some(fields) => fields["participant"].as_str().is_some_and(is_id),
            None => false,
        },
    }
}

/// Python `_history`: replay the append-only journal into the register
/// state. Any contract violation makes the whole journal unavailable.
pub fn history(raw: &Value, scope: &str, valid_days: i64) -> Option<State> {
    let events = raw.as_array()?;
    let mut state = State::default();
    for event in events {
        let fields = exact_fields(event, &["scope", "time", "actor", "action", "outcome", "data"])?;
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
            Some(index) => OPERATIONS[index],
            None => return None,
        };
        let data = &fields["data"];
        if !validate(operation, data, moment.date(), valid_days) {
            return None;
        }
        let participant = data["participant"].as_str().map(str::to_string);
        if let Some(participant) = &participant {
            if !state.participants.contains(participant) {
                state.participants.push(participant.clone());
            }
        }
        match operation {
            "design" => {
                state.design = Some(Design {
                    time: time.to_string(),
                    actor: fields["actor"].as_str().unwrap_or_default().to_string(),
                    greeting: data["greeting"].as_str().unwrap_or_default().to_string(),
                    feedback: data["feedback"].as_bool().unwrap_or_default(),
                    calendar: data["calendar"].as_bool().unwrap_or_default(),
                    reminder_days: as_int(&data["reminder_days"]).unwrap_or_default(),
                    retention_days: as_int(&data["retention_days"]).unwrap_or_default(),
                });
            }
            "invite" => {
                let participant = participant.expect("validated");
                let expires = data["expires"].as_str().unwrap_or_default();
                state.invitations.insert(
                    participant.clone(),
                    Invitation {
                        issued: time.to_string(),
                        days: as_int(&data["days"]).unwrap_or_default(),
                        expires: expires.to_string(),
                        expires_date: report_date(expires).unwrap_or_else(|| moment.date()),
                        token_digest: data["token_digest"].as_str().unwrap_or_default().to_string(),
                        origin: data["origin"].as_str().unwrap_or_default().to_string(),
                    },
                );
                state.responses.remove(&participant);
                state.revoked.remove(&participant);
                state.erased.remove(&participant);
            }
            "export" | "calendar" => {}
            "remind" => {
                state
                    .reminders
                    .entry(participant.expect("validated"))
                    .or_default()
                    .push(moment.date());
            }
            "respond" => {
                state.responses.insert(
                    participant.expect("validated"),
                    Response {
                        time: time.to_string(),
                        consent: data["consent"].as_bool().unwrap_or_default(),
                        has_message: data["has_message"].as_bool().unwrap_or_default(),
                        has_feedback: data["has_feedback"].as_bool().unwrap_or_default(),
                    },
                );
            }
            "submit" => {
                state
                    .submissions
                    .entry(participant.expect("validated"))
                    .or_default()
                    .push(Submission {
                        time: time.to_string(),
                        digest: data["digest"].as_str().unwrap_or_default().to_string(),
                        size: as_int(&data["size"]).unwrap_or_default(),
                    });
            }
            "revoke" => {
                state.revoked.insert(participant.expect("validated"));
            }
            _ => {
                let participant = participant.expect("validated");
                state.erased.insert(participant.clone());
                state.invitations.remove(&participant);
                state.responses.remove(&participant);
                state.reminders.remove(&participant);
                state.submissions.remove(&participant);
                state.revoked.remove(&participant);
            }
        }
    }
    Some(state)
}

// --- Append ------------------------------------------------------------------------

#[derive(Debug, PartialEq, Eq)]
pub enum Failure {
    Conflict,
}

/// One journaled record: the action plus its data (scope/outcome/time are
/// stamped on append).
pub struct Record {
    pub action: &'static str,
    pub actor: String,
    pub data: Value,
}

/// Post-append participant content operations, run under the journal lock
/// after the journal write (a submission is never unaudited; an erasure
/// never leaves content behind).
pub enum ContentOp {
    Store {
        path: PathBuf,
        scope: String,
        participant: String,
        time: String,
        kind: &'static str,
        text: String,
    },
    RemoveDir {
        path: PathBuf,
    },
}

/// Python `_append`: exclusive flock on the solution directory, replay and
/// conflict check under the lock, atomic journal replace with fsync, then
/// the optional content operations.
pub fn append(
    journal: &Path,
    scope: &str,
    valid_days: i64,
    expected: usize,
    records: Vec<Record>,
    content: Vec<ContentOp>,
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

    let time = Utc::now().format("%Y-%m-%dT%H:%M:%SZ").to_string();
    for record in records {
        let mut event = Map::new();
        event.insert("action".into(), Value::String(record.action.to_string()));
        event.insert("actor".into(), Value::String(record.actor));
        event.insert("data".into(), record.data);
        event.insert("scope".into(), Value::String(scope.to_string()));
        event.insert("outcome".into(), Value::String("success".into()));
        event.insert("time".into(), Value::String(time.clone()));
        events.push(Value::Object(event));
    }

    let serialized = match dumps_pretty(&Value::Array(events)) {
        Some(text) => text + "\n",
        None => return Err(std::io::Error::other("journal is not serializable")),
    };
    write_atomic(journal, serialized.as_bytes(), true, None)?;

    for operation in content {
        match operation {
            ContentOp::Store {
                path,
                scope,
                participant,
                time,
                kind,
                text,
            } => {
                store_content(&path, &scope, &participant, &time, kind, &text)?;
            }
            ContentOp::RemoveDir { path } => {
                // Python `shutil.rmtree(target, ignore_errors=True)`.
                let _ = std::fs::remove_dir_all(&path);
            }
        }
    }
    Ok(None)
}

/// Python `_store_content`: mkdir 0700 parents + write_snapshot(mode=0600),
/// the documented content file fields in insertion order.
pub fn store_content(
    path: &Path,
    scope: &str,
    participant: &str,
    time: &str,
    kind: &str,
    text: &str,
) -> std::io::Result<()> {
    let parent = path.parent().expect("content files live in a participant directory");
    // Python `mkdir(mode=0o700, exist_ok=True)`: the mode applies only when
    // the directory is created.
    if !parent.exists() {
        std::fs::create_dir_all(parent)?;
        set_mode(parent, 0o700)?;
    }
    let mut value = Map::new();
    value.insert("version".into(), Value::from(1));
    value.insert("scope".into(), Value::String(scope.to_string()));
    value.insert("participant".into(), Value::String(participant.to_string()));
    value.insert("time".into(), Value::String(time.to_string()));
    value.insert("kind".into(), Value::String(kind.to_string()));
    value.insert("text".into(), Value::String(text.to_string()));
    let serialized = match dumps_pretty(&Value::Object(value)) {
        Some(text) => text + "\n",
        None => return Err(std::io::Error::other("content is not serializable")),
    };
    write_atomic(path, serialized.as_bytes(), false, Some(0o600))
}

fn set_mode(path: &Path, mode: u32) -> std::io::Result<()> {
    use rustix::fs::Mode;
    let raw = Mode::from_bits(mode).ok_or_else(|| std::io::Error::other("invalid mode"))?;
    Ok(rustix::fs::chmod(path, raw)?)
}

/// NamedTemporaryFile + replace parity; the journal additionally fsyncs the
/// file before the rename (the crash-consistency contract).
fn write_atomic(path: &Path, contents: &[u8], fsync: bool, mode: Option<u32>) -> std::io::Result<()> {
    let directory = path.parent().expect("file has a parent");
    let temporary = directory.join(format!(
        ".tmp-participation-{}-{}",
        std::process::id(),
        std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .map(|elapsed| elapsed.as_nanos())
            .unwrap_or_default()
    ));
    match write_atomic_inner(&temporary, path, contents, fsync, mode) {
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
    mode: Option<u32>,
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
    if let Some(mode) = mode {
        set_mode(temporary, mode)?;
    }
    std::fs::rename(temporary, path)
}
