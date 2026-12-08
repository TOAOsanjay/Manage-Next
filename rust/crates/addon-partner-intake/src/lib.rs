//! Partner content intake addon (#136): a scoped partner ingestion workspace
//! on the merged Rust core contract. Device pairing and lifecycle, source
//! allowlists, protected single-use or revocable submission capabilities,
//! duplicate- and capacity-bounded content intake, operational status and a
//! reversible rental state, plus preparation, worker processing, rejection
//! notices and disposal — synthetic organizations, local adapters only.
//!
//! The pure core (`config`, `intake`) takes data and `now` as parameters;
//! `journal` is the crash-consistent write primitive (flock + expected-length
//! conflict check + fsync + atomic rename); `storage` is the local
//! content-addressed storage adapter; `auth` owns the scrypt confirmation and
//! terminal ceremony; `cli`/`hosted` are the two adapters on the fixed addon
//! contract. The Python acceptance suite is the judge:
//! `python3 tests/harness.py discover -s tests -p test_partner_intake.py`.

pub mod auth;
pub mod cli;
pub mod config;
pub mod hosted;
pub mod intake;
pub mod journal;
pub mod jsonfmt;
pub mod messages;
pub mod storage;
