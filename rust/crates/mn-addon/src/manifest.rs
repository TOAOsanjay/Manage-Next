//! Addon manifest contract v2 (extends solution config v1).
//!
//! An addon is an isolated, independently updatable failure domain. The
//! manifest is its container label: identity, version, `core_api` range,
//! mounts, grants, storage confinement, health, resource budget and the
//! capabilities it needs. The core checks `core_api` at install, never at
//! runtime; incompatible addons are refused before bind.

use semver::{Version, VersionReq};
use serde::Deserialize;
use std::collections::BTreeMap;

/// Core services an addon may require. Never another addon's internals:
/// cross-family reads stay file-mediated or go through declared ports.
pub const CORE_SERVICES: &[&str] = &[
    "gateway",
    "identity",
    "solution-registry",
    "journal",
    "addon-host",
    "decision-register",
];

#[derive(Debug, PartialEq, Eq)]
pub enum ManifestError {
    Json(String),
    DuplicateKey(String),
    InvalidId(String),
    BlankName,
    InvalidRoute(String),
    InvalidStoragePath(String),
    EmptyGrantName,
    InvalidPort(String),
    InvalidEntry(String),
    UnknownCoreService(String),
    CoreApiMismatch { required: String, core: String },
}

impl std::fmt::Display for ManifestError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            Self::Json(detail) => write!(f, "invalid manifest JSON: {detail}"),
            Self::DuplicateKey(key) => write!(f, "duplicate manifest key: {key}"),
            Self::InvalidId(id) => write!(f, "invalid addon id: {id}"),
            Self::BlankName => write!(f, "manifest name must be non-blank in en and nl"),
            Self::InvalidRoute(route) => write!(f, "invalid mount path: {route}"),
            Self::InvalidStoragePath(path) => write!(f, "invalid storage path: {path}"),
            Self::EmptyGrantName => write!(f, "grant names must be exact and non-blank"),
            Self::InvalidPort(port) => write!(f, "invalid service port: {port}"),
            Self::InvalidEntry(entry) => write!(f, "invalid bundle entry: {entry}"),
            Self::UnknownCoreService(name) => {
                write!(f, "requires.core may only name core services, not {name}")
            }
            Self::CoreApiMismatch { required, core } => {
                write!(f, "core_api {required} does not match core {core}")
            }
        }
    }
}

impl std::error::Error for ManifestError {}

#[derive(Debug, Deserialize, PartialEq)]
#[serde(deny_unknown_fields)]
pub struct Localized {
    pub en: String,
    pub nl: String,
}

#[derive(Debug, Deserialize, PartialEq)]
#[serde(deny_unknown_fields)]
pub struct Health {
    #[serde(default = "default_liveness")]
    pub liveness: String,
    #[serde(default = "default_readiness")]
    pub readiness: String,
}

fn default_liveness() -> String {
    "/healthz".into()
}

fn default_readiness() -> String {
    "/readyz".into()
}

#[derive(Debug, Deserialize, PartialEq)]
#[serde(deny_unknown_fields)]
pub struct Resources {
    pub cpu_millis: u32,
    pub mem_mib: u32,
    pub port: u16,
}

#[derive(Debug, Deserialize, PartialEq)]
#[serde(deny_unknown_fields)]
pub struct Requires {
    pub core: Vec<String>,
    #[serde(default)]
    pub capabilities: Option<crate::capability::FeatureRequirement>,
}

#[derive(Debug, Deserialize, PartialEq)]
#[serde(deny_unknown_fields)]
pub struct Manifest {
    pub id: String,
    pub version: Version,
    pub core_api: VersionReq,
    pub name: Localized,
    pub routes: Vec<String>,
    pub grants: BTreeMap<String, Vec<String>>,
    pub storage: Vec<String>,
    pub health: Health,
    pub resources: Resources,
    #[serde(default)]
    pub provides: Vec<String>,
    pub requires: Requires,
    /// Bundle-relative argv; the host appends `serve --config … --port …`.
    pub entry: Vec<String>,
}

