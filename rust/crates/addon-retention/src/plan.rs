//! Pure planning: due boundaries, legal holds, required-record preservation,
//! bounded oldest-first selection and per-target outcome codes. No IO, fixed
//! clocks in tests — the state machine the acceptance suite judges.

use chrono::NaiveDateTime;

use crate::config::Policy;
use crate::journal::{intake, state, Category, Event, Records, State};

pub const PREVIEW_LIMIT: i64 = 100;
pub const PREVIEW_DEFAULT: i64 = 25;
pub const MAX_TARGETS: usize = 100;

/// Per-target outcome codes, reported in this order in the bulk summary.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Code {
    Disposed,
    Pending,
    Unchanged,
    Changed,
    Held,
    Required,
    NotDue,
    Unknown,
}

pub const CODES: [Code; 8] = [
    Code::Disposed,
    Code::Pending,
    Code::Unchanged,
    Code::Changed,
    Code::Held,
    Code::Required,
    Code::NotDue,
    Code::Unknown,
];

impl Code {
    /// Message-catalog key for the per-target outcome text.
    pub fn message_key(self) -> &'static str {
        match self {
            Self::Disposed => "disposed",
            Self::Pending => "pending",
            Self::Unchanged => "unchanged",
            Self::Changed => "changed",
            Self::Held => "held",
            Self::Required => "required",
            Self::NotDue => "not_due",
            Self::Unknown => "unknown",
        }
    }

    /// Message-catalog key for the bulk-summary count label.
    pub fn count_key(self) -> &'static str {
        match self {
            Self::Disposed => "count_disposed",
            Self::Pending => "count_pending",
            Self::Unchanged => "count_unchanged",
            Self::Changed => "count_changed",
            Self::Held => "count_held",
            Self::Required => "count_required",
            Self::NotDue => "count_not_due",
            Self::Unknown => "count_unknown",
        }
    }

    /// Outcomes that end in the intended state without further action.
    pub fn is_noop(self) -> bool {
        matches!(self, Self::Disposed | Self::Unchanged)
    }

    /// Outcomes that require confirmation and move the journal or the store.
    pub fn is_actionable(self) -> bool {
        matches!(self, Self::Disposed | Self::Pending)
    }
}

/// Epoch seconds of a canonical UTC timestamp (validated at journal read).
pub fn epoch(closed_at: &str) -> i64 {
    NaiveDateTime::parse_from_str(closed_at, "%Y-%m-%dT%H:%M:%SZ")
        .expect("journal validation guarantees canonical timestamps")
        .and_utc()
        .timestamp()
}

/// Due rule (upload_recovery parity): due exactly at `closed_at + days*86400`.
pub fn due(category: Category, closed_at: &str, policy: &Policy, now: i64) -> bool {
    let days = policy.days[category.as_str()];
    now >= epoch(closed_at).saturating_add(days.saturating_mul(86400))
}

/// Plan one `dispose` target. `revision` is the 1-based record length the
/// operator inspected; a mismatch is `Changed` (inspect again).
fn plan_target(events: Option<&Vec<Event>>, revision: usize, policy: &Policy, now: i64) -> Code {
    let Some(events) = events else {
        return Code::Unknown;
    };
    match state(events) {
        State::Disposed => Code::Unchanged,
        // A durable intent exists: the command may finish it (idempotent retry).
        State::Pending => Code::Pending,
        State::Open => {
            if revision != events.len() {
                return Code::Changed;
            }
            let (category, _, _, closed_at, required) =
                intake(&events[0]).expect("validated records start with an intake");
            if required {
                return Code::Required;
            }
            if !due(*category, closed_at, policy, now) {
                return Code::NotDue;
            }
            Code::Disposed
        }
    }
}

/// Plan one target including the legal-hold check (needs the record id).
pub fn plan(
    id: &str,
    events: Option<&Vec<Event>>,
    revision: usize,
    policy: &Policy,
    now: i64,
) -> Code {
    let Some(events) = events else {
        return Code::Unknown;
    };
    if state(events) == State::Open && policy.holds().contains(id) {
        return Code::Held;
    }
    plan_target(Some(events), revision, policy, now)
}

/// Non-destructive preview: eligible records oldest-closed first, bounded by
/// `limit`, plus the exclusion counts the operator must see.
pub struct Preview {
    pub ids: Vec<String>,
    pub held: usize,
    pub required: usize,
    pub not_due: usize,
}

pub fn selection(records: &Records, policy: &Policy, now: i64, limit: i64) -> Preview {
    let mut eligible: Vec<(i64, &String)> = Vec::new();
    let mut preview = Preview {
        ids: Vec::new(),
        held: 0,
        required: 0,
        not_due: 0,
    };
    let holds = policy.holds();
    for (id, events) in records {
        if state(events) != State::Open {
            continue;
        }
        let (category, _, _, closed_at, required) =
            intake(&events[0]).expect("validated records start with an intake");
        if holds.contains(id.as_str()) {
            preview.held += 1;
        } else if required {
            preview.required += 1;
        } else if !due(*category, closed_at, policy, now) {
            preview.not_due += 1;
        } else {
            eligible.push((epoch(closed_at), id));
        }
    }
    eligible.sort_by(|a, b| a.0.cmp(&b.0).then_with(|| a.1.cmp(b.1)));
    preview.ids = eligible
        .into_iter()
        .take(limit.max(0) as usize)
        .map(|(_, id)| id.clone())
        .collect();
    preview
}

