//! Isolated participation-workflows addon binary (#138, Phase 2): its own
//! failure domain on the shared addon contract — later families get their
//! own isolated binaries rather than extending the multi-call `mn`.

use std::process::ExitCode;

fn main() -> ExitCode {
    // Python `main()` sets umask(0o077): journaled and stored participant
    // content is private by default.
    unsafe { libc::umask(0o077) };
    let args: Vec<String> = std::env::args().skip(1).collect();
    addon_participation::cli::run(&args)
}
