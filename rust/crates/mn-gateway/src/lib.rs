//! Core runtime edge: identity/session ownership, addon routing with the
//! circuit breaker, honest absence states and the operator admin API. The
//! hosting core lives in mn-cluster; this crate composes it into the
//! `mn-gateway serve` loopback binary. Addons are out-of-process children —
//! the core never imports addon code.

pub mod breaker;
pub mod identity;
pub mod serve;
