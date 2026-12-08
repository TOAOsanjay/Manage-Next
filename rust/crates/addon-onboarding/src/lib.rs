//! Solution-onboarding block (issue #139): a solution-configured onboarding
//! workflow with progress, prerequisite checks, retries, explicit completion
//! and approved skip rules. Verification and publication decisions stay
//! separate from progress indicators.
//!
//! The crate is self-contained on purpose: the write-block primitives it
//! needs (locked atomic journal writes, scrypt fresh authentication) follow
//! the merged `addon-retention` pattern until the gate-G2 port promotes them
//! into `mn-core`. Nothing outside this crate depends on it; the acceptance
//! judge is `tests/test_solution_onboarding.py`.

pub mod actor;
pub mod cli;
pub mod config;
pub mod confirm;
pub mod journal;
pub mod messages;
pub mod persist;
pub mod plan;
