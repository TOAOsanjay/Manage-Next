//! Reporting and delivery adapters (the `mn-reports` binary): the periodic operational
//! report over validated, fully covered solution-local operation exports,
//! plus the optional solution-local messaging adapter. Mirrors the Python
//! judges `reports.py`, `reporting.py` and `messaging.py`; the unchanged
//! acceptance suite (`tests/test_reports.py`) stays the contract.
//!
//! CLI-only and synchronous by design: no HTTP surface, no async runtime,
//! no network stack — least privilege for a one-shot report.

pub mod delivery;
pub mod producer;
pub mod reports;
pub mod solution;
