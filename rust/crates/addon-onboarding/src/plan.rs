//! Pure planning: step states, prerequisite satisfaction, eligibility and the
//! per-command outcome codes. No IO — the state machine the acceptance suite
//! judges.

use crate::config::{Plan, Step};
use crate::journal::{state, Event, Outcome, Progress, State};

/// Per-command outcome codes, reported in this order in summaries.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Code {
    Completed,
    FailedRecorded,
    Skipped,
    Unchanged,
    Changed,
    Finished,
    Prerequisites,
    SkipDenied,
    Unknown,
}

pub const CODES: [Code; 9] = [
    Code::Completed,
    Code::FailedRecorded,
    Code::Skipped,
    Code::Unchanged,
    Code::Changed,
    Code::Finished,
    Code::Prerequisites,
    Code::SkipDenied,
    Code::Unknown,
];

impl Code {
    /// Message-catalog key for the per-target outcome text.
    pub fn message_key(self) -> &'static str {
        match self {
            Self::Completed => "completed",
            Self::FailedRecorded => "failed_recorded",
            Self::Skipped => "skipped",
            Self::Unchanged => "unchanged",
            Self::Changed => "changed",
            Self::Finished => "finished",
            Self::Prerequisites => "prerequisites",
            Self::SkipDenied => "skip_denied",
            Self::Unknown => "unknown",
        }
    }

    /// Outcomes that append a journal event.
    pub fn is_write(self) -> bool {
        matches!(self, Self::Completed | Self::FailedRecorded | Self::Skipped)
    }

    /// Outcomes that end in the intended state without further action.
    pub fn is_noop(self) -> bool {
        matches!(self, Self::Unchanged)
    }

    /// Exit 0: the write succeeded or the intended state was already reached.
    pub fn is_success(self) -> bool {
        self.is_write() || self.is_noop()
    }
}

/// A prerequisite is satisfied by explicit completion or by an approved skip.
pub fn satisfies(state: State) -> bool {
    matches!(state, State::Done | State::Skipped)
}

pub fn step_state(progress: &Progress, id: &str) -> State {
    match crate::journal::find(progress, id) {
        Some(events) => state(events),
        None => State::Todo,
    }
}

pub fn prerequisites_met(step: &Step, progress: &Progress) -> bool {
    step.requires
        .iter()
        .all(|id| satisfies(step_state(progress, id)))
}

/// A step is eligible for `advance` when it is not finished and every
/// prerequisite is satisfied; a failed step stays eligible (retry).
pub fn eligible(step: &Step, progress: &Progress) -> bool {
    let current = step_state(progress, &step.id);
    matches!(current, State::Todo | State::Failed) && prerequisites_met(step, progress)
}

/// The `next` view: eligible steps in plan order plus the excluded counts.
pub fn selection<'a>(plan: &'a Plan, progress: &Progress) -> (Vec<&'a Step>, usize, usize) {
    let mut ready = Vec::new();
    let mut waiting = 0;
    let mut finished = 0;
    for step in &plan.steps {
        if eligible(step, progress) {
            ready.push(step);
        } else if satisfies(step_state(progress, &step.id)) {
            finished += 1;
        } else {
            waiting += 1;
        }
    }
    (ready, waiting, finished)
}

/// Decide one `advance` command. `revision` is the event count the operator
/// just inspected (0 for a step without events); a mismatch on an unfinished
/// step is `Changed` (inspect again). Terminal states answer before the
/// revision check so a repeated completion stays a safe no-op.
pub fn decide_advance(
    step: &Step,
    events: Option<&Vec<Event>>,
    revision: usize,
    outcome: Outcome,
    progress: &Progress,
) -> Code {
    let empty = Vec::new();
    let events = events.unwrap_or(&empty);
    match state(events) {
        State::Done => {
            if outcome == Outcome::Completed {
                Code::Unchanged
            } else {
                Code::Finished
            }
        }
        State::Skipped => Code::Finished,
        State::Todo | State::Failed => {
            if revision != events.len() {
                return Code::Changed;
            }
            if !prerequisites_met(step, progress) {
                return Code::Prerequisites;
            }
            match outcome {
                Outcome::Completed => Code::Completed,
                Outcome::Failed => Code::FailedRecorded,
            }
        }
    }
}

/// Decide one `skip` command: only steps the approved plan marks skippable
/// may be skipped, and only while they are unfinished with prerequisites met.
pub fn decide_skip(
    step: &Step,
    events: Option<&Vec<Event>>,
    revision: usize,
    progress: &Progress,
) -> Code {
    let empty = Vec::new();
    let events = events.unwrap_or(&empty);
    match state(events) {
        State::Skipped => Code::Unchanged,
        State::Done => Code::Finished,
        State::Todo | State::Failed => {
            if revision != events.len() {
                return Code::Changed;
            }
            if !step.skippable {
                return Code::SkipDenied;
            }
            if !prerequisites_met(step, progress) {
                return Code::Prerequisites;
            }
            Code::Skipped
        }
    }
}

