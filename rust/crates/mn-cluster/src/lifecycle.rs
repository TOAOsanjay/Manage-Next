//! Pure addon lifecycle: phases, failure counters, ceilings and quarantine.
//! No IO, no clock — the host feeds events; cargo tests drive fixed sequences.
//!
//! Quarantine freezes the *update path*, not the traffic: a healthy last-good
//! version keeps serving while further updates are refused until an operator
//! unquarantines (CIS D-P4). With no last-good version the addon stays absent.

use semver::Version;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Phase {
    Absent,
    Starting,
    Ready,
    Updating,
}

impl Phase {
    pub fn as_str(self) -> &'static str {
        match self {
            Self::Absent => "absent",
            Self::Starting => "starting",
            Self::Ready => "ready",
            Self::Updating => "updating",
        }
    }
}

/// Why an addon is absent — the real reason, never a fake empty state.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Absence {
    NeverInstalled,
    ManifestRefused,
    ReadinessTimeout,
    Exited {
        code: Option<i32>,
        signal: Option<i32>,
    },
}

impl Absence {
    /// Catalog key for the honest user-facing reason.
    pub fn catalog_key(&self) -> &'static str {
        match self {
            Self::NeverInstalled => "reason_never",
            Self::ManifestRefused => "reason_refused",
            Self::ReadinessTimeout => "reason_readiness",
            Self::Exited { .. } => "reason_exited",
        }
    }

    /// Operational detail for status/decisions (not user-facing copy).
    pub fn detail(&self) -> String {
        match self {
            Self::NeverInstalled => "never installed".into(),
            Self::ManifestRefused => "manifest refused before bind".into(),
            Self::ReadinessTimeout => "readiness failed within the window".into(),
            Self::Exited { code, signal } => match (code, signal) {
                (_, Some(signal)) => format!("process exited (signal {signal})"),
                (Some(code), None) => format!("process exited (code {code})"),
                _ => "process exited".into(),
            },
        }
    }
}

#[derive(Clone, Debug)]
pub struct Lifecycle {
    pub phase: Phase,
    pub version: Option<Version>,
    pub absence: Option<Absence>,
    pub failures: u32,
    pub quarantined: bool,
    pub ceiling: u32,
}

impl Lifecycle {
    pub fn new(ceiling: u32) -> Self {
        Self {
            phase: Phase::Absent,
            version: None,
            absence: Some(Absence::NeverInstalled),
            failures: 0,
            quarantined: false,
            ceiling,
        }
    }

    /// True while a process is serving traffic (ready or mid-update).
    pub fn serving(&self) -> bool {
        matches!(self.phase, Phase::Ready | Phase::Updating)
    }

    pub fn install_started(&mut self) {
        self.phase = Phase::Starting;
        self.absence = None;
    }

    pub fn install_succeeded(&mut self, version: Version) {
        self.phase = Phase::Ready;
        self.version = Some(version);
        self.absence = None;
        self.failures = 0;
    }

    pub fn update_started(&mut self) {
        self.phase = Phase::Updating;
    }

    pub fn update_succeeded(&mut self, version: Version) {
        self.install_succeeded(version);
    }

    /// A candidate failed (install or update). A failed update rolls back to
    /// the last-good version, which keeps serving. Returns whether the
    /// failure ceiling just quarantined the update path.
    pub fn candidate_failed(&mut self, absence: Absence) -> bool {
        self.failures += 1;
        if self.phase == Phase::Updating {
            self.phase = Phase::Ready;
        } else {
            self.phase = Phase::Absent;
            self.absence = Some(absence);
        }
        if self.failures >= self.ceiling {
            self.quarantined = true;
        }
        self.quarantined
    }

    /// The serving process died (kill, crash). No auto-restart in Phase 1.
    pub fn process_exited(&mut self, code: Option<i32>, signal: Option<i32>) {
        self.phase = Phase::Absent;
        self.absence = Some(Absence::Exited { code, signal });
    }

    /// Operator exit door: reset the counter, allow updates again.
    pub fn unquarantine(&mut self) {
        self.quarantined = false;
        self.failures = 0;
    }
}

#[cfg(test)]
mod tests {
    use super::{Absence, Lifecycle, Phase};
    use semver::Version;

    fn version(value: &str) -> Version {
        Version::parse(value).unwrap()
    }

    #[test]
    fn install_success_serves_and_resets_failures() {
        let mut life = Lifecycle::new(3);
        assert!(!life.serving());
        life.install_started();
        assert_eq!(life.phase, Phase::Starting);
        life.install_succeeded(version("0.1.0"));
        assert!(life.serving());
        assert_eq!(life.failures, 0);
    }

    #[test]
    fn failed_installs_quarantine_at_the_ceiling_and_stay_absent() {
        let mut life = Lifecycle::new(2);
        life.install_started();
        assert!(!life.candidate_failed(Absence::ReadinessTimeout));
        assert_eq!(life.phase, Phase::Absent);
        life.install_started();
        assert!(life.candidate_failed(Absence::ReadinessTimeout));
        assert!(life.quarantined);
        assert!(!life.serving());
        assert_eq!(life.absence, Some(Absence::ReadinessTimeout));
    }

    #[test]
    fn failed_update_rolls_back_to_the_serving_last_good() {
        let mut life = Lifecycle::new(2);
        life.install_started();
        life.install_succeeded(version("0.1.0"));
        life.update_started();
        assert!(life.serving()); // old version serves during the update
        assert!(!life.candidate_failed(Absence::ReadinessTimeout));
        assert_eq!(life.phase, Phase::Ready);
        assert_eq!(life.version, Some(version("0.1.0")));
        assert_eq!(life.failures, 1);
        life.update_started();
        assert!(life.candidate_failed(Absence::ReadinessTimeout));
        assert!(life.quarantined);
        assert!(life.serving()); // quarantine keeps the healthy last-good
    }

    #[test]
    fn successful_update_resets_the_failure_run() {
        let mut life = Lifecycle::new(3);
        life.install_started();
        life.install_succeeded(version("0.1.0"));
        life.update_started();
        life.candidate_failed(Absence::ReadinessTimeout);
        life.update_started();
        life.update_succeeded(version("0.2.0"));
        assert_eq!(life.failures, 0);
        assert_eq!(life.version, Some(version("0.2.0")));
    }

    #[test]
    fn exit_is_absent_with_the_real_reason() {
        let mut life = Lifecycle::new(3);
        life.install_started();
        life.install_succeeded(version("0.1.0"));
        life.process_exited(None, Some(9));
        assert!(!life.serving());
        assert_eq!(
            life.absence,
            Some(Absence::Exited {
                code: None,
                signal: Some(9)
            })
        );
        assert_eq!(life.absence.unwrap().detail(), "process exited (signal 9)");
    }

    #[test]
    fn unquarantine_resets_the_counter() {
        let mut life = Lifecycle::new(1);
        life.install_started();
        life.candidate_failed(Absence::ManifestRefused);
        assert!(life.quarantined);
        life.unquarantine();
        assert!(!life.quarantined);
        assert_eq!(life.failures, 0);
    }
}
