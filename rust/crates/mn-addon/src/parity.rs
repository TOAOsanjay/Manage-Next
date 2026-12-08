//! Parity launcher scaffold: the shape every block's workstation CLI shares
//! (`auditlog.serve_local` parity) — argparse-compatible argument parsing,
//! bilingual catalog selection, the tty password prompt, the loopback
//! Basic-auth gateway and the bind/ready/graceful-shutdown lifecycle.
//!
//! A block supplies only what is its own: the language variable, the block
//! catalog, the option spec, configuration loading and the request handler.
//! Keeping one scaffold means one launcher convention across families.

use std::collections::{HashMap, HashSet};
use std::path::PathBuf;
use std::process::ExitCode;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Arc;

use axum::body::Body;
use axum::response::Response;
use axum::Router;
use base64::Engine;
use mn_core::catalog::{self, Messages};
use mn_core::format::format_with;
use mn_core::query;
use mn_core::reply::Reply;
use mn_core::tty::read_password;
use subtle::ConstantTimeEq;

/// Which catalogs a block's launcher speaks.
pub struct Block {
    /// Environment variable selecting the language (`AUDITLOG_LANG`, …).
    pub lang_var: &'static str,
    /// Block catalog merged over the shared catalog (`analytics`); `None`
    /// means the block's copy lives in the shared catalog itself (audit).
    pub catalog: Option<&'static str>,
}

/// A loaded launcher: project root, merged bilingual catalogs, language.
pub struct Launcher {
    pub root: PathBuf,
    pub en: Messages,
    pub nl: Messages,
    pub lang: &'static str,
}

/// Operator-facing copy for the serve lifecycle.
pub struct Copy {
    /// `cli_bind`: cannot open the local port.
    pub bind: String,
    /// `cli_ready` template, formatted with `{url}`.
    pub ready: String,
    /// `cli_stopped`: printed after Ctrl+C.
    pub stopped: String,
}

/// The tty prompt's three messages.
pub struct Prompt {
    /// `cli_password`: the prompt written before echo is disabled.
    pub password: String,
    /// `cli_terminal`: no usable terminal.
    pub terminal: String,
    /// `cli_credentials`: unusable username or empty password.
    pub invalid: String,
}

impl Launcher {
    pub fn messages(&self) -> &Messages {
        if self.lang == "nl" {
            &self.nl
        } else {
            &self.en
        }
    }

    /// One owned catalog message.
    pub fn message(&self, key: &str) -> String {
        self.messages()[key].clone()
    }

    /// The ready-line URL suffix: `/` in English, `/?lang=nl` in Dutch
    /// (`page_link(lang)`).
    pub fn url_suffix(&self) -> &'static str {
        if self.lang == "nl" {
            "/?lang=nl"
        } else {
            "/"
        }
    }

    /// Owned serve copy, so the catalogs can move into the server state.
    pub fn copy(&self) -> Copy {
        Copy {
            bind: self.message("cli_bind"),
            ready: self.message("cli_ready"),
            stopped: self.message("cli_stopped"),
        }
    }

    /// Owned tty prompt messages, for the same reason as [`Self::copy`].
    pub fn prompt(&self) -> Prompt {
        Prompt {
            password: self.message("cli_password"),
            terminal: self.message("cli_terminal"),
            invalid: self.message("cli_credentials"),
        }
    }
}

/// Load the project root and both merged catalogs, then select the language.
/// `Err` is a terminal launcher exit whose message is already on stderr.
pub fn launcher(block: &Block) -> Result<Launcher, ExitCode> {
    let root = match catalog::project_root() {
        Ok(root) => root,
        Err(error) => {
            eprintln!("{error}");
            return Err(ExitCode::from(1));
        }
    };
    let load = |lang: &str| match block.catalog {
        Some(name) => catalog::load_block(&root, name, lang),
        None => catalog::load(&root, lang),
    };
    let en = match load("en") {
        Ok(messages) => messages,
        Err(error) => {
            eprintln!("{error}");
            return Err(ExitCode::from(1));
        }
    };
    let nl = match load("nl") {
        Ok(messages) => messages,
        Err(error) => {
            eprintln!("{error}");
            return Err(ExitCode::from(1));
        }
    };
    let lang = std::env::var(block.lang_var).unwrap_or_else(|_| "en".to_string());
    if lang != "en" && lang != "nl" {
        eprintln!("{}\n{}", en["cli_language"], nl["cli_language"]);
        return Err(ExitCode::from(2));
    }
    Ok(Launcher {
        root,
        en,
        nl,
        lang: if lang == "nl" { "nl" } else { "en" },
    })
}

