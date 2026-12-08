//! Shared HTTP/CLI adapter for the family's two blocks. One `BlockServer`
//! trait captures the per-block config/template/messages and the pure
//! `handle` pipeline; the runners here provide the two entry points every
//! block ships:
//!
//! * `run_parity` — the standalone launcher (`serve_local` parity): loopback
//!   Basic-auth gateway, PTY password, bilingual CLI, exit codes 0/1/2. This
//!   is the block's own `__main__` equivalent and the config-validate seam.
//! * `run_hosted` — the hosted addon (`serve --config … --port …`): the core
//!   gateway authenticates and injects identity behind the per-spawn host
//!   token; the request-local password verifier arrives as a relayed verdict.
//!
//! The Python acceptance suite judges the hosted path (the harness forwarder
//! speaks the hosted protocol); the parity path is the production launcher.

use std::path::{Path, PathBuf};
use std::process::ExitCode;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Arc;

use axum::body::Body;
use axum::extract::{Request, State};
use axum::http::header;
use axum::response::Response;
use axum::routing::any;
use axum::Router;
use base64::Engine;
use mn_core::catalog::{self, Messages};
use mn_core::format::format_with;
use mn_core::query;
use mn_core::reply::{Reply, Status};
use mn_core::seams::{Faults, FAULT_HEADER, NO_VERIFIER_HEADER};
use subtle::ConstantTimeEq;

/// Header the harness forwarder uses to relay the verifier verdict.
pub const VERIFY_HEADER: &str = "x-mn-verify";

pub struct RequestContext<'a> {
    pub method: &'a str,
    pub path: &'a str,
    pub query: &'a str,
    pub remote_user: Option<&'a str>,
    pub content_type: Option<&'a str>,
    pub content_length: usize,
    pub body: &'a [u8],
    pub verifier: Option<&'a dyn Fn(&str) -> bool>,
    pub faults: Faults,
}

pub trait BlockServer: Send + Sync + 'static {
    const LANG_VAR: &'static str;
    const CATALOG_BLOCK: &'static str;
    fn new(root: &Path, config: &Path) -> Result<Self, String>
    where
        Self: Sized;
    fn handle(&self, ctx: &RequestContext) -> Reply;
}

pub fn to_response(reply: Reply) -> Response {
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

fn basic_auth_matches(authorization: &str, expected: &[u8]) -> bool {
    let (scheme, value) = authorization.split_once(' ').unwrap_or((authorization, ""));
    let supplied = if scheme.eq_ignore_ascii_case("basic") {
        base64::engine::general_purpose::STANDARD
            .decode(value)
            .unwrap_or_default()
    } else {
        Vec::new()
    };
    supplied.ct_eq(expected).into()
}

fn challenge_language(query_string: &str) -> &'static str {
    if query::get(&query::parse_qs(query_string, false), "lang")
        .is_some_and(|values| values == ["nl"])
    {
        "nl"
    } else {
        "en"
    }
}

struct Args {
    config: PathBuf,
    user: String,
    port: u16,
}

enum Parse {
    Ok(Args),
    Help,
    Error,
}

fn is_negative_number(value: &str) -> bool {
    let Some(rest) = value.strip_prefix('-') else {
        return false;
    };
    !rest.is_empty()
        && (rest.bytes().all(|b| b.is_ascii_digit())
            || (rest.contains('.') && rest.bytes().all(|b| b.is_ascii_digit() || b == b'.')))
}

