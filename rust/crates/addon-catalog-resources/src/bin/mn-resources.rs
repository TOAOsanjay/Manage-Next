//! `mn-resources`: the platform-resources addon binary.
//!
//! `mn-resources CONFIG --user NAME [--port PORT]` is the standalone launcher
//! (loopback Basic-auth gateway, `serve_local` parity). `mn-resources serve
//! --config CONFIG --port PORT` is the hosted addon spawned by the core.

use std::process::ExitCode;

use addon_catalog_resources::adapter::{run_hosted, run_parity};
use addon_catalog_resources::resources::Server;

fn main() -> ExitCode {
    let args: Vec<String> = std::env::args().skip(1).collect();
    if args.first().map(String::as_str) == Some("serve") {
        run_hosted::<Server>(&args[1..])
    } else {
        run_parity::<Server>(&args)
    }
}
