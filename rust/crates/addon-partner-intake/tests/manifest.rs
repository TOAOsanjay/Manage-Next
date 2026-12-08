//! The partner intake addon's own manifest must satisfy the contract it ships with.

use mn_addon::manifest::Manifest;
use semver::Version;

#[test]
fn partner_intake_manifest_is_valid_and_matches_the_core() {
    let raw = include_str!("../addon.json");
    let manifest = Manifest::parse(raw).expect("valid partner intake manifest");
    assert_eq!(manifest.id, "partner-intake");
    assert_eq!(manifest.name.en, "Partner content intake");
    assert_eq!(manifest.name.nl, "Partnerinhoudsinname");
    assert_eq!(manifest.routes, vec!["/a/partner-intake".to_string()]);
    assert_eq!(manifest.entry, vec!["mn-partner-intake".to_string()]);
    assert!(manifest.check_core_api(&Version::new(0, 1, 0)).is_ok());
    assert!(manifest.check_core_api(&Version::new(1, 0, 0)).is_err());
}
