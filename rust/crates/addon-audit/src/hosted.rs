//! Hosted-mode adapter: `mn audit serve --config … --port …`, spawned by the
//! mn-cluster host. The gateway owns authentication; this adapter trusts only
//! the injected identity behind the per-spawn host token. The parity CLI
//! (`mn audit CONFIG --user …`) is unchanged — the acceptance judge keeps
//! judging it.

use std::process::ExitCode;
use std::sync::Arc;

use axum::extract::State;
use axum::http::Request;
use axum::response::Response;
use axum::routing::any;
use mn_core::catalog::{self, Messages};
use mn_core::escape::html_escape;
use mn_core::format::format_with;
use mn_core::reply::{Reply, Status};
use mn_core::solution::{load_solution, Solution};

use mn_addon::parity::{challenge_language, to_response};

use crate::view::{self, Context, Request as ViewRequest};

struct HostedState {
    name: String,
    solution: Solution,
    template: String,
    en: Messages,
    nl: Messages,
    token: String,
}

pub fn run(args: &[String]) -> ExitCode {
    let root = match catalog::project_root() {
        Ok(root) => root,
        Err(error) => {
            eprintln!("{error}");
            return ExitCode::from(1);
        }
    };
    let en = match catalog::load(&root, "en") {
        Ok(messages) => messages,
        Err(error) => {
            eprintln!("{error}");
            return ExitCode::from(1);
        }
    };
    let nl = match catalog::load(&root, "nl") {
        Ok(messages) => messages,
        Err(error) => {
            eprintln!("{error}");
            return ExitCode::from(1);
        }
    };
    let lang = std::env::var("AUDITLOG_LANG").unwrap_or_else(|_| "en".to_string());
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
    let solution = match load_solution(&serve_args.config, "events") {
        Ok(solution) => solution,
        Err(_) => {
            eprintln!(
                "{}",
                format_with(&messages["cli_config"], &[("version", "1")])
                    .unwrap_or_else(|_| messages["cli_config"].clone())
            );
            return ExitCode::from(2);
        }
    };
    let template = match std::fs::read_to_string(root.join("auditlog.html")) {
        Ok(template) => template,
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

    let state = Arc::new(HostedState {
        name: html_escape(&solution.name),
        solution,
        template,
        en,
        nl,
        token,
    });
    // Readiness means the adapter can serve; a missing snapshot stays an
    // honest per-request 503, exactly like the parity contract.
    let readiness: Arc<dyn Fn() -> bool + Send + Sync> = Arc::new(|| true);
    let app = mn_addon::hosted::health_routes(readiness)
        .fallback(any(handle))
        .with_state(state);
    mn_addon::hosted::run_server(app, serve_args.port)
}

async fn handle(
    State(state): State<Arc<HostedState>>,
    request: Request<axum::body::Body>,
) -> Response {
    let method = request.method().as_str().to_owned();
    let path = request.uri().path().to_owned();
    let query_string = request.uri().query().unwrap_or("").to_owned();

    let user = match mn_addon::hosted::authenticate(request.headers(), &state.token) {
        Ok(user) => user,
        Err(_) => {
            let lang = challenge_language(&query_string);
            let messages = if lang == "nl" { &state.nl } else { &state.en };
            return to_response(Reply::new(
                Status::Unauthorized,
                "text/plain",
                messages["sign_in"].clone(),
            ));
        }
    };

    let context = Context {
        name: &state.name,
        readers: &state.solution.readers,
        template: &state.template,
        en: &state.en,
        nl: &state.nl,
    };
    let view_request = ViewRequest {
        route: &path,
        query: &query_string,
        method: &method,
        remote_user: Some(&user),
    };
    let source = state.solution.source.clone();
    let reply = view::respond(view_request, context, move || {
        std::fs::read(&source).map_err(|error| error.to_string())
    });
    to_response(reply)
}
