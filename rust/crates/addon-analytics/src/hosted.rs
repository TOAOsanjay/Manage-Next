//! Hosted-mode adapter: `mn-analytics serve --config … --port …`,
//! spawned by the mn-cluster host. The gateway owns authentication; this
//! adapter trusts only the injected identity behind the per-spawn host token.
//!
//! Unlike the audit addon, a request whose token is valid but carries no
//! injected identity reaches the block, because the analytics contract answers
//! a missing reader with its own `403` (`analytics.py`:
//! `env.get("REMOTE_USER") not in readers`). The token gate is unchanged: no
//! valid host token, no block.

use std::process::ExitCode;
use std::sync::Arc;

use axum::extract::State;
use axum::http::Request;
use axum::response::Response;
use axum::routing::any;
use mn_addon::hosted::{self, HostedError};
use mn_addon::parity::{self, to_response};
use mn_core::format::format_with;
use mn_core::reply::{Reply, Status};

use crate::cli::BLOCK;
use crate::service::Service;
use crate::view::Request as ViewRequest;

struct HostedState {
    service: Service,
    token: String,
}

pub fn run(argv: &[String]) -> ExitCode {
    let launcher = match parity::launcher(&BLOCK) {
        Ok(launcher) => launcher,
        Err(code) => return code,
    };
    let messages = launcher.messages();

    let serve_args = match hosted::parse_serve_args(argv) {
        Ok(args) => args,
        Err(HostedError) => {
            eprintln!("{}", messages["cli_arguments"]);
            return ExitCode::from(2);
        }
    };
    let root = launcher.root.clone();
    let config_error = format_with(&messages["cli_config"], &[("version", "1")])
        .unwrap_or_else(|_| messages["cli_config"].clone());
    let service = match Service::load(&serve_args.config, &root, launcher.en, launcher.nl) {
        Some(service) => service,
        None => {
            eprintln!("{config_error}");
            return ExitCode::from(2);
        }
    };

    // Test-only validation seam: validate through the real binary without a
    // terminal and without a host.
    if parity::validate_only() {
        return ExitCode::SUCCESS;
    }

    let token = match hosted::host_token() {
        Ok(token) => token,
        Err(HostedError) => {
            eprintln!("Hosted mode requires MN_HOST_TOKEN from the core.");
            return ExitCode::from(1);
        }
    };

    let state = Arc::new(HostedState { service, token });
    // Readiness means the adapter can serve; a missing export stays an honest
    // per-request 503, exactly like the parity contract.
    let readiness: Arc<dyn Fn() -> bool + Send + Sync> = Arc::new(|| true);
    let app = hosted::health_routes(readiness)
        .fallback(any(handle))
        .with_state(state);
    hosted::run_server(app, serve_args.port)
}

async fn handle(
    State(state): State<Arc<HostedState>>,
    request: Request<axum::body::Body>,
) -> Response {
    let method = request.method().as_str().to_owned();
    let path = request.uri().path().to_owned();
    let query_string = request.uri().query().unwrap_or("").to_owned();

    let user = match hosted::authenticate_optional(request.headers(), &state.token) {
        Ok(user) => user,
        Err(HostedError) => {
            let lang = parity::challenge_language(&query_string);
            let messages = state.service.messages(lang);
            return to_response(Reply::new(
                Status::Unauthorized,
                "text/plain",
                messages["sign_in"].clone(),
            ));
        }
    };

    let reply = state.service.respond(ViewRequest {
        route: &path,
        query: &query_string,
        method: &method,
        remote_user: user.as_deref(),
    });
    to_response(reply)
}