/// argparse parity for `CONFIG --user NAME [--port PORT]` (no abbreviations).
fn parse_args(args: &[String]) -> Parse {
    let mut config: Option<String> = None;
    let mut user: Option<String> = None;
    let mut port: Option<String> = None;
    let mut positional_only = false;
    let mut iter = args.iter();
    while let Some(arg) = iter.next() {
        if !positional_only {
            match arg.as_str() {
                "-h" | "--help" => return Parse::Help,
                "--" => {
                    positional_only = true;
                    continue;
                }
                "--user" | "--port" => {
                    let Some(value) = iter.next() else {
                        return Parse::Error;
                    };
                    if value.starts_with('-') && !is_negative_number(value) {
                        return Parse::Error;
                    }
                    if arg == "--user" {
                        user = Some(value.clone());
                    } else {
                        port = Some(value.clone());
                    }
                    continue;
                }
                _ => {}
            }
            if let Some(rest) = arg.strip_prefix("--user=") {
                user = Some(rest.to_string());
                continue;
            }
            if let Some(rest) = arg.strip_prefix("--port=") {
                port = Some(rest.to_string());
                continue;
            }
            if arg.starts_with('-') && !is_negative_number(arg) {
                return Parse::Error;
            }
        }
        if config.is_some() {
            return Parse::Error;
        }
        config = Some(arg.clone());
    }
    let (Some(config), Some(user)) = (config, user) else {
        return Parse::Error;
    };
    let port = match port {
        None => 8080,
        Some(text) => match text.trim().parse::<i64>() {
            Ok(value) if (0..=65535).contains(&value) => value as u16,
            _ => return Parse::Error,
        },
    };
    Parse::Ok(Args {
        config: PathBuf::from(config),
        user,
        port,
    })
}

struct ParityState<S> {
    server: S,
    en: Messages,
    nl: Messages,
    user: String,
    password: String,
    expected: Vec<u8>,
}

/// The standalone launcher (`serve_local` parity). Exit codes 0/1/2.
pub fn run_parity<S: BlockServer>(args: &[String]) -> ExitCode {
    let root = match catalog::project_root() {
        Ok(root) => root,
        Err(error) => {
            eprintln!("{error}");
            return ExitCode::from(1);
        }
    };
    let (en, nl) = match load_pair(&root, S::CATALOG_BLOCK) {
        Ok(pair) => pair,
        Err(error) => {
            eprintln!("{error}");
            return ExitCode::from(1);
        }
    };
    let lang = std::env::var(S::LANG_VAR).unwrap_or_else(|_| "en".to_string());
    if lang != "en" && lang != "nl" {
        eprintln!("{}\n{}", en["cli_language"], nl["cli_language"]);
        return ExitCode::from(2);
    }
    let messages = if lang == "nl" { &nl } else { &en };

    let args = match parse_args(args) {
        Parse::Ok(args) => args,
        Parse::Help => {
            print!("{}", messages["cli_help"]);
            return ExitCode::SUCCESS;
        }
        Parse::Error => {
            eprintln!("{}", messages["cli_arguments"]);
            return ExitCode::from(2);
        }
    };

    let server = match S::new(&root, &args.config) {
        Ok(server) => server,
        Err(_) => {
            eprintln!(
                "{}",
                format_with(&messages["cli_config"], &[("version", "1")])
                    .unwrap_or_else(|_| messages["cli_config"].clone())
            );
            return ExitCode::from(2);
        }
    };

    // Test-only validation seam: validate without touching any terminal.
    if std::env::var("MN_VALIDATE_ONLY").as_deref() == Ok("1") {
        return ExitCode::SUCCESS;
    }

    let password = match mn_core::tty::read_password(&messages["cli_password"]) {
        Ok(password) => password,
        Err(_) => {
            eprintln!("{}", messages["cli_terminal"]);
            return ExitCode::from(2);
        }
    };
    if args.user.is_empty() || args.user.contains(':') || password.is_empty() {
        eprintln!("{}", messages["cli_credentials"]);
        return ExitCode::from(2);
    }

    let cli_bind = messages["cli_bind"].clone();
    let cli_ready = messages["cli_ready"].clone();
    let cli_stopped = messages["cli_stopped"].clone();
    let expected = format!("{}:{}", args.user, password).into_bytes();
    let state = Arc::new(ParityState {
        server,
        en,
        nl,
        user: args.user,
        password,
        expected,
    });

    let runtime = match tokio::runtime::Builder::new_current_thread()
        .enable_all()
        .build()
    {
        Ok(runtime) => runtime,
        Err(error) => {
            eprintln!("Cannot start the runtime: {error}");
            return ExitCode::from(1);
        }
    };
    runtime.block_on(async move {
        let listener = match std::net::TcpListener::bind(("127.0.0.1", args.port)) {
            Ok(listener) => listener,
            Err(_) => {
                eprintln!("{}", cli_bind);
                return ExitCode::from(1);
            }
        };
        if listener.set_nonblocking(true).is_err() {
            eprintln!("{}", cli_bind);
            return ExitCode::from(1);
        }
        let listener = match tokio::net::TcpListener::from_std(listener) {
            Ok(listener) => listener,
            Err(_) => {
                eprintln!("{}", cli_bind);
                return ExitCode::from(1);
            }
        };
        let local = listener.local_addr().expect("bound listener address");
        let app = Router::new()
            .fallback(any(parity_handle::<S>))
            .with_state(state);
        let suffix = if lang == "nl" { "/?lang=nl" } else { "/" };
        let url = format!("http://127.0.0.1:{}{suffix}", local.port());
        println!(
            "{}",
            format_with(&cli_ready, &[("url", &url)]).unwrap_or_else(|_| cli_ready.clone())
        );
        let interrupted = Arc::new(AtomicBool::new(false));
        let flag = interrupted.clone();
        let shutdown = async move {
            let ctrl_c = tokio::signal::ctrl_c();
            let mut terminate =
                tokio::signal::unix::signal(tokio::signal::unix::SignalKind::terminate())
                    .expect("SIGTERM handler");
            tokio::select! {
                _ = ctrl_c => { flag.store(true, Ordering::SeqCst); }
                _ = terminate.recv() => {}
            }
        };
        match axum::serve(listener, app)
            .with_graceful_shutdown(shutdown)
            .await
        {
            Ok(()) => {
                if interrupted.load(Ordering::SeqCst) {
                    println!("{}", cli_stopped);
                }
                ExitCode::SUCCESS
            }
            Err(error) => {
                eprintln!("Server error: {error}");
                ExitCode::from(1)
            }
        }
    })
}