impl Manifest {
    /// Parse and validate a manifest. Duplicate JSON keys are refused at any
    /// depth, mirroring the solution config's `unique_keys` contract.
    pub fn parse(raw: &str) -> Result<Manifest, ManifestError> {
        check_unique_keys(raw)?;
        let manifest: Manifest =
            serde_json::from_str(raw).map_err(|error| ManifestError::Json(error.to_string()))?;
        manifest.validate()?;
        Ok(manifest)
    }

    fn validate(&self) -> Result<(), ManifestError> {
        let id_ok = !self.id.is_empty()
            && self.id.len() <= 64
            && self.id.starts_with(|c: char| c.is_ascii_lowercase())
            && self
                .id
                .chars()
                .all(|c| c.is_ascii_lowercase() || c.is_ascii_digit() || c == '-');
        if !id_ok {
            return Err(ManifestError::InvalidId(self.id.clone()));
        }
        if self.name.en.trim().is_empty() || self.name.nl.trim().is_empty() {
            return Err(ManifestError::BlankName);
        }
        // Phase 1: exactly one mount, derived from the id (contract v2).
        let mount = format!("/a/{}", self.id);
        if self.routes.len() != 1 || self.routes[0] != mount {
            return Err(ManifestError::InvalidRoute(self.routes.join(",")));
        }
        for path in &self.storage {
            if path.is_empty() || path.starts_with('/') || path.split('/').any(|part| part == "..")
            {
                return Err(ManifestError::InvalidStoragePath(path.clone()));
            }
        }
        for names in self.grants.values() {
            if names.iter().any(|name| name.trim().is_empty()) {
                return Err(ManifestError::EmptyGrantName);
            }
        }
        for port in &self.provides {
            let parts: Vec<&str> = port.split('.').collect();
            let part_ok = |part: &str| {
                !part.is_empty()
                    && part.starts_with(|c: char| c.is_ascii_lowercase())
                    && part
                        .chars()
                        .all(|c| c.is_ascii_lowercase() || c.is_ascii_digit() || c == '-')
            };
            if parts.len() < 2 || !parts.iter().all(|part| part_ok(part)) {
                return Err(ManifestError::InvalidPort(port.clone()));
            }
        }
        for service in &self.requires.core {
            if !CORE_SERVICES.contains(&service.as_str()) {
                return Err(ManifestError::UnknownCoreService(service.clone()));
            }
        }
        if self.entry.is_empty() {
            return Err(ManifestError::InvalidEntry(String::new()));
        }
        let program = &self.entry[0];
        if program
            .split('/')
            .any(|part| part.is_empty() || part == "." || part == "..")
        {
            return Err(ManifestError::InvalidEntry(program.clone()));
        }
        if self.entry[1..].iter().any(|arg| arg.is_empty()) {
            return Err(ManifestError::InvalidEntry(self.entry.join(" ")));
        }
        Ok(())
    }

    /// Install-time gate: refuse an addon whose `core_api` range does not
    /// match the running core. Never checked at runtime.
    pub fn check_core_api(&self, core: &Version) -> Result<(), ManifestError> {
        if self.core_api.matches(core) {
            Ok(())
        } else {
            Err(ManifestError::CoreApiMismatch {
                required: self.core_api.to_string(),
                core: core.to_string(),
            })
        }
    }
}

/// Reject duplicate object keys at any depth before typed deserialization.
fn check_unique_keys(raw: &str) -> Result<(), ManifestError> {
    mn_core::json::check_unique_keys(raw).map_err(ManifestError::Json)
}

#[cfg(test)]
mod tests {
    use super::{Manifest, ManifestError};
    use semver::Version;

