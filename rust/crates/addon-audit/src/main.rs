//! Multi-call addon binary: `mn <block> ...`.
//!
//! `hello` is the G0 loopback probe (axum/tokio + clean Ctrl+C shutdown);
//! `audit` is the first ported family (gate G1); `reports` is the reporting
//! and delivery adapters family (Phase 2). Later families get their own
//! isolated binaries on the same contract.

mod hello;

use std::process::ExitCode;

fn main() -> ExitCode {
    let args: Vec<String> = std::env::args().skip(1).collect();
    match args.first().map(String::as_str) {
        Some("hello") => hello::run(&args[1..]),
        Some("audit") => {
            if args.get(1).map(String::as_str) == Some("serve") {
                addon_audit::hosted::run(&args[2..])
            } else {
                addon_audit::audit::run(&args[1..])
            }
        }
        Some("reports") => addon_reports::reports::run(&args[1..]),
        Some(other) => {
            eprintln!("Unknown block: {other}. Known blocks: hello, audit, reports.");
            ExitCode::from(2)
        }
        None => {
            eprintln!("Usage: mn <block> [args]. Known blocks: hello, audit, reports.");
            ExitCode::from(2)
        }
    }
}
