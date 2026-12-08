//! The retention journal: append-only event records under an exact schema,
//! validated like `upload_recovery._read`/`_validate`. Records are keyed by
//! 32 lowercase hex characters; the first event is the intake, disposal is a
//! two-phase pair (`pending` intent, then `disposed` completion) and nothing
//! may follow a completion.

use std::path::Path;

use mn_core::json::check_unique_keys;
use mn_core::time::is_canonical_utc;

use crate::config::{reason, text, CATEGORIES};

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Category {
    Analytics,
    Communications,
    Financial,
}

impl Category {
    pub fn parse(value: &str) -> Option<Self> {
        match value {
            "analytics" => Some(Self::Analytics),
            "communications" => Some(Self::Communications),
            "financial" => Some(Self::Financial),
            _ => None,
        }
    }

    pub fn as_str(self) -> &'static str {
        CATEGORIES[self as usize]
    }

    /// Catalog message key for the localized category name.
    pub fn message_key(self) -> &'static str {
        match self {
            Self::Analytics => "category_analytics",
            Self::Communications => "category_communications",
            Self::Financial => "category_financial",
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Outcome {
    Pending,
    Disposed,
}

#[derive(Debug, Clone, PartialEq)]
pub enum Event {
    Intake {
        actor: String,
        category: Category,
        name: String,
        bytes: i64,
        closed_at: String,
        required: bool,
    },
    Dispose {
        actor: String,
        reason: String,
        outcome: Outcome,
    },
}

impl Event {
    pub fn actor(&self) -> &str {
        match self {
            Self::Intake { actor, .. } | Self::Dispose { actor, .. } => actor,
        }
    }
}

/// Derived record state (the `_state` analogue): the last event decides.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum State {
    Open,
    Pending,
    Disposed,
}

pub fn state(events: &[Event]) -> State {
    match events.last() {
        Some(Event::Dispose { outcome, .. }) => match outcome {
            Outcome::Pending => State::Pending,
            Outcome::Disposed => State::Disposed,
        },
        _ => State::Open,
    }
}

/// Ordered records: id → events. Insertion order is preserved for listing.
pub type Records = Vec<(String, Vec<Event>)>;

fn parse_event(value: &serde_json::Value) -> Option<Event> {
    let object = value.as_object()?;
    let action = object.get("action")?.as_str()?;
    let actor = object.get("actor")?.as_str()?;
    if !text(actor) {
        return None;
    }
    match action {
        "intake" => {
            if object.len() != 7 {
                return None;
            }
            for key in [
                "action",
                "actor",
                "category",
                "name",
                "bytes",
                "closed_at",
                "required",
            ] {
                if !object.contains_key(key) {
                    return None;
                }
            }
            let category = Category::parse(object.get("category")?.as_str()?)?;
            let name = object.get("name")?.as_str()?;
            if !text(name) {
                return None;
            }
            let bytes = object.get("bytes")?.as_i64()?;
            if bytes <= 0 {
                return None;
            }
            let closed_at = object.get("closed_at")?.as_str()?;
            if !is_canonical_utc(closed_at) {
                return None;
            }
            let required = object.get("required")?.as_bool()?;
            Some(Event::Intake {
                actor: actor.to_string(),
                category,
                name: name.to_string(),
                bytes,
                closed_at: closed_at.to_string(),
                required,
            })
        }
        "dispose" => {
            if object.len() != 4 {
                return None;
            }
            for key in ["action", "actor", "reason", "outcome"] {
                if !object.contains_key(key) {
                    return None;
                }
            }
            let reason_text = object.get("reason")?.as_str()?;
            if !reason(reason_text) {
                return None;
            }
            let outcome = match object.get("outcome")?.as_str()? {
                "pending" => Outcome::Pending,
                "disposed" => Outcome::Disposed,
                _ => return None,
            };
            Some(Event::Dispose {
                actor: actor.to_string(),
                reason: reason_text.to_string(),
                outcome,
            })
        }
        _ => None,
    }
}

