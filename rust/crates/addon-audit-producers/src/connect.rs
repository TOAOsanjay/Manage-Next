//! Ingestion and integrity: per-request connection of every approved
//! producer source into one redacted, provenance-preserving event list.
//!
//! Each source follows the audit snapshot contract (a JSON array of events,
//! or the sampled form `{"events": [...], "sample_every": N}`); events are
//! projected to exactly `time, actor, action, outcome` plus the
//! server-assigned `source` id, so unrelated producer fields never leave
//! this crate. Connection is all-or-nothing: any missing or malformed
//! source fails the whole connect (mapped to 503), never a silently partial
//! list. The revision is the sha256 of the length-prefixed concatenation of
//! every source's id and raw bytes in declared order.

use mn_core::time::is_canonical_utc;
use serde_json::Value;
use sha2::{Digest, Sha256};

use crate::config::Producer;

pub const FIELDS: [&str; 5] = ["time", "actor", "action", "outcome", "source"];
pub const OUTCOMES: [&str; 2] = ["failed", "success"];

/// One connected event: the four audit fields plus the server-assigned
/// producer id.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Row {
    pub time: String,
    pub actor: String,
    pub action: String,
    pub outcome: String,
    pub source: String,
}

impl Row {
    /// Projected record in contract field order (the JSON API shape).
    pub fn record(&self) -> Vec<(String, String)> {
        vec![
            ("time".to_string(), self.time.clone()),
            ("actor".to_string(), self.actor.clone()),
            ("action".to_string(), self.action.clone()),
            ("outcome".to_string(), self.outcome.clone()),
            ("source".to_string(), self.source.clone()),
        ]
    }
}

/// Per-source connect state disclosed in the summary (estimate and
/// retention provenance).
#[derive(Debug, Clone)]
pub struct SourceState {
    pub id: String,
    pub sample_every: Option<u64>,
    pub retained_from: Option<String>,
    /// Recorded events excluded by the retention boundary at connect time.
    pub excluded: u64,
}

#[derive(Debug)]
pub struct Connected {
    pub rows: Vec<Row>,
    pub revision: String,
    pub sources: Vec<SourceState>,
}

fn sha256_hex(bytes: &[u8]) -> String {
    let digest = Sha256::digest(bytes);
    let mut out = String::with_capacity(64);
    for byte in digest {
        out.push_str(&format!("{byte:02x}"));
    }
    out
}

/// Parse one producer source (audit snapshot contract; duplicate JSON keys
/// inside a source keep the last value, like Python `json.loads`).
pub fn parse_source(raw: &[u8]) -> Result<(Vec<Row>, Option<u64>), String> {
    let text = std::str::from_utf8(raw).map_err(|_| "source is not valid UTF-8".to_string())?;
    let value: Value = serde_json::from_str(text).map_err(|error| error.to_string())?;
    let mut sample_every = None;
    let data = if let Some(object) = value.as_object() {
        let keys: Vec<&str> = object.keys().map(String::as_str).collect();
        if keys.len() == 2 && keys.contains(&"events") && keys.contains(&"sample_every") {
            let interval = &object["sample_every"];
            // Python `type(x) is int`: booleans and floats are refused.
            let interval = interval
                .as_u64()
                .ok_or_else(|| "Invalid sample interval".to_string())?;
            if !(2..=1_000_000).contains(&interval) {
                return Err("Invalid sample interval".into());
            }
            sample_every = Some(interval);
            object["events"].clone()
        } else {
            value
        }
    } else {
        value
    };
    let events = data
        .as_array()
        .ok_or_else(|| "Expected an array of events".to_string())?;
    let mut rows = Vec::with_capacity(events.len());
    for event in events {
        let object = event.as_object().ok_or_else(|| "Invalid event".to_string())?;
        let field = |name: &str| -> Result<&str, String> {
            match object.get(name).and_then(Value::as_str) {
                Some(text) if !text.is_empty() => Ok(text),
                _ => Err("Invalid event".into()),
            }
        };
        let time = field("time")?;
        let actor = field("actor")?;
        let action = field("action")?;
        let outcome = field("outcome")?;
        if !OUTCOMES.contains(&outcome) {
            return Err("Unknown outcome".into());
        }
        if !is_canonical_utc(time) {
            return Err("Expected canonical UTC timestamp".into());
        }
        rows.push(Row {
            time: time.to_string(),
            actor: actor.to_string(),
            action: action.to_string(),
            outcome: outcome.to_string(),
            // Filled in by `connect`; a data-supplied source field is never
            // trusted (redaction contract).
            source: String::new(),
        });
    }
    Ok((rows, sample_every))
}

