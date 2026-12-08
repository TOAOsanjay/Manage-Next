//! The journal: read and validate events, and grow the file atomically under
//! a directory flock. Mirrors the addon-verification journal (`fcntl.flock`
//! parity on the directory fd, expected-length conflict check, temp file +
//! fsync + rename). A grown journal is a conflicting update: `record`
//! returns `Ok(false)` and nothing is written.

use std::path::Path;

use rustix::fs::{FlockOperation, OFlags};
use serde_json::{Map, Value};

use crate::config::Solution;
use crate::jsonfmt::dump_events;
use crate::workspace::{validate, Event, Planned};

pub struct Loaded {
    /// Raw parsed events in file order; rewriting preserves their key order.
    pub raw: Vec<Map<String, Value>>,
    pub events: Vec<Event>,
}

fn read_maps(journal: &Path) -> Result<Vec<Map<String, Value>>, String> {
    let metadata = match std::fs::metadata(journal) {
        Ok(metadata) => metadata,
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => return Ok(Vec::new()),
        Err(error) => return Err(error.to_string()),
    };
    if !metadata.is_file() {
        return Err("Expected a regular file".into());
    }
    let raw = std::fs::read(journal).map_err(|error| error.to_string())?;
    let text = std::str::from_utf8(&raw).map_err(|_| "journal is not valid UTF-8".to_string())?;
    mn_core::json::check_unique_keys(text)?;
    let value: Value = serde_json::from_str(text).map_err(|error| error.to_string())?;
    let array = value
        .as_array()
        .ok_or_else(|| "Invalid partner journal".to_string())?;
    let mut maps = Vec::with_capacity(array.len());
    for entry in array {
        maps.push(
            entry
                .as_object()
                .ok_or_else(|| "Invalid object fields".to_string())?
                .clone(),
        );
    }
    Ok(maps)
}

/// Read and validate the journal. A missing file is an empty journal that
/// the first successful change creates; any symlink at the journal path is
/// refused (`solution_path` parity: the resolved path must equal the
/// configured path, which a symlink never does).
pub fn read(solution: &Solution) -> Result<Loaded, String> {
    match std::fs::symlink_metadata(&solution.journal) {
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => {
            return Ok(Loaded {
                raw: Vec::new(),
                events: Vec::new(),
            })
        }
        Err(error) => return Err(error.to_string()),
        Ok(metadata) if metadata.file_type().is_symlink() => {
            return Err("Journal must not be a symlink".into())
        }
        Ok(_) => {}
    }
    finish(solution, read_maps(&solution.journal)?)
}

fn finish(solution: &Solution, raw: Vec<Map<String, Value>>) -> Result<Loaded, String> {
    let mut events = Vec::with_capacity(raw.len());
    for map in &raw {
        events.push(validate(map, &solution.scope)?);
    }
    Ok(Loaded { raw, events })
}

/// One new journal record in writer field order:
/// actor, reason, action, action-specific fields, scope, outcome, time.
pub fn new_record(
    solution: &Solution,
    planned: &Planned,
    actor: &str,
    reason: &str,
    now: &str,
) -> Map<String, Value> {
    let text = |value: &str| Value::String(value.to_string());
    let mut map = Map::new();
    map.insert("actor".into(), text(actor));
    map.insert("reason".into(), text(reason));
    map.insert("action".into(), text(planned.action.as_str()));
    for (key, value) in &planned.fields {
        map.insert((*key).to_string(), text(value));
    }
    map.insert("scope".into(), text(&solution.scope));
    map.insert("outcome".into(), text(planned.outcome));
    map.insert("time".into(), text(now));
    map
}

/// Grow the journal under the directory lock. `Ok(false)` means the journal
/// grew since the plan was made: nothing was written (conflict).
pub fn record(
    solution: &Solution,
    additions: &[Map<String, Value>],
    expected: usize,
) -> Result<bool, String> {
    let parent = solution
        .journal
        .parent()
        .ok_or_else(|| "journal has no parent directory".to_string())?;
    let directory = rustix::fs::open(
        parent,
        OFlags::RDONLY | OFlags::DIRECTORY,
        rustix::fs::Mode::empty(),
    )
    .map_err(|error| error.to_string())?;
    let result = record_locked(&directory, solution, additions, expected);
    let _ = rustix::fs::flock(&directory, FlockOperation::Unlock);
    result
}

fn record_locked(
    directory: &rustix::fd::OwnedFd,
    solution: &Solution,
    additions: &[Map<String, Value>],
    expected: usize,
) -> Result<bool, String> {
    rustix::fs::flock(directory, FlockOperation::LockExclusive)
        .map_err(|error| error.to_string())?;
    let loaded = read(solution)?;
    if loaded.raw.len() != expected {
        return Ok(false);
    }
    let now = crate::auth::now();
    let mut events = loaded.raw.clone();
    for addition in additions {
        let mut record = addition.clone();
        // The recorded time is the locked-write instant, like the sibling blocks.
        record.insert("time".into(), Value::String(now.clone()));
        events.push(record);
    }
    let mut body = dump_events(&events)?;
    body.push('\n');

    let temp = parent_temp(solution)?;
    let owned = rustix::fs::open(
        &temp,
        OFlags::WRONLY | OFlags::CREATE | OFlags::EXCL,
        rustix::fs::Mode::RUSR | rustix::fs::Mode::WUSR,
    )
    .map_err(|error| {
        let _ = std::fs::remove_file(&temp);
        error.to_string()
    })?;
    let mut file = std::fs::File::from(owned);
    let written = (|| -> Result<(), String> {
        use std::io::Write;
        file.write_all(body.as_bytes())
            .map_err(|error| error.to_string())?;
        file.flush().map_err(|error| error.to_string())?;
        file.sync_all().map_err(|error| error.to_string())?;
        Ok(())
    })();
    drop(file);
    if let Err(error) = written {
        let _ = std::fs::remove_file(&temp);
        return Err(error);
    }
    if let Err(error) = std::fs::rename(&temp, &solution.journal) {
        let _ = std::fs::remove_file(&temp);
        return Err(error.to_string());
    }
    Ok(true)
}

