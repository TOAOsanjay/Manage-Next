//! The analytics addon's own manifest must satisfy the contract it ships with.

use mn_addon::manifest::Manifest;
use semver::Version;

#[test]
fn analytics_manifest_is_valid_and_matches_the_core() {
    let raw = include_str!("../addon.json");
    let manifest = Manifest::parse(raw).expect("valid analytics manifest");
    assert_eq!(manifest.id, "analytics");
    assert_eq!(manifest.name.en, "Scoped analytics");
    assert_eq!(manifest.name.nl, "Oplossingsanalyse");
    assert_eq!(manifest.routes, vec!["/a/analytics"]);
    assert_eq!(manifest.entry, vec!["mn-analytics"]);
    assert!(manifest.check_core_api(&Version::new(0, 1, 0)).is_ok());
    assert!(manifest.check_core_api(&Version::new(1, 0, 0)).is_err());
}
