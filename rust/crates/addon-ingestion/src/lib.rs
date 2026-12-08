//! Protected scoped content ingestion addon (#132): the second write block on
//! the Rust core. Pure typed ingestion core (pairings, resumable bounded
//! uploads with intake quarantine, watched folders, approved imports and the
//! integration gate) plus journal (flock/atomic rename/fsync), scrypt
//! confirmation and terminal-ceremony primitives; these live in-crate, as in
//! `addon-verification`, until the gate-G2 promotion review moves them into
//! mn-core. The Python acceptance suite is the judge:
//! `MN_BACKEND=rust python3 tests/harness.py discover -s tests -p test_content_ingestion.py`.

pub mod auth;
pub mod cli;
pub mod config;
pub mod hosted;
pub mod ingest;
pub mod journal;
pub mod jsonfmt;
pub mod messages;
