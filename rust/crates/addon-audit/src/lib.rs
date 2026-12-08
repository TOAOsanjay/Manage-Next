//! Pure audit-log core: snapshot validation, selection, ordering, grouping,
//! pagination and rendering. No IO, no clock: every input is data, so cargo
//! tests run with fixed snapshots and timestamps.

pub mod audit;
pub mod hosted;
pub mod snapshot;
pub mod view;

pub use snapshot::{Event, Snapshot};