/// One launcher option: `--name VALUE`, an optional value, or a `store_true`
/// flag. `-h`/`--help` is always present and always wins.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Kind {
    Required,
    Optional,
    Flag,
}

/// argparse parity surface: `allow_abbrev=False`, one `--` separator, negative
/// numbers count as positionals.
pub struct Spec {
    pub options: &'static [(&'static str, Kind)],
    /// Exact number of positionals the block accepts.
    pub positional: usize,
}

/// Parsed launcher arguments.
#[derive(Debug, PartialEq, Eq)]
pub struct Args {
    pub positional: Vec<String>,
    pub values: HashMap<&'static str, String>,
    pub flags: HashSet<&'static str>,
}

impl Args {
    /// One option's value, named without its leading dashes (`port`, `as-of`).
    pub fn value(&self, name: &str) -> Option<&str> {
        self.values
            .get(format!("--{name}").as_str())
            .map(String::as_str)
    }

    /// Whether a `store_true` flag was given, named without its dashes.
    pub fn flag(&self, name: &str) -> bool {
        self.flags.contains(format!("--{name}").as_str())
    }
}

#[derive(Debug, PartialEq, Eq)]
pub enum Parsed {
    Help,
    Error,
    Args(Args),
}

/// argparse treats a leading-dash token that looks numeric as a positional.
pub fn is_negative_number(value: &str) -> bool {
    let Some(rest) = value.strip_prefix('-') else {
        return false;
    };
    !rest.is_empty()
        && (rest.bytes().all(|b| b.is_ascii_digit())
            || (rest.contains('.') && rest.bytes().all(|b| b.is_ascii_digit() || b == b'.')))
}

fn option(spec: &Spec, name: &str) -> Option<(&'static str, Kind)> {
    spec.options.iter().find(|(long, _)| *long == name).copied()
}

/// Parse launcher arguments exactly like the Python `argparse` surface.
pub fn parse(spec: &Spec, argv: &[String]) -> Parsed {
    let mut positional: Vec<String> = Vec::new();
    let mut values: HashMap<&'static str, String> = HashMap::new();
    let mut flags: HashSet<&'static str> = HashSet::new();
    let mut positional_only = false;
    let mut iter = argv.iter();
    while let Some(arg) = iter.next() {
        if !positional_only {
            if arg == "-h" || arg == "--help" {
                return Parsed::Help;
            }
            if arg == "--" {
                positional_only = true;
                continue;
            }
            if let Some(long) = arg.strip_prefix("--") {
                let (name, inline) = match long.split_once('=') {
                    Some((name, value)) => (name, Some(value.to_string())),
                    None => (long, None),
                };
                let qualified = format!("--{name}");
                match option(spec, &qualified) {
                    Some((name, Kind::Flag)) => {
                        if inline.is_some() {
                            return Parsed::Error;
                        }
                        flags.insert(name);
                        continue;
                    }
                    Some((name, _)) => {
                        let value = match inline {
                            Some(value) => value,
                            None => match iter.next() {
                                Some(value)
                                    if !value.starts_with('-') || is_negative_number(value) =>
                                {
                                    value.clone()
                                }
                                _ => return Parsed::Error,
                            },
                        };
                        values.insert(name, value);
                        continue;
                    }
                    None => return Parsed::Error,
                }
            }
            if arg.starts_with('-') && !is_negative_number(arg) {
                return Parsed::Error;
            }
        }
        positional.push(arg.clone());
        if positional.len() > spec.positional {
            return Parsed::Error;
        }
    }
    if positional.len() != spec.positional {
        return Parsed::Error;
    }
    for (name, kind) in spec.options {
        if *kind == Kind::Required && !values.contains_key(name) {
            return Parsed::Error;
        }
    }
    Parsed::Args(Args {
        positional,
        values,
        flags,
    })
}

/// Test-only validation seam (sibling of the sanctioned `MN_FAULT_INJECT`
/// pattern): the acceptance harness validates a configuration through the real
/// binary without touching a terminal.
pub fn validate_only() -> bool {
    std::env::var("MN_VALIDATE_ONLY").as_deref() == Ok("1")
}

