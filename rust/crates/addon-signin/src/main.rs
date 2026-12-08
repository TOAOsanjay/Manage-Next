//! Sign-in ceremonies addon binary: `mn-signin …`.
//!
//! Default form is the ceremony launcher (`CONFIG [--port PORT]`); the
//! maintenance and synthetic-client subcommands share the same grammar;
//! `serve --config … --port …` is the hosted mode spawned by the core.

use std::process::ExitCode;

fn main() -> ExitCode {
    let args: Vec<String> = std::env::args().skip(1).collect();
    if args.first().map(String::as_str) == Some("serve") {
        addon_signin::hosted::run(&args[1..])
    } else {
        addon_signin::cli::run(&args)
    }
}
