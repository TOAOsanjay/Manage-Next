//! Service catalog & resources family (roadmap issue #21): pure typed cores
//! plus the shared CLI/HTTP adapter, on the stable mn-core contract.
//!
//! Two isolated addons ship from this crate, each its own binary and failure
//! domain: `mn-resources` (read-only platform resource inspection) and
//! `mn-service-catalog` (service health + audited loopback handoff). They
//! share the family grammar and bounded synthetic-JSON inventory read; the
//! catalog depends on the resources primitives exactly as the Python blocks
//! do (`service_catalog.py` imports `resources.py`). The Python acceptance
//! suite is the judge; no assertion changes.

pub mod adapter;
pub mod catalog;
pub mod inventory;
pub mod resources;