#[cfg(test)]
mod tests {
    use super::{due, epoch, plan, selection, Code, MAX_TARGETS, PREVIEW_LIMIT};
    use crate::config::Policy;
    use crate::journal::{Category, Event, Outcome};
    use std::collections::HashMap;

    fn policy_with(days: i64, holds: Vec<String>) -> Policy {
        Policy {
            days: HashMap::from([
                ("analytics", days),
                ("communications", days),
                ("financial", days),
            ]),
            holds,
        }
    }

    fn record(closed_at: &str, category: Category, required: bool) -> Vec<Event> {
        vec![Event::Intake {
            actor: "platform-intake".into(),
            category,
            name: "rows.json".into(),
            bytes: 10,
            closed_at: closed_at.into(),
            required,
        }]
    }

    const NOW: i64 = 1_800_000_000; // fixed clock

    #[test]
    fn expiry_boundary_is_inclusive_at_the_exact_deadline() {
        let policy = policy_with(30, vec![]);
        let closed = "2025-12-01T00:00:00Z";
        let deadline = epoch(closed) + 30 * 86400;
        assert!(!due(Category::Analytics, closed, &policy, deadline - 1));
        assert!(due(Category::Analytics, closed, &policy, deadline));
        assert!(due(Category::Analytics, closed, &policy, deadline + 1));
    }

    #[test]
    fn plans_every_refusal_before_the_destructive_code() {
        let id = "0a1b2c3d4e5f60718293a4b5c6d7e8f0";
        let policy = policy_with(30, vec![id.to_string()]);
        let old = "2020-01-01T00:00:00Z";
        assert_eq!(plan(id, None, 1, &policy, NOW), Code::Unknown);
        // Held beats due-and-open.
        assert_eq!(
            plan(
                id,
                Some(&record(old, Category::Analytics, false)),
                1,
                &policy,
                NOW
            ),
            Code::Held
        );
        let open = policy_with(30, vec![]);
        // Required beats due.
        assert_eq!(
            plan(
                id,
                Some(&record(old, Category::Financial, true)),
                1,
                &open,
                NOW
            ),
            Code::Required
        );
        // Not due.
        assert_eq!(
            plan(
                id,
                Some(&record("2099-01-01T00:00:00Z", Category::Analytics, false)),
                1,
                &open,
                NOW
            ),
            Code::NotDue
        );
        // Stale revision.
        assert_eq!(
            plan(
                id,
                Some(&record(old, Category::Analytics, false)),
                9,
                &open,
                NOW
            ),
            Code::Changed
        );
        // Due and unobstructed.
        assert_eq!(
            plan(
                id,
                Some(&record(old, Category::Analytics, false)),
                1,
                &open,
                NOW
            ),
            Code::Disposed
        );
        // A durable intent plans as completion regardless of holds/due dates.
        let mut pending = record(old, Category::Analytics, false);
        pending.push(Event::Dispose {
            actor: "archivist".into(),
            reason: "r".into(),
            outcome: Outcome::Pending,
        });
        assert_eq!(plan(id, Some(&pending), 2, &policy, NOW), Code::Pending);
        // A finished disposal is a safe no-op even at a wrong revision.
        let mut disposed = pending.clone();
        disposed.push(Event::Dispose {
            actor: "archivist".into(),
            reason: "r".into(),
            outcome: Outcome::Disposed,
        });
        assert_eq!(plan(id, Some(&disposed), 3, &policy, NOW), Code::Unchanged);
    }

    #[test]
    fn selection_is_oldest_first_bounded_and_counts_exclusions() {
        let held_id = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";
        let policy = policy_with(30, vec![held_id.to_string()]);
        let mut records = Vec::new();
        for index in 1..=5u8 {
            let id = format!("{:0>32x}", index);
            let closed = format!("2020-01-{index:02}T00:00:00Z");
            records.push((id, record(&closed, Category::Analytics, false)));
        }
        records.push((
            held_id.to_string(),
            record("2020-01-01T00:00:00Z", Category::Analytics, false),
        ));
        records.push((
            "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb".to_string(),
            record("2020-01-01T00:00:00Z", Category::Financial, true),
        ));
        records.push((
            "cccccccccccccccccccccccccccccccc".to_string(),
            record("2099-01-01T00:00:00Z", Category::Analytics, false),
        ));

        let preview = selection(&records, &policy, NOW, 3);
        assert_eq!(
            preview.ids,
            [
                "00000000000000000000000000000001",
                "00000000000000000000000000000002",
                "00000000000000000000000000000003"
            ]
        );
        assert_eq!((preview.held, preview.required, preview.not_due), (1, 1, 1));

        let all = selection(&records, &policy, NOW, PREVIEW_LIMIT);
        assert_eq!(all.ids.len(), 5);
        assert_eq!(all.ids.first().unwrap(), "00000000000000000000000000000001");
        assert!(MAX_TARGETS as i64 <= PREVIEW_LIMIT);
    }
}
