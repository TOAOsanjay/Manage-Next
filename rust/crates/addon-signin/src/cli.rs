//! CLI launcher and maintenance subcommands:
//! `mn-signin CONFIG [--port PORT]` starts the loopback ceremony server
//! (the acceptance surface); `purge`, `state`, `consume`, `assert` and
//! `keygen` are the operator and synthetic-client subcommands. The
//! destructive maintenance paths (`purge`, `consume`) require the terminal
//! ceremony: a typed confirmation word from /dev/tty plus an operator
//! passphrase verified against the configuration's scrypt verifiers
//! (`local_auth.py` parity). Configuration is validated before any prompt
//! or bind and never reloaded at runtime. Exit codes 0/1/2.

use std::path::PathBuf;
use std::process::ExitCode;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Arc;

use axum::routing::any;
use axum::Router;
use mn_core::catalog::Messages;
use mn_core::format::format_with;

use crate::config::{self, Config};
use crate::crypto;
use crate::http::{self, HttpState};
use crate::messages;
use crate::service::Service;

struct Args {
    config: PathBuf,
    port: u16,
    command: Command,
}

enum Command {
    Serve,
    Purge,
    State,
    Consume { record: String },
    Assert { identity: String, challenge: String, keystore: Option<PathBuf> },
    Keygen { identity: String, keystore: Option<PathBuf>, seed_hex: Option<String> },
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

/// Strict argparse-parity surface: one positional config, an optional
/// subcommand with its own options, `--port` (default 8080), `-h/--help`,
/// no abbreviations.
fn parse_args(args: &[String]) -> Parse {
    let mut config: Option<String> = None;
    let mut port: Option<String> = None;
    let mut subcommand: Option<String> = None;
    let mut record: Option<String> = None;
    let mut identity: Option<String> = None;
    let mut challenge: Option<String> = None;
    let mut keystore: Option<String> = None;
    let mut seed_hex: Option<String> = None;
    let mut positional_only = false;
    let mut iter = args.iter();

    fn option_value<'a>(iter: &mut std::slice::Iter<'a, String>) -> Option<&'a String> {
        let value = iter.next()?;
        if value.starts_with('-') && !is_negative_number(value) {
            return None;
        }
        Some(value)
    }

    while let Some(arg) = iter.next() {
        if !positional_only {
            match arg.as_str() {
                "-h" | "--help" => return Parse::Help,
                "--" => {
                    positional_only = true;
                    continue;
                }
                "--port" => {
                    let Some(value) = option_value(&mut iter) else {
                        return Parse::Error;
                    };
                    port = Some(value.clone());
                    continue;
                }
                "--record" => {
                    let Some(value) = option_value(&mut iter) else {
                        return Parse::Error;
                    };
                    record = Some(value.clone());
                    continue;
                }
                "--identity" => {
                    let Some(value) = option_value(&mut iter) else {
                        return Parse::Error;
                    };
                    identity = Some(value.clone());
                    continue;
                }
                "--challenge" => {
                    let Some(value) = option_value(&mut iter) else {
                        return Parse::Error;
                    };
                    challenge = Some(value.clone());
                    continue;
                }
                "--keystore" => {
                    let Some(value) = option_value(&mut iter) else {
                        return Parse::Error;
                    };
                    keystore = Some(value.clone());
                    continue;
                }
                "--seed-hex" => {
                    let Some(value) = option_value(&mut iter) else {
                        return Parse::Error;
                    };
                    seed_hex = Some(value.clone());
                    continue;
                }
                _ => {}
            }
            if let Some(rest) = arg.strip_prefix("--port=") {
                port = Some(rest.to_string());
                continue;
            }
            if arg.starts_with('-') && !is_negative_number(arg) {
                return Parse::Error;
            }
        }
        if config.is_none() {
            config = Some(arg.clone());
        } else if subcommand.is_none() && !positional_only {
            match arg.as_str() {
                "purge" | "state" | "consume" | "assert" | "keygen" => {
                    subcommand = Some(arg.clone());
                }
                _ => return Parse::Error,
            }
        } else {
            return Parse::Error;
        }
    }
    let Some(config) = config else {
        return Parse::Error;
    };
    let port = match port {
        None => 8080,
        Some(text) => match text.trim().parse::<i64>() {
            Ok(value) if (0..=65535).contains(&value) => value as u16,
            _ => return Parse::Error,
        },
    };
    // Options only their subcommand accepts.
    let keystore_path = keystore.as_ref().map(PathBuf::from);
    let command = match subcommand.as_deref() {
        None => {
            if record.is_some() || identity.is_some() || challenge.is_some() || keystore.is_some() || seed_hex.is_some() {
                return Parse::Error;
            }
            Command::Serve
        }
        Some("purge") | Some("state") => {
            if record.is_some() || identity.is_some() || challenge.is_some() || keystore.is_some() || seed_hex.is_some() {
                return Parse::Error;
            }
            if subcommand.as_deref() == Some("purge") {
                Command::Purge
            } else {
                Command::State
            }
        }
        Some("consume") => {
            if identity.is_some() || challenge.is_some() || keystore.is_some() || seed_hex.is_some() {
                return Parse::Error;
            }
            let Some(record) = record.filter(|value| !value.is_empty()) else {
                return Parse::Error;
            };
            Command::Consume { record }
        }
        Some("assert") => {
            if record.is_some() || seed_hex.is_some() {
                return Parse::Error;
            }
            let (Some(identity), Some(challenge)) = (identity, challenge) else {
                return Parse::Error;
            };
            Command::Assert { identity, challenge, keystore: keystore_path }
        }
        Some("keygen") => {
            if record.is_some() || challenge.is_some() {
                return Parse::Error;
            }
            let Some(identity) = identity else {
                return Parse::Error;
            };
            Command::Keygen { identity, keystore: keystore_path, seed_hex }
        }
        Some(_) => return Parse::Error,
    };
    Parse::Ok(Args {
        config: PathBuf::from(config),
        port,
        command,
    })
}

