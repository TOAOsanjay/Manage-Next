//! The audit addon's own manifest must satisfy the contract it ships with.

use mn_addon::manifest::Manifest;
use semver::Version;

#[test]
fn audit_manifest_is_valid_and_matches_the_spike_core() {
    let raw = include_str!("../addon.json");
    let manifest = Manifest::parse(raw).expect("valid audit manifest");
    assert_eq!(manifest.id, "audit");
    assert_eq!(manifest.name.en, "Audit log");
    assert_eq!(manifest.name.nl, "Auditlog");
    assert!(manifest.check_core_api(&Version::new(0, 1, 0)).is_ok());
    assert!(manifest.check_core_api(&Version::new(1, 0, 0)).is_err());
}
