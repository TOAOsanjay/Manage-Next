//! Data-retention CLI block: `mn-retention PROJECT list|show|preview|dispose`.
//!
//! Isolated Rust-native addon for issue #114 (apply approved data retention).
//! CLI-only like `upload_recovery.py`: destructive lifecycle operations run
//! behind a typed confirmation and fresh passphrase authentication.

use std::process::ExitCode;

fn main() -> ExitCode {
    let args: Vec<String> = std::env::args().skip(1).collect();
    addon_retention::cli::run(&args)
}
