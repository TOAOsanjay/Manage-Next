//! The onboarding journal: append-only progress records under an exact
//! schema, validated like the retention block's journal. Records are keyed by
//! the 32-hex step id of the approved plan; events are attempts (completed or
//! failed) and approved skips, and nothing may follow a terminal event.
//!
//! The schema is exact on purpose: there is no field in which a verification
//! verdict or a publication decision could be recorded. Progress indicators
//! and those decisions stay separate (issue #139).

use std::collections::HashSet;
use std::path::Path;

use mn_core::json::check_unique_keys;

use crate::config::{hex_id, reason, text};

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Outcome {
    Completed,
    Failed,
}

#[derive(Debug, Clone, PartialEq)]
pub enum Event {
    Attempt {
        actor: String,
        outcome: Outcome,
        reason: String,
    },
    Skip {
        actor: String,
        reason: String,
    },
}

impl Event {
    pub fn actor(&self) -> &str {
        match self {
            Self::Attempt { actor, .. } | Self::Skip { actor, .. } => actor,
        }
    }

    /// Terminal events close a step: nothing may follow them.
    pub fn is_terminal(&self) -> bool {
        matches!(
            self,
            Self::Attempt {
                outcome: Outcome::Completed,
                ..
            } | Self::Skip { .. }
        )
    }
}

/// Derived step state: the last event decides; no events means not started.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum State {
    Todo,
    Failed,
    Done,
    Skipped,
}

pub fn state(events: &[Event]) -> State {
    match events.last() {
        Some(Event::Attempt { outcome, .. }) => match outcome {
            Outcome::Completed => State::Done,
            Outcome::Failed => State::Failed,
        },
        Some(Event::Skip { .. }) => State::Skipped,
        None => State::Todo,
    }
}

/// Ordered progress: step id → events. Insertion order is preserved.
pub type Progress = Vec<(String, Vec<Event>)>;

fn parse_event(value: &serde_json::Value) -> Option<Event> {
    let object = value.as_object()?;
    let action = object.get("action")?.as_str()?;
    let actor = object.get("actor")?.as_str()?;
    if !text(actor) {
        return None;
    }
    match action {
        "attempt" => {
            if object.len() != 4 {
                return None;
            }
            for key in ["action", "actor", "outcome", "reason"] {
                if !object.contains_key(key) {
                    return None;
                }
            }
            let outcome = match object.get("outcome")?.as_str()? {
                "completed" => Outcome::Completed,
                "failed" => Outcome::Failed,
                _ => return None,
            };
            let reason_text = object.get("reason")?.as_str()?;
            if !reason(reason_text) {
                return None;
            }
            Some(Event::Attempt {
                actor: actor.to_string(),
                outcome,
                reason: reason_text.to_string(),
            })
        }
        "skip" => {
            if object.len() != 3 {
                return None;
            }
            for key in ["action", "actor", "reason"] {
                if !object.contains_key(key) {
                    return None;
                }
            }
            let reason_text = object.get("reason")?.as_str()?;
            if !reason(reason_text) {
                return None;
            }
            Some(Event::Skip {
                actor: actor.to_string(),
                reason: reason_text.to_string(),
            })
        }
        _ => None,
    }
}

fn validate_sequence(events: &[Event]) -> bool {
    // Every event but the last must be a failed attempt: retries accumulate,
    // and nothing follows a terminal completion or skip.
    events.iter().take(events.len() - 1).all(|event| {
        matches!(
            event,
            Event::Attempt {
                outcome: Outcome::Failed,
                ..
            }
        )
    })
}

pub fn event_to_value(event: &Event) -> serde_json::Value {
    match event {
        Event::Attempt {
            actor,
            outcome,
            reason,
        } => serde_json::json!({
            "action": "attempt",
            "actor": actor,
            "outcome": match outcome {
                Outcome::Completed => "completed",
                Outcome::Failed => "failed",
            },
            "reason": reason,
        }),
        Event::Skip { actor, reason } => serde_json::json!({
            "action": "skip",
            "actor": actor,
            "reason": reason,
        }),
    }
}

/// Read and fully validate the journal against the approved plan's step ids.
/// Any IO, schema or sequence defect is one opaque error: the register is
/// unavailable (never partially trusted).
pub fn read(path: &Path, scope: &str, allowed: &HashSet<String>) -> Result<Progress, &'static str> {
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
    let progress = object
        .get("progress")
        .and_then(serde_json::Value::as_object)
        .ok_or("schema")?;
    let mut parsed: Progress = Vec::with_capacity(progress.len());
    for (id, value) in progress {
        if !hex_id(id) || !allowed.contains(id) {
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

/// Re-serialize progress for `persist::write_atomic` in the exact contract shape.
pub fn to_value(scope: &str, progress: &Progress) -> serde_json::Value {
    let mut map = serde_json::Map::new();
    for (id, events) in progress {
        let array = events
            .iter()
            .map(event_to_value)
            .collect::<Vec<serde_json::Value>>();
        map.insert(id.clone(), serde_json::Value::Array(array));
    }
    serde_json::json!({ "scope": scope, "progress": serde_json::Value::Object(map) })
}

pub fn find<'a>(progress: &'a Progress, id: &str) -> Option<&'a Vec<Event>> {
    progress
        .iter()
        .find(|(key, _)| key == id)
        .map(|(_, events)| events)
}