/// Launcher entry point; exit codes 0/1/2 exactly like the audit launcher.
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

    // Activation gate: named identity ownership plus an approved policy
    // and activation decision reference are validated here, before any
    // credential prompt or bind.
    let config = match config::load(&args.config) {
        Ok(config) => config,
        Err(_) => {
            eprintln!(
                "{}",
                format_with(&messages["cli_config"], &[("version", "1")])
                    .unwrap_or_else(|_| messages["cli_config"].clone())
            );
            return ExitCode::from(2);
        }
    };

    // Test-only validation seam (the harness pattern): validate without
    // touching any terminal.
    if std::env::var("MN_VALIDATE_ONLY").as_deref() == Ok("1") {
        return ExitCode::SUCCESS;
    }

    match args.command {
        Command::Serve => serve(config, args.port, lang, en, nl),
        Command::Purge => purge(&config, messages),
        Command::State => state(&config),
        Command::Consume { record } => consume(&config, &record, messages),
        Command::Assert { identity, challenge, keystore } => {
            assert_passkey(&config, &identity, &challenge, keystore, messages)
        }
        Command::Keygen { identity, keystore, seed_hex } => {
            keygen(&config, &identity, keystore, seed_hex, messages)
        }
    }
}

fn serve(
    config: Config,
    port: u16,
    lang: String,
    en: Messages,
    nl: Messages,
) -> ExitCode {
    let messages = if lang == "nl" { &nl } else { &en };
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
        let listener = match std::net::TcpListener::bind(("127.0.0.1", port)) {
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
        let state = Arc::new(HttpState {
            service: Arc::new(Service::new(config)),
            en,
            nl,
            token: None,
        });
        let app = Router::new().fallback(any(http::handle)).with_state(state);
        // Arm the termination handlers BEFORE the ready line is printed: a
        // supervisor may signal the instant it sees the line, and the
        // contract promises exit 0, not a default signal death.
        let mut terminate =
            tokio::signal::unix::signal(tokio::signal::unix::SignalKind::terminate())
                .expect("SIGTERM handler");
        let interrupted = Arc::new(AtomicBool::new(false));
        let flag = interrupted.clone();
        let shutdown = async move {
            tokio::select! {
                _ = tokio::signal::ctrl_c() => { flag.store(true, Ordering::SeqCst); }
                _ = terminate.recv() => {}
            }
        };
        let url = format!("http://127.0.0.1:{}/", local.port());
        println!(
            "{}",
            format_with(&cli_ready_template, &[("url", &url)])
                .unwrap_or_else(|_| cli_ready_template.clone())
        );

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

/// Read one echoed line from the tty file, up to 256 bytes like Python's
/// `terminal.readline(256)` (`local_auth.py` parity).
fn read_confirm_line(tty: &mut std::fs::File) -> Result<String, ()> {
    use std::io::Read;
    let mut bytes: Vec<u8> = Vec::new();
    let mut chunk = [0u8; 1];
    while bytes.len() < 256 {
        match tty.read(&mut chunk) {
            Ok(0) => break,
            Ok(_) => {
                if chunk[0] == b'\n' {
                    break;
                }
                bytes.push(chunk[0]);
            }
            Err(error) if error.kind() == std::io::ErrorKind::Interrupted => continue,
            Err(_) => return Err(()),
        }
    }
    while bytes.last() == Some(&b'\r') {
        bytes.pop();
    }
    String::from_utf8(bytes).map_err(|_| ())
}

/// The maintenance fresh-authentication ceremony: typed confirmation word
/// from /dev/tty (echo on, prompt on stderr) plus an operator passphrase
/// (echo off) verified against every configured scrypt verifier in constant
/// time. `Ok(operator)` names the matched operator.
fn confirm_and_authenticate(config: &Config, messages: &Messages) -> Result<String, &'static str> {
    use std::io::Write;
    let confirm_word = messages["confirm_word"].clone();
    {
        let fd = rustix::fs::open(
            "/dev/tty",
            rustix::fs::OFlags::RDWR,
            rustix::fs::Mode::empty(),
        )
        .map_err(|_| "terminal_required")?;
        let mut tty = std::fs::File::from(fd);
        eprint!("{} ", messages["confirm_prompt"]);
        std::io::stderr().flush().ok();
        let line = read_confirm_line(&mut tty).map_err(|_| "terminal_required")?;
        if line != confirm_word {
            return Err("not_confirmed");
        }
    }
    let secret = mn_core::tty::read_password(&messages["operator_passphrase"])
        .map_err(|_| "terminal_required")?;
    if secret.is_empty() || secret.chars().count() > 1024 {
        return Err("auth_failed");
    }
    for (operator, credential) in &config.operators {
        if crypto::scrypt_matches(&secret, &credential.salt, &credential.verifier) {
            return Ok(operator.clone());
        }
    }
    Err("auth_failed")
}

fn refusal(messages: &Messages, key: &str) -> ExitCode {
    println!("{}", messages[key]);
    ExitCode::from(1)
}

/// Operation: purge expired authentication codes and rate-limit records.
fn purge(config: &Config, messages: &Messages) -> ExitCode {
    match confirm_and_authenticate(config, messages) {
        Ok(_) => {}
        Err(key) => return refusal(messages, key),
    }
    let service = Service::new(config.clone());
    match service.purge(crypto::now_epoch()) {
        Ok((codes, rates)) => {
            println!(
                "{}",
                format_with(
                    &messages["purge_result"],
                    &[("codes", &codes.to_string()), ("rates", &rates.to_string())]
                )
                .unwrap_or_else(|_| messages["purge_result"].clone())
            );
            ExitCode::SUCCESS
        }
        Err(_) => refusal(messages, "http_state"),
    }
}

/// Operation: read the time-limited authentication state (metadata only).
fn state(config: &Config) -> ExitCode {
    let lang = std::env::var(messages::LANG_VARIABLE).unwrap_or_else(|_| "en".to_string());
    let (_, en, nl) = messages::load_pair().expect("catalogs validated at startup");
    let catalog = if lang == "nl" { &nl } else { &en };
    let service = Service::new(config.clone());
    match service.state() {
        Ok(records) if records.is_empty() => {
            println!("{}", catalog["state_empty"]);
            ExitCode::SUCCESS
        }
        Ok(records) => {
            let value = serde_json::Value::Array(records);
            println!("{}", serde_json::to_string(&value).expect("serialization"));
            ExitCode::SUCCESS
        }
        Err(_) => {
            println!("{}", catalog["http_state"]);
            ExitCode::from(1)
        }
    }
}

/// Operation: consume one time-limited state record by id (fresh auth).
fn consume(config: &Config, record: &str, messages: &Messages) -> ExitCode {
    match confirm_and_authenticate(config, messages) {
        Ok(_) => {}
        Err(key) => return refusal(messages, key),
    }
    let service = Service::new(config.clone());
    match service.consume(record, crypto::now_epoch()) {
        Ok(true) => {
            println!(
                "{}",
                format_with(&messages["consume_result"], &[("id", record)])
                    .unwrap_or_else(|_| messages["consume_result"].clone())
            );
            ExitCode::SUCCESS
        }
        Ok(false) => {
            println!("{}", messages["consume_missing"]);
            ExitCode::from(1)
        }
        Err(_) => refusal(messages, "http_state"),
    }
}

fn keystore_path(config: &Config, keystore: Option<PathBuf>) -> PathBuf {
    keystore.unwrap_or_else(|| config.dir.join("passkeys-client.json"))
}

fn read_keystore(path: &PathBuf) -> Result<serde_json::Map<String, serde_json::Value>, ()> {
    let raw = std::fs::read(path).map_err(|_| ())?;
    let text = std::str::from_utf8(&raw).map_err(|_| ())?;
    let value: serde_json::Value = serde_json::from_str(text).map_err(|_| ())?;
    value.as_object().cloned().ok_or(())
}

fn write_keystore(path: &PathBuf, store: &serde_json::Map<String, serde_json::Value>) -> Result<(), ()> {
    let body = serde_json::to_string(&serde_json::Value::Object(store.clone())).map_err(|_| ())?;
    std::fs::write(path, body + "\n").map_err(|_| ())
}

/// The synthetic passkey client: sign one challenge with the client-side
/// seed. The server never sees this key material; enrollment of personal
/// passkeys stays in #107 — this is local client provisioning for the
/// synthetic acceptance surface.
fn assert_passkey(
    config: &Config,
    identity: &str,
    challenge: &str,
    keystore: Option<PathBuf>,
    messages: &Messages,
) -> ExitCode {
    if !config::valid_id(identity) || !config::valid_hex(challenge, 32) {
        println!("{}", messages["invalid_challenge"]);
        return ExitCode::from(2);
    }
    let path = keystore_path(config, keystore);
    let store = match read_keystore(&path) {
        Ok(store) => store,
        Err(_) => {
            println!("{}", messages["keystore_invalid"]);
            return ExitCode::from(1);
        }
    };
    let seed_hex = store
        .get(identity)
        .and_then(|entry| entry.get("seed"))
        .and_then(|seed| seed.as_str())
        .filter(|seed| config::valid_hex(seed, 64));
    let Some(seed_hex) = seed_hex else {
        println!("{}", messages["assert_identity_missing"]);
        return ExitCode::from(1);
    };
    let seed: [u8; 32] = config::hex_bytes(seed_hex)
        .try_into()
        .expect("validated 32-byte hex");
    println!("{}", crypto::passkey_sign(&seed, challenge.as_bytes()));
    ExitCode::SUCCESS
}

/// Create client-side passkey material for one synthetic identity and
/// print the verifying key the configuration stores.
fn keygen(
    config: &Config,
    identity: &str,
    keystore: Option<PathBuf>,
    seed_hex: Option<String>,
    messages: &Messages,
) -> ExitCode {
    if !config::valid_id(identity) {
        println!("{}", messages["cli_arguments"]);
        return ExitCode::from(2);
    }
    let seed_hex = match seed_hex {
        Some(seed) => {
            if !config::valid_hex(&seed, 64) {
                println!("{}", messages["cli_arguments"]);
                return ExitCode::from(2);
            }
            seed
        }
        None => crypto::random_hex(32),
    };
    let path = keystore_path(config, keystore);
    let mut store = match std::fs::metadata(&path) {
        Ok(_) => match read_keystore(&path) {
            Ok(store) => store,
            Err(_) => {
                println!("{}", messages["keystore_invalid"]);
                return ExitCode::from(1);
            }
        },
        Err(_) => serde_json::Map::new(),
    };
    if store.contains_key(identity) {
        println!("{}", messages["keygen_exists"]);
        return ExitCode::from(1);
    }
    store.insert(
        identity.to_string(),
        serde_json::json!({"seed": seed_hex}),
    );
    if write_keystore(&path, &store).is_err() {
        println!("{}", messages["keystore_invalid"]);
        return ExitCode::from(1);
    }
    let seed: [u8; 32] = config::hex_bytes(&seed_hex)
        .try_into()
        .expect("validated 32-byte hex");
    let verifying_key = crypto::to_hex(&crypto::passkey_verifying_key(&seed));
    println!(
        "{}",
        format_with(&messages["keygen_result"], &[("verifying_key", &verifying_key)])
            .unwrap_or_else(|_| messages["keygen_result"].clone())
    );
    ExitCode::SUCCESS
}