/// Connect every approved producer in declared order. Any source failure
/// (missing, unreadable, malformed) fails the whole connect.
pub fn connect(producers: &[Producer]) -> Result<Connected, String> {
    let mut revision_input = Vec::new();
    let mut rows: Vec<Row> = Vec::new();
    let mut sources = Vec::with_capacity(producers.len());
    for producer in producers {
        let raw = std::fs::read(&producer.source).map_err(|error| error.to_string())?;
        revision_input.extend_from_slice(producer.id.as_bytes());
        revision_input.extend_from_slice(b":");
        revision_input.extend_from_slice(raw.len().to_string().as_bytes());
        revision_input.extend_from_slice(b":");
        revision_input.extend_from_slice(&raw);
        let (mut parsed, sample_every) = parse_source(&raw)?;
        let mut excluded = 0u64;
        if let Some(boundary) = &producer.retained_from {
            // Canonical UTC timestamps order lexicographically.
            let before = parsed.len();
            parsed.retain(|row| &row.time >= boundary);
            excluded = (before - parsed.len()) as u64;
        }
        for row in &mut parsed {
            row.source.clone_from(&producer.id);
        }
        rows.extend(parsed);
        sources.push(SourceState {
            id: producer.id.clone(),
            sample_every,
            retained_from: producer.retained_from.clone(),
            excluded,
        });
    }
    // Stable sort: newest first, equal timestamps keep connection order
    // (declared producer order, then source order), across page boundaries.
    rows.sort_by(|a, b| b.time.cmp(&a.time));
    Ok(Connected {
        rows,
        revision: sha256_hex(&revision_input),
        sources,
    })
}

/// Action group key = sha256("<revision>:<action>"), the audit grammar.
pub fn action_key(revision: &str, action: &str) -> String {
    sha256_hex(format!("{revision}:{action}").as_bytes())
}

#[cfg(test)]
mod tests {
    use super::{action_key, connect, parse_source};
    use crate::config::Producer;
    use std::path::{Path, PathBuf};
    use std::sync::atomic::{AtomicU64, Ordering};

    static COUNTER: AtomicU64 = AtomicU64::new(0);

    fn temp_dir() -> PathBuf {
        let dir = std::env::temp_dir().join(format!(
            "mn-producers-connect-test-{}-{}",
            std::process::id(),
            COUNTER.fetch_add(1, Ordering::SeqCst)
        ));
        std::fs::create_dir_all(&dir).unwrap();
        dir
    }

    fn producer(dir: &Path, id: &str, file: &str, contents: &str) -> Producer {
        std::fs::write(dir.join(file), contents).unwrap();
        Producer {
            id: id.to_string(),
            source: dir.join(file),
            contract: format!("producer-contract-{id}-v1"),
            decision: format!("synthetic-decision-{id}"),
            retained_from: None,
        }
    }

    const EVENT: &str =
        r#"{"time":"2026-03-01T12:00:00Z","actor":"Owner","action":"Inspect","outcome":"failed"}"#;

