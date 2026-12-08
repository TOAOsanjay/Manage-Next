//! Pure typed ingestion core: event validation, deterministic journal fold,
//! change planning against the current clock and state rendering. No clock
//! reads — callers pass `now` — so every rule is unit-testable with fixed
//! timestamps. Mirrors `ingestion.py` exactly; the Python acceptance suite is
//! the judge.

use std::collections::HashMap;

use mn_core::format::format_with;
use mn_core::time::is_canonical_utc;
use sha2::{Digest, Sha256};

use crate::messages::message;

pub const MODE: &str = "synthetic-test-only";

pub const PAIRED: &str = "ingestion.pairing.paired";
pub const REVOKED: &str = "ingestion.pairing.revoked";
pub const DISCONNECTED: &str = "ingestion.client.disconnected";
pub const BEGUN: &str = "ingestion.upload.begun";
pub const RECEIVED: &str = "ingestion.chunk.received";
pub const QUARANTINED: &str = "ingestion.upload.quarantined";
pub const RELEASED: &str = "ingestion.upload.released";
pub const DISPOSED: &str = "ingestion.upload.disposed";
pub const COMPLETED: &str = "ingestion.upload.completed";
pub const ABORTED: &str = "ingestion.upload.aborted";
pub const WATCH_ADDED: &str = "ingestion.watch.added";
pub const WATCH_ASSIGNED: &str = "ingestion.watch.assigned";
pub const WATCH_STARTED: &str = "ingestion.watch.started";
pub const WATCH_PAUSED: &str = "ingestion.watch.paused";
pub const WATCH_REMOVED: &str = "ingestion.watch.removed";
pub const WATCH_AUTOSTART: &str = "ingestion.watch.autostart";
pub const IMPORTED: &str = "ingestion.import.recorded";
pub const ENABLED: &str = "ingestion.integration.enabled";

pub const COMMON: [&str; 6] = ["scope", "time", "actor", "action", "outcome", "reason"];

pub const MAX_CHUNKS_LIMIT: u64 = 10_000;
pub const MAX_CHUNK_BYTES_LIMIT: u64 = 64 * 1024 * 1024;

/// Python `str.isprintable()` parity: False for Cc/Cf/Zl/Zp/Zs (except the
/// ASCII space) and the other nonprinting categories.
fn printable(c: char) -> bool {
    if c == ' ' {
        return true;
    }
    !c.is_control()
        && !matches!(c as u32,
            0x00A0 | 0x1680 | 0x2000..=0x200F | 0x2028..=0x202F
            | 0x205F..=0x2064 | 0x2066..=0x206F | 0x3000 | 0xFEFF | 0xFFF9..=0xFFFB)
}

/// `_text`: nonempty printable text of at most `limit` characters, equal to
/// its own Python `strip()`.
pub fn is_text(value: &str, limit: usize) -> bool {
    let chars = value.chars().count();
    chars > 0
        && chars <= limit
        && value == mn_core::solution::py_strip(value)
        && value.chars().all(printable)
}

/// `_identifier`: `[a-z][a-z0-9-]{0,63}`, full match.
pub fn is_identifier(value: &str) -> bool {
    let mut chars = value.chars();
    match chars.next() {
        Some(first) if first.is_ascii_lowercase() => {}
        _ => return false,
    }
    let rest: Vec<char> = chars.collect();
    rest.len() <= 63
        && rest
            .iter()
            .all(|c| c.is_ascii_lowercase() || c.is_ascii_digit() || *c == '-')
}

fn is_component(value: &str) -> bool {
    let mut chars = value.chars();
    match chars.next() {
        Some(first) if first.is_ascii_lowercase() || first.is_ascii_digit() => {}
        _ => return false,
    }
    let rest: Vec<char> = chars.collect();
    rest.len() <= 23
        && rest
            .iter()
            .all(|c| c.is_ascii_lowercase() || c.is_ascii_digit() || *c == '-')
}

/// `_destination`: a bounded virtual destination — 1-4 components of
/// `[a-z0-9][a-z0-9-]{0,23}`, at most 120 characters, never the reserved
/// `clients` component.
pub fn is_destination(value: &str) -> bool {
    let chars = value.chars().count();
    if chars == 0 || chars > 120 {
        return false;
    }
    let parts: Vec<&str> = value.split('/').collect();
    (1..=4).contains(&parts.len())
        && parts.iter().all(|part| is_component(part))
        && !parts.contains(&"clients")
}

/// `_target`: printable https target without spaces, at most 200 characters.
pub fn is_target(value: &str) -> bool {
    is_text(value, 200) && value.starts_with("https://") && !value.contains(' ')
}

/// `_count`: a canonical decimal integer in `[low, high]`.
pub fn is_count(value: &str, low: u128, high: u128) -> bool {
    let canonical = value == "0"
        || value
            .chars()
            .next()
            .is_some_and(|first| first.is_ascii_digit() && first != '0')
            && value.chars().all(|c| c.is_ascii_digit());
    canonical
        && value
            .parse::<u128>()
            .is_ok_and(|number| low <= number && number <= high)
}

fn is_hex(value: &str, length: usize) -> bool {
    value.len() == length
        && value
            .bytes()
            .all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b))
}

pub fn is_hex64(value: &str) -> bool {
    is_hex(value, 64)
}

pub fn is_hex32(value: &str) -> bool {
    is_hex(value, 32)
}

pub fn sha256_hex(bytes: &[u8]) -> String {
    let mut hasher = Sha256::new();
    hasher.update(bytes);
    let digest = hasher.finalize();
    digest.iter().map(|b| format!("{b:02x}")).collect()
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Default)]
pub enum Action {
    /// The default is a placeholder for planner-constructed additions; every
    /// validated or planned event carries its real action.
    #[default]
    Paired,
    Revoked,
    Disconnected,
    Begun,
    Received,
    Quarantined,
    Released,
    Disposed,
    Completed,
    Aborted,
    WatchAdded,
    WatchAssigned,
    WatchStarted,
    WatchPaused,
    WatchRemoved,
    WatchAutostart,
    Imported,
    Enabled,
}

impl Action {
    pub fn parse(value: &str) -> Option<Action> {
        match value {
            PAIRED => Some(Action::Paired),
            REVOKED => Some(Action::Revoked),
            DISCONNECTED => Some(Action::Disconnected),
            BEGUN => Some(Action::Begun),
            RECEIVED => Some(Action::Received),
            QUARANTINED => Some(Action::Quarantined),
            RELEASED => Some(Action::Released),
            DISPOSED => Some(Action::Disposed),
            COMPLETED => Some(Action::Completed),
            ABORTED => Some(Action::Aborted),
            WATCH_ADDED => Some(Action::WatchAdded),
            WATCH_ASSIGNED => Some(Action::WatchAssigned),
            WATCH_STARTED => Some(Action::WatchStarted),
            WATCH_PAUSED => Some(Action::WatchPaused),
            WATCH_REMOVED => Some(Action::WatchRemoved),
            WATCH_AUTOSTART => Some(Action::WatchAutostart),
            IMPORTED => Some(Action::Imported),
            ENABLED => Some(Action::Enabled),
            _ => None,
        }
    }

