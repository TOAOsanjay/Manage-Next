//! CLI and loopback gateway: `mn-audit-producers CONFIG --user NAME
//! [--port PORT]`, the same launcher contract as the audit block (exit
//! 0/1/2, bilingual CLI, private password prompt, constant-time Basic-auth
//! compare, catalog realm). The gateway owns authentication; the view trusts
//! only the identity the gateway injects, never browser-supplied headers.
//! Configuration is validated before bind (and before the password prompt)
//! and never reloaded at runtime.

use std::path::PathBuf;
use std::process::ExitCode;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Arc;

use axum::body::Body;
use axum::extract::{Request, State};
use axum::response::Response;
use axum::routing::any;
use axum::Router;
use base64::Engine;
use mn_core::catalog::Messages;
use mn_core::escape::html_escape;
use mn_core::format::format_with;
use mn_core::reply::Reply;
use mn_core::tty::read_password;
use subtle::ConstantTimeEq;

use crate::config;
use crate::connect;
use crate::messages;
use crate::view::{self, Context, Request as ViewRequest};

struct AppState {
    solution: config::ProducerSolution,
    producer_ids: Vec<String>,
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
            || (rest.contains('.') && rest.bytes().all(|b| b == b'.' || b.is_ascii_digit())))
}

/// argparse parity for the three-argument surface: one positional config,
/// required `--user`, `--port` (default 8080), `-h/--help`, no abbreviations.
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
    let Some(config) = config else {
        return Parse::Error;
    };
    let Some(user) = user else {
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

/// Launcher entry point; exit codes 0/1/2 exactly like the audit launcher.
pub fn run(args: &[String]) -> ExitCode {
    let (root, en, nl) = match messages::load_pair() {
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

    // Activation gate: named audit ownership and an approved producer
    // contract reference per producer are validated here, before any
    // credential prompt or bind.
    let solution = match config::load(&args.config) {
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

    // Test-only validation seam (the harness pattern): validate without
    // touching any terminal.
    if std::env::var("MN_VALIDATE_ONLY").as_deref() == Ok("1") {
        return ExitCode::SUCCESS;
    }

    let password = match read_password(&messages["cli_password"]) {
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

    // Owned copies: the catalogs move into the server state below.
    let cli_bind = messages["cli_bind"].clone();
    let cli_ready_template = messages["cli_ready"].clone();
    let cli_stopped = messages["cli_stopped"].clone();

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
        let producer_ids: Vec<String> = solution
            .producers
            .iter()
            .map(|producer| producer.id.clone())
            .collect();
        let state = Arc::new(AppState {
            name: html_escape(&solution.name),
            solution,
            producer_ids,
            template,
            en,
            nl,
            expected: format!("{}:{}", args.user, password).into_bytes(),
            user: args.user,
        });
        let app = Router::new().fallback(any(handle)).with_state(state);
        let suffix = if lang == "nl" { "/?lang=nl" } else { "/" };
        let url = format!("http://127.0.0.1:{}{suffix}", local.port());
        println!(
            "{}",
            format_with(&cli_ready_template, &[("url", &url)])
                .unwrap_or_else(|_| cli_ready_template.clone())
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

/// Gateway check: Basic scheme, strict base64, constant-time compare.
/// Browser-supplied identity headers never participate in this decision.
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

/// Language of the 401 challenge: `lang=nl` alone selects Dutch
/// (parse_qs without keep_blank_values, like the audit launcher).
pub(crate) fn challenge_language(query_string: &str) -> &'static str {
    if mn_core::query::get(&mn_core::query::parse_qs(query_string, false), "lang")
        .is_some_and(|values| values == ["nl"])
    {
        "nl"
    } else {
        "en"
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

    let authenticated = basic_auth_matches(&authorization, &state.expected);
    if !authenticated {
        let lang = challenge_language(&query_string);
        let messages = if lang == "nl" { &state.nl } else { &state.en };
        let reply = Reply::new(
            mn_core::reply::Status::Unauthorized,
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
        producers: &state.producer_ids,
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
    let producers = state.solution.producers.clone();
    let reply = view::respond(view_request, context, move || connect::connect(&producers));
    to_response(reply)
}

pub(crate) fn to_response(reply: Reply) -> Response {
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

#[cfg(test)]
mod tests {
    use super::{basic_auth_matches, challenge_language, is_negative_number, parse_args, Parse};
    use base64::Engine;

    fn args(values: &[&str]) -> Vec<String> {
        values.iter().map(|value| value.to_string()).collect()
    }

    #[test]
    fn parses_the_contract_surface() {
        match parse_args(&args(&[
            "producers.json",
            "--user",
            "reader",
            "--port",
            "0",
        ])) {
            Parse::Ok(parsed) => {
                assert_eq!(parsed.config.to_str().unwrap(), "producers.json");
                assert_eq!(parsed.user, "reader");
                assert_eq!(parsed.port, 0);
            }
            _ => panic!("expected parse"),
        }
        match parse_args(&args(&["producers.json", "--user=reader"])) {
            Parse::Ok(parsed) => assert_eq!(parsed.port, 8080),
            _ => panic!("expected default port"),
        }
        assert!(matches!(parse_args(&args(&["--help"])), Parse::Help));
        assert!(matches!(
            parse_args(&args(&["-1", "--user", "r"])),
            Parse::Ok(_)
        ));
        assert!(is_negative_number("-1.5"));
        for bad in [
            vec![],
            vec!["--unknown"],
            vec!["a.json", "b.json", "--user", "reader"],
            vec!["a.json", "--user"],
            vec!["a.json", "--user", "reader", "--port", "65536"],
            vec!["a.json", "--user", "reader", "--port", "-1"],
            vec!["a.json", "--us", "reader"],
        ] {
            assert!(
                matches!(parse_args(&args(&bad)), Parse::Error),
                "accepted {bad:?}"
            );
        }
    }

    #[test]
    fn gateway_accepts_only_the_exact_credentials() {
        let expected = b"reader:synthetic-only".to_vec();
        let header = |user_pass: &str| {
            format!(
                "Basic {}",
                base64::engine::general_purpose::STANDARD.encode(user_pass)
            )
        };
        assert!(basic_auth_matches(
            &header("reader:synthetic-only"),
            &expected
        ));
        assert!(!basic_auth_matches(&header("reader:wrong"), &expected));
        assert!(!basic_auth_matches(
            &header("outsider:synthetic-only"),
            &expected
        ));
        assert!(!basic_auth_matches("Bearer abc", &expected));
        assert!(!basic_auth_matches("Basic !!!invalid!!!", &expected));
        assert_eq!(challenge_language("lang=nl"), "nl");
        assert_eq!(challenge_language("lang="), "en");
        assert_eq!(challenge_language("outcome=failed&lang=nl"), "nl");
    }
}
