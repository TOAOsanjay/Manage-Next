//! The signin addon's own manifest must satisfy the contract it ships with.

use mn_addon::manifest::Manifest;
use semver::Version;

#[test]
fn signin_manifest_is_valid_and_matches_the_core() {
    let raw = include_str!("../addon.json");
    let manifest = Manifest::parse(raw).expect("valid signin manifest");
    assert_eq!(manifest.id, "signin");
    assert_eq!(manifest.routes, vec!["/a/signin"]);
    assert_eq!(manifest.name.en, "Sign-in ceremonies");
    assert_eq!(manifest.name.nl, "Aanmeldprocedures");
    assert_eq!(manifest.entry, vec!["mn-signin"]);
    assert!(manifest.check_core_api(&Version::new(0, 1, 0)).is_ok());
    assert!(manifest.check_core_api(&Version::new(1, 0, 0)).is_err());
}
