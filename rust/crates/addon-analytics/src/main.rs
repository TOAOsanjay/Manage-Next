//! Scoped analytics addon binary: `mn-analytics …`.
//!
//! Default form is the parity launcher (`CONFIG --user NAME [--port PORT]`);
//! `serve --config … --port …` is the hosted mode spawned by the core.
//! CLI and loopback HTTP only: the block reads solution-local exports and
//! never contacts a live analytics service.

use std::process::ExitCode;

fn main() -> ExitCode {
    let args: Vec<String> = std::env::args().skip(1).collect();
    if args.first().map(String::as_str) == Some("serve") {
        addon_analytics::hosted::run(&args[1..])
    } else {
        addon_analytics::cli::run(&args)
    }
}
