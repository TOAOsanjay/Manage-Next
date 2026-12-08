//! Test-only fault seams (design report §10.2).
//!
//! The Python judge injects faults with `unittest.mock.patch`; those patches
//! cannot reach a spawned Rust process. The harness forwarder translates an
//! active patch into a per-request header, and a child honors it ONLY when it
//! was spawned with `MN_TEST_SEAMS=1` (the harness launch layer). Production
//! spawns never set the variable, so the headers are inert data.

/// Per-request fault flags; the pure core takes them as input.
pub const FAULT_HEADER: &str = "x-mn-fault";
/// Per-request suppression of the gateway's `manage_next.reauthenticate`
/// verifier (Python: the test deletes the env entry before the call).
pub const NO_VERIFIER_HEADER: &str = "x-mn-test-no-verifier";

#[derive(Debug, Clone, Copy, Default, PartialEq, Eq)]
pub struct Faults {
    /// `snapshot.Path.replace` failure: the journal rename fails (EIO class),
    /// the journal stays byte-identical and no temporary file remains.
    pub replace_eio: bool,
    /// `SyntheticObservationAdapter.read` assertion: reading an observation
    /// source during this request must fail the request loudly.
    pub observer_read: bool,
}

/// True when this process was spawned by the harness with test seams on.
pub fn seams_enabled() -> bool {
    std::env::var("MN_TEST_SEAMS").as_deref() == Ok("1")
}

impl Faults {
    /// Parse the fault header; inert unless seams are enabled.
    pub fn from_header(value: Option<&str>) -> Faults {
        let mut faults = Faults::default();
        if !seams_enabled() {
            return faults;
        }
        for flag in value.unwrap_or("").split(',') {
            match flag.trim() {
                "replace-eio" => faults.replace_eio = true,
                "observer-read" => faults.observer_read = true,
                _ => {}
            }
        }
        faults
    }

    /// Whether the verifier hook is suppressed for this request.
    pub fn no_verifier(value: Option<&str>) -> bool {
        seams_enabled() && value == Some("1")
    }
}

#[cfg(test)]
mod tests {
    use super::Faults;

    #[test]
    fn parses_flags_when_enabled() {
        // Seams are off by default in cargo tests: headers stay inert.
        assert_eq!(Faults::from_header(Some("replace-eio")), Faults::default());
        std::env::set_var("MN_TEST_SEAMS", "1");
        let faults = Faults::from_header(Some("replace-eio,observer-read"));
        assert!(faults.replace_eio && faults.observer_read);
        assert_eq!(Faults::from_header(None), Faults::default());
        assert!(Faults::no_verifier(Some("1")));
        assert!(!Faults::no_verifier(None));
        std::env::remove_var("MN_TEST_SEAMS");
    }
}
