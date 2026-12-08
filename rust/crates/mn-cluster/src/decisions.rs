//! Decision register: the append-only core journal of install/update/rollback/
//! quarantine outcomes with frozen proposal digests (the ops-decisions T1
//! pattern). Single writer via flock on the directory fd; crash-consistent
//! tmp + fsync + rename + fsync(dir), the ledger contract.

use std::collections::BTreeMap;
use std::fs::File;
use std::io::Write;
use std::path::{Path, PathBuf};

use rustix::fs::{flock, FlockOperation, OFlags};
use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};

/// One recorded decision. `proposal` is the frozen digest of what was
/// proposed; `outcome` and `reason` record what actually happened.
#[derive(Clone, Debug, Serialize, Deserialize, PartialEq, Eq)]
pub struct Decision {
    pub seq: u64,
    pub at: String,
    pub addon: String,
    pub kind: String,
    pub from: Option<String>,
    pub to: Option<String>,
    pub proposal: String,
    pub outcome: String,
    pub reason: Option<String>,
}

fn hex(bytes: &[u8]) -> String {
    bytes.iter().fold(String::new(), |mut out, byte| {
        use std::fmt::Write;
        let _ = write!(out, "{byte:02x}");
        out
    })
}

/// Digest of raw manifest bytes (the bundle label that was proposed).
pub fn manifest_digest(raw: &str) -> String {
    hex(&Sha256::digest(raw.as_bytes()))
}

/// Freeze a proposal: sha256 over canonical JSON (sorted keys, compact) of
/// the addon, kind, versions and manifest digest. Pure and deterministic.
pub fn freeze(
    addon: &str,
    kind: &str,
    from: Option<&str>,
    to: Option<&str>,
    manifest_sha256: &str,
) -> String {
    let mut proposal: BTreeMap<&str, serde_json::Value> = BTreeMap::new();
    proposal.insert("addon", addon.into());
    proposal.insert("kind", kind.into());
    proposal.insert(
        "from",
        from.map(Into::into).unwrap_or(serde_json::Value::Null),
    );
    proposal.insert("to", to.map(Into::into).unwrap_or(serde_json::Value::Null));
    proposal.insert("manifest", manifest_sha256.into());
    let canonical = serde_json::to_string(&proposal).expect("serializable proposal");
    hex(&Sha256::digest(canonical.as_bytes()))
}

impl Decision {
    /// A proposed decision; the register assigns `seq` and `at` at record
    /// time (the frozen proposal is computed before the outcome is known).
    pub fn draft(
        addon: &str,
        kind: &str,
        from: Option<String>,
        to: Option<String>,
        proposal: String,
        outcome: &str,
        reason: Option<String>,
    ) -> Decision {
        Decision {
            seq: 0,
            at: String::new(),
            addon: addon.into(),
            kind: kind.into(),
            from,
            to,
            proposal,
            outcome: outcome.into(),
            reason,
        }
    }
}

pub struct Register {
    path: PathBuf,
}

impl Register {
    pub fn new(path: PathBuf) -> Self {
        Self { path }
    }

    /// Read the register; a missing file is an empty register.
    pub fn load(&self) -> Result<Vec<Decision>, String> {
        match std::fs::read_to_string(&self.path) {
            Ok(raw) => {
                mn_core::json::check_unique_keys(&raw)?;
                serde_json::from_str(&raw).map_err(|error| error.to_string())
            }
            Err(error) if error.kind() == std::io::ErrorKind::NotFound => Ok(Vec::new()),
            Err(error) => Err(error.to_string()),
        }
    }

    /// Append one decision under flock; assigns seq and the canonical UTC
    /// timestamp, then persists atomically (tmp + fsync + rename + fsync dir).
    pub fn record(&self, decision: Decision) -> Result<Decision, String> {
        let parent = self.path.parent().unwrap_or(Path::new("."));
        std::fs::create_dir_all(parent).map_err(|error| error.to_string())?;
        let dir = rustix::fs::open(
            parent,
            OFlags::RDONLY | OFlags::DIRECTORY | OFlags::CLOEXEC,
            rustix::fs::Mode::empty(),
        )
        .map_err(|error| error.to_string())?;
        flock(&dir, FlockOperation::LockExclusive).map_err(|error| error.to_string())?;
        let result = self.append_locked(decision);
        let _ = flock(&dir, FlockOperation::Unlock);
        result
    }