fn parent_temp(solution: &Solution) -> Result<std::path::PathBuf, String> {
    let parent = solution
        .journal
        .parent()
        .ok_or_else(|| "journal has no parent directory".to_string())?;
    Ok(parent.join(format!(
        ".partner-operations-{}-{}.tmp",
        std::process::id(),
        std::time::SystemTime::now()
            .duration_since(std::time::SystemTime::UNIX_EPOCH)
            .map_err(|error| error.to_string())?
            .as_nanos()
    )))
}

#[cfg(test)]
mod tests {
    use super::{new_record, read, record};
    use crate::config::{check_policy, load};
    use crate::workspace::{fold, Action, Planned};
    use std::path::PathBuf;

    fn setup(name: &str) -> PathBuf {
        let dir = std::env::temp_dir().join(format!(
            "mn-partners-journal-{}-{}",
            std::process::id(),
            name
        ));
        let _ = std::fs::remove_dir_all(&dir);
        std::fs::create_dir_all(&dir).unwrap();
        std::fs::write(
            dir.join("partner-operations.json"),
            r#"{"version": 1, "name": "Workshop", "mode": "synthetic-test-only", "scope": "synthetic-workshop", "readers": ["reader"], "reviewers": {}, "events": "partner-operations-events.json", "devices": "partner-operations-devices.json"}"#,
        )
        .unwrap();
        dir
    }

    fn solution(dir: &std::path::Path) -> crate::config::Solution {
        check_policy(load(&dir.join("partner-operations.json")).unwrap()).unwrap()
    }

    fn unit_registered(id: &str, kind: &str, name: &str) -> Planned {
        Planned {
            action: Action::UnitRegistered,
            outcome: "success",
            fields: vec![
                ("unit", id.to_string()),
                ("kind", kind.to_string()),
                ("name", name.to_string()),
            ],
        }
    }

    #[test]
    fn missing_journal_reads_empty_and_first_record_creates_it() {
        let dir = setup("create");
        let solution = solution(&dir);
        assert!(read(&solution).unwrap().events.is_empty());
        assert!(fold(&[]).unwrap().units.is_empty());
        let addition = new_record(
            &solution,
            &unit_registered("room-hall", "room", "Hall"),
            "reader",
            "Synthetic",
            "2026-12-08T00:00:00Z",
        );
        assert!(record(&solution, &[addition], 0).unwrap());
        let raw = std::fs::read_to_string(&solution.journal).unwrap();
        assert!(raw.ends_with("]\n"));
        assert!(raw.starts_with("[\n  {\n    \"actor\": \"reader\",\n"));
        let loaded = read(&solution).unwrap();
        assert_eq!(loaded.events.len(), 1);
        assert_eq!(loaded.events[0].field("unit"), Some("room-hall"));
        // Stale expectation is a conflict, and nothing was written.
        assert!(!record(
            &solution,
            &[new_record(
                &solution,
                &unit_registered("room-stage", "room", "Stage"),
                "reader",
                "Synthetic",
                "2026-12-08T00:00:00Z"
            )],
            0
        )
        .unwrap());
        assert_eq!(read(&solution).unwrap().events.len(), 1);
        std::fs::remove_dir_all(dir).unwrap();
    }

    #[test]
    fn corrupt_journal_fails_closed() {
        let dir = setup("corrupt");
        let solution = solution(&dir);
        for contents in [
            "{}",
            // Another solution's scope.
            r#"[{"scope": "synthetic-library", "time": "2026-07-01T09:00:00Z", "actor": "lead", "action": "partner.unit.registered", "outcome": "success", "reason": "x", "unit": "room-a", "kind": "room", "name": "A"}]"#,
            // An impossible history: completion without a request.
            r#"[{"scope": "synthetic-workshop", "time": "2026-07-01T09:00:00Z", "actor": "lead", "action": "partner.pairing.completed", "outcome": "success", "reason": "x", "account": "ada", "device": "display-a", "room": "room-a"}]"#,
            // A simulated success for a device command that never validates.
            r#"[{"scope": "synthetic-workshop", "time": "2026-07-01T09:00:00Z", "actor": "lead", "action": "partner.unit.registered", "outcome": "unavailable", "reason": "x", "unit": "room-a", "kind": "room", "name": "A"}]"#,
        ] {
            std::fs::write(&solution.journal, contents).unwrap();
            // The CLI judges read and fold together; both fail closed.
            let result = read(&solution).and_then(|loaded| fold(&loaded.events).map(|_| ()));
            assert!(result.is_err(), "accepted {contents}");
        }
        std::fs::remove_dir_all(dir).unwrap();
    }

    #[test]
    fn symlinked_journal_is_refused() {
        let dir = setup("symlink");
        let solution = solution(&dir);
        let outside = dir.join("outside.json");
        std::fs::write(&outside, "[]").unwrap();
        std::os::unix::fs::symlink(&outside, &solution.journal).unwrap();
        assert!(read(&solution).is_err());
        std::fs::remove_dir_all(dir).unwrap();
    }
}