async fn parity_handle<S: BlockServer>(
    State(state): State<Arc<ParityState<S>>>,
    request: Request,
) -> Response {
    let authorization = request
        .headers()
        .get(header::AUTHORIZATION)
        .and_then(|value| value.to_str().ok())
        .unwrap_or("")
        .to_owned();
    let query_string = request.uri().query().unwrap_or("").to_owned();
    if !basic_auth_matches(&authorization, &state.expected) {
        let lang = challenge_language(&query_string);
        let messages = if lang == "nl" { &state.nl } else { &state.en };
        return to_response(
            Reply::new(
                Status::Unauthorized,
                "text/plain",
                messages["sign_in"].clone(),
            )
            .with_header(
                "WWW-Authenticate",
                format!("Basic realm=\"{}\", charset=\"UTF-8\"", messages["realm"]),
            ),
        );
    }
    let (parts, body) = request.into_parts();
    let body = axum::body::to_bytes(body, 64 * 1024)
        .await
        .unwrap_or_default();
    let method = parts.method.as_str().to_owned();
    let path = parts.uri.path().to_owned();
    let query = parts.uri.query().unwrap_or("").to_owned();
    let content_type = parts
        .headers
        .get(header::CONTENT_TYPE)
        .and_then(|v| v.to_str().ok())
        .map(str::to_owned);
    let content_length = body.len();
    let faults = Faults::from_header(
        parts
            .headers
            .get(FAULT_HEADER)
            .and_then(|v| v.to_str().ok()),
    );
    let no_verifier = Faults::no_verifier(
        parts
            .headers
            .get(NO_VERIFIER_HEADER)
            .and_then(|v| v.to_str().ok()),
    );
    let password = state.password.clone();
    let verifier = |candidate: &str| bool::from(candidate.as_bytes().ct_eq(password.as_bytes()));
    let ctx = RequestContext {
        method: &method,
        path: &path,
        query: &query,
        remote_user: Some(&state.user),
        content_type: content_type.as_deref(),
        content_length,
        body: &body,
        verifier: if no_verifier { None } else { Some(&verifier) },
        faults,
    };
    to_response(state.server.handle(&ctx))
}

struct HostedState<S> {
    server: S,
    en: Messages,
    nl: Messages,
    token: String,
}