    fn append_locked(&self, mut decision: Decision) -> Result<Decision, String> {
        let mut decisions = self.load()?;
        let seq = decisions
            .iter()
            .map(|decision| decision.seq)
            .max()
            .unwrap_or(0)
            + 1;
        decision.seq = seq;
        decision.at = chrono::Utc::now().format("%Y-%m-%dT%H:%M:%SZ").to_string();
        decisions.push(decision.clone());
        let mut body =
            serde_json::to_string_pretty(&decisions).map_err(|error| error.to_string())?;
        body.push('\n');
        let parent = self.path.parent().unwrap_or(Path::new("."));
        let tmp = parent.join(format!(".decisions-{}-{}.tmp", std::process::id(), seq));
        let mut file = File::create(&tmp).map_err(|error| error.to_string())?;
        file.write_all(body.as_bytes())
            .map_err(|error| error.to_string())?;
        rustix::fs::fsync(&file).map_err(|error| error.to_string())?;
        drop(file);
        std::fs::rename(&tmp, &self.path).map_err(|error| {
            let _ = std::fs::remove_file(&tmp);
            error.to_string()
        })?;
        let dir = rustix::fs::open(
            parent,
            OFlags::RDONLY | OFlags::DIRECTORY | OFlags::CLOEXEC,
            rustix::fs::Mode::empty(),
        )
        .map_err(|error| error.to_string())?;
        rustix::fs::fsync(&dir).map_err(|error| error.to_string())?;
        Ok(decision)
    }
}

#[cfg(test)]
mod tests {
    use super::{freeze, manifest_digest, Decision, Register};

    fn temp_register(name: &str) -> (std::path::PathBuf, Register) {
        let dir =
            std::env::temp_dir().join(format!("mn-decisions-{}-{}", std::process::id(), name));
        std::fs::create_dir_all(&dir).unwrap();
        let path = dir.join("decisions.json");
        let register = Register::new(path.clone());
        (dir, register)
    }

    #[test]
    fn freeze_is_deterministic_and_sensitive() {
        let digest = manifest_digest("{\"id\":\"audit\"}");
        let a = freeze("audit", "update", Some("0.1.0"), Some("0.2.0"), &digest);
        let b = freeze("audit", "update", Some("0.1.0"), Some("0.2.0"), &digest);
        assert_eq!(a, b);
        assert_eq!(a.len(), 64);
        assert_ne!(
            a,
            freeze("audit", "update", Some("0.1.0"), Some("0.3.0"), &digest)
        );
        assert_ne!(
            a,
            freeze("probe", "update", Some("0.1.0"), Some("0.2.0"), &digest)
        );
        assert_ne!(manifest_digest("{}"), digest);
    }

    #[test]
    fn records_round_trip_with_monotonic_seq_and_canonical_time() {
        let (dir, register) = temp_register("roundtrip");
        assert!(register.load().unwrap().is_empty());
        let first = register
            .record(Decision::draft(
                "audit",
                "install",
                None,
                Some("0.1.0".into()),
                freeze("audit", "install", None, Some("0.1.0"), "m"),
                "succeeded",
                None,
            ))
            .unwrap();
        let second = register
            .record(Decision::draft(
                "audit",
                "update",
                Some("0.1.0".into()),
                Some("0.2.0".into()),
                freeze("audit", "update", Some("0.1.0"), Some("0.2.0"), "m"),
                "rolled-back",
                Some("readiness failed".into()),
            ))
            .unwrap();
        assert_eq!(first.seq, 1);
        assert_eq!(second.seq, 2);
        assert!(mn_core::time::is_canonical_utc(&first.at));
        let loaded = register.load().unwrap();
        assert_eq!(loaded, vec![first, second]);
        let raw = std::fs::read_to_string(dir.join("decisions.json")).unwrap();
        assert!(raw.ends_with("]\n"));
        assert!(raw.contains("  \"seq\": 1"));
        std::fs::remove_dir_all(dir).unwrap();
    }

    #[test]
    fn no_tmp_residue_after_records() {
        let (dir, register) = temp_register("residue");
        for seq in 0..3 {
            register
                .record(Decision::draft(
                    "audit",
                    "install",
                    None,
                    None,
                    format!("p{seq}"),
                    "succeeded",
                    None,
                ))
                .unwrap();
        }
        let residue: Vec<_> = std::fs::read_dir(&dir)
            .unwrap()
            .filter_map(|entry| entry.ok())
            .filter(|entry| {
                entry
                    .file_name()
                    .to_string_lossy()
                    .starts_with(".decisions-")
            })
            .collect();
        assert!(residue.is_empty());
        std::fs::remove_dir_all(dir).unwrap();
    }
}
