//! Vulnerability-disclosure custody addon (#112): pure core for the CLI
//! parity binary `mn-disclosure`. Mirrors `disclosure.py` exactly — the
//! Python acceptance suite (`tests/test_disclosure.py`) is the judge on both
//! backends. No IO in the pure modules: crypto, validation and journal
//! replay are data-in/data-out so cargo tests run with fixed fixtures.

pub mod cli;
pub mod config;
pub mod crypto;
pub mod journal;
pub mod messages;
pub mod text;