    #[test]
    fn parses_and_refuses_like_the_snapshot_contract() {
        let (rows, sample) = parse_source(format!("[{EVENT}]").as_bytes()).unwrap();
        assert_eq!(rows.len(), 1);
        assert_eq!(sample, None);
        let raw = format!(r#"{{"sample_every": 4, "events": [{EVENT}]}}"#);
        let (_, sample) = parse_source(raw.as_bytes()).unwrap();
        assert_eq!(sample, Some(4));
        // Extra producer fields are projected away (redaction).
        let raw = format!(
            r#"[{{"scope":"secret-scope","data":{{"x":1}},{}}}]"#,
            EVENT.trim_start_matches('{').trim_end_matches('}')
        );
        let (rows, _) = parse_source(raw.as_bytes()).unwrap();
        assert_eq!(rows[0].actor, "Owner");
        for bad in [
            "{".to_string(),
            r#"{"events": [], "sample_every": 1}"#.to_string(),
            r#"{"events": [], "sample_every": true}"#.to_string(),
            r#"[{"time":"2026-3-1T12:00:00Z","actor":"Owner","action":"Inspect","outcome":"failed"}]"#.to_string(),
            r#"[{"time":"2026-03-01T12:00:00Z","actor":"Owner","action":"Inspect","outcome":"typo"}]"#.to_string(),
            r#"[{"time":"2026-03-01T12:00:00Z","actor":"","action":"Inspect","outcome":"failed"}]"#.to_string(),
        ] {
            assert!(parse_source(bad.as_bytes()).is_err(), "accepted {bad}");
        }
    }

    #[test]
    fn connects_independent_producers_with_provenance_and_order() {
        let dir = temp_dir();
        let a = producer(&dir, "orders", "a.json", &format!("[{EVENT}]"));
        let second = EVENT
            .replace("2026-03-01T12:00:00Z", "2026-03-02T12:00:00Z")
            .replace("Inspect", "Deliver");
        let same_time = EVENT.replace("Owner", "Second");
        let b = producer(
            &dir,
            "risks",
            "b.json",
            &format!("[{second},{same_time}]"),
        );
        let connected = connect(&[a, b]).unwrap();
        // Newest first; equal timestamps keep declared producer order.
        let order: Vec<(&str, &str)> = connected
            .rows
            .iter()
            .map(|row| (row.source.as_str(), row.actor.as_str()))
            .collect();
        assert_eq!(
            order,
            vec![("risks", "Owner"), ("orders", "Owner"), ("risks", "Second")]
        );
        assert_eq!(connected.sources.len(), 2);
        assert_eq!(connected.sources[0].excluded, 0);
        std::fs::remove_dir_all(dir).unwrap();
    }

    #[test]
    fn any_unavailable_source_fails_the_whole_connect() {
        let dir = temp_dir();
        let a = producer(&dir, "orders", "a.json", &format!("[{EVENT}]"));
        let b = producer(&dir, "risks", "b.json", "[]");
        std::fs::remove_file(dir.join("b.json")).unwrap();
        assert!(connect(&[a.clone(), b.clone()]).is_err());
        std::fs::write(dir.join("b.json"), "{").unwrap();
        assert!(connect(&[a, b]).is_err());
        std::fs::remove_dir_all(dir).unwrap();
    }

    #[test]
    fn retention_boundary_excludes_and_counts() {
        let dir = temp_dir();
        let old = EVENT.replace("2026-03-01T12:00:00Z", "2025-12-31T23:59:59Z");
        let boundary = EVENT.replace("Owner", "Boundary"); // exactly at boundary
        let mut producer = producer(
            &dir,
            "orders",
            "a.json",
            &format!("[{old},{EVENT},{boundary}]"),
        );
        producer.retained_from = Some("2026-03-01T12:00:00Z".to_string());
        let connected = connect(&[producer]).unwrap();
        assert_eq!(connected.rows.len(), 2);
        assert!(connected
            .rows
            .iter()
            .all(|row| row.time.as_str() >= "2026-03-01T12:00:00Z"));
        assert_eq!(connected.sources[0].excluded, 1);
        std::fs::remove_dir_all(dir).unwrap();
    }

    #[test]
    fn revision_is_deterministic_and_source_order_sensitive() {
        let dir = temp_dir();
        let a = producer(&dir, "orders", "a.json", &format!("[{EVENT}]"));
        let b = producer(&dir, "risks", "b.json", "[]");
        let first = connect(&[a.clone(), b.clone()]).unwrap().revision;
        let again = connect(&[a.clone(), b.clone()]).unwrap().revision;
        let swapped = connect(&[b, a.clone()]).unwrap().revision;
        assert_eq!(first, again);
        assert_ne!(first, swapped);
        // A content change moves the revision (stale links become 409).
        std::fs::write(dir.join("a.json"), "[]").unwrap();
        assert_ne!(connect(&[a]).unwrap().revision, first);
        assert_ne!(action_key(&first, "Inspect"), action_key(&first, "Other"));
        std::fs::remove_dir_all(dir).unwrap();
    }
}