fn validate_sequence(events: &[Event]) -> bool {
    let mut seen_intake = false;
    let mut previous_dispose: Option<Outcome> = None;
    for event in events {
        match event {
            Event::Intake { .. } => {
                if seen_intake {
                    return false;
                }
                seen_intake = true;
            }
            Event::Dispose { outcome, .. } => {
                if !seen_intake {
                    return false;
                }
                match (previous_dispose, outcome) {
                    (None, Outcome::Pending) => {}
                    (Some(Outcome::Pending), Outcome::Disposed) => {}
                    _ => return false,
                }
                previous_dispose = Some(*outcome);
            }
        }
    }
    seen_intake
}

pub fn event_to_value(event: &Event) -> serde_json::Value {
    match event {
        Event::Intake {
            actor,
            category,
            name,
            bytes,
            closed_at,
            required,
        } => serde_json::json!({
            "action": "intake",
            "actor": actor,
            "category": category.as_str(),
            "name": name,
            "bytes": bytes,
            "closed_at": closed_at,
            "required": required,
        }),
        Event::Dispose {
            actor,
            reason,
            outcome,
        } => serde_json::json!({
            "action": "dispose",
            "actor": actor,
            "reason": reason,
            "outcome": match outcome {
                Outcome::Pending => "pending",
                Outcome::Disposed => "disposed",
            },
        }),
    }
}

pub fn intake(event: &Event) -> Option<(&Category, &str, i64, &str, bool)> {
    match event {
        Event::Intake {
            category,
            name,
            bytes,
            closed_at,
            required,
            ..
        } => Some((category, name, *bytes, closed_at, *required)),
        _ => None,
    }
}

/// Read and fully validate the journal. Any IO, schema or sequence defect is
/// one opaque error: the register is unavailable (never partially trusted).
pub fn read(path: &Path, scope: &str) -> Result<Records, &'static str> {
    let metadata = std::fs::metadata(path).map_err(|_| "io")?;
    if !metadata.is_file() {
        return Err("schema");
    }
    let raw = std::fs::read(path).map_err(|_| "io")?;
    let text = std::str::from_utf8(&raw).map_err(|_| "io")?;
    check_unique_keys(text).map_err(|_| "io")?;
    let value: serde_json::Value = serde_json::from_str(text).map_err(|_| "io")?;
    let object = value.as_object().ok_or("schema")?;
    if object.len() != 2 || object.get("scope").and_then(serde_json::Value::as_str) != Some(scope) {
        return Err("schema");
    }
    let records = object
        .get("records")
        .and_then(serde_json::Value::as_object)
        .ok_or("schema")?;
    let mut parsed: Records = Vec::with_capacity(records.len());
    for (id, value) in records {
        if id.len() != 32 || !id.bytes().all(|b| matches!(b, b'0'..=b'9' | b'a'..=b'f')) {
            return Err("schema");
        }
        let array = value.as_array().ok_or("schema")?;
        if array.is_empty() {
            return Err("schema");
        }
        let events = array
            .iter()
            .map(parse_event)
            .collect::<Option<Vec<Event>>>()
            .ok_or("schema")?;
        if !validate_sequence(&events) {
            return Err("schema");
        }
        parsed.push((id.clone(), events));
    }
    Ok(parsed)
}

/// Re-serialize records for `persist::write_atomic` in the exact contract shape.
pub fn to_value(scope: &str, records: &Records) -> serde_json::Value {
    let mut map = serde_json::Map::new();
    for (id, events) in records {
        let array = events
            .iter()
            .map(event_to_value)
            .collect::<Vec<serde_json::Value>>();
        map.insert(id.clone(), serde_json::Value::Array(array));
    }
    serde_json::json!({ "scope": scope, "records": serde_json::Value::Object(map) })
}

pub fn find<'a>(records: &'a Records, id: &str) -> Option<&'a Vec<Event>> {
    records
        .iter()
        .find(|(key, _)| key == id)
        .map(|(_, events)| events)
}

pub fn find_mut<'a>(records: &'a mut Records, id: &str) -> Option<&'a mut Vec<Event>> {
    records
        .iter_mut()
        .find(|(key, _)| key == id)
        .map(|(_, events)| events)
}

