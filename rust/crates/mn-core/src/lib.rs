//! Shared contract primitives for Manage-Next Rust addons.
//!
//! Every primitive mirrors the Python acceptance contract exactly; the Python
//! test suite is the judge. G0+G1 ships the read-path primitives; journal,
//! flock/atomic/fsync and scrypt confirmation arrive with the first write
//! block (gate G2).

pub mod catalog;
pub mod escape;
pub mod format;
pub mod journal;
pub mod json;
pub mod query;
pub mod reply;
pub mod seams;
pub mod solution;
pub mod template;
pub mod time;
pub mod tty;
