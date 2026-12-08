//! Hosted mode: `mn-partners serve --config … --port …`, spawned by the
//! core. The gateway owns authentication; this adapter trusts only the
//! injected identity behind the per-spawn host token and serves the
//! read-only workspace view (text/plain, the same lines the CLI prints).
//! Changes stay on the parity CLI, where the terminal ceremony lives.

use std::process::ExitCode;
use std::sync::Arc;

use axum::body::Body;
use axum::extract::State;
use axum::http::Request;
use axum::response::Response;
use axum::routing::any;
use mn_core::catalog::Messages;
use mn_core::reply::{Reply, Status};

use crate::config::{self, Solution};
use crate::messages::message;
use crate::{auth, devices, journal, workspace};

struct HostedState {
    solution: Solution,
    en: Messages,
    nl: Messages,
    token: String,
}

pub fn run(args: &[String]) -> ExitCode {
    let root = match mn_core::catalog::project_root() {
        Ok(root) => root,
        Err(error) => {
            eprintln!("{error}");
            return ExitCode::from(1);
        }
    };
    let en = match crate::messages::load(&root, "en") {
        Ok(messages) => messages,
        Err(error) => {
            eprintln!("{error}");
            return ExitCode::from(1);
        }
    };
    let nl = match crate::messages::load(&root, "nl") {
        Ok(messages) => messages,
        Err(error) => {
            eprintln!("{error}");
            return ExitCode::from(1);
        }
    };
    let lang = match std::env::var("PARTNERS_LANG") {
        Ok(value) if value == "nl" => "nl",
        _ => "en",
    };
    let messages = if lang == "nl" { &nl } else { &en };
    let serve_args = match mn_addon::hosted::parse_serve_args(args) {
        Ok(args) => args,
        Err(_) => {
            eprintln!("{}", message(messages, "invalid_arguments"));
            return ExitCode::from(2);
        }
    };
    let solution = match config::load(&serve_args.config).and_then(config::check_policy) {
        Ok(solution) => solution,
        Err(_) => {
            eprintln!("{}", message(messages, "invalid_solution"));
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
        solution,
        en,
        nl,
        token,
    });
    // Readiness means the adapter can serve; a broken journal or adapter
    // stays an honest per-request 503, exactly like the CLI's refusal.
    let readiness: Arc<dyn Fn() -> bool + Send + Sync> = Arc::new(|| true);
    let app = mn_addon::hosted::health_routes(readiness)
        .fallback(any(handle))
        .with_state(state);
    mn_addon::hosted::run_server(app, serve_args.port)
}

fn to_response(reply: Reply) -> Response {
    let mut builder = Response::builder().status(reply.status.code());
    for (name, value) in reply.headers() {
        // axum computes the exact byte length itself.
        if name.eq_ignore_ascii_case("content-length") {
            continue;
        }
        builder = builder.header(name, value);
    }
    builder
        .body(Body::from(reply.body))
        .expect("valid response")
}

fn language(query_string: &str) -> &'static str {
    if mn_core::query::get(&mn_core::query::parse_qs(query_string, false), "lang")
        .is_some_and(|values| values == ["nl"])
    {
        "nl"
    } else {
        "en"
    }
}

async fn handle(State(state): State<Arc<HostedState>>, request: Request<Body>) -> Response {
    let method = request.method().clone();
    let path = request.uri().path().to_owned();
    let query_string = request.uri().query().unwrap_or("").to_owned();
    let lang = language(&query_string);
    let messages = if lang == "nl" { &state.nl } else { &state.en };

    let user = match mn_addon::hosted::authenticate(request.headers(), &state.token) {
        Ok(user) => user,
        Err(_) => {
            return to_response(Reply::new(
                Status::Unauthorized,
                "text/plain",
                message(messages, "sign_in").to_string(),
            ))
        }
    };
    if path != "/" || method != axum::http::Method::GET {
        return to_response(Reply::new(
            Status::NotFound,
            "text/plain",
            message(messages, "not_found").to_string(),
        ));
    }
    if !state.solution.readers.contains(&user) {
        return to_response(Reply::new(
            Status::Forbidden,
            "text/plain",
            message(messages, "denied").to_string(),
        ));
    }
    let unavailable = |key: &'static str| {
        to_response(Reply::new(
            Status::ServiceUnavailable,
            "text/plain",
            message(messages, key).to_string(),
        ))
    };
    let loaded = match journal::read(&state.solution) {
        Ok(loaded) => loaded,
        Err(_) => return unavailable("journal_unavailable"),
    };
    let workspace = match workspace::fold(&loaded.events) {
        Ok(workspace) => workspace,
        Err(_) => return unavailable("journal_unavailable"),
    };
    let devices = match devices::read(&state.solution.devices) {
        Ok(devices) => devices,
        Err(_) => return unavailable("devices_unavailable"),
    };
    let now = auth::now();
    let title = mn_core::format::format_with(
        message(messages, "title"),
        &[("name", &state.solution.name)],
    )
    .unwrap_or_default();
    let body = format!(
        "{}\n{}\n{}{}",
        title,
        message(messages, "boundary"),
        if workspace.units.is_empty() && workspace.grants.is_empty() && devices.is_empty() {
            format!("{}\n", message(messages, "empty"))
        } else {
            String::new()
        },
        workspace::render_body(messages, &workspace, &devices, &now)
    );
    to_response(Reply::new(Status::Ok, "text/plain", body))
}
