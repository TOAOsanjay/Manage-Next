//! Isolated addon binary: `mn-partner-intake <config> [change] [--reason TEXT]`
//! is the parity CLI (the acceptance judge); `mn-partner-intake serve --config
//! … --port …` is the hosted read-only mode behind the mn-gateway contract.

use std::process::ExitCode;

fn main() -> ExitCode {
    let args: Vec<String> = std::env::args().skip(1).collect();
    if args.first().map(String::as_str) == Some("serve") {
        addon_partner_intake::hosted::run(&args[1..])
    } else {
        addon_partner_intake::cli::run(&args)
    }
}
