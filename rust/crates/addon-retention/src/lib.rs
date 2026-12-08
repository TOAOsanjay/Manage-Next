//! Data-retention block (issue #114): retention schedules, legal holds and
//! disposal over synthetic analytics, communications and financial records.
//!
//! The crate is self-contained on purpose: the write-block primitives it
//! needs (locked atomic journal writes, scrypt fresh authentication) live
//! here until the gate-G2 port promotes them into `mn-core`. Nothing outside
//! this crate depends on it; the acceptance judge is `tests/test_data_retention.py`.

pub mod actor;
pub mod cli;
pub mod config;
pub mod confirm;
pub mod journal;
pub mod messages;
pub mod persist;
pub mod plan;
pub mod store;