pub fn find_or_insert<'a>(progress: &'a mut Progress, id: &str) -> &'a mut Vec<Event> {
    if let Some(position) = progress.iter().position(|(key, _)| key == id) {
        return &mut progress[position].1;
    }
    progress.push((id.to_string(), Vec::new()));
    &mut progress.last_mut().expect("just pushed").1
}

#[cfg(test)]
mod tests {
    use super::{read, state, to_value, Event, Outcome, State};
    use serde_json::json;

    const ID: &str = "0a1b2c3d4e5f60718293a4b5c6d7e8f0";
    const OTHER: &str = "1b2c3d4e5f60718293a4b5c6d7e8f0a1";

    fn attempt(outcome: &str) -> serde_json::Value {
        json!({"action": "attempt", "actor": "exercise-operator", "outcome": outcome,
               "reason": "Synthetic exercise step."})
    }

    fn skip() -> serde_json::Value {
        json!({"action": "skip", "actor": "exercise-operator",
               "reason": "Approved by the plan for this exercise."})
    }

    fn allowed() -> std::collections::HashSet<String> {
        [ID.to_string(), OTHER.to_string()].into_iter().collect()
    }

    fn temp_file(name: &str, value: &serde_json::Value) -> std::path::PathBuf {
        let path = std::env::temp_dir().join(format!(
            "mn-onboarding-journal-{name}-{}.json",
            std::process::id()
        ));
        std::fs::write(&path, serde_json::to_string_pretty(value).unwrap()).unwrap();
        path
    }

    #[test]
    fn validates_the_sequence_and_schema_rules() {
        let valid = json!({"scope": "workshop", "progress": {
            ID: [attempt("failed"), attempt("failed"), attempt("completed")],
            OTHER: [skip()]}});
        let path = temp_file("valid", &valid);
        let progress = read(&path, "workshop", &allowed()).unwrap();
        assert_eq!(state(&progress[0].1), State::Done);
        assert_eq!(state(&progress[1].1), State::Skipped);
        // Round-trip is stable.
        assert_eq!(to_value("workshop", &progress), valid);
        std::fs::remove_file(&path).unwrap();

        let mut foreign = attempt("failed").as_object().cloned().unwrap();
        foreign.insert("verification".into(), json!("pass"));
        let invalid = vec![
            // foreign scope
            json!({"scope": "library", "progress": {ID: [attempt("completed")]}}),
            // step outside the approved plan
            json!({"scope": "workshop", "progress": {"ff1b2c3d4e5f60718293a4b5c6d7e8f0": [attempt("completed")]}}),
            // event after a terminal completion
            json!({"scope": "workshop", "progress": {ID: [attempt("completed"), attempt("failed")]}}),
            // event after a skip
            json!({"scope": "workshop", "progress": {ID: [skip(), attempt("completed")]}}),
            // skip after a completion
            json!({"scope": "workshop", "progress": {ID: [attempt("completed"), skip()]}}),
            // unknown outcome
            json!({"scope": "workshop", "progress": {ID: [attempt("published")]}}),
            // a verification verdict has no field to live in
            json!({"scope": "workshop", "progress": {ID: [serde_json::Value::Object(foreign)]}}),
            // non-canonical actor
            json!({"scope": "workshop", "progress": {ID: [json!({"action": "attempt", "actor": "  padded", "outcome": "failed", "reason": "r."})]}}),
            // blank reason
            json!({"scope": "workshop", "progress": {ID: [json!({"action": "attempt", "actor": "a", "outcome": "failed", "reason": "   "})]}}),
            // missing key
            json!({"scope": "workshop", "progress": {ID: [json!({"action": "skip", "actor": "a"})]}}),
            // empty record
            json!({"scope": "workshop", "progress": {ID: []}}),
            // bad id
            json!({"scope": "workshop", "progress": {"nothex": [attempt("completed")]}}),
        ];
        for (index, value) in invalid.into_iter().enumerate() {
            let path = temp_file(&format!("invalid-{index}"), &value);
            assert!(read(&path, "workshop", &allowed()).is_err(), "accepted {value}");
            std::fs::remove_file(&path).unwrap();
        }
    }

    #[test]
    fn state_derives_from_the_last_event() {
        assert_eq!(state(&[]), State::Todo);
        let failed = vec![Event::Attempt {
            actor: "guide".into(),
            outcome: Outcome::Failed,
            reason: "r".into(),
        }];
        assert_eq!(state(&failed), State::Failed);
        let mut done = failed.clone();
        done.push(Event::Attempt {
            actor: "guide".into(),
            outcome: Outcome::Completed,
            reason: "r".into(),
        });
        assert_eq!(state(&done), State::Done);
        assert!(done[1].is_terminal() && !failed[0].is_terminal());
        let skipped = vec![Event::Skip {
            actor: "guide".into(),
            reason: "r".into(),
        }];
        assert_eq!(state(&skipped), State::Skipped);
        assert_eq!(
            to_value("workshop", &vec![(ID.to_string(), done)])["progress"][ID][1]["outcome"],
            "completed"
        );
    }
}
