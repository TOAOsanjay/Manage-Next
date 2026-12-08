//! Pure typed register core: event validation, deterministic journal fold,
//! change planning against the current clock and register rendering. No I/O,
//! no clock reads — callers pass `now` — so every rule is unit-testable with
//! fixed timestamps. Mirrors `verification.py` exactly; the Python acceptance
//! suite is the judge.

use mn_core::format::format_with;
use mn_core::time::is_canonical_utc;

use crate::messages::message;

pub const MODE: &str = "synthetic-test-only";

pub const REGISTERED: &str = "verification.subject.registered";
pub const APPROVED: &str = "verification.decision.approved";
pub const DENIED: &str = "verification.decision.denied";
pub const GRANTED: &str = "verification.exception.granted";
pub const REVOKED: &str = "verification.exception.revoked";

pub const COMMON: [&str; 6] = ["scope", "time", "actor", "action", "outcome", "reason"];

/// Python `str.isprintable()` parity: False for Cc/Cf/Zl/Zp/Zs (except the
/// ASCII space) and the other nonprinting categories. Unassigned code points
/// are treated as printable; acceptance never observes that difference.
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
/// its own Python `strip()` (Unicode whitespace plus U+001C..U+001F).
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

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Action {
    Registered,
    Approved,
    Denied,
    Granted,
    Revoked,
}

impl Action {
    pub fn parse(value: &str) -> Option<Action> {
        match value {
            REGISTERED => Some(Action::Registered),
            APPROVED => Some(Action::Approved),
            DENIED => Some(Action::Denied),
            GRANTED => Some(Action::Granted),
            REVOKED => Some(Action::Revoked),
            _ => None,
        }
    }

