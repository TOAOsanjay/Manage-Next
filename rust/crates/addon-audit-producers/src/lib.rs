//! Audit producers addon (#127): connect approved synthetic audit producers
//! to one read-only inspection view.
//!
//! The block owns the producer solution config v1 (named audit ownership and
//! an approved producer contract reference per producer gate activation),
//! per-request all-or-nothing ingestion with source and estimate provenance,
//! connect-time retention boundaries, redaction to a fixed five-field
//! projection, and the audit UX grammar (filter, group, page, summary,
//! language switch) over the shared `auditlog.html` template data.
//!
//! Isolation: no dependency on any other addon crate; snapshot parsing and
//! launcher plumbing are deliberately owned here (the addon contract forbids
//! cross-addon imports and this task may not extend the shared core).

pub mod cli;
pub mod config;
pub mod connect;
pub mod hosted;
pub mod messages;
pub mod view;
