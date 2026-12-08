//! Govern scoped partner operations (issue #135): an isolated Rust-native
//! addon on the merged core contract. A scoped partner workspace for
//! managed rooms, assigned resources, displays, operational groups, staff
//! and incidents, including authorized display status, remote control and
//! reviewed local shift handoff — synthetic organizations and local device
//! adapters only; no physical control is ever activated.
//!
//! Operator actions stay separate from device pairing and display control:
//! every scoped action needs an active journaled partner grant whose
//! authority class (operator, pairing or physical) covers the action and
//! whose organization and room scope cover the target. Governance changes
//! need a reviewer credential from the solution configuration, a typed
//! confirmation and a fresh scrypt passphrase.
//!
//! The pure core (`workspace`) takes data and `now` as parameters;
//! `journal` is the G2 write primitive (flock + atomic rename + fsync);
//! `auth` is the terminal ceremony; `devices` is the local device adapter;
//! `cli`/`hosted` are the two adapters on the fixed addon contract. The
//! journal/scrypt/json primitives stay in-crate, sibling of
//! addon-verification, until a core-promotion gate (G2 review) moves them.

pub mod auth;
pub mod cli;
pub mod config;
pub mod devices;
pub mod hosted;
pub mod journal;
pub mod jsonfmt;
pub mod messages;
pub mod workspace;