/// The hosted addon entry point (`serve --config … --port …`).
pub fn run_hosted<S: BlockServer>(args: &[String]) -> ExitCode {
    let root = match catalog::project_root() {
        Ok(root) => root,
        Err(error) => {
            eprintln!("{error}");
            return ExitCode::from(1);
        }
    };
    let (en, nl) = match load_pair(&root, S::CATALOG_BLOCK) {
        Ok(pair) => pair,
        Err(error) => {
            eprintln!("{error}");
            return ExitCode::from(1);
        }
    };
    let lang = std::env::var(S::LANG_VAR).unwrap_or_else(|_| "en".to_string());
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
    let server = match S::new(&root, &serve_args.config) {
        Ok(server) => server,
        Err(_) => {
            eprintln!(
                "{}",
                format_with(&messages["cli_config"], &[("version", "1")])
                    .unwrap_or_else(|_| messages["cli_config"].clone())
            );
            return ExitCode::from(2);
        }
    };
    // Test-only validation seam (the harness probes config without binding).
    if std::env::var("MN_VALIDATE_ONLY").as_deref() == Ok("1") {
        return ExitCode::SUCCESS;
    }
    let token = match mn_addon::hosted::host_token() {
        Ok(token) => token,
        Err(_) => {
            eprintln!("Hosted mode requires MN_HOST_TOKEN from the core.");
            return ExitCode::from(1);
        }
    };
    let state = Arc::new(HostedState {
        server,
        en,
        nl,
        token,
    });
    let readiness: Arc<dyn Fn() -> bool + Send + Sync> = Arc::new(|| true);
    let app = mn_addon::hosted::health_routes(readiness)
        .fallback(any(hosted_handle::<S>))
        .with_state(state);
    mn_addon::hosted::run_server(app, serve_args.port)
}

async fn hosted_handle<S: BlockServer>(
    State(state): State<Arc<HostedState<S>>>,
    request: Request,
) -> Response {
    let query_string = request.uri().query().unwrap_or("").to_owned();
    // Host-token gate first (constant time); a bad token is a 401.
    let token = request
        .headers()
        .get(mn_addon::hosted::HOST_TOKEN_HEADER)
        .and_then(|value| value.to_str().ok())
        .unwrap_or("");
    if !bool::from(token.as_bytes().ct_eq(state.token.as_bytes())) {
        let lang = challenge_language(&query_string);
        let messages = if lang == "nl" { &state.nl } else { &state.en };
        return to_response(Reply::new(
            Status::Unauthorized,
            "text/plain",
            messages["sign_in"].clone(),
        ));
    }
    // Identity is optional here: a missing injected user yields the block's
    // own 403 (Python parity), not a gateway 401 — the core gateway always
    // injects identity in a real deployment.
    let remote_user = request
        .headers()
        .get(mn_addon::hosted::REMOTE_USER_HEADER)
        .and_then(|value| value.to_str().ok())
        .filter(|value| !value.is_empty())
        .map(str::to_owned);

    let (parts, body) = request.into_parts();
    let body = axum::body::to_bytes(body, 64 * 1024)
        .await
        .unwrap_or_default();
    let method = parts.method.as_str().to_owned();
    let path = parts.uri.path().to_owned();
    let query = parts.uri.query().unwrap_or("").to_owned();
    let content_type = parts
        .headers
        .get(header::CONTENT_TYPE)
        .and_then(|v| v.to_str().ok())
        .map(str::to_owned);
    let content_length = parts
        .headers
        .get(header::CONTENT_LENGTH)
        .and_then(|v| v.to_str().ok())
        .and_then(|v| v.parse::<usize>().ok())
        .unwrap_or(body.len());
    let faults = Faults::from_header(
        parts
            .headers
            .get(FAULT_HEADER)
            .and_then(|v| v.to_str().ok()),
    );
    let verify_header = parts
        .headers
        .get(VERIFY_HEADER)
        .and_then(|v| v.to_str().ok())
        .unwrap_or("")
        .to_owned();
    let pass_verifier = |_: &str| true;
    let fail_verifier = |_: &str| false;
    let verifier: Option<&dyn Fn(&str) -> bool> = match verify_header.as_str() {
        "pass" => Some(&pass_verifier),
        "fail" => Some(&fail_verifier),
        _ => None,
    };
    let ctx = RequestContext {
        method: &method,
        path: &path,
        query: &query,
        remote_user: remote_user.as_deref(),
        content_type: content_type.as_deref(),
        content_length,
        body: &body,
        verifier,
        faults,
    };
    to_response(state.server.handle(&ctx))
}

fn load_pair(root: &Path, block: &str) -> Result<(Messages, Messages), catalog::CatalogError> {
    Ok((
        catalog::load_block(root, block, "en")?,
        catalog::load_block(root, block, "nl")?,
    ))
}
