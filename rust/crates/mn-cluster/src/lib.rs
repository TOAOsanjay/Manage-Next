//! Addon host core: the stable core that hosts out-of-process addons.
//!
//! The core never imports addon code. It reads manifests from versioned
//! bundles, validates them before bind (including the install-time `core_api`
//! range check), spawns the bundle entry as a child process, gates traffic on
//! readiness, swaps routing atomically, rolls back on failure and quarantines
//! the update path after the failure ceiling. Every outcome lands in the
//! decision register with a frozen proposal digest.
//!
//! Phase 1 hosts local loopback processes; the bootstrap orchestrator layers
//! (typed step journal, provider adapters) arrive at gate G4 in this crate.

pub mod decisions;
pub mod host;
pub mod lifecycle;
pub mod registry;
