//! Solution-onboarding CLI block:
//! `mn-onboarding PROJECT list|show|next|advance|skip`.
//!
//! Isolated Rust-native addon for issue #139 (govern solution onboarding).
//! CLI-only like the retention block: sensitive completions and skips run
//! behind a typed confirmation and fresh passphrase authentication.

use std::process::ExitCode;

fn main() -> ExitCode {
    let args: Vec<String> = std::env::args().skip(1).collect();
    addon_onboarding::cli::run(&args)
}
