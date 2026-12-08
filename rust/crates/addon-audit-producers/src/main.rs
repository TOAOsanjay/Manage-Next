//! Audit producers addon binary: `mn-audit-producers …`.
//!
//! Default form is the parity launcher (`CONFIG --user NAME [--port PORT]`);
//! `serve --config … --port …` is the hosted mode spawned by the core.

use std::process::ExitCode;

fn main() -> ExitCode {
    let args: Vec<String> = std::env::args().skip(1).collect();
    if args.first().map(String::as_str) == Some("serve") {
        addon_audit_producers::hosted::run(&args[1..])
    } else {
        addon_audit_producers::cli::run(&args)
    }
}
