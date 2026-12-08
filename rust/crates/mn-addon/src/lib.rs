//! Addon SDK: manifest contract v2, the capability model and the hosted
//! adapter.
//!
//! The manifest is the container label (identity, version, `core_api` range,
//! mounts, grants, storage confinement, health, resources, entry); the
//! capability model lets the manage-app gray out unavailable features with a
//! reason and an upgrade path. `hosted` is the addon side of the fixed
//! contract: host-token + injected-identity authentication, health routes and
//! the loopback serve lifecycle the mn-cluster host spawns. `parity` is the
//! shared workstation-launcher scaffold every block's CLI is built from:
//! argparse-compatible parsing, bilingual catalog selection, the tty password
//! prompt, the loopback Basic-auth gateway and the bind/ready/shutdown cycle.

pub mod capability;
pub mod hosted;
pub mod manifest;
pub mod parity;