    pub fn as_str(self) -> &'static str {
        match self {
            Action::Paired => PAIRED,
            Action::Revoked => REVOKED,
            Action::Disconnected => DISCONNECTED,
            Action::Begun => BEGUN,
            Action::Received => RECEIVED,
            Action::Quarantined => QUARANTINED,
            Action::Released => RELEASED,
            Action::Disposed => DISPOSED,
            Action::Completed => COMPLETED,
            Action::Aborted => ABORTED,
            Action::WatchAdded => WATCH_ADDED,
            Action::WatchAssigned => WATCH_ASSIGNED,
            Action::WatchStarted => WATCH_STARTED,
            Action::WatchPaused => WATCH_PAUSED,
            Action::WatchRemoved => WATCH_REMOVED,
            Action::WatchAutostart => WATCH_AUTOSTART,
            Action::Imported => IMPORTED,
            Action::Enabled => ENABLED,
        }
    }

    /// The subject fields beyond the common set, in journal field order.
    pub fn fields(self) -> &'static [&'static str] {
        match self {
            Action::Paired => &["client", "expires", "digest"],
            Action::Revoked => &["client", "expires"],
            Action::Disconnected => &["client"],
            Action::Begun => &["upload", "client", "destination", "chunks"],
            Action::Received => &["upload", "chunk", "digest", "size"],
            Action::Quarantined => &["upload", "detail"],
            Action::Released | Action::Disposed | Action::Aborted => &["upload"],
            Action::Completed => &["upload", "destination", "digest"],
            Action::WatchAdded | Action::WatchAssigned => &["watch", "destination"],
            Action::WatchStarted | Action::WatchPaused | Action::WatchRemoved => &["watch"],
            Action::WatchAutostart => &["watch", "consent"],
            Action::Imported => &["item", "target", "destination"],
            Action::Enabled => &["integration", "policy"],
        }
    }
}

#[derive(Debug, Clone, PartialEq, Eq, Default)]
pub struct Event {
    pub scope: String,
    pub time: String,
    pub actor: String,
    pub action: Action,
    pub outcome: String,
    pub reason: String,
    pub client: Option<String>,
    pub expires: Option<String>,
    pub digest: Option<String>,
    pub upload: Option<String>,
    pub destination: Option<String>,
    pub chunks: Option<String>,
    pub chunk: Option<String>,
    pub size: Option<String>,
    pub detail: Option<String>,
    pub watch: Option<String>,
    pub consent: Option<String>,
    pub item: Option<String>,
    pub target: Option<String>,
    pub integration: Option<String>,
    pub policy: Option<String>,
}

impl Event {
    pub fn field(&self, name: &str) -> Option<&str> {
        match name {
            "client" => self.client.as_deref(),
            "expires" => self.expires.as_deref(),
            "digest" => self.digest.as_deref(),
            "upload" => self.upload.as_deref(),
            "destination" => self.destination.as_deref(),
            "chunks" => self.chunks.as_deref(),
            "chunk" => self.chunk.as_deref(),
            "size" => self.size.as_deref(),
            "detail" => self.detail.as_deref(),
            "watch" => self.watch.as_deref(),
            "consent" => self.consent.as_deref(),
            "item" => self.item.as_deref(),
            "target" => self.target.as_deref(),
            "integration" => self.integration.as_deref(),
            "policy" => self.policy.as_deref(),
            _ => None,
        }
    }

    fn set_field(&mut self, name: &str, value: String) {
        let slot = match name {
            "client" => &mut self.client,
            "expires" => &mut self.expires,
            "digest" => &mut self.digest,
            "upload" => &mut self.upload,
            "destination" => &mut self.destination,
            "chunks" => &mut self.chunks,
            "chunk" => &mut self.chunk,
            "size" => &mut self.size,
            "detail" => &mut self.detail,
            "watch" => &mut self.watch,
            "consent" => &mut self.consent,
            "item" => &mut self.item,
            "target" => &mut self.target,
            "integration" => &mut self.integration,
            "policy" => &mut self.policy,
            _ => return,
        };
        *slot = Some(value);
    }
}

fn field_valid(field: &str, value: &str) -> bool {
    match field {
        "client" | "upload" | "watch" | "item" | "integration" | "detail" => is_identifier(value),
        "destination" => is_destination(value),
        "digest" => is_hex64(value),
        "expires" => is_canonical_utc(value),
        "chunks" => is_count(value, 1, MAX_CHUNKS_LIMIT as u128),
        "chunk" | "size" => is_count(value, 0, 2u128.pow(63)),
        "target" => is_target(value),
        _ => is_text(value, 200), // consent, policy
    }
}