    const VALID: &str = r#"{
        "id": "audit",
        "version": "0.1.0",
        "core_api": "^0.1",
        "name": {"en": "Audit log", "nl": "Auditlog"},
        "routes": ["/a/audit"],
        "grants": {"read": []},
        "storage": [],
        "health": {},
        "resources": {"cpu_millis": 100, "mem_mib": 32, "port": 0},
        "provides": [],
        "requires": {"core": ["solution-registry"]},
        "entry": ["mn", "audit"]
    }"#;

    #[test]
    fn parses_a_valid_manifest() {
        let manifest = Manifest::parse(VALID).unwrap();
        assert_eq!(manifest.id, "audit");
        assert_eq!(manifest.health.liveness, "/healthz");
        assert_eq!(manifest.health.readiness, "/readyz");
        assert!(manifest.check_core_api(&Version::new(0, 1, 4)).is_ok());
    }

    #[test]
    fn refuses_incompatible_core_api_at_install() {
        let manifest = Manifest::parse(VALID).unwrap();
        assert_eq!(
            manifest.check_core_api(&Version::new(2, 0, 0)),
            Err(ManifestError::CoreApiMismatch {
                required: "^0.1".into(),
                core: "2.0.0".into()
            })
        );
    }

    #[test]
    fn refuses_duplicate_keys_at_any_depth() {
        let raw = VALID.replace("\"read\": []", "\"read\": [], \"read\": [\"x\"]");
        assert!(matches!(Manifest::parse(&raw), Err(ManifestError::Json(_))));
        let raw = VALID.replace("\"en\": \"Audit log\"", "\"en\": \"A\", \"en\": \"B\"");
        assert!(matches!(Manifest::parse(&raw), Err(ManifestError::Json(_))));
    }

    #[test]
    fn refuses_path_escape_and_unknown_fields() {
        let raw = VALID.replace("\"/a/audit\"", "\"/a/../escape\"");
        assert_eq!(
            Manifest::parse(&raw),
            Err(ManifestError::InvalidRoute("/a/../escape".into()))
        );
        let raw = VALID.replace("\"storage\": []", "\"storage\": [\"../outside\"]");
        assert_eq!(
            Manifest::parse(&raw),
            Err(ManifestError::InvalidStoragePath("../outside".into()))
        );
        let raw = VALID.replace("\"provides\": []", "\"provides\": [], \"surprise\": 1");
        assert!(matches!(Manifest::parse(&raw), Err(ManifestError::Json(_))));
    }

    #[test]
    fn refuses_addon_internals_in_requires() {
        let raw = VALID.replace("\"solution-registry\"", "\"risks\"");
        assert_eq!(
            Manifest::parse(&raw),
            Err(ManifestError::UnknownCoreService("risks".into()))
        );
    }

    #[test]
    fn refuses_bad_identity_and_grants() {
        let raw = VALID.replace("\"audit\"", "\"Audit\"");
        assert!(matches!(
            Manifest::parse(&raw),
            Err(ManifestError::InvalidId(_))
        ));
        let raw = VALID.replace("\"read\": []", "\"read\": [\" \"]");
        assert_eq!(Manifest::parse(&raw), Err(ManifestError::EmptyGrantName));
        let raw = VALID.replace("\"en\": \"Audit log\"", "\"en\": \" \"");
        assert_eq!(Manifest::parse(&raw), Err(ManifestError::BlankName));
    }

    #[test]
    fn refuses_bad_entry_and_foreign_mounts() {
        for entry in [
            "[]",
            "[\"../escape\"]",
            "[\"/bin/sh\"]",
            "[\"mn\", \"\"]",
            "[\"a//b\"]",
        ] {
            let raw = VALID.replace("[\"mn\", \"audit\"]", entry);
            assert!(
                matches!(Manifest::parse(&raw), Err(ManifestError::InvalidEntry(_))),
                "accepted entry {entry}"
            );
        }
        let raw = VALID.replace("\"/a/audit\"", "\"/a/other\"");
        assert_eq!(
            Manifest::parse(&raw),
            Err(ManifestError::InvalidRoute("/a/other".into()))
        );
        let raw = VALID.replace("\"routes\": [\"/a/audit\"]", "\"routes\": []");
        assert!(matches!(
            Manifest::parse(&raw),
            Err(ManifestError::InvalidRoute(_))
        ));
    }
}
