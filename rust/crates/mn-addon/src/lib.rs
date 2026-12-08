//! Addon SDK groundwork: manifest contract v2 and the capability model.
//!
//! Phase 1 fixes the addon contract; this spike lays the typed groundwork:
//! manifest parse/validate, `core_api` range check at install, and the
//! capability/feature-availability model the manage-app uses to gray out
//! unavailable features with a reason and an upgrade path. No runtime
//! enforcement yet: the gateway and addon host arrive in Phase 1.

pub mod capability;
pub mod manifest;