/// `_validate(event, scope)`: exact field set per action, canonical UTC time,
/// matching scope, `success` outcome, printable actor/reason and validated
/// per-action fields.
pub fn validate(
    raw: &serde_json::Map<String, serde_json::Value>,
    scope: &str,
) -> Result<Event, String> {
    let action = raw.get("action").and_then(serde_json::Value::as_str);
    let Some(action) = action.and_then(Action::parse) else {
        return Err("Invalid ingestion event action".into());
    };
    let mut expected: Vec<&str> = COMMON.to_vec();
    expected.extend_from_slice(action.fields());
    if raw.len() != expected.len() || !expected.iter().all(|key| raw.contains_key(*key)) {
        return Err("Invalid object fields".into());
    }
    let text = |key: &str| {
        raw.get(key)
            .and_then(serde_json::Value::as_str)
            .unwrap_or("")
    };
    if !is_canonical_utc(text("time")) {
        return Err("Expected a UTC timestamp".into());
    }
    if text("scope") != scope
        || text("outcome") != "success"
        || !is_text(text("actor"), 200)
        || !is_text(text("reason"), 200)
    {
        return Err("Invalid ingestion event".into());
    }
    let mut event = Event {
        scope: text("scope").to_string(),
        time: text("time").to_string(),
        actor: text("actor").to_string(),
        action,
        outcome: text("outcome").to_string(),
        reason: text("reason").to_string(),
        ..Event::default()
    };
    for field in action.fields() {
        let value = text(field);
        if !field_valid(field, value) {
            return Err(format!("Invalid ingestion event field {field}"));
        }
        event.set_field(field, value.to_string());
    }
    Ok(event)
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum PairingStatus {
    Active,
    Revoked,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Pairing {
    pub status: PairingStatus,
    pub expires: String,
    pub digest: String,
    pub paired: String,
    pub actor: String,
    pub reason: String,
    pub revoked: Option<String>,
    pub disconnected: bool,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum UploadStatus {
    InFlight,
    Completed,
    Quarantined,
    Aborted,
    Disposed,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Upload {
    pub status: UploadStatus,
    pub client: String,
    pub destination: String,
    pub chunks: u64,
    /// chunk index -> (digest, size); canonical decimal keys only.
    pub received: HashMap<u64, (String, u64)>,
    pub begun: String,
    pub time: Option<String>,
    pub actor: Option<String>,
    pub reason: Option<String>,
    pub detail: Option<String>,
    pub digest: Option<String>,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum WatchStatus {
    Idle,
    Running,
    Paused,
    Removed,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Watch {
    pub status: WatchStatus,
    pub destination: String,
    pub autostart: Option<String>,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Import {
    pub target: String,
    pub destination: String,
    pub time: String,
    pub actor: String,
    pub reason: String,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Integration {
    pub policy: String,
    pub time: String,
    pub actor: String,
    pub reason: String,
}

/// Insertion-ordered map semantics (Python dict): replace in place, push new.
fn upsert<T>(rows: &mut Vec<(String, T)>, key: &str, row: T) {
    match rows.iter_mut().find(|(existing, _)| existing == key) {
        Some((_, slot)) => *slot = row,
        None => rows.push((key.to_string(), row)),
    }
}

#[derive(Debug, Default)]
pub struct State {
    pub pairings: Vec<(String, Pairing)>,
    pub uploads: Vec<(String, Upload)>,
    pub watches: Vec<(String, Watch)>,
    pub imports: Vec<(String, Import)>,
    pub integrations: Vec<(String, Integration)>,
}

impl State {
    pub fn pairing(&self, key: &str) -> Option<&Pairing> {
        self.pairings
            .iter()
            .find(|(existing, _)| existing == key)
            .map(|(_, row)| row)
    }

    pub fn upload(&self, key: &str) -> Option<&Upload> {
        self.uploads
            .iter()
            .find(|(existing, _)| existing == key)
            .map(|(_, row)| row)
    }

    pub fn upload_mut(&mut self, key: &str) -> Option<&mut Upload> {
        self.uploads
            .iter_mut()
            .find(|(existing, _)| existing == key)
            .map(|(_, row)| row)
    }

    pub fn watch(&self, key: &str) -> Option<&Watch> {
        self.watches
            .iter()
            .find(|(existing, _)| existing == key)
            .map(|(_, row)| row)
    }

    pub fn watch_mut(&mut self, key: &str) -> Option<&mut Watch> {
        self.watches
            .iter_mut()
            .find(|(existing, _)| existing == key)
            .map(|(_, row)| row)
    }

    pub fn is_empty(&self) -> bool {
        self.pairings.is_empty()
            && self.uploads.is_empty()
            && self.watches.is_empty()
            && self.imports.is_empty()
            && self.integrations.is_empty()
    }
}

/// `_combined`: the finalization digest — sha256 over the ordered chunk
/// digests joined by newlines.
pub fn combined(received: &HashMap<u64, (String, u64)>, chunks: u64) -> String {
    let joined: Vec<&str> = (0..chunks)
        .map(|index| {
            received
                .get(&index)
                .map(|(digest, _)| digest.as_str())
                .unwrap_or("")
        })
        .collect();
    sha256_hex(joined.join("\n").as_bytes())
}

/// `_fold`: replay the journal, rejecting impossible histories. Rules use
/// only journal data (event timestamps), so replays stay deterministic;
/// expiry against the current clock is enforced at read and plan time only.
pub fn fold(events: &[Event]) -> Result<State, String> {
    let mut state = State::default();
    for event in events {
        match event.action {
            Action::Paired | Action::Revoked | Action::Disconnected => {
                let key = event
                    .client
                    .as_deref()
                    .expect("pairing events carry a client");
                let alive = state.pairing(key).is_some_and(|pairing| {
                    pairing.status == PairingStatus::Active && pairing.expires > event.time
                });
                if event.action == Action::Paired {
                    if alive {
                        return Err("Overlapping pairing".into());
                    }
                    upsert(
                        &mut state.pairings,
                        key,
                        Pairing {
                            status: PairingStatus::Active,
                            expires: event.expires.clone().expect("paired carries an expiry"),
                            digest: event.digest.clone().expect("paired carries a digest"),
                            paired: event.time.clone(),
                            actor: event.actor.clone(),
                            reason: event.reason.clone(),
                            revoked: None,
                            disconnected: false,
                        },
                    );
                    continue;
                }
                if !alive {
                    return Err("Revocation or disconnection without an active pairing".into());
                }
                let (_, pairing) = state
                    .pairings
                    .iter_mut()
                    .find(|(existing, _)| existing == key)
                    .expect("checked alive");
                if event.action == Action::Revoked {
                    pairing.status = PairingStatus::Revoked;
                    pairing.revoked = Some(event.time.clone());
                    pairing.actor = event.actor.clone();
                    pairing.reason = event.reason.clone();
                } else {
                    pairing.disconnected = true;
                }
            }
            Action::Begun
            | Action::Received
            | Action::Quarantined
            | Action::Released
            | Action::Disposed
            | Action::Completed
            | Action::Aborted => {
                let key = event
                    .upload
                    .as_deref()
                    .expect("upload events carry an upload");
                if event.action == Action::Begun {
                    if let Some(upload) = state.upload(key) {
                        if !matches!(
                            upload.status,
                            UploadStatus::Aborted | UploadStatus::Disposed
                        ) {
                            return Err("Upload begun while active or final".into());
                        }
                    }
                    upsert(
                        &mut state.uploads,
                        key,
                        Upload {
                            status: UploadStatus::InFlight,
                            client: event.client.clone().expect("begun carries a client"),
                            destination: event
                                .destination
                                .clone()
                                .expect("begun carries a destination"),
                            chunks: event
                                .chunks
                                .as_deref()
                                .expect("begun carries chunks")
                                .parse()
                                .expect("validated chunk count"),
                            received: HashMap::new(),
                            begun: event.time.clone(),
                            time: None,
                            actor: None,
                            reason: None,
                            detail: None,
                            digest: None,
                        },
                    );
                    continue;
                }
                let Some(upload) = state.upload(key) else {
                    return Err("Upload event without a begun upload".into());
                };
                match event.action {
                    Action::Received => {
                        let chunk = event.chunk.as_deref().expect("received carries a chunk");
                        let index: u64 = chunk.parse().expect("validated chunk index");
                        if upload.status != UploadStatus::InFlight || index >= upload.chunks {
                            return Err("Chunk outside an in-flight upload".into());
                        }
                        if upload.received.contains_key(&index) {
                            return Err("Chunk recorded twice".into());
                        }
                        let upload = state.upload_mut(key).expect("present");
                        upload.received.insert(
                            index,
                            (
                                event.digest.clone().expect("received carries a digest"),
                                event
                                    .size
                                    .as_deref()
                                    .expect("received carries a size")
                                    .parse()
                                    .expect("validated size"),
                            ),
                        );
                    }
                    Action::Quarantined => {
                        if upload.status != UploadStatus::InFlight {
                            return Err("Quarantine without an in-flight upload".into());
                        }
                        let upload = state.upload_mut(key).expect("present");
                        upload.status = UploadStatus::Quarantined;
                        upload.time = Some(event.time.clone());
                        upload.actor = Some(event.actor.clone());
                        upload.detail = event.detail.clone();
                    }
                    Action::Released => {
                        if upload.status != UploadStatus::Quarantined {
                            return Err("Release without a quarantined upload".into());
                        }
                        let upload = state.upload_mut(key).expect("present");
                        upload.status = UploadStatus::InFlight;
                        upload.time = None;
                        upload.actor = None;
                        upload.detail = None;
                    }
                    Action::Disposed => {
                        if upload.status != UploadStatus::Quarantined {
                            return Err("Disposal without a quarantined upload".into());
                        }
                        let upload = state.upload_mut(key).expect("present");
                        upload.status = UploadStatus::Disposed;
                        upload.time = Some(event.time.clone());
                        upload.actor = Some(event.actor.clone());
                        upload.reason = Some(event.reason.clone());
                    }
                    Action::Completed => {
                        let consistent = upload.status == UploadStatus::InFlight
                            && upload.received.len() as u64 == upload.chunks
                            && event.destination.as_deref() == Some(upload.destination.as_str())
                            && event.digest.as_deref()
                                == Some(combined(&upload.received, upload.chunks).as_str());
                        if !consistent {
                            return Err(
                                "Completion without a fully received in-flight upload".into()
                            );
                        }
                        let upload = state.upload_mut(key).expect("present");
                        upload.status = UploadStatus::Completed;
                        upload.time = Some(event.time.clone());
                        upload.actor = Some(event.actor.clone());
                        upload.digest = event.digest.clone();
                    }
                    _ => {
                        // Aborted
                        if upload.status != UploadStatus::InFlight {
                            return Err("Abort without an in-flight upload".into());
                        }
                        let upload = state.upload_mut(key).expect("present");
                        upload.status = UploadStatus::Aborted;
                        upload.time = Some(event.time.clone());
                        upload.actor = Some(event.actor.clone());
                        upload.reason = Some(event.reason.clone());
                    }
                }
            }
            Action::WatchAdded
            | Action::WatchAssigned
            | Action::WatchStarted
            | Action::WatchPaused
            | Action::WatchRemoved
            | Action::WatchAutostart => {
                let key = event.watch.as_deref().expect("watch events carry a watch");
                if event.action == Action::WatchAdded {
                    if let Some(watch) = state.watch(key) {
                        if watch.status != WatchStatus::Removed {
                            return Err("Watch added twice without removal".into());
                        }
                    }
                    upsert(
                        &mut state.watches,
                        key,
                        Watch {
                            status: WatchStatus::Idle,
                            destination: event
                                .destination
                                .clone()
                                .expect("watch-added carries a destination"),
                            autostart: None,
                        },
                    );
                    continue;
                }
                let active = state
                    .watch(key)
                    .is_some_and(|watch| watch.status != WatchStatus::Removed);
                if !active {
                    return Err("Watch event without an active watch".into());
                }
                let watch = state.watch_mut(key).expect("checked active");
                match event.action {
                    Action::WatchAssigned => {
                        watch.destination = event
                            .destination
                            .clone()
                            .expect("watch-assigned carries a destination");
                    }
                    Action::WatchStarted => {
                        if !matches!(watch.status, WatchStatus::Idle | WatchStatus::Paused) {
                            return Err("Watch started twice".into());
                        }
                        watch.status = WatchStatus::Running;
                    }
                    Action::WatchPaused => {
                        if watch.status != WatchStatus::Running {
                            return Err("Watch paused without running".into());
                        }
                        watch.status = WatchStatus::Paused;
                    }
                    Action::WatchRemoved => watch.status = WatchStatus::Removed,
                    _ => {
                        // WatchAutostart
                        if watch.autostart.is_some() {
                            return Err("Autostart consent recorded twice".into());
                        }
                        watch.autostart = Some(event.time.clone());
                    }
                }
            }
            Action::Imported => {
                let key = event.item.as_deref().expect("imports carry an item");
                if state.imports.iter().any(|(existing, _)| existing == key) {
                    return Err("Import recorded twice".into());
                }
                state.imports.push((
                    key.to_string(),
                    Import {
                        target: event.target.clone().expect("imports carry a target"),
                        destination: event
                            .destination
                            .clone()
                            .expect("imports carry a destination"),
                        time: event.time.clone(),
                        actor: event.actor.clone(),
                        reason: event.reason.clone(),
                    },
                ));
            }
            Action::Enabled => {
                let key = event
                    .integration
                    .as_deref()
                    .expect("enablement carries a name");
                if state
                    .integrations
                    .iter()
                    .any(|(existing, _)| existing == key)
                {
                    return Err("Integration enabled twice".into());
                }
                state.integrations.push((
                    key.to_string(),
                    Integration {
                        policy: event.policy.clone().expect("enablement carries a policy"),
                        time: event.time.clone(),
                        actor: event.actor.clone(),
                        reason: event.reason.clone(),
                    },
                ));
            }
        }
    }
    Ok(state)
}

/// `_pairing_state`: the clock-enforced pairing status.
pub fn pairing_state(pairing: Option<&Pairing>, now: &str) -> Option<&'static str> {
    match pairing {
        None => None,
        Some(pairing) if pairing.status != PairingStatus::Active => Some("revoked"),
        Some(pairing) if pairing.expires.as_str() > now => Some("active"),
        Some(_) => Some("expired"),
    }
}

/// `_pairing_refusal`: the catalog error key for a missing/expired/revoked
/// pairing, or None when the pairing is active.
pub fn pairing_refusal(pairing: Option<&Pairing>, now: &str) -> Option<&'static str> {
    match pairing_state(pairing, now) {
        Some("active") => None,
        Some("expired") => Some("expired_pairing"),
        Some(_) => Some("revoked_pairing"),
        None => Some("not_paired"),
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Operation {
    Pair,
    RevokePairing,
    Disconnect,
    Begin,
    Send,
    Complete,
    Abort,
    Release,
    Dispose,
    WatchAdd,
    WatchAssign,
    WatchStart,
    WatchPause,
    WatchRemove,
    WatchAutostart,
    Import,
    EnableIntegration,
}

impl Operation {
    /// The per-solution role required for the operation.
    pub fn role(self) -> &'static str {
        match self {
            Operation::Pair
            | Operation::RevokePairing
            | Operation::Release
            | Operation::Dispose
            | Operation::Import
            | Operation::EnableIntegration => "custodian",
            _ => "ingester",
        }
    }

    /// Custodian operations carry the terminal ceremony with a preview.
    pub fn ceremony(self) -> bool {
        self.role() == "custodian"
    }
}

/// One validated change request.
pub struct Change<'a> {
    pub operation: Operation,
    pub primary: &'a str,
    pub client: Option<&'a str>,
    pub destination: Option<&'a str>,
    pub chunks: Option<&'a str>,
    pub chunk: Option<&'a str>,
    pub file: Option<&'a str>,
    pub digest: Option<&'a str>,
    pub expires: Option<&'a str>,
    pub consent: Option<&'a str>,
    pub target: Option<&'a str>,
    pub reason: &'a str,
}

/// An artifact written before (`Pre`) or removed after (`Post`) the journal
/// record: the client credential file or the finalization receipt.
pub enum Side {
    Pre {
        receipt: bool,
        dir: std::path::PathBuf,
        name: String,
        payload: Vec<(String, String)>,
        mode: rustix::fs::Mode,
        cleanup: std::path::PathBuf,
    },
    Post {
        path: std::path::PathBuf,
    },
}

pub struct Planned {
    pub additions: Vec<Event>,
    pub preview: Option<String>,
    pub lines: Vec<String>,
    pub side: Option<Side>,
    pub code: u8,
}

pub enum Plan {
    Error(&'static str),
    Noop(String),
    Record(Planned),
}

fn addition(action: Action, reason: &str) -> Event {
    Event {
        action,
        reason: reason.to_string(),
        ..Event::default()
    }
}

/// The 16-byte random pairing token as 32 lowercase hex characters
/// (`secrets.token_hex(16)` parity).
fn new_token() -> Result<String, ()> {
    let mut bytes = [0u8; 16];
    rustix::rand::getrandom(&mut bytes, rustix::rand::GetRandomFlags::empty()).map_err(|_| ())?;
    Ok(bytes.iter().map(|b| format!("{b:02x}")).collect())
}

/// Read the paired client's local credential token
/// (`ingestion.py::_client_token`): a confined JSON file with the exact
/// fields, matching client and scope and a 32-hex token.
fn client_token(solution: &crate::config::Solution, client: &str) -> Result<String, ()> {
    let path = solution
        .storage
        .join("clients")
        .join(format!("{client}.json"));
    let raw = std::fs::read(&path).map_err(|_| ())?;
    let text = std::str::from_utf8(&raw).map_err(|_| ())?;
    mn_core::json::check_unique_keys(text).map_err(|_| ())?;
    let value: serde_json::Value = serde_json::from_str(text).map_err(|_| ())?;
    let object = value.as_object().ok_or(())?;
    let keys: std::collections::HashSet<&str> = object.keys().map(String::as_str).collect();
    if keys
        != ["client", "scope", "expires", "token"]
            .into_iter()
            .collect()
    {
        return Err(());
    }
    let text = |key: &str| {
        object
            .get(key)
            .and_then(serde_json::Value::as_str)
            .unwrap_or("")
    };
    if text("client") != client || text("scope") != solution.scope || !is_hex32(text("token")) {
        return Err(());
    }
    Ok(text("token").to_string())
}

fn fmt(messages: &mn_core::catalog::Messages, key: &str, pairs: &[(&str, &str)]) -> String {
    format_with(message(messages, key), pairs).unwrap_or_default()
}

/// `_plan`: plan one change against the current state and clock. Mirrors the
/// Python ordering exactly, including where the credential-file and
/// chunk-file reads happen.
pub fn plan(
    messages: &mn_core::catalog::Messages,
    solution: &crate::config::Solution,
    change: &Change<'_>,
    state: &State,
    now: &str,
) -> Plan {
    use Operation as Op;
    let reason = change.reason;
    let add = |action: Action, fields: &[(&str, &str)]| {
        let mut event = addition(action, reason);
        for (name, value) in fields {
            event.set_field(name, (*value).to_string());
        }
        event
    };

    // Upload operations authenticate the client first: pairing state, then
    // the local credential, then the token digest in constant time.
    if matches!(
        change.operation,
        Op::Begin | Op::Send | Op::Complete | Op::Abort
    ) {
        let client = change.client.expect("upload operations carry a client");
        let pairing = state.pairing(client);
        if let Some(key) = pairing_refusal(pairing, now) {
            return Plan::Error(key);
        }
        let Ok(token) = client_token(solution, client) else {
            return Plan::Error("no_credential");
        };
        let actual = sha256_hex(token.as_bytes());
        let expected: Vec<u8> = (0..64)
            .step_by(2)
            .map(|i| u8::from_str_radix(&pairing.expect("active").digest[i..i + 2], 16))
            .collect::<Result<Vec<u8>, _>>()
            .unwrap_or_default();
        let actual_bytes = (0..64)
            .step_by(2)
            .map(|i| u8::from_str_radix(&actual[i..i + 2], 16))
            .collect::<Result<Vec<u8>, _>>()
            .expect("hex digest");
        use subtle::ConstantTimeEq;
        if !bool::from(actual_bytes.ct_eq(&expected)) {
            return Plan::Error("denied");
        }
    }

    match change.operation {
        Op::Pair => {
            let client = change.primary;
            let expires = change.expires.expect("pair carries an expiry");
            if expires <= now {
                return Plan::Error("expiry_past");
            }
            if pairing_state(state.pairing(client), now) == Some("active") {
                return Plan::Error("already_paired");
            }
            let Ok(token) = new_token() else {
                return Plan::Error("credential_failed");
            };
            let digest = sha256_hex(token.as_bytes());
            let path = solution
                .storage
                .join("clients")
                .join(format!("{client}.json"));
            let payload = vec![
                ("client".to_string(), client.to_string()),
                ("scope".to_string(), solution.scope.clone()),
                ("expires".to_string(), expires.to_string()),
                ("token".to_string(), token),
            ];
            let side = Side::Pre {
                receipt: false,
                dir: path.parent().expect("clients directory").to_path_buf(),
                name: path
                    .file_name()
                    .expect("file name")
                    .to_string_lossy()
                    .into_owned(),
                payload,
                mode: rustix::fs::Mode::RUSR | rustix::fs::Mode::WUSR,
                cleanup: path.clone(),
            };
            let preview = fmt(
                messages,
                "pair_preview",
                &[("client", client), ("expires", expires)],
            );
            Plan::Record(Planned {
                additions: vec![add(
                    Action::Paired,
                    &[
                        ("client", client),
                        ("expires", expires),
                        ("digest", &digest),
                    ],
                )],
                preview: Some(preview),
                lines: vec![message(messages, "paired_done").to_string()],
                side: Some(side),
                code: 0,
            })
        }
        Op::RevokePairing => {
            let client = change.primary;
            let Some(pairing) = state.pairing(client) else {
                return Plan::Error("not_paired");
            };
            if let Some(key) = pairing_refusal(Some(pairing), now) {
                return Plan::Error(key);
            }
            let preview = fmt(
                messages,
                "revoke_preview",
                &[("client", client), ("expires", &pairing.expires)],
            );
            let expires = pairing.expires.clone();
            Plan::Record(Planned {
                additions: vec![add(
                    Action::Revoked,
                    &[("client", client), ("expires", &expires)],
                )],
                preview: Some(preview),
                lines: vec![message(messages, "recorded").to_string()],
                side: None,
                code: 0,
            })
        }
        Op::Disconnect => {
            let client = change.primary;
            if let Some(key) = pairing_refusal(state.pairing(client), now) {
                return Plan::Error(key);
            }
            let path = solution
                .storage
                .join("clients")
                .join(format!("{client}.json"));
            Plan::Record(Planned {
                additions: vec![add(Action::Disconnected, &[("client", client)])],
                preview: None,
                lines: vec![message(messages, "disconnected_done").to_string()],
                side: Some(Side::Post { path }),
                code: 0,
            })
        }
        Op::Begin => {
            let key = change.primary;
            let destination = change.destination.expect("begin carries a destination");
            let chunks = change.chunks.expect("begin carries a chunk count");
            if let Some(upload) = state.upload(key) {
                match upload.status {
                    UploadStatus::Aborted | UploadStatus::Disposed => {}
                    UploadStatus::Completed => return Plan::Error("upload_final"),
                    UploadStatus::InFlight => return Plan::Error("already_in_flight"),
                    UploadStatus::Quarantined => return Plan::Error("upload_in_use"),
                }
            }
            if !solution.destinations.iter().any(|item| item == destination) {
                return Plan::Error("destination_unapproved");
            }
            let client = change.client.expect("begin carries a client");
            let lines = vec![fmt(
                messages,
                "begun_done",
                &[
                    ("id", key),
                    ("destination", destination),
                    ("chunks", chunks),
                ],
            )];
            Plan::Record(Planned {
                additions: vec![add(
                    Action::Begun,
                    &[
                        ("upload", key),
                        ("client", client),
                        ("destination", destination),
                        ("chunks", chunks),
                    ],
                )],
                preview: None,
                lines,
                side: None,
                code: 0,
            })
        }
        Op::Send => plan_send(messages, solution, change, state, add),
        Op::Complete => {
            let key = change.primary;
            let Some(upload) = state.upload(key) else {
                return Plan::Error("unknown_upload");
            };
            match upload.status {
                UploadStatus::Completed => return Plan::Error("upload_final"),
                UploadStatus::InFlight => {}
                _ => return Plan::Error("upload_not_flight"),
            }
            if upload.received.len() as u64 != upload.chunks {
                return Plan::Error("upload_incomplete");
            }
            let digest = combined(&upload.received, upload.chunks);
            let directory = upload
                .destination
                .split('/')
                .fold(solution.storage.clone(), |path, part| path.join(part));
            let path = directory.join(format!("{key}.json"));
            let payload = vec![
                ("upload".to_string(), key.to_string()),
                ("destination".to_string(), upload.destination.clone()),
                ("chunks".to_string(), upload.chunks.to_string()),
                ("digest".to_string(), digest.clone()),
                ("scope".to_string(), solution.scope.clone()),
                ("time".to_string(), now.to_string()),
            ];
            let side = Side::Pre {
                receipt: true,
                dir: directory,
                name: path
                    .file_name()
                    .expect("file name")
                    .to_string_lossy()
                    .into_owned(),
                payload,
                mode: rustix::fs::Mode::RUSR
                    | rustix::fs::Mode::WUSR
                    | rustix::fs::Mode::RGRP
                    | rustix::fs::Mode::ROTH,
                cleanup: path,
            };
            let destination = upload.destination.clone();
            let chunks = upload.chunks.to_string();
            let lines = vec![
                fmt(
                    messages,
                    "completed_done",
                    &[("id", key), ("chunks", &chunks), ("digest", &digest)],
                ),
                message(messages, "retention_disclosure").to_string(),
            ];
            Plan::Record(Planned {
                additions: vec![add(
                    Action::Completed,
                    &[
                        ("upload", key),
                        ("destination", &destination),
                        ("digest", &digest),
                    ],
                )],
                preview: None,
                lines,
                side: Some(side),
                code: 0,
            })
        }
        Op::Abort => {
            let key = change.primary;
            let Some(upload) = state.upload(key) else {
                return Plan::Error("unknown_upload");
            };
            match upload.status {
                UploadStatus::Completed => return Plan::Error("upload_final"),
                UploadStatus::InFlight => {}
                _ => return Plan::Error("upload_not_flight"),
            }
            Plan::Record(Planned {
                additions: vec![add(Action::Aborted, &[("upload", key)])],
                preview: None,
                lines: vec![fmt(messages, "aborted_done", &[("id", key)])],
                side: None,
                code: 0,
            })
        }
        Op::Release | Op::Dispose => {
            let key = change.primary;
            let Some(upload) = state.upload(key) else {
                return Plan::Error("unknown_upload");
            };
            if upload.status != UploadStatus::Quarantined {
                return Plan::Error("not_quarantined");
            }
            let template = if change.operation == Op::Release {
                "release_preview"
            } else {
                "dispose_preview"
            };
            let action = if change.operation == Op::Release {
                Action::Released
            } else {
                Action::Disposed
            };
            Plan::Record(Planned {
                additions: vec![add(action, &[("upload", key)])],
                preview: Some(fmt(messages, template, &[("id", key)])),
                lines: vec![message(messages, "recorded").to_string()],
                side: None,
                code: 0,
            })
        }
        Op::WatchAdd | Op::WatchAssign => {
            let key = change.primary;
            let destination = change
                .destination
                .expect("watch operations carry a destination");
            if !solution.destinations.iter().any(|item| item == destination) {
                return Plan::Error("destination_unapproved");
            }
            let watch = state.watch(key);
            if change.operation == Op::WatchAdd {
                if watch.is_some_and(|watch| watch.status != WatchStatus::Removed) {
                    return Plan::Error("watch_exists");
                }
                return Plan::Record(Planned {
                    additions: vec![add(
                        Action::WatchAdded,
                        &[("watch", key), ("destination", destination)],
                    )],
                    preview: None,
                    lines: vec![message(messages, "recorded").to_string()],
                    side: None,
                    code: 0,
                });
            }
            let Some(watch) = watch.filter(|watch| watch.status != WatchStatus::Removed) else {
                return Plan::Error("unknown_watch");
            };
            let _ = watch;
            Plan::Record(Planned {
                additions: vec![add(
                    Action::WatchAssigned,
                    &[("watch", key), ("destination", destination)],
                )],
                preview: None,
                lines: vec![message(messages, "recorded").to_string()],
                side: None,
                code: 0,
            })
        }
        Op::WatchStart | Op::WatchPause | Op::WatchRemove | Op::WatchAutostart => {
            let key = change.primary;
            let Some(watch) = state
                .watch(key)
                .filter(|watch| watch.status != WatchStatus::Removed)
            else {
                return Plan::Error("unknown_watch");
            };
            match change.operation {
                Op::WatchStart => {
                    if watch.status == WatchStatus::Running {
                        return Plan::Noop(message(messages, "watch_noop").to_string());
                    }
                    Plan::Record(Planned {
                        additions: vec![add(Action::WatchStarted, &[("watch", key)])],
                        preview: None,
                        lines: vec![message(messages, "recorded").to_string()],
                        side: None,
                        code: 0,
                    })
                }
                Op::WatchPause => {
                    if watch.status != WatchStatus::Running {
                        return Plan::Error("watch_not_running");
                    }
                    Plan::Record(Planned {
                        additions: vec![add(Action::WatchPaused, &[("watch", key)])],
                        preview: None,
                        lines: vec![message(messages, "recorded").to_string()],
                        side: None,
                        code: 0,
                    })
                }
                Op::WatchRemove => Plan::Record(Planned {
                    additions: vec![add(Action::WatchRemoved, &[("watch", key)])],
                    preview: None,
                    lines: vec![message(messages, "recorded").to_string()],
                    side: None,
                    code: 0,
                }),
                _ => {
                    if watch.autostart.is_some() {
                        return Plan::Error("autostart_exists");
                    }
                    let consent = change.consent.expect("autostart carries a consent");
                    Plan::Record(Planned {
                        additions: vec![add(
                            Action::WatchAutostart,
                            &[("watch", key), ("consent", consent)],
                        )],
                        preview: None,
                        lines: vec![message(messages, "recorded").to_string()],
                        side: None,
                        code: 0,
                    })
                }
            }
        }
        Op::Import => {
            let key = change.primary;
            let target = change.target.expect("import carries a target");
            let destination = change.destination.expect("import carries a destination");
            if state.imports.iter().any(|(existing, _)| existing == key) {
                return Plan::Error("duplicate_import");
            }
            if !solution.targets.iter().any(|item| item == target) {
                return Plan::Error("target_unapproved");
            }
            if !solution.destinations.iter().any(|item| item == destination) {
                return Plan::Error("destination_unapproved");
            }
            let preview = fmt(
                messages,
                "import_preview",
                &[
                    ("item", key),
                    ("target", target),
                    ("destination", destination),
                ],
            );
            Plan::Record(Planned {
                additions: vec![add(
                    Action::Imported,
                    &[
                        ("item", key),
                        ("target", target),
                        ("destination", destination),
                    ],
                )],
                preview: Some(preview),
                lines: vec![
                    message(messages, "recorded").to_string(),
                    message(messages, "import_disclosure").to_string(),
                ],
                side: None,
                code: 0,
            })
        }
        Op::EnableIntegration => {
            // The activation gate: no recorded policy reference, no enablement.
            let Some(policy) = solution.integration_policy.as_deref() else {
                return Plan::Error("integration_disabled");
            };
            let key = change.primary;
            if state
                .integrations
                .iter()
                .any(|(existing, _)| existing == key)
            {
                return Plan::Error("integration_exists");
            }
            let preview = fmt(
                messages,
                "integration_preview",
                &[("name", key), ("policy", policy)],
            );
            Plan::Record(Planned {
                additions: vec![add(
                    Action::Enabled,
                    &[("integration", key), ("policy", policy)],
                )],
                preview: Some(preview),
                lines: vec![message(messages, "recorded").to_string()],
                side: None,
                code: 0,
            })
        }
    }
}

/// `_plan_send`: the chunk intake path — range, bounded file read, declared
/// digest (quantine on mismatch), duplicate detection, then the receipt of
/// the received chunk.
fn plan_send<F>(
    messages: &mn_core::catalog::Messages,
    solution: &crate::config::Solution,
    change: &Change<'_>,
    state: &State,
    add: F,
) -> Plan
where
    F: Fn(Action, &[(&str, &str)]) -> Event,
{
    let key = change.primary;
    let Some(upload) = state.upload(key) else {
        return Plan::Error("unknown_upload");
    };
    match upload.status {
        UploadStatus::Completed => return Plan::Error("upload_final"),
        UploadStatus::InFlight => {}
        _ => return Plan::Error("upload_not_flight"),
    }
    let chunk = change.chunk.expect("send carries a chunk index");
    let index: u64 = chunk.parse().expect("validated chunk index");
    if index >= upload.chunks {
        return Plan::Error("chunk_out_of_range");
    }
    let path = std::path::Path::new(change.file.expect("send carries a file"));
    let resolved = mn_core::solution::resolve_lenient(path);
    let Ok(resolved) = resolved else {
        return Plan::Error("chunk_unreadable");
    };
    let root = &solution.root;
    if resolved == solution.config
        || resolved == *root
        || !resolved.starts_with(root)
        || !resolved.is_file()
    {
        return Plan::Error("chunk_unreadable");
    }
    let content = match std::fs::read(&resolved) {
        Ok(content) if !content.is_empty() => content,
        _ => return Plan::Error("chunk_unreadable"),
    };
    if content.len() as u64 > solution.limits.max_chunk_bytes {
        return Plan::Error("chunk_too_large");
    }
    let digest = sha256_hex(&content);
    if let Some(declared) = change.digest {
        if declared != digest {
            // Intake validation failed: the upload is quarantined, never finalized.
            return Plan::Record(Planned {
                additions: vec![add(
                    Action::Quarantined,
                    &[("upload", key), ("detail", "digest-mismatch")],
                )],
                preview: None,
                lines: vec![fmt(messages, "quarantined_done", &[("id", key)])],
                side: None,
                code: 1,
            });
        }
    }
    if let Some((previous, _)) = upload.received.get(&index) {
        if previous != &digest {
            return Plan::Error("duplicate_chunk");
        }
        return Plan::Noop(fmt(
            messages,
            "unchanged_chunk",
            &[("id", key), ("chunk", chunk)],
        ));
    }
    let size = content.len().to_string();
    Plan::Record(Planned {
        additions: vec![add(
            Action::Received,
            &[
                ("upload", key),
                ("chunk", chunk),
                ("digest", &digest),
                ("size", &size),
            ],
        )],
        preview: None,
        lines: vec![fmt(
            messages,
            "received_done",
            &[("id", key), ("chunk", chunk), ("size", &size)],
        )],
        side: None,
        code: 0,
    })
}

/// `_show`: the state body after title and boundary. Pairing expiry is
/// enforced here against `now`: an expired pairing is shown as expired,
/// never as an allowance.
pub fn render_body(
    messages: &mn_core::catalog::Messages,
    solution: &crate::config::Solution,
    state: &State,
    now: &str,
) -> String {
    let mut out = String::new();
    out.push_str(message(messages, "destinations_heading"));
    out.push('\n');
    for destination in &solution.destinations {
        out.push_str("  ");
        out.push_str(destination);
        out.push('\n');
    }
    out.push_str(message(messages, "pairings_heading"));
    out.push('\n');
    if state.pairings.is_empty() {
        out.push_str(message(messages, "no_pairings"));
        out.push('\n');
    }
    for (key, row) in &state.pairings {
        let common = [
            ("client", key.as_str()),
            ("expires", row.expires.as_str()),
            ("paired", row.paired.as_str()),
            ("actor", row.actor.as_str()),
            ("reason", row.reason.as_str()),
            ("revoked", row.revoked.as_deref().unwrap_or("")),
        ];
        let template = match pairing_state(Some(row), now) {
            Some("revoked") => "pairing_revoked",
            Some("expired") => "pairing_expired",
            _ if row.disconnected => "pairing_active_disconnected",
            _ => "pairing_active",
        };
        out.push_str(&fmt(messages, template, &common));
        out.push('\n');
    }
    out.push_str(message(messages, "uploads_heading"));
    out.push('\n');
    if state.uploads.is_empty() {
        out.push_str(message(messages, "no_uploads"));
        out.push('\n');
    }
    for (key, row) in &state.uploads {
        let line = match row.status {
            UploadStatus::InFlight => fmt(
                messages,
                "upload_flight",
                &[
                    ("id", key),
                    ("destination", &row.destination),
                    ("client", &row.client),
                    ("received", &row.received.len().to_string()),
                    ("chunks", &row.chunks.to_string()),
                    ("begun", &row.begun),
                ],
            ),
            UploadStatus::Quarantined => fmt(
                messages,
                "upload_quarantined",
                &[
                    ("id", key),
                    ("time", row.time.as_deref().unwrap_or("")),
                    ("actor", row.actor.as_deref().unwrap_or("")),
                    ("detail", row.detail.as_deref().unwrap_or("")),
                ],
            ),
            UploadStatus::Completed => fmt(
                messages,
                "upload_completed",
                &[
                    ("id", key),
                    ("time", row.time.as_deref().unwrap_or("")),
                    ("actor", row.actor.as_deref().unwrap_or("")),
                    ("destination", &row.destination),
                    ("digest", row.digest.as_deref().unwrap_or("")),
                ],
            ),
            UploadStatus::Aborted | UploadStatus::Disposed => {
                let template = if row.status == UploadStatus::Aborted {
                    "upload_aborted"
                } else {
                    "upload_disposed"
                };
                fmt(
                    messages,
                    template,
                    &[
                        ("id", key),
                        ("time", row.time.as_deref().unwrap_or("")),
                        ("actor", row.actor.as_deref().unwrap_or("")),
                        ("reason", row.reason.as_deref().unwrap_or("")),
                    ],
                )
            }
        };
        out.push_str(&line);
        out.push('\n');
    }
    out.push_str(message(messages, "watches_heading"));
    out.push('\n');
    let shown: Vec<&(String, Watch)> = state
        .watches
        .iter()
        .filter(|(_, row)| row.status != WatchStatus::Removed)
        .collect();
    if shown.is_empty() {
        out.push_str(message(messages, "no_watches"));
        out.push('\n');
    }
    for (key, row) in shown {
        let state_key = match row.status {
            WatchStatus::Idle => "state_idle",
            WatchStatus::Running => "state_running",
            _ => "state_paused",
        };
        let autostart = match &row.autostart {
            Some(time) => fmt(messages, "autostart_suffix", &[("time", time)]),
            None => String::new(),
        };
        out.push_str(&fmt(
            messages,
            "watch_row",
            &[
                ("watch", key),
                ("destination", &row.destination),
                ("state", message(messages, state_key)),
                ("autostart", &autostart),
            ],
        ));
        out.push('\n');
    }
    out.push_str(message(messages, "imports_heading"));
    out.push('\n');
    if state.imports.is_empty() {
        out.push_str(message(messages, "no_imports"));
        out.push('\n');
    }
    for (key, row) in &state.imports {
        out.push_str(&fmt(
            messages,
            "import_row",
            &[
                ("item", key),
                ("target", &row.target),
                ("destination", &row.destination),
                ("time", &row.time),
                ("actor", &row.actor),
                ("reason", &row.reason),
            ],
        ));
        out.push('\n');
    }
    out.push_str(message(messages, "integrations_heading"));
    out.push('\n');
    if state.integrations.is_empty() {
        out.push_str(message(messages, "no_integrations"));
        out.push('\n');
    }
    for (key, row) in &state.integrations {
        out.push_str(&fmt(
            messages,
            "integration_row",
            &[
                ("integration", key),
                ("time", &row.time),
                ("actor", &row.actor),
                ("policy", &row.policy),
                ("reason", &row.reason),
            ],
        ));
        out.push('\n');
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    fn event(action: Action, time: &str) -> Event {
        Event {
            scope: "synthetic-workshop".into(),
            time: time.into(),
            actor: "lead".into(),
            action,
            outcome: "success".into(),
            reason: "Synthetic".into(),
            ..Event::default()
        }
    }

    fn paired(client: &str, time: &str, expires: &str) -> Event {
        let mut event = event(Action::Paired, time);
        event.client = Some(client.into());
        event.expires = Some(expires.into());
        event.digest = Some("0".repeat(64));
        event
    }

    #[test]
    fn validators_match_python() {
        assert!(is_identifier("client-a"));
        assert!(!is_identifier("Client"));
        assert!(!is_identifier(&format!("a{}", "-".repeat(64))));
        assert!(is_destination("imports/2026"));
        assert!(is_destination("a"));
        assert!(!is_destination("../escape"));
        assert!(!is_destination("/abs"));
        assert!(!is_destination("a/b/c/d/e"));
        assert!(!is_destination("clients/x"));
        assert!(!is_destination(""));
        assert!(is_target("https://synthetic.example/imports"));
        assert!(!is_target("ftp://synthetic.example"));
        assert!(!is_target("https://synthetic.example /x"));
        assert!(is_count("0", 0, 64));
        assert!(is_count("64", 1, 64));
        assert!(!is_count("064", 0, 64));
        assert!(!is_count("-1", 0, 64));
        assert!(!is_count("65", 1, 64));
        assert!(is_hex64(&"a".repeat(64)));
        assert!(!is_hex64(&"A".repeat(64)));
        assert!(is_hex32(&"0".repeat(32)));
        assert!(is_text("Synthetic reason", 200));
        assert!(!is_text(" padded ", 200));
    }

    #[test]
    fn fold_enforces_the_state_machine() {
        let base = vec![paired(
            "client-a",
            "2026-07-01T09:00:00Z",
            "2027-06-01T00:00:00Z",
        )];
        let state = fold(&base).unwrap();
        assert_eq!(
            pairing_state(state.pairing("client-a"), "2026-12-08T00:00:00Z"),
            Some("active")
        );
        assert_eq!(
            pairing_state(state.pairing("client-a"), "2027-07-01T00:00:00Z"),
            Some("expired")
        );

        // Overlapping pairing fails; after revocation a new pairing is allowed.
        let mut overlap = base.clone();
        overlap.push(paired(
            "client-a",
            "2026-07-02T09:00:00Z",
            "2027-06-02T00:00:00Z",
        ));
        assert!(fold(&overlap).is_err());
        let mut revoke = base.clone();
        let mut revoked = event(Action::Revoked, "2026-07-03T09:00:00Z");
        revoked.client = Some("client-a".into());
        revoked.expires = Some("2027-06-01T00:00:00Z".into());
        revoke.push(revoked.clone());
        let state = fold(&revoke).unwrap();
        assert_eq!(
            pairing_state(state.pairing("client-a"), "2026-12-08T00:00:00Z"),
            Some("revoked")
        );
        // Revocation of an expired pairing is an impossible history.
        let mut late = base.clone();
        let mut revoked_late = revoked.clone();
        revoked_late.time = "2027-07-01T00:00:00Z".into();
        late.push(revoked_late);
        assert!(fold(&late).is_err());
        // Disconnection keeps the pairing active and marks the local side.
        let mut disconnect = base.clone();
        let mut disconnected = event(Action::Disconnected, "2026-07-04T09:00:00Z");
        disconnected.client = Some("client-a".into());
        disconnect.push(disconnected);
        let state = fold(&disconnect).unwrap();
        assert!(state.pairing("client-a").unwrap().disconnected);
        assert_eq!(
            pairing_state(state.pairing("client-a"), "2026-12-08T00:00:00Z"),
            Some("active")
        );
    }

    fn begun(key: &str, chunks: &str) -> Event {
        let mut event = event(Action::Begun, "2026-07-05T09:00:00Z");
        event.upload = Some(key.into());
        event.client = Some("client-a".into());
        event.destination = Some("imports/2026".into());
        event.chunks = Some(chunks.into());
        event
    }

    fn received(key: &str, chunk: &str, digest: &str, time: &str) -> Event {
        let mut event = event(Action::Received, time);
        event.upload = Some(key.into());
        event.chunk = Some(chunk.into());
        event.digest = Some(digest.into());
        event.size = Some("17".into());
        event
    }

    #[test]
    fn upload_fold_completes_only_with_matching_digests() {
        let d0 = sha256_hex(b"synthetic-chunk-0");
        let d1 = sha256_hex(b"synthetic-chunk-1");
        let final_digest = combined(
            &HashMap::from([(0, (d0.clone(), 17)), (1, (d1.clone(), 17))]),
            2,
        );
        let mut events = vec![begun("up-x", "2")];
        events.push(received("up-x", "0", &d0, "2026-07-05T09:05:00Z"));
        events.push(received("up-x", "1", &d1, "2026-07-05T09:06:00Z"));
        // Completion with a wrong digest is an impossible history.
        let mut bad = events.clone();
        let mut completed = event(Action::Completed, "2026-07-05T10:00:00Z");
        completed.upload = Some("up-x".into());
        completed.destination = Some("imports/2026".into());
        completed.digest = Some("0".repeat(64));
        bad.push(completed.clone());
        assert!(fold(&bad).is_err());
        // Incomplete completion is refused too.
        let mut incomplete = vec![begun("up-x", "2")];
        incomplete.push(received("up-x", "0", &d0, "2026-07-05T09:05:00Z"));
        incomplete.push(completed.clone());
        assert!(fold(&incomplete).is_err());
        // A chunk recorded twice, or outside the range, is refused.
        let mut twice = events.clone();
        twice.push(received("up-x", "0", &d0, "2026-07-05T09:07:00Z"));
        assert!(fold(&twice).is_err());
        let mut ranged = vec![begun("up-x", "2")];
        ranged.push(received("up-x", "2", &d0, "2026-07-05T09:05:00Z"));
        assert!(fold(&ranged).is_err());
        // The consistent history folds, and a begun after completion fails.
        completed.digest = Some(final_digest.clone());
        events.push(completed);
        let state = fold(&events).unwrap();
        let upload = state.upload("up-x").unwrap();
        assert_eq!(upload.status, UploadStatus::Completed);
        assert_eq!(upload.digest.as_deref(), Some(final_digest.as_str()));
        let mut reuse = events.clone();
        reuse.push(begun("up-x", "1"));
        assert!(fold(&reuse).is_err());
        // After an abort the ID can begin again.
        let mut aborted = vec![begun("up-x", "2")];
        let mut abort = event(Action::Aborted, "2026-07-06T09:00:00Z");
        abort.upload = Some("up-x".into());
        aborted.push(abort);
        aborted.push(begun("up-x", "1"));
        assert_eq!(
            fold(&aborted).unwrap().upload("up-x").unwrap().status,
            UploadStatus::InFlight
        );
        // Quarantine holds chunks; release resumes; dispose is terminal.
        let mut quarantine = vec![begun("up-q", "2")];
        quarantine.push(received("up-q", "0", &d0, "2026-07-05T09:05:00Z"));
        let mut quarantined = event(Action::Quarantined, "2026-07-05T09:06:00Z");
        quarantined.upload = Some("up-q".into());
        quarantined.detail = Some("digest-mismatch".into());
        quarantine.push(quarantined);
        let mut released = event(Action::Released, "2026-07-05T09:07:00Z");
        released.upload = Some("up-q".into());
        quarantine.push(released);
        let state = fold(&quarantine).unwrap();
        let upload = state.upload("up-q").unwrap();
        assert_eq!(upload.status, UploadStatus::InFlight);
        assert_eq!(upload.received.len(), 1);
        let mut disposal = quarantine.clone();
        disposal.pop();
        let mut disposed = event(Action::Disposed, "2026-07-05T09:08:00Z");
        disposed.upload = Some("up-q".into());
        disposal.push(disposed.clone());
        assert_eq!(
            fold(&disposal).unwrap().upload("up-q").unwrap().status,
            UploadStatus::Disposed
        );
        disposal.push(disposed);
        assert!(fold(&disposal).is_err());
    }

    #[test]
    fn watch_import_and_integration_folds_reject_impossible_histories() {
        let mut added = event(Action::WatchAdded, "2026-07-02T09:00:00Z");
        added.watch = Some("inbox".into());
        added.destination = Some("imports/2026".into());
        let mut started = event(Action::WatchStarted, "2026-07-02T09:10:00Z");
        started.watch = Some("inbox".into());
        let mut autostart = event(Action::WatchAutostart, "2026-07-02T09:05:00Z");
        autostart.watch = Some("inbox".into());
        autostart.consent = Some("Synthetic consent".into());
        let events = vec![added.clone(), autostart.clone(), started.clone()];
        let state = fold(&events).unwrap();
        assert_eq!(state.watch("inbox").unwrap().status, WatchStatus::Running);
        assert!(state.watch("inbox").unwrap().autostart.is_some());
        // Started twice, autostart twice, and events without a watch all fail.
        let mut twice = events.clone();
        twice.push(started.clone());
        assert!(fold(&twice).is_err());
        let mut consent_twice = events.clone();
        consent_twice.push(autostart);
        assert!(fold(&consent_twice).is_err());
        let mut orphan = vec![started.clone()];
        assert!(fold(&orphan).is_err());
        // Removal then re-add starts a fresh watch.
        let mut removed = event(Action::WatchRemoved, "2026-07-03T09:00:00Z");
        removed.watch = Some("inbox".into());
        let mut cycle = events.clone();
        cycle.push(removed);
        cycle.push(added);
        assert_eq!(
            fold(&cycle).unwrap().watch("inbox").unwrap().status,
            WatchStatus::Idle
        );
        orphan.clear();
        // Imports and integrations are recorded once each.
        let mut imported = event(Action::Imported, "2026-07-03T09:00:00Z");
        imported.item = Some("item-one".into());
        imported.target = Some("https://synthetic.example/imports".into());
        imported.destination = Some("imports/2026".into());
        let mut enabled = event(Action::Enabled, "2026-07-04T09:00:00Z");
        enabled.integration = Some("editor-bridge".into());
        enabled.policy = Some("POL-SYNTHETIC-1".into());
        let state = fold(&[imported.clone(), enabled.clone()]).unwrap();
        assert_eq!(state.imports.len(), 1);
        assert_eq!(state.integrations.len(), 1);
        assert!(fold(&[imported.clone(), imported]).is_err());
        assert!(fold(&[enabled.clone(), enabled]).is_err());
    }

    #[test]
    fn validate_rejects_foreign_scopes_and_bad_fields() {
        let mut raw = serde_json::Map::new();
        raw.insert("actor".into(), "lead".into());
        raw.insert("reason".into(), "Synthetic".into());
        raw.insert("action".into(), PAIRED.into());
        raw.insert("client".into(), "client-a".into());
        raw.insert("expires".into(), "2027-06-01T00:00:00Z".into());
        raw.insert("digest".into(), "0".repeat(64).into());
        raw.insert("scope".into(), "synthetic-library".into());
        raw.insert("outcome".into(), "success".into());
        raw.insert("time".into(), "2026-07-01T09:00:00Z".into());
        assert!(validate(&raw, "synthetic-workshop").is_err());
        raw.insert("scope".into(), "synthetic-workshop".into());
        assert!(validate(&raw, "synthetic-workshop").is_ok());
        raw.insert("digest".into(), "0".repeat(63).into());
        assert!(validate(&raw, "synthetic-workshop").is_err());
        raw.insert("digest".into(), "0".repeat(64).into());
        raw.insert("extra".into(), "x".into());
        assert!(validate(&raw, "synthetic-workshop").is_err());
    }
}