/// Prompt on the tty and validate the `user:password` pair. `Err` is a
/// terminal exit whose message is already on stderr.
pub fn credentials(prompt: &Prompt, user: &str) -> Result<Vec<u8>, ExitCode> {
    let password = match read_password(&prompt.password) {
        Ok(password) => password,
        Err(_) => {
            eprintln!("{}", prompt.terminal);
            return Err(ExitCode::from(2));
        }
    };
    if user.is_empty() || user.contains(':') || password.is_empty() {
        eprintln!("{}", prompt.invalid);
        return Err(ExitCode::from(2));
    }
    Ok(format!("{user}:{password}").into_bytes())
}

/// Bind loopback, print the ready line, serve until Ctrl+C (which prints
/// `copy.stopped`) or SIGTERM. Exit 1 on a bind failure, 0 otherwise.
pub fn serve(port: u16, app: Router, copy: &Copy, url_suffix: &str) -> ExitCode {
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
        let listener = match std::net::TcpListener::bind(("127.0.0.1", port)) {
            Ok(listener) => listener,
            Err(_) => {
                eprintln!("{}", copy.bind);
                return ExitCode::from(1);
            }
        };
        if listener.set_nonblocking(true).is_err() {
            eprintln!("{}", copy.bind);
            return ExitCode::from(1);
        }
        let listener = match tokio::net::TcpListener::from_std(listener) {
            Ok(listener) => listener,
            Err(_) => {
                eprintln!("{}", copy.bind);
                return ExitCode::from(1);
            }
        };
        let local = listener.local_addr().expect("bound listener address");
        let url = format!("http://127.0.0.1:{}{url_suffix}", local.port());
        println!(
            "{}",
            format_with(&copy.ready, &[("url", &url)]).unwrap_or_else(|_| copy.ready.clone())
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
                    println!("{}", copy.stopped);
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
pub fn basic_auth_matches(authorization: &str, expected: &[u8]) -> bool {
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
/// (`parse_qs` without `keep_blank_values`, like `local_login`).
pub fn challenge_language(query_string: &str) -> &'static str {
    if query::get(&query::parse_qs(query_string, false), "lang")
        .is_some_and(|values| values == ["nl"])
    {
        "nl"
    } else {
        "en"
    }
}

/// Turn a contract `Reply` into an axum response. axum computes the exact
/// `Content-Length` itself, so the contract value is not re-sent.
pub fn to_response(reply: Reply) -> Response {
    let mut builder = Response::builder().status(reply.status.code());
    for (name, value) in reply.headers() {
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
    use super::{
        basic_auth_matches, challenge_language, is_negative_number, parse, Kind, Parsed, Spec,
    };
    use base64::Engine;

    static LAUNCHER: Spec = Spec {
        options: &[("--user", Kind::Required), ("--port", Kind::Optional)],
        positional: 1,
    };
    static REPORT: Spec = Spec {
        options: &[
            ("--as-of", Kind::Optional),
            ("--scheduled", Kind::Flag),
            ("--deliver", Kind::Flag),
        ],
        positional: 1,
    };

    fn args(values: &[&str]) -> Vec<String> {
        values.iter().map(|value| value.to_string()).collect()
    }

    #[test]
    fn parses_the_launcher_surface() {
        match parse(
            &LAUNCHER,
            &args(&["solution.json", "--user", "reader", "--port", "0"]),
        ) {
            Parsed::Args(parsed) => {
                assert_eq!(parsed.positional, ["solution.json"]);
                assert_eq!(parsed.value("user"), Some("reader"));
                assert_eq!(parsed.value("port"), Some("0"));
            }
            other => panic!("expected parse, got {other:?}"),
        }
        match parse(&LAUNCHER, &args(&["solution.json", "--user=reader"])) {
            Parsed::Args(parsed) => assert_eq!(parsed.value("port"), None),
            other => panic!("expected inline form, got {other:?}"),
        }
    }

    #[test]
    fn parses_flags_and_optional_values() {
        match parse(
            &REPORT,
            &args(&[
                "report.json",
                "--as-of",
                "2026-07-07",
                "--scheduled",
                "--deliver",
            ]),
        ) {
            Parsed::Args(parsed) => {
                assert_eq!(parsed.value("as-of"), Some("2026-07-07"));
                assert!(parsed.flag("scheduled"));
                assert!(parsed.flag("deliver"));
            }
            other => panic!("expected parse, got {other:?}"),
        }
        match parse(&REPORT, &args(&["report.json"])) {
            Parsed::Args(parsed) => {
                assert_eq!(parsed.value("as-of"), None);
                assert!(!parsed.flag("scheduled"));
            }
            other => panic!("expected parse, got {other:?}"),
        }
        match parse(
            &REPORT,
            &args(&["report.json", "--as-of=2026-07-07", "--deliver"]),
        ) {
            Parsed::Args(parsed) => {
                assert_eq!(parsed.value("as-of"), Some("2026-07-07"));
                assert!(parsed.flag("deliver"));
            }
            other => panic!("expected parse, got {other:?}"),
        }
    }

    #[test]
    fn help_wins_and_errors_exit_two() {
        assert_eq!(parse(&LAUNCHER, &args(&["--help"])), Parsed::Help);
        assert_eq!(parse(&LAUNCHER, &args(&["-h", "--unknown"])), Parsed::Help);
        assert_eq!(parse(&REPORT, &args(&["r.json", "-h"])), Parsed::Help);
        for (spec, bad) in [
            (&LAUNCHER, vec![]),
            (&LAUNCHER, vec!["--unknown"]),
            (&LAUNCHER, vec!["a.json", "--user", "reader", "--extra"]),
            (&LAUNCHER, vec!["--user", "reader"]),
            (&LAUNCHER, vec!["a.json", "b.json", "--user", "reader"]),
            (&LAUNCHER, vec!["a.json", "--user"]),
            (&LAUNCHER, vec!["a.json", "--us", "reader"]),
            (
                &LAUNCHER,
                vec!["a.json", "--user", "reader", "--port", "abc", "--port"],
            ),
            (&REPORT, vec![]),
            (&REPORT, vec!["a.json", "b.json"]),
            (&REPORT, vec!["a.json", "--as-of"]),
            (&REPORT, vec!["a.json", "--as-of", "--deliver"]),
            (&REPORT, vec!["a.json", "--scheduled=yes"]),
            (&REPORT, vec!["a.json", "--sched"]),
            (&REPORT, vec!["a.json", "-x"]),
        ] {
            assert_eq!(parse(spec, &args(&bad)), Parsed::Error, "accepted {bad:?}");
        }
    }

    #[test]
    fn separator_and_negative_numbers_match_argparse() {
        // After `--` a dash token is a positional, not an unknown option.
        assert_eq!(parse(&REPORT, &args(&["-x"])), Parsed::Error);
        match parse(&REPORT, &args(&["--", "-x"])) {
            Parsed::Args(parsed) => {
                assert_eq!(parsed.positional, ["-x"]);
                assert!(!parsed.flag("deliver"));
            }
            other => panic!("expected positionals after --, got {other:?}"),
        }
        assert!(is_negative_number("-1"));
        assert!(is_negative_number("-1.5"));
        assert!(!is_negative_number("-x"));
        match parse(&LAUNCHER, &args(&["-1", "--user", "reader"])) {
            Parsed::Args(parsed) => assert_eq!(parsed.positional, ["-1"]),
            other => panic!("negative number should be a positional, got {other:?}"),
        }
        match parse(
            &LAUNCHER,
            &args(&["a.json", "--user", "reader", "--port", "-1"]),
        ) {
            Parsed::Args(parsed) => assert_eq!(parsed.value("port"), Some("-1")),
            other => panic!("negative port should be accepted as a value, got {other:?}"),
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
        assert!(basic_auth_matches(
            &format!(
                "basic {}",
                base64::engine::general_purpose::STANDARD.encode("reader:synthetic-only")
            ),
            &expected
        ));
        assert!(!basic_auth_matches(&header("reader:wrong"), &expected));
        assert!(!basic_auth_matches(
            &header("outsider:synthetic-only"),
            &expected
        ));
        assert!(!basic_auth_matches("", &expected));
        assert!(!basic_auth_matches("Bearer abc", &expected));
        assert!(!basic_auth_matches("Basic !!!invalid!!!", &expected));
        // Truncated base64 is refused, like Python validate=True (Incorrect padding).
        assert!(!basic_auth_matches(
            "Basic cmVhZGVyOnN5bnRoZXRpYy1vbmx",
            &expected
        ));
    }

    #[test]
    fn challenge_language_follows_local_login() {
        assert_eq!(challenge_language("lang=nl"), "nl");
        assert_eq!(challenge_language(""), "en");
        assert_eq!(challenge_language("lang=en"), "en");
        assert_eq!(challenge_language("lang="), "en");
        assert_eq!(challenge_language("lang=nl&lang=en"), "en");
        assert_eq!(challenge_language("outcome=failed&lang=nl"), "nl");
    }
}
