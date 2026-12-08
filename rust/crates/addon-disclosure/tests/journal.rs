//! Journal behaviour: replay validation (the foreign-scope and shape rules)
//! and the append contract — conflict detection under the expected length,
//! the renew date-window recheck, atomic replace and the publication write
//! that follows the event (publication is never unaudited).

use std::fs;
use std::path::{Path, PathBuf};

use addon_disclosure::journal::{self, Failure, Publication, ACTION_POLICY, ACTION_RENEW};
use serde_json::{json, Value};

fn temp_dir(tag: &str) -> PathBuf {
    let dir = std::env::temp_dir().join(format!(
        "mn-disclosure-journal-{}-{}-{}",
        tag,
        std::process::id(),
        std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .unwrap()
            .as_nanos()
    ));
    fs::create_dir_all(&dir).unwrap();
    dir
}

fn event(action: &str, time: &str, data: Value) -> Value {
    json!({
        "action": action,
        "actor": "sanjay",
        "data": data,
        "scope": "synthetic-workshop",
        "outcome": "success",
        "time": time,
    })
}

fn write(dir: &Path, events: &Value) {
    fs::write(
        dir.join("disclosure-events.json"),
        journal::dumps_pretty(events).unwrap() + "\n",
    )
    .unwrap();
}

#[test]
fn replays_policy_activation_and_challenges() {
    // Fixed dates: the renew window is validated against the event's own day.
    let events = json!([
        event(
            "disclosure.policy.updated",
            "2026-12-01T10:00:00Z",
            json!({"text": "Policy one"})
        ),
        event(
            "disclosure.custody.activated",
            "2026-12-02T10:00:00Z",
            json!({"retention_days": 30, "decision": "d-1", "reason": "exercise"})
        ),
        event(
            "disclosure.verification.initiated",
            "2026-12-03T10:00:00Z",
            json!({"recipient": "reporter-two", "challenge": "ab".repeat(16)})
        ),
        event(
            "disclosure.verification.initiated",
            "2026-12-04T10:00:00Z",
            json!({"recipient": "reporter-one", "challenge": "cd".repeat(16)})
        ),
        event(
            "disclosure.verification.initiated",
            "2026-12-05T10:00:00Z",
            json!({"recipient": "reporter-two", "challenge": "ef".repeat(16)})
        ),
        event(
            ACTION_RENEW,
            "2026-12-06T10:00:00Z",
            json!({"until": "2026-12-08"})
        ),
        event(
            "disclosure.report.decrypted",
            "2026-12-07T10:00:00Z",
            json!({"report": "incident-one"})
        ),
    ]);
    let state = journal::history(&events, "synthetic-workshop", 7).unwrap();
    assert_eq!(state.policy.unwrap().text, "Policy one");
    assert_eq!(state.activation.unwrap().days, 30);
    // Latest challenge per recipient, sorted display order.
    let recipients: Vec<&String> = state.challenges.keys().collect();
    assert_eq!(recipients, vec!["reporter-one", "reporter-two"]);
    assert_eq!(state.challenges["reporter-two"], "ef".repeat(16));
    assert_eq!(
        state.handled,
        vec![(
            "incident-one".to_string(),
            "2026-12-07T10:00:00Z".to_string(),
            "sanjay".to_string()
        )]
    );
}