/// Completing a sensitive step and every skip run behind the typed
/// confirmation and fresh authentication gate.
pub fn requires_ceremony(outcome: Outcome, step: &Step) -> bool {
    outcome == Outcome::Completed && step.sensitive
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::config::Step;
    use crate::journal::{Event, Outcome};

    const A: &str = "0a1b2c3d4e5f60718293a4b5c6d7e8f0";
    const B: &str = "1b2c3d4e5f60718293a4b5c6d7e8f0a1";

    fn step(id: &'static str, requires: Vec<&'static str>, sensitive: bool, skippable: bool) -> Step {
        Step {
            id: id.to_string(),
            name: format!("Step {id}"),
            requires: requires.into_iter().map(String::from).collect(),
            sensitive,
            skippable,
        }
    }

    fn attempt(outcome: Outcome) -> Event {
        Event::Attempt {
            actor: "guide".into(),
            outcome,
            reason: "r".into(),
        }
    }

    fn skip_event() -> Event {
        Event::Skip {
            actor: "guide".into(),
            reason: "r".into(),
        }
    }

    #[test]
    fn advance_decision_table() {
        let plain = step(A, vec![], false, false);
        let empty: Progress = Vec::new();
        // Explicit completion at revision 0.
        assert_eq!(decide_advance(&plain, None, 0, Outcome::Completed, &empty), Code::Completed);
        // Failure recording keeps the retry path open.
        assert_eq!(decide_advance(&plain, None, 0, Outcome::Failed, &empty), Code::FailedRecorded);
        let failed = vec![(A.to_string(), vec![attempt(Outcome::Failed)])];
        assert_eq!(
            decide_advance(&plain, Some(&failed[0].1), 1, Outcome::Completed, &failed),
            Code::Completed
        );
        // Stale revision.
        assert_eq!(
            decide_advance(&plain, Some(&failed[0].1), 2, Outcome::Completed, &failed),
            Code::Changed
        );
        // Terminal states answer before the revision check.
        let done = vec![(A.to_string(), vec![attempt(Outcome::Completed)])];
        assert_eq!(
            decide_advance(&plain, Some(&done[0].1), 9, Outcome::Completed, &done),
            Code::Unchanged
        );
        assert_eq!(
            decide_advance(&plain, Some(&done[0].1), 1, Outcome::Failed, &done),
            Code::Finished
        );
        let skipped = vec![(A.to_string(), vec![skip_event()])];
        assert_eq!(
            decide_advance(&plain, Some(&skipped[0].1), 1, Outcome::Completed, &skipped),
            Code::Finished
        );
        // Prerequisites gate both outcomes.
        let dependent = step(B, vec![A], false, false);
        assert_eq!(decide_advance(&dependent, None, 0, Outcome::Completed, &empty), Code::Prerequisites);
        assert_eq!(decide_advance(&dependent, None, 0, Outcome::Failed, &empty), Code::Prerequisites);
        // A completed or approved-skipped prerequisite satisfies the edge.
        assert_eq!(decide_advance(&dependent, None, 0, Outcome::Completed, &done), Code::Completed);
        assert_eq!(
            decide_advance(&dependent, None, 0, Outcome::Completed, &skipped),
            Code::Completed
        );
        // A failed prerequisite does not.
        assert_eq!(
            decide_advance(&dependent, None, 0, Outcome::Completed, &failed),
            Code::Prerequisites
        );
    }

    #[test]
    fn skip_decision_table() {
        let approved = step(A, vec![], false, true);
        let guarded = step(A, vec![], false, false);
        let empty: Progress = Vec::new();
        assert_eq!(decide_skip(&approved, None, 0, &empty), Code::Skipped);
        assert_eq!(decide_skip(&guarded, None, 0, &empty), Code::SkipDenied);
        let skipped = vec![(A.to_string(), vec![skip_event()])];
        assert_eq!(decide_skip(&approved, Some(&skipped[0].1), 7, &skipped), Code::Unchanged);
        let done = vec![(A.to_string(), vec![attempt(Outcome::Completed)])];
        assert_eq!(decide_skip(&approved, Some(&done[0].1), 1, &done), Code::Finished);
        let failed = vec![(A.to_string(), vec![attempt(Outcome::Failed)])];
        assert_eq!(decide_skip(&approved, Some(&failed[0].1), 5, &failed), Code::Changed);
    }

    #[test]
    fn eligibility_and_selection() {
        let plan = Plan {
            steps: vec![
                step(A, vec![], false, false),
                step(B, vec![A], true, true),
            ],
        };
        let empty: Progress = Vec::new();
        let (ready, waiting, finished) = selection(&plan, &empty);
        assert_eq!(ready.len(), 1);
        assert_eq!(ready[0].id, A);
        assert_eq!((waiting, finished), (1, 0));

        let done = vec![(A.to_string(), vec![attempt(Outcome::Completed)])];
        let (ready, waiting, finished) = selection(&plan, &done);
        assert_eq!(ready.len(), 1);
        assert_eq!(ready[0].id, B);
        assert_eq!((waiting, finished), (0, 1));

        let skipped_b = vec![
            (A.to_string(), vec![attempt(Outcome::Failed)]),
            (B.to_string(), vec![skip_event()]),
        ];
        let (ready, waiting, finished) = selection(&plan, &skipped_b);
        assert_eq!(ready.len(), 1);
        assert_eq!(ready[0].id, A); // failed stays eligible (retry)
        assert_eq!((waiting, finished), (0, 1));
        assert!(requires_ceremony(Outcome::Completed, &plan.steps[1]));
        assert!(!requires_ceremony(Outcome::Failed, &plan.steps[1]));
        assert!(!requires_ceremony(Outcome::Completed, &plan.steps[0]));
    }
}
