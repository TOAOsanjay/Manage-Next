//! Dedicated addon binary: `mn-factors …` (issue #107, Phase 2).
//! Parity CLI by default; `serve` selects the hosted contract.

use std::process::ExitCode;

fn main() -> ExitCode {
    let args: Vec<String> = std::env::args().skip(1).collect();
    if args.first().map(String::as_str) == Some("serve") {
        addon_factors::hosted::run(&args[1..])
    } else {
        addon_factors::factors::run(&args)
    }
}