#[test]
fn refuses_foreign_scope_and_broken_events() {
    let valid = json!([event(
        ACTION_POLICY,
        "2026-12-01T10:00:00Z",
        json!({"text": "Policy"})
    )]);
    assert!(journal::history(&valid, "synthetic-workshop", 7).is_some());
    assert!(journal::history(&valid, "synthetic-library", 7).is_none());

    let mut wrong_field = event(
        ACTION_POLICY,
        "2026-12-01T10:00:00Z",
        json!({"text": "Policy"}),
    );
    wrong_field["extra"] = json!(1);
    assert!(journal::history(&json!([wrong_field]), "synthetic-workshop", 7).is_none());

    let bad_outcome = json!([{
        "action": ACTION_POLICY, "actor": "sanjay", "data": {"text": "Policy"},
        "scope": "synthetic-workshop", "outcome": "failed", "time": "2026-12-01T10:00:00Z",
    }]);
    assert!(journal::history(&bad_outcome, "synthetic-workshop", 7).is_none());

    let bad_time = json!([event(
        ACTION_POLICY,
        "2026-12-01T10:00:00+00:00",
        json!({"text": "Policy"})
    )]);
    assert!(journal::history(&bad_time, "synthetic-workshop", 7).is_none());

    let long_policy = json!([event(
        ACTION_POLICY,
        "2026-12-01T10:00:00Z",
        json!({"text": "x".repeat(4001)})
    )]);
    assert!(journal::history(&long_policy, "synthetic-workshop", 7).is_none());

    let bad_challenge = json!([event(
        "disclosure.verification.initiated",
        "2026-12-01T10:00:00Z",
        json!({"recipient": "reporter-one", "challenge": "zz"})
    )]);
    assert!(journal::history(&bad_challenge, "synthetic-workshop", 7).is_none());

    let bad_retention = json!([event(
        "disclosure.custody.activated",
        "2026-12-01T10:00:00Z",
        json!({"retention_days": true, "decision": "d", "reason": "r"})
    )]);
    assert!(journal::history(&bad_retention, "synthetic-workshop", 7).is_none());

    // A renewal outside the validity window invalidates the journal.
    let far_renew = json!([event(
        ACTION_RENEW,
        "2026-12-01T10:00:00Z",
        json!({"until": "2027-06-01"})
    )]);
    assert!(journal::history(&far_renew, "synthetic-workshop", 7).is_none());

    assert!(journal::history(&json!({}), "synthetic-workshop", 7).is_none());
}

#[test]
fn append_conflict_date_window_and_publication() {
    let dir = temp_dir("append");
    let journal_path = dir.join("disclosure-events.json");
    write(&dir, &json!([]));

    // Wrong expected length is a conflict, and nothing was written.
    let before = fs::read(&journal_path).unwrap();
    let result = journal::append(
        &journal_path,
        "synthetic-workshop",
        7,
        3,
        ACTION_POLICY,
        "sanjay",
        json!({"text": "Policy"}),
        None,
    )
    .unwrap();
    assert_eq!(result, Some(Failure::Conflict));
    assert_eq!(fs::read(&journal_path).unwrap(), before);

    // A successful append keeps the Python byte format.
    let result = journal::append(
        &journal_path,
        "synthetic-workshop",
        7,
        0,
        ACTION_POLICY,
        "sanjay",
        json!({"text": "Policy"}),
        None,
    )
    .unwrap();
    assert_eq!(result, None);
    let raw = fs::read_to_string(&journal_path).unwrap();
    assert!(raw.ends_with("]\n"));
    let events: Value = serde_json::from_str(&raw).unwrap();
    assert_eq!(events.as_array().unwrap().len(), 1);
    let fields: Vec<&String> = events[0].as_object().unwrap().keys().collect();
    assert_eq!(
        fields,
        vec!["action", "actor", "data", "scope", "outcome", "time"]
    );

    // The renew window is rechecked under the lock.
    let today = chrono::Utc::now().date_naive();
    let far = (today + chrono::Days::new(30)).to_string();
    let publication = Publication {
        scope: "synthetic-workshop".into(),
        key_id: "artifact-test-key".into(),
        key_secret: vec![0x11; 32],
        policy: "Policy".into(),
        until: far,
        path: dir.join("disclosure-artifact.json"),
    };
    let before = fs::read(&journal_path).unwrap();
    let result = journal::append(
        &journal_path,
        "synthetic-workshop",
        7,
        1,
        ACTION_RENEW,
        "sanjay",
        json!({"until": publication.until.clone()}),
        Some(&publication),
    )
    .unwrap();
    assert_eq!(result, Some(Failure::DateWindow));
    assert_eq!(fs::read(&journal_path).unwrap(), before);
    assert!(!publication.path.exists());

    // Inside the window, the event lands first and the artifact follows it.
    let near = (today + chrono::Days::new(2)).to_string();
    let publication = Publication {
        until: near.clone(),
        path: dir.join("disclosure-artifact.json"),
        ..publication
    };
    let result = journal::append(
        &journal_path,
        "synthetic-workshop",
        7,
        1,
        ACTION_RENEW,
        "sanjay",
        json!({"until": near}),
        Some(&publication),
    )
    .unwrap();
    assert_eq!(result, None);
    let artifact: Value =
        serde_json::from_str(&fs::read_to_string(&publication.path).unwrap()).unwrap();
    assert_eq!(artifact["until"], serde_json::json!(publication.until));
    assert_eq!(artifact["signature"].as_str().unwrap().len(), 64);
    let events: Value = serde_json::from_str(&fs::read_to_string(&journal_path).unwrap()).unwrap();
    assert_eq!(events.as_array().unwrap().len(), 2);
    fs::remove_dir_all(&dir).unwrap();
}
