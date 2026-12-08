//! Isolated disclosure-custody addon binary (#112, Phase 2): its own
//! failure domain on the shared addon contract — later families get their
//! own isolated binaries rather than extending the multi-call `mn`.

use std::process::ExitCode;

fn main() -> ExitCode {
    let args: Vec<String> = std::env::args().skip(1).collect();
    addon_disclosure::cli::run(&args)
}
