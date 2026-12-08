//! Isolated addon binary: `mn-reports SOLUTION [--as-of YYYY-MM-DD]
//! [--scheduled] [--deliver]` — the parity CLI for the reporting and
//! delivery adapters family (the acceptance judge). CLI-only by design:
//! the block has no hosted HTTP surface, so there is no `serve` mode.

use std::process::ExitCode;

fn main() -> ExitCode {
    let args: Vec<String> = std::env::args().skip(1).collect();
    addon_reports::reports::run(&args)
}
