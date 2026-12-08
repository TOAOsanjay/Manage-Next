//! Addon SDK: manifest contract v2, the capability model and the hosted
//! adapter.
//!
//! The manifest is the container label (identity, version, `core_api` range,
//! mounts, grants, storage confinement, health, resources, entry); the
//! capability model lets the manage-app gray out unavailable features with a
//! reason and an upgrade path. `hosted` is the addon side of the fixed
//! contract: host-token + injected-identity authentication, health routes and
//! the loopback serve lifecycle the mn-cluster host spawns.

pub mod capability;
pub mod hosted;
pub mod manifest;
