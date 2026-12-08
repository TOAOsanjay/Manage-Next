//! Snapshot contract: a JSON array of events, or the sampled form
//! `{"events": [...], "sample_every": N}`. Validation mirrors
//! `auditlog._read_snapshot`; every failure maps to 503 for authorized reads.

use mn_core::time::is_canonical_utc;
use serde_json::Value;

pub const FIELDS: [&str; 4] = ["time", "actor", "action", "outcome"];
pub const OUTCOMES: [&str; 2] = ["failed", "success"];

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Event {
    pub time: String,
    pub actor: String,
    pub action: String,
    pub outcome: String,
}

impl Event {
    /// Projected record in contract field order (the JSON API shape).
    pub fn record(&self) -> Vec<(String, String)> {
        vec![
            ("time".to_string(), self.time.clone()),
            ("actor".to_string(), self.actor.clone()),
            ("action".to_string(), self.action.clone()),
            ("outcome".to_string(), self.outcome.clone()),
        ]
    }
}

#[derive(Debug)]
pub struct Snapshot {
    pub rows: Vec<Event>,
    pub sample_every: Option<u64>,
    pub raw: Vec<u8>,
}

/// Parse and validate raw snapshot bytes. Duplicate JSON keys inside the
/// snapshot are accepted (Python `json.loads` keeps the last value); only
/// the configuration refuses duplicates.
pub fn parse(raw: &[u8]) -> Result<Snapshot, String> {
    let text = std::str::from_utf8(raw).map_err(|_| "snapshot is not valid UTF-8".to_string())?;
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
        let object = event
            .as_object()
            .ok_or_else(|| "Invalid event".to_string())?;
        let mut fields: [Option<&str>; 4] = [None; 4];
        for (index, field) in FIELDS.iter().enumerate() {
            match object.get(*field).and_then(Value::as_str) {
                Some(text) if !text.is_empty() => fields[index] = Some(text),
                _ => return Err("Invalid event".into()),
            }
        }
        let outcome = fields[3].unwrap();
        if !OUTCOMES.contains(&outcome) {
            return Err("Unknown outcome".into());
        }
        let time = fields[0].unwrap();
        if !is_canonical_utc(time) {
            return Err("Expected canonical UTC timestamp".into());
        }
        rows.push(Event {
            time: time.to_string(),
            actor: fields[1].unwrap().to_string(),
            action: fields[2].unwrap().to_string(),
            outcome: outcome.to_string(),
        });
    }
    Ok(Snapshot {
        rows,
        sample_every,
        raw: raw.to_vec(),
    })
}

#[cfg(test)]
mod tests {
    use super::parse;

    const EVENT: &str =
        r#"{"time":"2026-03-01T12:00:00Z","actor":"Owner","action":"Inspect","outcome":"failed"}"#;

    #[test]
    fn parses_a_plain_array() {
        let snapshot = parse(format!("[{EVENT}]").as_bytes()).unwrap();
        assert_eq!(snapshot.rows.len(), 1);
        assert_eq!(snapshot.sample_every, None);
        assert_eq!(snapshot.rows[0].actor, "Owner");
    }

    #[test]
    fn parses_the_sampled_form() {
        let raw = format!(r#"{{"sample_every": 4, "events": [{EVENT}]}}"#);
        let snapshot = parse(raw.as_bytes()).unwrap();
        assert_eq!(snapshot.sample_every, Some(4));
        assert_eq!(snapshot.rows.len(), 1);
    }

    #[test]
    fn refuses_invalid_shapes_and_values() {
        for raw in [
            "{".to_string(),
            "{}".to_string(),
            r#"{"events": []}"#.to_string(),
            r#"{"events": [], "sample_every": 4, "extra": 1}"#.to_string(),
            r#"{"events": [], "sample_every": true}"#.to_string(),
            r#"{"events": [], "sample_every": 4.0}"#.to_string(),
            r#"{"events": [], "sample_every": 1}"#.to_string(),
            r#"{"events": [], "sample_every": 1000001}"#.to_string(),
            r#"{"events": [], "sample_every": "4"}"#.to_string(),
            "[1]".to_string(),
            r#"[{"time":"2026-03-01T12:00:00Z","actor":"Owner","action":"Inspect"}]"#.to_string(),
            r#"[{"time":"2026-03-01T12:00:00Z","actor":"","action":"Inspect","outcome":"failed"}]"#.to_string(),
            r#"[{"time":"2026-03-01T12:00:00Z","actor":"Owner","action":"Inspect","outcome":"typo"}]"#.to_string(),
            r#"[{"time":"2026-3-1T12:00:00Z","actor":"Owner","action":"Inspect","outcome":"failed"}]"#.to_string(),
            r#"[{"time":"2026-03-01T12:00:00Z","actor":"Owner","action":"Inspect","outcome":"failed","extra":"allowed"}]"#.to_string(),
        ] {
            let result = parse(raw.as_bytes());
            if raw.contains("\"extra\":\"allowed\"") {
                assert!(result.is_ok(), "extra event fields are projected away");
            } else {
                assert!(result.is_err(), "accepted {raw}");
            }
        }
    }

    #[test]
    fn refuses_invalid_utf8() {
        assert!(parse(&[0xff, 0xfe]).is_err());
    }

    #[test]
    fn duplicate_snapshot_keys_keep_the_last_value_like_python() {
        let raw = r#"[{"time":"2026-03-01T12:00:00Z","actor":"First","actor":"Last","action":"Inspect","outcome":"failed"}]"#.to_string();
        let snapshot = parse(raw.as_bytes()).unwrap();
        assert_eq!(snapshot.rows[0].actor, "Last");
    }
}
