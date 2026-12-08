//! Hosted-mode adapter: `mn-signin serve --config … --port …`, spawned by
//! the mn-cluster host. The gateway owns operator authentication; this
//! adapter trusts the injected identity only behind the per-spawn host
//! token, and only for the operator-only `/state` route — the ceremony
//! routes authenticate through their own ceremonies and never trust
//! injected identity headers. The parity CLI launcher stays independent of
//! this mode.

use std::process::ExitCode;
use std::sync::Arc;

use axum::routing::any;
use mn_addon::hosted::health_routes;

use crate::config;
use crate::http::{self, HttpState};
use crate::messages;
use crate::service::Service;

pub fn run(args: &[String]) -> ExitCode {
    let (_root, en, nl) = match messages::load_pair() {
        Ok(loaded) => loaded,
        Err(error) => {
            eprintln!("{error}");
            return ExitCode::from(1);
        }
    };
    let lang = std::env::var(messages::LANG_VARIABLE).unwrap_or_else(|_| "en".to_string());
    if lang != "en" && lang != "nl" {
        eprintln!("{}\n{}", en["cli_language"], nl["cli_language"]);
        return ExitCode::from(2);
    }
    let messages = if lang == "nl" { &nl } else { &en };

    let serve_args = match mn_addon::hosted::parse_serve_args(args) {
        Ok(args) => args,
        Err(_) => {
            eprintln!("{}", messages["cli_arguments"]);
            return ExitCode::from(2);
        }
    };
    // Activation gate applies to the hosted mode as well: refused with
    // exit 2 before any bind.
    let config = match config::load(&serve_args.config) {
        Ok(config) => config,
        Err(_) => {
            eprintln!("{}", messages["cli_config"]);
            return ExitCode::from(2);
        }
    };
    let token = match mn_addon::hosted::host_token() {
        Ok(token) => token,
        Err(_) => {
            eprintln!("Hosted mode requires MN_HOST_TOKEN from the core.");
            return ExitCode::from(1);
        }
    };

    let state = Arc::new(HttpState {
        service: Arc::new(Service::new(config)),
        en,
        nl,
        token: Some(token),
    });
    // Readiness means the adapter can serve; an unavailable delivery
    // adapter or state store stays an honest per-request 503, exactly like
    // the parity contract.
    let readiness: Arc<dyn Fn() -> bool + Send + Sync> = Arc::new(|| true);
    let app = health_routes(readiness)
        .fallback(any(http::handle))
        .with_state(state);
    mn_addon::hosted::run_server(app, serve_args.port)
}
