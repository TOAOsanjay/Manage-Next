//! Capability/feature-availability model (captain directive, 2026-12-08).
//!
//! Each install exposes what it supports: node count, installed addons,
//! base services, kernel/eBPF and resources. A feature declares what it
//! needs; the pure evaluation returns availability or concrete reasons,
//! each carrying an upgrade path. The manage-app grays out unavailable
//! features with the reason and the upgrade path (Phase 3 renders the
//! bilingual copy; the model is the contract).
//!
//! Committed: the model shape and evaluation. Speculative until Phase 1:
//! how an install introspects its real capabilities (cluster reads).

use serde::Deserialize;

/// What one installation supports.
#[derive(Clone, Debug, Deserialize, PartialEq, Eq)]
#[serde(deny_unknown_fields)]
pub struct InstallCapabilities {
    pub nodes: u32,
    pub control_planes: u32,
    #[serde(default)]
    pub addons: Vec<String>,
    #[serde(default)]
    pub base_services: Vec<String>,
    /// Kernel supports eBPF (for example Retina live-traffic observability).
    #[serde(default)]
    pub ebpf: bool,
    pub cpu_millis: u32,
    pub mem_mib: u32,
}

/// What one feature needs from the install.
#[derive(Clone, Debug, Default, Deserialize, PartialEq, Eq)]
#[serde(deny_unknown_fields)]
pub struct FeatureRequirement {
    #[serde(default)]
    pub min_nodes: Option<u32>,
    #[serde(default)]
    pub min_control_planes: Option<u32>,
    #[serde(default)]
    pub addons: Vec<String>,
    #[serde(default)]
    pub base_services: Vec<String>,
    #[serde(default)]
    pub ebpf: bool,
    #[serde(default)]
    pub cpu_millis: Option<u32>,
    #[serde(default)]
    pub mem_mib: Option<u32>,
}

/// Why a feature is unavailable, with the upgrade path that unlocks it.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Unavailable {
    Nodes { required: u32, present: u32 },
    ControlPlanes { required: u32, present: u32 },
    Addon { id: String },
    BaseService { id: String },
    Ebpf,
    CpuMillis { required: u32, present: u32 },
    MemMib { required: u32, present: u32 },
}

/// The concrete next step an operator can take to unlock a feature.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum UpgradePath {
    AddNodes,
    ExpandControlPlane,
    InstallAddon(String),
    InstallBaseService(String),
    EbpfCapableKernel,
    LargerVps,
}

impl Unavailable {
    pub fn upgrade_path(&self) -> UpgradePath {
        match self {
            Self::Nodes { .. } => UpgradePath::AddNodes,
            Self::ControlPlanes { .. } => UpgradePath::ExpandControlPlane,
            Self::Addon { id } => UpgradePath::InstallAddon(id.clone()),
            Self::BaseService { id } => UpgradePath::InstallBaseService(id.clone()),
            Self::Ebpf => UpgradePath::EbpfCapableKernel,
            Self::CpuMillis { .. } | Self::MemMib { .. } => UpgradePath::LargerVps,
        }
    }
}

/// Evaluate a feature against an install. `Ok(())` means available;
/// otherwise every unmet requirement is reported (the UI shows the first
/// reason and its upgrade path, never a fake empty state).
pub fn availability(
    requirement: &FeatureRequirement,
    install: &InstallCapabilities,
) -> Result<(), Vec<Unavailable>> {
    let mut reasons = Vec::new();
    if let Some(required) = requirement.min_nodes {
        if install.nodes < required {
            reasons.push(Unavailable::Nodes {
                required,
                present: install.nodes,
            });
        }
    }
    if let Some(required) = requirement.min_control_planes {
        if install.control_planes < required {
            reasons.push(Unavailable::ControlPlanes {
                required,
                present: install.control_planes,
            });
        }
    }
    for id in &requirement.addons {
        if !install.addons.contains(id) {
            reasons.push(Unavailable::Addon { id: id.clone() });
        }
    }
    for id in &requirement.base_services {
        if !install.base_services.contains(id) {
            reasons.push(Unavailable::BaseService { id: id.clone() });
        }
    }
    if requirement.ebpf && !install.ebpf {
        reasons.push(Unavailable::Ebpf);
    }
    if let Some(required) = requirement.cpu_millis {
        if install.cpu_millis < required {
            reasons.push(Unavailable::CpuMillis {
                required,
                present: install.cpu_millis,
            });
        }
    }
    if let Some(required) = requirement.mem_mib {
        if install.mem_mib < required {
            reasons.push(Unavailable::MemMib {
                required,
                present: install.mem_mib,
            });
        }
    }
    if reasons.is_empty() {
        Ok(())
    } else {
        Err(reasons)
    }
}

#[cfg(test)]
mod tests {
    use super::{availability, FeatureRequirement, InstallCapabilities, Unavailable, UpgradePath};

    fn lean_vps() -> InstallCapabilities {
        InstallCapabilities {
            nodes: 1,
            control_planes: 1,
            addons: vec!["audit".into()],
            base_services: vec!["ingress".into(), "monitoring".into(), "backup".into()],
            ebpf: true,
            cpu_millis: 2000,
            mem_mib: 4096,
        }
    }

    #[test]
    fn lean_single_vps_supports_the_lightweight_default() {
        let retina = FeatureRequirement {
            ebpf: true,
            base_services: vec!["monitoring".into()],
            ..Default::default()
        };
        assert_eq!(availability(&retina, &lean_vps()), Ok(()));
    }

    #[test]
    fn three_cp_feature_is_grayed_out_on_one_vps_with_upgrade_path() {
        let cilium_hubble = FeatureRequirement {
            min_control_planes: Some(3),
            ..Default::default()
        };
        let reasons = availability(&cilium_hubble, &lean_vps()).unwrap_err();
        assert_eq!(
            reasons,
            vec![Unavailable::ControlPlanes {
                required: 3,
                present: 1
            }]
        );
        assert_eq!(reasons[0].upgrade_path(), UpgradePath::ExpandControlPlane);
    }

    #[test]
    fn missing_addon_and_old_kernel_report_concrete_reasons() {
        let feature = FeatureRequirement {
            addons: vec!["mail".into()],
            ebpf: true,
            ..Default::default()
        };
        let mut install = lean_vps();
        install.ebpf = false;
        let reasons = availability(&feature, &install).unwrap_err();
        assert_eq!(
            reasons,
            vec![Unavailable::Addon { id: "mail".into() }, Unavailable::Ebpf]
        );
        assert_eq!(
            reasons[0].upgrade_path(),
            UpgradePath::InstallAddon("mail".into())
        );
        assert_eq!(reasons[1].upgrade_path(), UpgradePath::EbpfCapableKernel);
    }

    #[test]
    fn resource_budgets_gate_heavy_features() {
        let heavy = FeatureRequirement {
            cpu_millis: Some(4000),
            mem_mib: Some(8192),
            ..Default::default()
        };
        let reasons = availability(&heavy, &lean_vps()).unwrap_err();
        assert_eq!(reasons.len(), 2);
        assert!(reasons
            .iter()
            .all(|reason| reason.upgrade_path() == UpgradePath::LargerVps));
    }
}
