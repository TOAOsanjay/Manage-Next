//! Journal behaviour: replay validation (the foreign-scope and shape rules)
//! and the append contract — conflict detection under the expected length,
//! atomic replace, the content write that follows the response event (a
//! submission is never unaudited) and the erasure directory removal.

use std::fs;
use std::path::{Path, PathBuf};

use addon_participation::journal::{
    self, ContentOp, Failure, Record, ACTION_DESIGN, ACTION_ERASED, ACTION_ISSUED,
    ACTION_RESPONDED,
};
use serde_json::{json, Value};

fn temp_dir(tag: &str) -> PathBuf {
    let dir = std::env::temp_dir().join(format!(
        "mn-participation-journal-{}-{}-{}",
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

fn design(greeting: &str) -> Value {
    json!({"greeting": greeting, "feedback": true, "calendar": false,
           "reminder_days": 2, "retention_days": 90})
}

fn issued(participant: &str, day: &str, days: i64, digest: &str) -> Value {
    event(
        ACTION_ISSUED,
        &format!("{day}T10:00:00Z"),
        json!({"participant": participant, "days": days, "expires": expires(day, days),
               "token_digest": digest, "origin": "invite"}),
    )
}

fn expires(day: &str, days: i64) -> String {
    let date = chrono::NaiveDate::parse_from_str(day, "%Y-%m-%d").unwrap();
    (date + chrono::Duration::days(days)).to_string()
}

fn write(dir: &Path, events: &Value) {
    fs::write(
        dir.join("participation-events.json"),
        journal::dumps_pretty(events).unwrap() + "\n",
    )
    .unwrap();
}

#[test]
fn replays_design_invitations_responses_and_erasure() {
    let digest = "ab".repeat(32);
    let events = json!([
        event(ACTION_DESIGN, "2026-12-01T10:00:00Z", design("Welcome")),
        issued("workshop-one", "2026-12-01", 7, &digest),
        issued("workshop-two", "2026-12-02", 7, &"cd".repeat(32)),
        event(ACTION_RESPONDED, "2026-12-03T10:00:00Z",
              json!({"participant": "workshop-one", "consent": true,
                     "has_message": true, "has_feedback": false})),
        event("participation.reminder.sent", "2026-12-03T11:00:00Z",
              json!({"participant": "workshop-two", "idempotency_key": "ef".repeat(32)})),
        event("participation.content.submitted", "2026-12-04T10:00:00Z",
              json!({"participant": "workshop-one", "digest": "11".repeat(32), "size": 12})),
        event(ACTION_ERASED, "2026-12-05T10:00:00Z", json!({"participant": "workshop-one"})),
    ]);
    let state = journal::history(&events, "synthetic-workshop", 30).unwrap();
    let design = state.design.as_ref().unwrap();
    assert_eq!(design.greeting, "Welcome");
    assert!(design.feedback && !design.calendar);
    assert_eq!(design.reminder_days, 2);
    // The erasure cleared the personal data but kept the audit trail order.
    assert_eq!(state.participants, vec!["workshop-one", "workshop-two"]);
    assert!(state.erased.contains("workshop-one"));
    assert!(!state.invitations.contains_key("workshop-one"));
    assert!(!state.responses.contains_key("workshop-one"));
    assert!(!state.submissions.contains_key("workshop-one"));
    assert!(state.invitations.contains_key("workshop-two"));
    assert_eq!(state.reminders["workshop-two"].len(), 1);
    let invitation = &state.invitations["workshop-two"];
    assert_eq!(invitation.expires, expires("2026-12-02", 7));
    assert_eq!(invitation.origin, "invite");
}

#[test]
fn a_reissued_invitation_reopens_the_lifecycle() {
    let digest = "ab".repeat(32);
    let events = json!([
        event(ACTION_DESIGN, "2026-12-01T10:00:00Z", design("Welcome")),
        issued("workshop-one", "2026-12-01", 7, &digest),
        event(ACTION_RESPONDED, "2026-12-02T10:00:00Z",
              json!({"participant": "workshop-one", "consent": false,
                     "has_message": false, "has_feedback": false})),
        issued("workshop-one", "2026-12-03", 7, &"cd".repeat(32)),
    ]);
    let state = journal::history(&events, "synthetic-workshop", 30).unwrap();
    assert!(!state.responses.contains_key("workshop-one"));
    assert!(!state.revoked.contains("workshop-one"));
    assert_eq!(state.invitations["workshop-one"].token_digest, "cd".repeat(32));
    assert_eq!(state.participants, vec!["workshop-one"]);
}

#[test]
fn refuses_foreign_scope_and_broken_events() {
    let valid = json!([event(ACTION_DESIGN, "2026-12-01T10:00:00Z", design("Welcome"))]);
    assert!(journal::history(&valid, "synthetic-workshop", 30).is_some());
    assert!(journal::history(&valid, "synthetic-library", 30).is_none());

    let mut wrong_field = event(ACTION_DESIGN, "2026-12-01T10:00:00Z", design("Welcome"));
    wrong_field["extra"] = json!(1);
    assert!(journal::history(&json!([wrong_field]), "synthetic-workshop", 30).is_none());

    let bad_outcome = json!([{
        "action": ACTION_DESIGN, "actor": "sanjay", "data": design("Welcome"),
        "scope": "synthetic-workshop", "outcome": "failed", "time": "2026-12-01T10:00:00Z",
    }]);
    assert!(journal::history(&bad_outcome, "synthetic-workshop", 30).is_none());

    let bad_time = json!([event(ACTION_DESIGN, "2026-12-01T10:00:00+00:00", design("Welcome"))]);
    assert!(journal::history(&bad_time, "synthetic-workshop", 30).is_none());

    // A non-boolean consent flag is not a Python bool.
    let bad_consent = json!([event(ACTION_RESPONDED, "2026-12-01T10:00:00Z",
        json!({"participant": "workshop-one", "consent": "yes",
               "has_message": false, "has_feedback": false}))]);
    assert!(journal::history(&bad_consent, "synthetic-workshop", 30).is_none());

    // An expiry that does not match the issue day plus the day count.
    let bad_expiry = json!([event(ACTION_ISSUED, "2026-12-01T10:00:00Z",
        json!({"participant": "workshop-one", "days": 7, "expires": "2026-12-30",
               "token_digest": "ab".repeat(32), "origin": "invite"}))]);
    assert!(journal::history(&bad_expiry, "synthetic-workshop", 30).is_none());

    // A day count beyond the solution's valid_days invalidates the journal.
    let long_invitation = json!([event(ACTION_ISSUED, "2026-12-01T10:00:00Z",
        json!({"participant": "workshop-one", "days": 60, "expires": "2027-01-30",
               "token_digest": "ab".repeat(32), "origin": "invite"}))]);
    assert!(journal::history(&long_invitation, "synthetic-workshop", 30).is_none());

    // A raw token in the journal (instead of its digest) breaks the shape.
    let raw_token = json!([event(ACTION_ISSUED, "2026-12-01T10:00:00Z",
        json!({"participant": "workshop-one", "days": 7, "expires": "2026-12-08",
               "token_digest": "zz", "origin": "invite"}))]);
    assert!(journal::history(&raw_token, "synthetic-workshop", 30).is_none());

    assert!(journal::history(&json!({}), "synthetic-workshop", 30).is_none());
}

#[test]
fn append_conflict_content_write_and_erasure() {
    let dir = temp_dir("append");
    let journal_path = dir.join("participation-events.json");
    write(&dir, &json!([]));

    // Wrong expected length is a conflict, and nothing was written.
    let before = fs::read(&journal_path).unwrap();
    let result = journal::append(
        &journal_path,
        "synthetic-workshop",
        30,
        3,
        vec![Record {
            action: ACTION_DESIGN,
            actor: "sanjay".into(),
            data: design("Welcome"),
        }],
        vec![],
    )
    .unwrap();
    assert_eq!(result, Some(Failure::Conflict));
    assert_eq!(fs::read(&journal_path).unwrap(), before);

    // A response event lands first; its private content follows under the
    // same lock, permission-protected.
    let content_path = dir.join("submissions").join("workshop-one").join("message.json");
    let result = journal::append(
        &journal_path,
        "synthetic-workshop",
        30,
        0,
        vec![Record {
            action: ACTION_RESPONDED,
            actor: "sanjay".into(),
            data: json!({"participant": "workshop-one", "consent": true,
                         "has_message": true, "has_feedback": false}),
        }],
        vec![ContentOp::Store {
            path: content_path.clone(),
            scope: "synthetic-workshop".into(),
            participant: "workshop-one".into(),
            time: "2026-12-08T10:00:00Z".into(),
            kind: "message",
            text: "Synthetic participant message".into(),
        }],
    )
    .unwrap();
    assert_eq!(result, None);
    let raw = fs::read_to_string(&journal_path).unwrap();
    assert!(raw.ends_with("]\n"));
    assert!(!raw.contains("Synthetic participant message"));
    let events: Value = serde_json::from_str(&raw).unwrap();
    assert_eq!(events.as_array().unwrap().len(), 1);
    let fields: Vec<&String> = events[0].as_object().unwrap().keys().collect();
    assert_eq!(fields, vec!["action", "actor", "data", "scope", "outcome", "time"]);
    let stored: Value = serde_json::from_str(&fs::read_to_string(&content_path).unwrap()).unwrap();
    assert_eq!(stored["kind"], json!("message"));
    assert_eq!(stored["text"], json!("Synthetic participant message"));
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        assert_eq!(fs::metadata(&content_path).unwrap().permissions().mode() & 0o777, 0o600);
    }

    // The erasure removes the participant directory after the event.
    let result = journal::append(
        &journal_path,
        "synthetic-workshop",
        30,
        1,
        vec![Record {
            action: ACTION_ERASED,
            actor: "sanjay".into(),
            data: json!({"participant": "workshop-one"}),
        }],
        vec![ContentOp::RemoveDir {
            path: dir.join("submissions").join("workshop-one"),
        }],
    )
    .unwrap();
    assert_eq!(result, None);
    assert!(!dir.join("submissions").join("workshop-one").exists());
    let events: Value = serde_json::from_str(&fs::read_to_string(&journal_path).unwrap()).unwrap();
    assert_eq!(events.as_array().unwrap().len(), 2);
    fs::remove_dir_all(&dir).unwrap();
}
