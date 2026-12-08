//! Sign-in and recovery ceremonies addon (#130): code issuance and
//! redemption, strong-factor sign-in (authenticator, recovery code,
//! passkey), second-factor challenges, scoped sign-in and account-to-scope
//! handoffs, signed role hints, one shared authentication rate limit, the
//! time-limited authentication state store, and the safe response for
//! retired sign-in links.
//!
//! The block owns the ceremony solution config v1 (named identity ownership
//! plus an approved policy and activation decision reference gate
//! activation), the flock/atomic state store that holds every time-limited
//! record, and the ceremony state machine as a pure typed core with an
//! injectable clock.
//!
//! Isolation: no dependency on any other addon crate; the launcher, state
//! store and crypto primitives are deliberately owned here (the addon
//! contract forbids cross-addon imports and this task may not extend the
//! shared core). Synthetic identities and local adapters only; nothing here
//! activates a production identity boundary.

pub mod cli;
pub mod config;
pub mod crypto;
pub mod delivery;
pub mod hosted;
pub mod http;
pub mod messages;
pub mod service;
pub mod store;
