//! The audit-producers addon's own manifest must satisfy the contract it
//! ships with.

use mn_addon::manifest::Manifest;
use semver::Version;

#[test]
fn producers_manifest_is_valid_and_matches_the_core() {
    let raw = include_str!("../addon.json");
    let manifest = Manifest::parse(raw).expect("valid audit-producers manifest");
    assert_eq!(manifest.id, "audit-producers");
    assert_eq!(manifest.routes, vec!["/a/audit-producers"]);
    assert_eq!(manifest.name.en, "Audit producers");
    assert_eq!(manifest.name.nl, "Auditbronnen");
    assert_eq!(manifest.entry, vec!["mn-audit-producers"]);
    assert!(manifest.check_core_api(&Version::new(0, 1, 0)).is_ok());
    assert!(manifest.check_core_api(&Version::new(1, 0, 0)).is_err());
}
