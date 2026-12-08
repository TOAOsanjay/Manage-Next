//! The ingestion addon's own manifest must satisfy the contract it ships with.

use mn_addon::manifest::Manifest;
use semver::Version;

#[test]
fn ingestion_manifest_is_valid_and_matches_the_core() {
    let raw = include_str!("../addon.json");
    let manifest = Manifest::parse(raw).expect("valid ingestion manifest");
    assert_eq!(manifest.id, "ingestion");
    assert_eq!(manifest.name.en, "Content ingestion");
    assert_eq!(manifest.name.nl, "Inhoudsinname");
    assert_eq!(manifest.routes, vec!["/a/ingestion".to_string()]);
    assert_eq!(manifest.entry, vec!["mn-ingestion".to_string()]);
    assert!(manifest.check_core_api(&Version::new(0, 1, 0)).is_ok());
    assert!(manifest.check_core_api(&Version::new(1, 0, 0)).is_err());
}