    pub fn as_str(self) -> &'static str {
        match self {
            Action::Registered => REGISTERED,
            Action::Approved => APPROVED,
            Action::Denied => DENIED,
            Action::Granted => GRANTED,
            Action::Revoked => REVOKED,
        }
    }

    /// The subject fields beyond the common set, in journal field order.
    fn fields(self) -> &'static [&'static str] {
        match self {
            Action::Registered => &["subject", "name"],
            Action::Approved | Action::Denied => &["subject"],
            Action::Granted | Action::Revoked => &["subject", "expires"],
        }
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Event {
    pub scope: String,
    pub time: String,
    pub actor: String,
    pub action: Action,
    pub outcome: String,
    pub reason: String,
    pub subject: String,
    pub name: Option<String>,
    pub expires: Option<String>,
}

/// `_validate(event, scope)`: exact field set per action, canonical UTC time,
/// matching scope, `success` outcome, printable actor/reason, identifier
/// subject, and canonical expiry for exception events.
pub fn validate(
    raw: &serde_json::Map<String, serde_json::Value>,
    scope: &str,
) -> Result<Event, String> {
    let action = raw.get("action").and_then(serde_json::Value::as_str);
    let Some(action) = action.and_then(Action::parse) else {
        return Err("Invalid verification event action".into());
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
        return Err("Invalid verification event".into());
    }
    if !is_identifier(text("subject")) {
        return Err("Invalid subject ID".into());
    }
    let name = match action {
        Action::Registered => {
            if !is_text(text("name"), 200) {
                return Err("Invalid subject name".into());
            }
            Some(text("name").to_string())
        }
        _ => None,
    };
    let expires = match action {
        Action::Granted | Action::Revoked => {
            if !is_canonical_utc(text("expires")) {
                return Err("Expected a UTC timestamp".into());
            }
            Some(text("expires").to_string())
        }
        _ => None,
    };
    Ok(Event {
        scope: text("scope").to_string(),
        time: text("time").to_string(),
        actor: text("actor").to_string(),
        action,
        outcome: text("outcome").to_string(),
        reason: text("reason").to_string(),
        subject: text("subject").to_string(),
        name,
        expires,
    })
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Status {
    Pending,
    Verified,
    Denied,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Subject {
    pub name: String,
    pub status: Status,
    pub requested: String,
    pub decided: Option<String>,
    pub actor: Option<String>,
    pub reason: Option<String>,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ExceptionStatus {
    Granted,
    Revoked,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Exception {
    pub status: ExceptionStatus,
    pub expires: String,
    pub granted: String,
    pub actor: String,
    pub reason: String,
    pub revoked: Option<String>,
}

/// Insertion-ordered map semantics (Python dict): replace in place, push new.
fn upsert(rows: &mut Vec<(String, Subject)>, key: &str, row: Subject) {
    match rows.iter_mut().find(|(existing, _)| existing == key) {
        Some((_, slot)) => *slot = row,
        None => rows.push((key.to_string(), row)),
    }
}

#[derive(Debug, Default)]
pub struct Register {
    pub subjects: Vec<(String, Subject)>,
    pub exceptions: Vec<(String, Exception)>,
}

impl Register {
    pub fn subject(&self, key: &str) -> Option<&Subject> {
        self.subjects
            .iter()
            .find(|(existing, _)| existing == key)
            .map(|(_, row)| row)
    }

    pub fn exception(&self, key: &str) -> Option<&Exception> {
        self.exceptions
            .iter()
            .find(|(existing, _)| existing == key)
            .map(|(_, row)| row)
    }
}

/// `_fold`: replay the journal, rejecting impossible histories. Rules use
/// only journal data (event timestamps), so replays stay deterministic;
/// expiry against the current clock is enforced at read and plan time only.
pub fn fold(events: &[Event]) -> Result<Register, String> {
    let mut register = Register::default();
    for event in events {
        let key = event.subject.as_str();
        match event.action {
            Action::Registered => {
                if let Some(subject) = register.subject(key) {
                    if subject.status != Status::Denied {
                        return Err("Subject registered twice without denial".into());
                    }
                }
                // Re-registration after denial starts a fresh request; the old exception never returns.
                upsert(
                    &mut register.subjects,
                    key,
                    Subject {
                        name: event.name.clone().expect("registered events carry a name"),
                        status: Status::Pending,
                        requested: event.time.clone(),
                        decided: None,
                        actor: None,
                        reason: None,
                    },
                );
                if let Some(position) = register
                    .exceptions
                    .iter()
                    .position(|(existing, _)| existing == key)
                {
                    register.exceptions.remove(position);
                }
            }
            Action::Approved | Action::Denied => {
                let Some(subject) = register
                    .subjects
                    .iter_mut()
                    .find(|(existing, _)| existing.as_str() == key)
                    .map(|(_, row)| row)
                else {
                    return Err("Decision without pending subject".into());
                };
                if subject.status != Status::Pending {
                    return Err("Decision without pending subject".into());
                }
                subject.status = if event.action == Action::Approved {
                    Status::Verified
                } else {
                    Status::Denied
                };
                subject.decided = Some(event.time.clone());
                subject.actor = Some(event.actor.clone());
                subject.reason = Some(event.reason.clone());
            }
            Action::Granted => {
                let pending = register
                    .subject(key)
                    .is_some_and(|subject| subject.status == Status::Pending);
                if !pending {
                    return Err("Exception without pending subject".into());
                }
                if let Some(previous) = register.exception(key) {
                    if previous.status == ExceptionStatus::Granted && previous.expires > event.time
                    {
                        return Err("Overlapping exception grant".into());
                    }
                }
                let row = Exception {
                    status: ExceptionStatus::Granted,
                    expires: event.expires.clone().expect("grants carry an expiry"),
                    granted: event.time.clone(),
                    actor: event.actor.clone(),
                    reason: event.reason.clone(),
                    revoked: None,
                };
                match register
                    .exceptions
                    .iter_mut()
                    .find(|(existing, _)| existing == key)
                {
                    Some((_, slot)) => *slot = row,
                    None => register.exceptions.push((key.to_string(), row)),
                }
            }
            Action::Revoked => {
                let Some((_, previous)) = register
                    .exceptions
                    .iter_mut()
                    .find(|(existing, _)| existing == key)
                else {
                    return Err("Revocation without active exception".into());
                };
                if previous.status != ExceptionStatus::Granted || previous.expires <= event.time {
                    return Err("Revocation without active exception".into());
                }
                previous.status = ExceptionStatus::Revoked;
                previous.revoked = Some(event.time.clone());
                previous.actor = event.actor.clone();
                previous.reason = event.reason.clone();
            }
        }
    }
    Ok(register)
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Operation {
    Register,
    Approve,
    Deny,
    Grant,
    Revoke,
}

/// One validated change request: the operation plus its already-validated
/// subject, optional name and optional canonical expiry.
pub struct Change<'a> {
    pub operation: Operation,
    pub subject: &'a str,
    pub name: Option<&'a str>,
    pub expires: Option<&'a str>,
    pub reason: &'a str,
}

/// `_plan`: (journal additions, preview text) or a catalog error key for the
/// current state. `now` is a canonical UTC timestamp supplied by the caller.
pub fn plan(
    messages: &mn_core::catalog::Messages,
    change: &Change<'_>,
    register: &Register,
    now: &str,
) -> Result<(Vec<Event>, String), &'static str> {
    let key = change.subject;
    let subject = register.subject(key);
    let addition = |action: Action, name: Option<&str>, expires: Option<&str>| Event {
        scope: String::new(),
        time: String::new(),
        actor: String::new(),
        action,
        outcome: String::new(),
        reason: String::new(),
        subject: key.to_string(),
        name: name.map(str::to_string),
        expires: expires.map(str::to_string),
    };
    match change.operation {
        Operation::Register => {
            if let Some(subject) = subject {
                match subject.status {
                    Status::Pending => return Err("already_pending"),
                    Status::Verified => return Err("verified_final"),
                    Status::Denied => {}
                }
            }
            let name = change.name.expect("register carries a name");
            Ok((
                vec![addition(Action::Registered, Some(name), None)],
                format_with(
                    message(messages, "register_preview"),
                    &[("id", key), ("name", name)],
                )
                .unwrap_or_default(),
            ))
        }
        Operation::Approve | Operation::Deny => {
            let Some(subject) = subject else {
                return Err("unknown_subject");
            };
            if subject.status != Status::Pending {
                return Err("not_pending");
            }
            let operation = if change.operation == Operation::Approve {
                "approve"
            } else {
                "deny"
            };
            Ok((
                vec![addition(
                    if change.operation == Operation::Approve {
                        Action::Approved
                    } else {
                        Action::Denied
                    },
                    None,
                    None,
                )],
                format_with(
                    message(messages, &format!("{operation}_preview")),
                    &[("id", key), ("name", &subject.name)],
                )
                .unwrap_or_default(),
            ))
        }
        Operation::Grant | Operation::Revoke => {
            let Some(subject) = subject else {
                return Err("unknown_subject");
            };
            let exception = register.exception(key);
            let active = exception.is_some_and(|row| {
                row.status == ExceptionStatus::Granted && row.expires.as_str() > now
            });
            if change.operation == Operation::Grant {
                if subject.status != Status::Pending {
                    return Err("not_pending");
                }
                let expires = change.expires.expect("grant carries an expiry");
                if expires <= now {
                    return Err("expiry_past");
                }
                if active {
                    return Err("exception_exists");
                }
                Ok((
                    vec![addition(Action::Granted, None, Some(expires))],
                    format_with(
                        message(messages, "grant_preview"),
                        &[("id", key), ("expires", expires)],
                    )
                    .unwrap_or_default(),
                ))
            } else {
                let Some(exception) = exception.filter(|_| active) else {
                    return Err("unknown_exception");
                };
                Ok((
                    vec![addition(Action::Revoked, None, Some(&exception.expires))],
                    format_with(
                        message(messages, "revoke_preview"),
                        &[("id", key), ("expires", &exception.expires)],
                    )
                    .unwrap_or_default(),
                ))
            }
        }
    }
}

/// `_show`: the register body after title and boundary. Expiry is enforced
/// here against `now`: an expired exception is shown as expired, never as an
/// allowance.
pub fn render_body(
    messages: &mn_core::catalog::Messages,
    register: &Register,
    now: &str,
) -> String {
    let mut out = String::new();
    out.push_str(message(messages, "subjects_heading"));
    out.push('\n');
    if register.subjects.is_empty() {
        out.push_str(message(messages, "no_subjects"));
        out.push('\n');
    }
    for (key, row) in &register.subjects {
        let line = match row.status {
            Status::Pending => format_with(
                message(messages, "subject_pending"),
                &[
                    ("id", key),
                    ("name", &row.name),
                    ("requested", &row.requested),
                ],
            ),
            Status::Verified | Status::Denied => {
                let template = match row.status {
                    Status::Verified => "subject_verified",
                    _ => "subject_denied",
                };
                format_with(
                    message(messages, template),
                    &[
                        ("id", key),
                        ("name", &row.name),
                        ("decided", row.decided.as_deref().unwrap_or("")),
                        ("actor", row.actor.as_deref().unwrap_or("")),
                        ("reason", row.reason.as_deref().unwrap_or("")),
                    ],
                )
            }
        };
        out.push_str(&line.unwrap_or_default());
        out.push('\n');
    }
    out.push_str(message(messages, "exceptions_heading"));
    out.push('\n');
    if register.exceptions.is_empty() {
        out.push_str(message(messages, "no_exceptions"));
        out.push('\n');
    }
    for (key, row) in &register.exceptions {
        let template = match row.status {
            ExceptionStatus::Revoked => "exception_revoked",
            ExceptionStatus::Granted if row.expires.as_str() > now => "exception_active",
            ExceptionStatus::Granted => "exception_expired",
        };
        let line = format_with(
            message(messages, template),
            &[
                ("id", key),
                ("expires", &row.expires),
                ("granted", &row.granted),
                ("actor", &row.actor),
                ("reason", &row.reason),
                ("revoked", row.revoked.as_deref().unwrap_or("")),
            ],
        );
        out.push_str(&line.unwrap_or_default());
        out.push('\n');
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    fn event(action: Action, subject: &str, time: &str) -> Event {
        Event {
            scope: "synthetic-workshop".into(),
            time: time.into(),
            actor: "lead".into(),
            action,
            outcome: "success".into(),
            reason: "Synthetic".into(),
            subject: subject.into(),
            name: (action == Action::Registered).then(|| "Name".to_string()),
            expires: matches!(action, Action::Granted | Action::Revoked)
                .then(|| "2026-11-01T00:00:00Z".to_string()),
        }
    }

    #[test]
    fn identifiers_and_text_match_python() {
        assert!(is_identifier("ada-v"));
        assert!(is_identifier("a"));
        assert!(!is_identifier("Ada"));
        assert!(!is_identifier("1ada"));
        assert!(!is_identifier("-ada"));
        assert!(!is_identifier(&format!("a{}", "-".repeat(64))));
        assert!(is_identifier(&format!("a{}", "-".repeat(63))));
        assert!(is_text("Ada Verification", 200));
        assert!(!is_text("", 200));
        assert!(!is_text(" padded ", 200));
        assert!(!is_text(&"x".repeat(201), 200));
        assert!(!is_text("control\u{7}char", 200));
        assert!(!is_text("nbsp\u{a0}sep", 200));
        assert!(is_text("café · 日本語", 200));
    }

    #[test]
    fn fold_enforces_the_state_machine() {
        let base = vec![event(Action::Registered, "ada-v", "2026-07-01T09:00:00Z")];
        let register = fold(&base).unwrap();
        assert_eq!(register.subject("ada-v").unwrap().status, Status::Pending);

        // Decision without pending subject, twice-decided, unknown subject.
        let mut bad = base.clone();
        bad.push(event(Action::Approved, "ada-v", "2026-07-02T09:00:00Z"));
        bad.push(event(Action::Denied, "ada-v", "2026-07-03T09:00:00Z"));
        assert!(fold(&bad).is_err());
        bad.pop();
        bad.push(event(Action::Approved, "stranger", "2026-07-02T09:00:00Z"));
        assert!(fold(&bad).is_err());

        // Double registration while pending fails; after denial it restarts fresh.
        let mut twice = base.clone();
        twice.push(event(Action::Registered, "ada-v", "2026-07-02T09:00:00Z"));
        assert!(fold(&twice).is_err());
        twice.pop();
        twice.push(event(Action::Denied, "ada-v", "2026-07-02T09:00:00Z"));
        twice.push(event(Action::Registered, "ada-v", "2026-07-03T09:00:00Z"));
        let register = fold(&twice).unwrap();
        assert_eq!(register.subject("ada-v").unwrap().status, Status::Pending);

        // Exceptions: pending subject only, no overlap, revoke only unexpired.
        let mut grant = base.clone();
        grant.push(event(Action::Granted, "ada-v", "2026-07-03T09:00:00Z"));
        let register = fold(&grant).unwrap();
        assert_eq!(
            register.exception("ada-v").unwrap().status,
            ExceptionStatus::Granted
        );
        let mut overlap = grant.clone();
        overlap.push(event(Action::Granted, "ada-v", "2026-07-04T09:00:00Z"));
        assert!(fold(&overlap).is_err());
        let mut revoke = grant.clone();
        revoke.push(event(Action::Revoked, "ada-v", "2026-07-04T09:00:00Z"));
        assert_eq!(
            fold(&revoke).unwrap().exception("ada-v").unwrap().status,
            ExceptionStatus::Revoked
        );
        // Revocation after the expiry moment is an impossible history.
        let mut late = grant.clone();
        late.push(event(Action::Revoked, "ada-v", "2026-12-01T00:00:00Z"));
        assert!(fold(&late).is_err());
        // Re-registration clears the exception slot.
        let mut reconsider = revoke.clone();
        reconsider.push(event(Action::Denied, "ada-v", "2026-07-05T09:00:00Z"));
        reconsider.push(event(Action::Registered, "ada-v", "2026-07-06T09:00:00Z"));
        assert!(fold(&reconsider).unwrap().exception("ada-v").is_none());
    }

    fn messages() -> mn_core::catalog::Messages {
        let root = mn_core::catalog::project_root().expect("project root");
        crate::messages::load(&root, "en").expect("english catalog")
    }

    #[test]
    fn plan_enforces_expiry_and_state_against_the_current_clock() {
        let messages = messages();
        let now = "2026-12-08T00:00:00Z";
        let register = fold(&[
            event(Action::Registered, "ada-v", "2026-07-01T09:00:00Z"),
            event(Action::Granted, "ada-v", "2026-07-03T09:00:00Z"),
        ])
        .unwrap();
        let change = |operation, expires| Change {
            operation,
            subject: "ada-v",
            name: None,
            expires,
            reason: "Synthetic",
        };
        // The seeded exception (2026-11-01) expired before `now`: a fresh
        // grant is allowed, and revoking the expired exception is refused.
        assert_eq!(
            plan(&messages, &change(Operation::Revoke, None), &register, now),
            Err("unknown_exception")
        );
        assert_eq!(
            plan(
                &messages,
                &change(Operation::Grant, Some("2026-12-07T00:00:00Z")),
                &register,
                now
            ),
            Err("expiry_past")
        );
        let (additions, preview) = plan(
            &messages,
            &change(Operation::Grant, Some("2027-01-01T00:00:00Z")),
            &register,
            now,
        )
        .unwrap();
        assert_eq!(additions[0].action, Action::Granted);
        assert_eq!(
            preview,
            "Grant ada-v an exception until 2027-01-01T00:00:00Z."
        );
        // With an active exception, a second grant is refused.
        let active = fold(&[
            event(Action::Registered, "ada-v", "2026-07-01T09:00:00Z"),
            {
                let mut grant = event(Action::Granted, "ada-v", "2026-12-01T09:00:00Z");
                grant.expires = Some("2027-06-01T00:00:00Z".into());
                grant
            },
        ])
        .unwrap();
        assert_eq!(
            plan(
                &messages,
                &change(Operation::Grant, Some("2027-01-01T00:00:00Z")),
                &active,
                now
            ),
            Err("exception_exists")
        );
        assert!(plan(&messages, &change(Operation::Revoke, None), &active, now).is_ok());
        // Decided subjects cannot be decided again nor carry exceptions.
        let decided = fold(&[
            event(Action::Registered, "ada-v", "2026-07-01T09:00:00Z"),
            event(Action::Approved, "ada-v", "2026-07-02T09:00:00Z"),
        ])
        .unwrap();
        assert_eq!(
            plan(&messages, &change(Operation::Approve, None), &decided, now),
            Err("not_pending")
        );
        assert_eq!(
            plan(
                &messages,
                &change(Operation::Grant, Some("2027-01-01T00:00:00Z")),
                &decided,
                now
            ),
            Err("not_pending")
        );
        let unknown = Change {
            operation: Operation::Deny,
            subject: "stranger",
            name: None,
            expires: None,
            reason: "Synthetic",
        };
        assert_eq!(
            plan(&messages, &unknown, &decided, now),
            Err("unknown_subject")
        );
    }

    #[test]
    fn render_marks_expired_exceptions_and_decided_subjects() {
        let messages = messages();
        let register = fold(&[
            event(Action::Registered, "ada-v", "2026-07-01T09:00:00Z"),
            event(Action::Registered, "bob-v", "2026-07-01T09:05:00Z"),
            event(Action::Approved, "bob-v", "2026-07-02T10:00:00Z"),
            event(Action::Granted, "ada-v", "2026-07-03T08:00:00Z"),
        ])
        .unwrap();
        let body = render_body(&messages, &register, "2026-10-01T00:00:00Z");
        assert!(body.contains("ada-v: Name (pending, requested 2026-07-01T09:00:00Z)"));
        assert!(body.contains("bob-v: Name (verified 2026-07-02T10:00:00Z by lead: Synthetic)"));
        // The seeded expiry 2026-11-01 is future for this `now`: active.
        assert!(body.contains("ada-v: allowed until 2026-11-01T00:00:00Z"));
        let body = render_body(&messages, &register, "2026-12-08T00:00:00Z");
        assert!(body.contains("ada-v: expired 2026-11-01T00:00:00Z"));
    }
}
