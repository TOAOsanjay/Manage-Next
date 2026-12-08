//! Scoped analytics addon: the pure cores behind `reporting.py`,
//! `audience_analytics.py` and `analytics.py`.
//!
//! Every core is data in, data out — no filesystem, no clock, no sockets — so
//! cargo tests run with fixed exports, fixed dates and fixed catalog bytes.
//! The adapters in this crate add exactly the IO the Python block has.
//!
//! The report CLI of this family is the merged `addon-reports` crate
//! (`mn-reports`); this addon owns the interactive analytics page only.

pub mod aggregate;
pub mod cli;
pub mod config;
pub mod export;
pub mod hosted;
pub mod service;
pub mod view;

pub use aggregate::{Metric, Policy};
pub use export::{Source, State};
