//! Verification decisions and exceptions addon (#123): the first write block
//! on the Rust core. Pure typed register core plus journal (flock/atomic
//! rename/fsync), scrypt confirmation and terminal-ceremony primitives; these
//! live in-crate until a second write block earns their promotion to mn-core
//! (gate G2 review). The Python acceptance suite is the judge:
//! `MN_BACKEND=rust python3 tests/harness.py discover -s tests -p test_verification.py`.

pub mod auth;
pub mod cli;
pub mod config;
pub mod hosted;
pub mod journal;
pub mod jsonfmt;
pub mod messages;
pub mod register;
