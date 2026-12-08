//! Participation workflows addon (#138): pure core for the CLI parity binary
//! `mn-participation`. Mirrors `participation.py` exactly — the Python
//! acceptance suite (`tests/test_participation.py`) is the judge on both
//! backends. No IO in the pure modules: crypto, validation and journal
//! replay are data-in/data-out so cargo tests run with fixed fixtures.

pub mod cli;
pub mod config;
pub mod crypto;
pub mod delivery;
pub mod journal;
pub mod messages;
pub mod text;