#[cfg(test)]
mod tests {
    use super::{read, state, to_value, Category, Event, Outcome, State};
    use serde_json::json;

    fn intake(closed_at: &str, required: bool) -> serde_json::Value {
        json!({"action": "intake", "actor": "platform-intake", "category": "analytics",
               "name": "rows.json", "bytes": 1024, "closed_at": closed_at, "required": required})
    }

    fn dispose(outcome: &str) -> serde_json::Value {
        json!({"action": "dispose", "actor": "archivist", "reason": "Retention elapsed.",
               "outcome": outcome})
    }

    fn temp_file(name: &str, value: &serde_json::Value) -> std::path::PathBuf {
        let path = std::env::temp_dir().join(format!(
            "mn-retention-journal-{name}-{}.json",
            std::process::id()
        ));
        std::fs::write(&path, serde_json::to_string_pretty(value).unwrap()).unwrap();
        path
    }

    #[test]
    fn validates_the_sequence_rules() {
        let id = "0a1b2c3d4e5f60718293a4b5c6d7e8f0";
        let valid = json!({"scope": "workshop", "records": {
            id: [intake("2025-09-01T09:00:00Z", false), dispose("pending"), dispose("disposed")]}});
        let path = temp_file("valid", &valid);
        let records = read(&path, "workshop").unwrap();
        assert_eq!(state(&records[0].1), State::Disposed);
        std::fs::remove_file(&path).unwrap();

        let invalid = vec![
            // foreign scope
            json!({"scope": "library", "records": {id: [intake("2025-09-01T09:00:00Z", false)]}}),
            // completion without intent
            json!({"scope": "workshop", "records": {id: [intake("2025-09-01T09:00:00Z", false), dispose("disposed")]}}),
            // two intents
            json!({"scope": "workshop", "records": {id: [intake("2025-09-01T09:00:00Z", false), dispose("pending"), dispose("pending")]}}),
            // event after completion
            json!({"scope": "workshop", "records": {id: [intake("2025-09-01T09:00:00Z", false), dispose("pending"), dispose("disposed"), dispose("pending")]}}),
            // non-canonical timestamp
            json!({"scope": "workshop", "records": {id: [intake("2025-09-01 09:00:00", false)]}}),
            // extra key
            json!({"scope": "workshop", "records": {id: [intake("2025-09-01T09:00:00Z", false).as_object().cloned().map(|mut o| { o.insert("extra".into(), json!(1)); serde_json::Value::Object(o) }).unwrap()]}}),
            // empty record
            json!({"scope": "workshop", "records": {id: []}}),
            // bad id
            json!({"scope": "workshop", "records": {"nothex": [intake("2025-09-01T09:00:00Z", false)]}}),
        ];
        for (index, value) in invalid.into_iter().enumerate() {
            let path = temp_file(&format!("invalid-{index}"), &value);
            assert!(read(&path, "workshop").is_err(), "accepted {value}");
            std::fs::remove_file(&path).unwrap();
        }
    }

    #[test]
    fn state_derives_from_the_last_event() {
        let events = vec![Event::Intake {
            actor: "platform-intake".into(),
            category: Category::Financial,
            name: "ledger.json".into(),
            bytes: 10,
            closed_at: "2025-09-01T09:00:00Z".into(),
            required: false,
        }];
        assert_eq!(state(&events), State::Open);
        let mut pending = events.clone();
        pending.push(Event::Dispose {
            actor: "archivist".into(),
            reason: "r".into(),
            outcome: Outcome::Pending,
        });
        assert_eq!(state(&pending), State::Pending);
        let mut disposed = pending.clone();
        disposed.push(Event::Dispose {
            actor: "archivist".into(),
            reason: "r".into(),
            outcome: Outcome::Disposed,
        });
        assert_eq!(state(&disposed), State::Disposed);
        // Round-trip keeps the schema shape.
        let value = to_value(
            "workshop",
            &vec![("0a1b2c3d4e5f60718293a4b5c6d7e8f0".to_string(), disposed)],
        );
        assert_eq!(
            value["records"]["0a1b2c3d4e5f60718293a4b5c6d7e8f0"][2]["outcome"],
            "disposed"
        );
    }
}
