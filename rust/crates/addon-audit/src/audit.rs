//! CLI and HTTP adapter: `serve_local`, `local_login` and `create_app`
//! parity. The launcher owns the loopback Basic-auth gateway; the app trusts
//! only the identity the gateway injects, never browser-supplied headers.
//! Configuration is validated before bind and never reloaded at runtime.

use std::path::PathBuf;
use std::process::ExitCode;
use std::sync::Arc;

use axum::extract::{Request, State};
use axum::response::Response;
use axum::routing::any;
use axum::Router;
use mn_addon::parity::{self, challenge_language, to_response, Kind, Parsed, Spec};
use mn_core::catalog::Messages;
use mn_core::escape::html_escape;
use mn_core::format::format_with;
use mn_core::reply::{Reply, Status};
use mn_core::solution::{load_solution, Solution};

use crate::view::{self, Context, Request as ViewRequest};

/// `auditlog.py`'s launcher surface: one positional configuration path,
/// required `--user`, `--port` (default 8080), `-h/--help`, no abbreviations.
static SPEC: Spec = Spec {
    options: &[("--user", Kind::Required), ("--port", Kind::Optional)],
    positional: 1,
};

const DEFAULT_PORT: u16 = 8080;

struct AppState {
    solution: Solution,
    name: String,
    template: String,
    en: Messages,
    nl: Messages,
    user: String,
    expected: Vec<u8>,
}

struct Args {
    config: PathBuf,
    user: String,
    port: u16,
}

/// Launcher entry point; exit codes 0/1/2 exactly like `serve_local`.
pub fn run(args: &[String]) -> ExitCode {
    let launcher = match parity::launcher(&parity::Block {
        lang_var: "AUDITLOG_LANG",
        catalog: None,
    }) {
        Ok(launcher) => launcher,
        Err(code) => return code,
    };
    let messages = launcher.messages();

    let args = match parity::parse(&SPEC, args) {
        Parsed::Args(args) => match port(&args) {
            Some(port) => Args {
                config: PathBuf::from(&args.positional[0]),
                user: args.value("user").expect("--user is required").to_string(),
                port,
            },
            None => {
                eprintln!("{}", messages["cli_arguments"]);
                return ExitCode::from(2);
            }
        },
        Parsed::Help => {
            print!("{}", messages["cli_help"]);
            return ExitCode::SUCCESS;
        }
        Parsed::Error => {
            eprintln!("{}", messages["cli_arguments"]);
            return ExitCode::from(2);
        }
    };

    let solution = match load_solution(&args.config, "events") {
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
    let template = match std::fs::read_to_string(launcher.root.join("auditlog.html")) {
        Ok(template) => template,
        Err(_) => {
            eprintln!("{}", messages["cli_config"]);
            return ExitCode::from(2);
        }
    };

    // Test-only validation seam: the harness probe validates without touching
    // any terminal.
    if parity::validate_only() {
        return ExitCode::SUCCESS;
    }

    // Owned copies: the catalogs move into the server state below.
    let prompt = launcher.prompt();
    let copy = launcher.copy();
    let suffix = launcher.url_suffix();

    let expected = match parity::credentials(&prompt, &args.user) {
        Ok(expected) => expected,
        Err(code) => return code,
    };

    let state = Arc::new(AppState {
        name: html_escape(&solution.name),
        expected,
        solution,
        template,
        en: launcher.en,
        nl: launcher.nl,
        user: args.user,
    });
    let app = Router::new().fallback(any(handle)).with_state(state);
    parity::serve(args.port, app, &copy, suffix)
}

/// `--port` parity: an integer in 0..=65535, default 8080.
fn port(args: &parity::Args) -> Option<u16> {
    match args.value("port") {
        None => Some(DEFAULT_PORT),
        Some(text) => match text.trim().parse::<i64>() {
            Ok(value) if (0..=65535).contains(&value) => Some(value as u16),
            _ => None,
        },
    }
}

async fn handle(State(state): State<Arc<AppState>>, request: Request) -> Response {
    let method = request.method().as_str().to_owned();
    let path = request.uri().path().to_owned();
    let query_string = request.uri().query().unwrap_or("").to_owned();
    let authorization = request
        .headers()
        .get(axum::http::header::AUTHORIZATION)
        .and_then(|value| value.to_str().ok())
        .unwrap_or("")
        .to_owned();

    // Gateway: loopback Basic auth, constant-time compare, catalog realm.
    if !parity::basic_auth_matches(&authorization, &state.expected) {
        let lang = challenge_language(&query_string);
        let messages = if lang == "nl" { &state.nl } else { &state.en };
        let reply = Reply::new(
            Status::Unauthorized,
            "text/plain",
            messages["sign_in"].clone(),
        )
        .with_header(
            "WWW-Authenticate",
            format!("Basic realm=\"{}\", charset=\"UTF-8\"", messages["realm"]),
        );
        return to_response(reply);
    }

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
        remote_user: Some(&state.user),
    };
    let source = state.solution.source.clone();
    let reply = view::respond(view_request, context, move || {
        std::fs::read(&source).map_err(|error| error.to_string())
    });
    to_response(reply)
}
