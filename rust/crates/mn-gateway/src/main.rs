//! The stable core binary: `mn-gateway serve --config CORE.json [--port N]`.

use std::process::ExitCode;

fn main() -> ExitCode {
    let args: Vec<String> = std::env::args().skip(1).collect();
    mn_gateway::serve::run(&args)
}
