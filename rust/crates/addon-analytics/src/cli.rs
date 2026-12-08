//! Parity launcher for the analytics block (`analytics.py`'s `serve_local`):
//! the launcher owns the loopback Basic-auth gateway, and the app trusts only
//! the identity the gateway injects — never a browser-supplied header.
//! Configuration is validated before bind and never reloaded at runtime.

use std::path::PathBuf;
use std::process::ExitCode;
use std::sync::Arc;

use axum::extract::{Request, State};
use axum::response::Response;
use axum::routing::any;
use axum::Router;
use mn_addon::parity::{self, challenge_language, to_response, Kind, Parsed, Spec};
use mn_core::format::format_with;
use mn_core::reply::{Reply, Status};

use crate::service::Service;
use crate::view::Request as ViewRequest;

/// `analytics.py`'s launcher surface: one positional configuration path,
/// required `--user`, `--port` (default 8080), `-h/--help`, no abbreviations.
static SPEC: Spec = Spec {
    options: &[("--user", Kind::Required), ("--port", Kind::Optional)],
    positional: 1,
};

const DEFAULT_PORT: u16 = 8080;

/// The block descriptor for the shared launcher scaffold.
pub const BLOCK: parity::Block = parity::Block {
    lang_var: "ANALYTICS_LANG",
    catalog: Some("analytics"),
};

struct AppState {
    service: Service,
    user: String,
    expected: Vec<u8>,
}

/// Launcher entry point; exit codes 0/1/2 exactly like `serve_local`.
pub fn run(argv: &[String]) -> ExitCode {
    let launcher = match parity::launcher(&BLOCK) {
        Ok(launcher) => launcher,
        Err(code) => return code,
    };
    // Owned copies: the catalogs move into the service below.
    let cli_arguments = launcher.message("cli_arguments");
    let cli_help = launcher.message("cli_help");
    let cli_config = launcher.message("cli_config");
    let prompt = launcher.prompt();
    let copy = launcher.copy();
    let suffix = launcher.url_suffix();
    let root = launcher.root.clone();

    let (config, user, port) = match parity::parse(&SPEC, argv) {
        Parsed::Args(args) => match port(&args) {
            Some(port) => (
                PathBuf::from(&args.positional[0]),
                args.value("user").expect("--user is required").to_string(),
                port,
            ),
            None => {
                eprintln!("{cli_arguments}");
                return ExitCode::from(2);
            }
        },
        Parsed::Help => {
            print!("{cli_help}");
            return ExitCode::SUCCESS;
        }
        Parsed::Error => {
            eprintln!("{cli_arguments}");
            return ExitCode::from(2);
        }
    };

    let service = match Service::load(&config, &root, launcher.en, launcher.nl) {
        Some(service) => service,
        None => {
            eprintln!(
                "{}",
                format_with(&cli_config, &[("version", "1")])
                    .unwrap_or_else(|_| cli_config.clone())
            );
            return ExitCode::from(2);
        }
    };

    // Test-only validation seam: the harness probe validates without touching
    // a terminal.
    if parity::validate_only() {
        return ExitCode::SUCCESS;
    }

    let expected = match parity::credentials(&prompt, &user) {
        Ok(expected) => expected,
        Err(code) => return code,
    };

    let app = Router::new()
        .fallback(any(handle))
        .with_state(Arc::new(AppState {
            service,
            user,
            expected,
        }));
    parity::serve(port, app, &copy, suffix)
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
        let messages = state.service.messages(lang);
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

    let reply = state.service.respond(ViewRequest {
        route: &path,
        query: &query_string,
        method: &method,
        remote_user: Some(&state.user),
    });
    to_response(reply)
}
