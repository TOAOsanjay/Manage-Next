//! CLI adapter: argument parsing and the operation flow, mirroring
//! `disclosure.py` exactly (message keys, exit codes 0/1/2, stdout/stderr
//! split, preview-then-confirm ordering). The Python acceptance suite is
//! the judge; nothing here may drift from it.

use std::collections::HashMap;
use std::io::{Read, Write};
use std::path::{Path, PathBuf};
use std::process::ExitCode;

use chrono::{NaiveDate, NaiveDateTime, Utc};
use subtle::ConstantTimeEq;

use crate::config::{Config, Credential, KEY_PURPOSES, MODE};
use crate::crypto;
use crate::journal::{self, ReadError};
use crate::messages::{message, Messages};
use crate::text::{as_int, instant, is_hex, is_id, is_text, report_date};

const POLICY_LIMIT: usize = 4000;

// --- Argument parsing ---------------------------------------------------------

#[derive(Debug, PartialEq, Eq, Clone, Copy)]
pub enum Operation {
    Show,
    Policy,
    Verify,
    Decrypt,
    Renew,
    Read,
    Activate,
}

impl Operation {
    fn parse(token: &str) -> Option<Self> {
        Some(match token {
            "show" => Self::Show,
            "policy" => Self::Policy,
            "verify" => Self::Verify,
            "decrypt" => Self::Decrypt,
            "renew" => Self::Renew,
            "read" => Self::Read,
            "activate" => Self::Activate,
            _ => return None,
        })
    }

    fn is_writing(self) -> bool {
        !matches!(self, Self::Show | Self::Read)
    }
}

#[derive(Debug)]
pub enum ParseError {
    Help,
    Error,
}

pub struct Args {
    pub solution: String,
    pub as_of: Option<String>,
    pub op: Operation,
    pub text: Option<String>,
    pub recipient: Option<String>,
    pub report: Option<String>,
    pub until: Option<String>,
    pub retention_days: Option<i64>,
    pub decision: Option<String>,
    pub reason: Option<String>,
}

fn is_negative_number(value: &str) -> bool {
    let Some(rest) = value.strip_prefix('-') else {
        return false;
    };
    !rest.is_empty()
        && rest.bytes().all(|b| b.is_ascii_digit() || b == b'.')
        && rest.matches('.').count() <= 1
}

/// Take the value of `--name value` / `--name=value` like argparse: a
/// following token that starts with '-' must look like a negative number.
fn option_value<'a>(
    arg: &str,
    name: &str,
    iter: &mut impl Iterator<Item = &'a String>,
) -> Result<Option<String>, ParseError> {
    if let Some(rest) = arg.strip_prefix(&format!("{name}=")) {
        return Ok(Some(rest.to_string()));
    }
    if arg == name {
        let Some(value) = iter.next() else {
            return Err(ParseError::Error);
        };
        if value.starts_with('-') && !is_negative_number(value) {
            return Err(ParseError::Error);
        }
        return Ok(Some(value.clone()));
    }
    Ok(None)
}

pub fn parse_args(arguments: &[String]) -> Result<Args, ParseError> {
    let mut solution: Option<String> = None;
    let mut as_of: Option<String> = None;
    let mut op: Option<Operation> = None;
    let mut positional_only = false;
    let mut iter = arguments.iter();
    let mut carry: Option<&String> = None;
    while let Some(arg) = carry.take().or_else(|| iter.next()) {
        if op.is_some() {
            carry = Some(arg);
            break;
        }
        {
            if !positional_only {
                if arg == "-h" || arg == "--help" {
                    return Err(ParseError::Help);
                }
                if arg == "--" {
                    positional_only = true;
                    continue;
                }
                match option_value(arg, "--as-of", &mut iter)? {
                    Some(value) => {
                        as_of = Some(value);
                        continue;
                    }
                    None => {}
                }
                if arg.starts_with('-') && !is_negative_number(arg) {
                    return Err(ParseError::Error);
                }
            }
            if solution.is_none() {
                solution = Some(arg.clone());
            } else {
                op = Operation::parse(arg);
                if op.is_none() {
                    return Err(ParseError::Error);
                }
            }
        }
    }
    let (Some(solution), Some(op)) = (solution, op) else {
        return Err(ParseError::Error);
    };

    let mut text = None;
    let mut recipient = None;
    let mut report = None;
    let mut until = None;
    let mut retention_days: Option<i64> = None;
    let mut decision = None;
    let mut reason = None;
    while let Some(arg) = carry.take().or_else(|| iter.next()) {
        if arg == "-h" || arg == "--help" {
            return Err(ParseError::Help);
        }
        let takes_positional = matches!(op, Operation::Verify | Operation::Decrypt);
        if !arg.starts_with('-') || (takes_positional && is_negative_number(arg)) {
            match op {
                Operation::Verify if recipient.is_none() => recipient = Some(arg.clone()),
                Operation::Decrypt if report.is_none() => report = Some(arg.clone()),
                _ => return Err(ParseError::Error),
            }
            continue;
        }
        let matched = match op {
            Operation::Policy => {
                if let Some(value) = option_value(arg, "--text", &mut iter)? {
                    text = Some(value);
                    true
                } else {
                    false
                }
            }
            Operation::Renew => {
                if let Some(value) = option_value(arg, "--until", &mut iter)? {
                    until = Some(value);
                    true
                } else {
                    false
                }
            }
            Operation::Activate => {
                if let Some(value) = option_value(arg, "--retention-days", &mut iter)? {
                    retention_days =
                        Some(value.trim().parse::<i64>().map_err(|_| ParseError::Error)?);
                    true
                } else if let Some(value) = option_value(arg, "--decision", &mut iter)? {
                    decision = Some(value);
                    true
                } else if let Some(value) = option_value(arg, "--reason", &mut iter)? {
                    reason = Some(value);
                    true
                } else {
                    false
                }
            }
            _ => false,
        };
        if !matched {
            return Err(ParseError::Error);
        }
    }
    let valid = match op {
        Operation::Show | Operation::Read => true,
        Operation::Policy => text.is_some(),
        Operation::Verify => recipient.is_some(),
        Operation::Decrypt => report.is_some(),
        Operation::Renew => until.is_some(),
        Operation::Activate => retention_days.is_some() && decision.is_some() && reason.is_some(),
    };
    if !valid {
        return Err(ParseError::Error);
    }
    Ok(Args {
        solution,
        as_of,
        op,
        text,
        recipient,
        report,
        until,
        retention_days,
        decision,
        reason,
    })
}

// --- Identity and fresh authentication ------------------------------------------

/// The OS account name of the calling uid (Python `pwd.getpwuid(os.getuid())`).
fn current_user() -> Option<String> {
    unsafe {
        let entry = libc::getpwuid(libc::getuid());
        if entry.is_null() || (*entry).pw_name.is_null() {
            return None;
        }
        Some(
            std::ffi::CStr::from_ptr((*entry).pw_name)
                .to_string_lossy()
                .into_owned(),
        )
    }
}

enum AuthFailure {
    NotConfirmed,
    AuthFailed,
    TerminalRequired,
}

impl AuthFailure {
    fn key(&self) -> &'static str {
        match self {
            Self::NotConfirmed => "not_confirmed",
            Self::AuthFailed => "auth_failed",
            Self::TerminalRequired => "terminal_required",
        }
    }
}

/// Echo-suppressed passphrase read from `/dev/tty` with Python `getpass`
/// ordering: termios ECHO is disabled *before* the prompt is written, so a
/// fast answer can never be echoed into a transcript. (mn-core's shared
/// reader writes the prompt first and loses that race; the core stays
/// untouched, so this crate carries its own correctly ordered reader.)
fn read_passphrase(prompt: &str) -> Result<String, AuthFailure> {
    use rustix::termios::{tcgetattr, tcsetattr, LocalModes, OptionalActions};
    let fd = rustix::fs::open(
        "/dev/tty",
        rustix::fs::OFlags::RDWR,
        rustix::fs::Mode::empty(),
    )
    .map_err(|_| AuthFailure::TerminalRequired)?;
    let mut tty = std::fs::File::from(fd);
    let original = tcgetattr(&tty).map_err(|_| AuthFailure::TerminalRequired)?;
    let mut quiet = original.clone();
    quiet.local_modes.remove(LocalModes::ECHO);
    tcsetattr(&tty, OptionalActions::Now, &quiet).map_err(|_| AuthFailure::TerminalRequired)?;
    let _ = tty.write_all(prompt.as_bytes());
    let _ = tty.flush();
    let mut line = Vec::new();
    let mut chunk = [0u8; 1];
    let result = loop {
        match tty.read(&mut chunk) {
            Ok(0) => break Err(AuthFailure::TerminalRequired), // Python: EOFError
            Ok(_) => {
                if chunk[0] == b'\n' {
                    break Ok(());
                }
                line.push(chunk[0]);
            }
            Err(error) if error.kind() == std::io::ErrorKind::Interrupted => continue,
            Err(_) => break Err(AuthFailure::TerminalRequired),
        }
    };
    // Restore even when the read failed, then newline like getpass.
    let _ = tcsetattr(&tty, OptionalActions::Now, &original);
    let _ = tty.write_all(b"\n");
    result?;
    if line.last() == Some(&b'\r') {
        line.pop();
    }
    String::from_utf8(line).map_err(|_| AuthFailure::TerminalRequired)
}

/// Python `local_auth.confirm_and_authenticate`: typed confirmation word
/// from /dev/tty (echoed), then an echo-suppressed passphrase checked
/// against the salted scrypt verifier. No terminal is an error, never a
/// fallback.
fn confirm_and_authenticate(
    m: &Messages,
    prompt_key: &str,
    word_key: &str,
    credential: &Credential,
) -> Result<(), AuthFailure> {
    let fd = rustix::fs::open(
        "/dev/tty",
        rustix::fs::OFlags::RDWR,
        rustix::fs::Mode::empty(),
    )
    .map_err(|_| AuthFailure::TerminalRequired)?;
    let mut tty = std::fs::File::from(fd);
    eprint!("{} ", m[prompt_key]);
    let _ = std::io::stderr().flush();
    let mut line = Vec::new();
    let mut chunk = [0u8; 1];
    loop {
        match tty.read(&mut chunk) {
            Ok(0) => break,
            Ok(_) => {
                if chunk[0] == b'\n' {
                    break;
                }
                line.push(chunk[0]);
            }
            Err(error) if error.kind() == std::io::ErrorKind::Interrupted => continue,
            Err(_) => return Err(AuthFailure::TerminalRequired),
        }
    }
    if line.last() == Some(&b'\r') {
        line.pop();
    }
    drop(tty);
    let word = String::from_utf8(line).map_err(|_| AuthFailure::TerminalRequired)?;
    if word != m[word_key] {
        return Err(AuthFailure::NotConfirmed);
    }
    let secret = read_passphrase(&m["password"])?;
    if secret.is_empty() || secret.chars().count() > 1024 {
        return Err(AuthFailure::AuthFailed);
    }
    if crypto::scrypt_ok(&secret, &credential.salt, &credential.verifier) {
        Ok(())
    } else {
        Err(AuthFailure::AuthFailed)
    }
}

fn random_challenge() -> String {
    let mut bytes = [0u8; 16];
    rustix::rand::getrandom(&mut bytes[..], rustix::rand::GetRandomFlags::empty())
        .expect("the kernel provides getrandom");
    crypto::to_hex(&bytes)
}

// --- Evidence files ----------------------------------------------------------------

#[derive(PartialEq, Eq, Clone, Copy)]
enum KeyStatus {
    Ok,
    Expired,
    Unavailable,
}

struct Key {
    key_id: String,
    expires: NaiveDate,
    secret: Vec<u8>,
}

/// Python `_load_key` + `_key_state`.
fn key_state(config: &Config, purpose: &str, day: NaiveDate) -> (KeyStatus, Option<Key>) {
    let path = &config.key_paths[purpose];
    let Some(resolved) = journal::solution_path(path, &config.config_path, &config.root) else {
        return (KeyStatus::Unavailable, None);
    };
    let Ok(value) = journal::read_json_file(&resolved) else {
        return (KeyStatus::Unavailable, None);
    };
    let Some(fields) = value.as_object() else {
        return (KeyStatus::Unavailable, None);
    };
    let expected = ["mode", "scope", "key_id", "purpose", "expires", "secret"];
    if fields.len() != expected.len() || !expected.iter().all(|key| fields.contains_key(*key)) {
        return (KeyStatus::Unavailable, None);
    }
    let (Some(mode), Some(scope), Some(key_id), Some(file_purpose), Some(expires), Some(secret)) = (
        fields["mode"].as_str(),
        fields["scope"].as_str(),
        fields["key_id"].as_str(),
        fields["purpose"].as_str(),
        fields["expires"].as_str(),
        fields["secret"].as_str(),
    ) else {
        return (KeyStatus::Unavailable, None);
    };
    if mode != MODE
        || scope != config.scope
        || file_purpose != purpose
        || !is_id(key_id)
        || !is_hex(secret, 64)
    {
        return (KeyStatus::Unavailable, None);
    }
    let (Some(expires), Some(secret)) = (report_date(expires), crypto::from_hex(secret)) else {
        return (KeyStatus::Unavailable, None);
    };
    let key = Key {
        key_id: key_id.to_string(),
        expires,
        secret,
    };
    if key.expires < day {
        (KeyStatus::Expired, Some(key))
    } else {
        (KeyStatus::Ok, Some(key))
    }
}

struct Seal {
    key_id: String,
    nonce: Vec<u8>,
    ciphertext: Vec<u8>,
    tag: String,
}

/// Python `_sealed_report`: the documented synthetic seal format, scope-bound.
fn sealed_report(config: &Config, path: &Path) -> Result<Seal, ()> {
    let resolved = journal::solution_path(path, &config.config_path, &config.root).ok_or(())?;
    let value = journal::read_json_file(&resolved).map_err(|_| ())?;
    let fields = value.as_object().ok_or(())?;
    let expected = ["version", "scope", "key_id", "nonce", "ciphertext", "tag"];
    if fields.len() != expected.len() || !expected.iter().all(|key| fields.contains_key(*key)) {
        return Err(());
    }
    if as_int(&fields["version"]) != Some(1) || fields["scope"].as_str() != Some(&config.scope) {
        return Err(());
    }
    let key_id = fields["key_id"]
        .as_str()
        .filter(|value| is_id(value))
        .ok_or(())?;
    let nonce = fields["nonce"]
        .as_str()
        .filter(|value| is_hex(value, 32))
        .ok_or(())?;
    let ciphertext = fields["ciphertext"]
        .as_str()
        .filter(|value| !value.is_empty() && value.len() % 2 == 0 && is_hex(value, value.len()))
        .ok_or(())?;
    let tag = fields["tag"]
        .as_str()
        .filter(|value| is_hex(value, 64))
        .ok_or(())?;
    Ok(Seal {
        key_id: key_id.to_string(),
        nonce: crypto::from_hex(nonce).ok_or(())?,
        ciphertext: crypto::from_hex(ciphertext).ok_or(())?,
        tag: tag.to_string(),
    })
}

enum ResponseError {
    NotFound,
    Failed,
}

/// Python `_check_response`: the synthetic recipient response, bound to
/// scope, recipient and the open challenge.
fn check_response(
    config: &Config,
    path: &Path,
    recipient: &str,
    challenge: &str,
    secret: &[u8],
) -> Result<NaiveDateTime, ResponseError> {
    let resolved = journal::solution_path(path, &config.config_path, &config.root)
        .ok_or(ResponseError::Failed)?;
    let value = match journal::read_json_file(&resolved) {
        Ok(value) => value,
        Err(ReadError::NotFound) => return Err(ResponseError::NotFound),
        Err(ReadError::Other) => return Err(ResponseError::Failed),
    };
    let fields = value.as_object().ok_or(ResponseError::Failed)?;
    let expected = [
        "version",
        "scope",
        "recipient",
        "challenge",
        "response",
        "time",
    ];
    if fields.len() != expected.len() || !expected.iter().all(|key| fields.contains_key(*key)) {
        return Err(ResponseError::Failed);
    }
    if as_int(&fields["version"]) != Some(1)
        || fields["scope"].as_str() != Some(config.scope.as_str())
        || fields["recipient"].as_str() != Some(recipient)
        || fields["challenge"].as_str() != Some(challenge)
        || !fields["response"]
            .as_str()
            .is_some_and(|value| is_hex(value, 64))
    {
        return Err(ResponseError::Failed);
    }
    let supplied = fields["response"].as_str().unwrap_or_default();
    let expected = crypto::verification_response(secret, &config.scope, recipient, challenge);
    if expected.as_bytes().ct_eq(supplied.as_bytes()).unwrap_u8() != 1 {
        return Err(ResponseError::Failed);
    }
    instant(fields["time"].as_str().unwrap_or_default()).ok_or(ResponseError::Failed)
}

#[derive(PartialEq, Eq)]
enum PublicationStatus {
    Missing,
    Invalid,
    KeyUnavailable,
    KeyExpired,
    Expired,
    Verified,
}

struct Artifact {
    published: String,
    until: String,
    policy: String,
    until_date: NaiveDate,
}

/// Python `_publication`: missing, invalid, key-unavailable, key-expired,
/// stale and verified stay distinct.
fn publication(
    config: &Config,
    day: NaiveDate,
    key_status: &KeyStatus,
    key: Option<&Key>,
) -> (PublicationStatus, Option<Artifact>) {
    let Some(resolved) =
        journal::solution_path(&config.artifact, &config.config_path, &config.root)
    else {
        return (PublicationStatus::Invalid, None);
    };
    let value = match journal::read_json_file(&resolved) {
        Ok(value) => value,
        Err(ReadError::NotFound) => return (PublicationStatus::Missing, None),
        Err(ReadError::Other) => return (PublicationStatus::Invalid, None),
    };
    let Some(fields) = value.as_object() else {
        return (PublicationStatus::Invalid, None);
    };
    let expected = [
        "version",
        "scope",
        "key_id",
        "policy",
        "published",
        "until",
        "signature",
    ];
    if fields.len() != expected.len() || !expected.iter().all(|key| fields.contains_key(*key)) {
        return (PublicationStatus::Invalid, None);
    }
    let parsed = (|| {
        if as_int(&fields["version"]) != Some(1)
            || fields["scope"].as_str() != Some(config.scope.as_str())
            || !fields["key_id"].as_str().is_some_and(is_id)
            || !fields["policy"]
                .as_str()
                .is_some_and(|value| is_text(value, POLICY_LIMIT))
            || !fields["signature"]
                .as_str()
                .is_some_and(|value| is_hex(value, 64))
        {
            return None;
        }
        let published = fields["published"].as_str()?;
        instant(published)?;
        let until_text = fields["until"].as_str()?;
        let until = report_date(until_text)?;
        Some(Artifact {
            published: published.to_string(),
            until: until_text.to_string(),
            policy: fields["policy"].as_str()?.to_string(),
            // until date re-derived below
            until_date: until,
        })
    })();
    let Some(artifact) = parsed else {
        return (PublicationStatus::Invalid, None);
    };
    if *key_status == KeyStatus::Unavailable {
        return (PublicationStatus::KeyUnavailable, Some(artifact));
    }
    if *key_status == KeyStatus::Expired {
        return (PublicationStatus::KeyExpired, Some(artifact));
    }
    let key = key.expect("an ok key status carries the key");
    if fields["key_id"].as_str() != Some(key.key_id.as_str()) {
        return (PublicationStatus::Invalid, None);
    }
    let payload = crypto::artifact_payload(
        &config.scope,
        &key.key_id,
        &artifact.policy,
        &artifact.published,
        &artifact.until,
    );
    let signature = crypto::artifact_signature(&key.secret, &payload);
    if signature
        .as_bytes()
        .ct_eq(fields["signature"].as_str().unwrap_or_default().as_bytes())
        .unwrap_u8()
        != 1
    {
        return (PublicationStatus::Invalid, None);
    }
    if artifact.until_date < day {
        (PublicationStatus::Expired, Some(artifact))
    } else {
        (PublicationStatus::Verified, Some(artifact))
    }
}

fn publication_text(
    m: &Messages,
    status: &PublicationStatus,
    data: Option<&Artifact>,
    key: Option<&Key>,
) -> String {
    match status {
        PublicationStatus::Verified => {
            let data = data.expect("verified carries the artifact");
            message(
                m,
                "publication",
                &[("published", &data.published), ("until", &data.until)],
            )
        }
        PublicationStatus::Expired => {
            let data = data.expect("expired carries the artifact");
            message(m, "artifact_expired", &[("until", &data.until)])
        }
        PublicationStatus::Invalid => m["artifact_invalid"].clone(),
        PublicationStatus::Missing => m["artifact_missing"].clone(),
        PublicationStatus::KeyUnavailable => {
            message(m, "key_unavailable", &[("purpose", &m["purpose_artifact"])])
        }
        PublicationStatus::KeyExpired => message(
            m,
            "key_expired",
            &[
                ("purpose", &m["purpose_artifact"]),
                (
                    "expires",
                    &key.expect("expired carries the key").expires.to_string(),
                ),
            ],
        ),
    }
}

// --- Entry point --------------------------------------------------------------------

fn fail(m: &Messages, key: &str, code: u8, values: &[(&str, &str)]) -> ExitCode {
    eprintln!("{}", message(m, key, values));
    ExitCode::from(code)
}

pub fn run(arguments: &[String]) -> ExitCode {
    let lang = match std::env::var("DISCLOSURE_LANG") {
        Ok(value) if value == "nl" => "nl",
        _ => "en",
    };
    let root = match mn_core::catalog::project_root() {
        Ok(root) => root,
        Err(error) => {
            eprintln!("{error}");
            return ExitCode::from(1);
        }
    };
    let m = match crate::messages::load_block(&root, "disclosure", lang) {
        Ok(messages) => messages,
        Err(error) => {
            eprintln!("{error}");
            return ExitCode::from(1);
        }
    };
    let args = match parse_args(arguments) {
        Ok(args) => args,
        Err(ParseError::Help) => {
            println!("{}", m["help"]);
            return ExitCode::SUCCESS;
        }
        Err(ParseError::Error) => {
            eprintln!("{}\n{}", m["invalid_arguments"], m["help"]);
            return ExitCode::from(2);
        }
    };

    let now = Utc::now();
    let day = match &args.as_of {
        None => now.date_naive(),
        Some(value) => match report_date(value) {
            Some(day) => day,
            None => return fail(&m, "invalid_arguments", 2, &[]),
        },
    };
    if args.op.is_writing() && args.as_of.is_some() {
        return fail(&m, "invalid_arguments", 2, &[]);
    }
    if args.op == Operation::Verify && !args.recipient.as_deref().is_some_and(is_id) {
        return fail(&m, "invalid_arguments", 2, &[]);
    }
    if args.op == Operation::Decrypt && !args.report.as_deref().is_some_and(is_id) {
        return fail(&m, "invalid_arguments", 2, &[]);
    }
    let until = if args.op == Operation::Renew {
        match args.until.as_deref().and_then(report_date) {
            Some(until) => until,
            None => return fail(&m, "invalid_arguments", 2, &[]),
        }
    } else {
        now.date_naive()
    };
    if args.op == Operation::Activate {
        let retention = args.retention_days.unwrap_or_default();
        let decision = args.decision.as_deref().unwrap_or_default();
        let reason = args.reason.as_deref().unwrap_or_default();
        if !(journal::RETENTION_DAYS).contains(&retention)
            || !is_text(decision, 200)
            || !is_text(reason, 200)
        {
            return fail(&m, "invalid_arguments", 2, &[]);
        }
    }
    if args.op == Operation::Policy
        && !args
            .text
            .as_deref()
            .is_some_and(|t| is_text(t, POLICY_LIMIT))
    {
        return fail(&m, "invalid_policy", 2, &[]);
    }

    let raw = match crate::config::load_raw(Path::new(&args.solution)) {
        Ok(raw) => raw,
        Err(()) => return fail(&m, "invalid_solution", 2, &[]),
    };
    let Some(actor) = current_user() else {
        return fail(&m, "invalid_solution", 2, &[]);
    };
    if !raw.readers.contains(&actor) {
        return fail(&m, "denied", 1, &[]);
    }
    let config = match crate::config::validate(raw) {
        Ok(config) => config,
        Err(()) => return fail(&m, "invalid_solution", 2, &[]),
    };

    let granted = match args.op {
        Operation::Policy | Operation::Verify => config.editors.contains(&actor),
        Operation::Decrypt => config.decryptors.contains(&actor),
        Operation::Renew => config.publishers.contains(&actor),
        Operation::Activate => actor == config.control_owner,
        Operation::Show | Operation::Read => true,
    };
    if !granted {
        return fail(&m, "denied", 1, &[]);
    }

    if args.op == Operation::Read {
        let (key_status, key) = key_state(&config, "artifact", day);
        let (status, data) = publication(&config, day, &key_status, key.as_ref());
        let text = publication_text(&m, &status, data.as_ref(), key.as_ref());
        if status != PublicationStatus::Verified {
            eprintln!("{text}");
            return ExitCode::from(1);
        }
        println!(
            "{}",
            message(
                &m,
                "heading",
                &[("name", &config.name), ("date", &day.to_string())]
            )
        );
        println!("{}", m["boundary"]);
        println!("{text}");
        println!("{}", data.expect("verified carries the artifact").policy);
        return ExitCode::SUCCESS;
    }

    let raw_journal = match journal::read_json_file(&config.journal) {
        Ok(value) => value,
        Err(_) => return fail(&m, "journal_unavailable", 1, &[]),
    };
    let events_len = match raw_journal.as_array() {
        Some(events) => events.len(),
        None => return fail(&m, "journal_unavailable", 1, &[]),
    };
    let state = match journal::history(&raw_journal, &config.scope, config.valid_days) {
        Some(state) => state,
        None => return fail(&m, "journal_unavailable", 1, &[]),
    };

    if args.op == Operation::Show {
        return show(&m, &config, day, &state);
    }

    let (action, data);
    let mut auth: Option<(&str, &str)> = None;
    let mut plaintext: Option<String> = None;
    let mut challenge: Option<String> = None;
    let mut publication_write: Option<journal::Publication> = None;

    match args.op {
        Operation::Policy => {
            let text = args.text.clone().expect("validated");
            if state
                .policy
                .as_ref()
                .is_some_and(|policy| policy.text == text)
            {
                return fail(&m, "unchanged", 1, &[]);
            }
            action = journal::ACTION_POLICY;
            data = serde_json::json!({ "text": text });
        }
        Operation::Verify => {
            let recipient = args.recipient.clone().expect("validated");
            let new_challenge = random_challenge();
            action = journal::ACTION_VERIFY;
            data = serde_json::json!({ "recipient": recipient, "challenge": new_challenge });
            challenge = Some(new_challenge);
        }
        Operation::Activate => {
            let days = args.retention_days.expect("validated");
            println!(
                "{}",
                message(
                    &m,
                    "preview_activate",
                    &[
                        ("days", &days.to_string()),
                        ("decision", args.decision.as_deref().unwrap_or_default()),
                        ("reason", args.reason.as_deref().unwrap_or_default()),
                    ]
                )
            );
            let _ = std::io::stdout().flush();
            action = journal::ACTION_ACTIVATE;
            data = serde_json::json!({
                "retention_days": days,
                "decision": args.decision.clone().expect("validated"),
                "reason": args.reason.clone().expect("validated"),
            });
            auth = Some(("activate_prompt", "activate_word"));
        }
        Operation::Renew => {
            if state.activation.is_none() {
                return fail(&m, "not_activated", 1, &[]);
            }
            let Some(policy) = state.policy.as_ref() else {
                return fail(&m, "no_policy", 1, &[]);
            };
            let age = (until - now.date_naive()).num_days();
            if !(0..config.valid_days).contains(&age) {
                return fail(&m, "date_window", 2, &[]);
            }
            let (key_status, key) = key_state(&config, "artifact", now.date_naive());
            if key_status == KeyStatus::Unavailable {
                return fail(
                    &m,
                    "key_unavailable",
                    1,
                    &[("purpose", &m["purpose_artifact"].clone())],
                );
            }
            if key_status == KeyStatus::Expired {
                let expired = key.as_ref().expect("expired carries the key");
                return fail(
                    &m,
                    "key_expired",
                    1,
                    &[
                        ("purpose", &m["purpose_artifact"].clone()),
                        ("expires", &expired.expires.to_string()),
                    ],
                );
            }
            let key = key.expect("an ok key status carries the key");
            println!(
                "{}",
                message(
                    &m,
                    "preview_renew",
                    &[
                        ("until", args.until.as_deref().unwrap_or_default()),
                        ("time", &policy.time),
                        ("actor", &policy.actor),
                    ]
                )
            );
            println!("{}", policy.text);
            action = journal::ACTION_RENEW;
            data = serde_json::json!({ "until": args.until.clone().expect("validated") });
            publication_write = Some(journal::Publication {
                scope: config.scope.clone(),
                key_id: key.key_id.clone(),
                key_secret: key.secret.clone(),
                policy: policy.text.clone(),
                until: args.until.clone().expect("validated"),
                path: config.artifact.clone(),
            });
            auth = Some(("renew_prompt", "renew_word"));
        }
        Operation::Decrypt => {
            if state.activation.is_none() {
                return fail(&m, "not_activated", 1, &[]);
            }
            let report = args.report.clone().expect("validated");
            let report_path = config.reports.join(format!("{report}.json"));
            if !report_path.is_file() {
                return fail(&m, "unknown_report", 1, &[]);
            }
            let Ok(seal) = sealed_report(&config, &report_path) else {
                return fail(&m, "invalid_seal", 1, &[]);
            };
            let (key_status, key) = key_state(&config, "custody", now.date_naive());
            if key_status == KeyStatus::Unavailable {
                return fail(
                    &m,
                    "key_unavailable",
                    1,
                    &[("purpose", &m["purpose_custody"].clone())],
                );
            }
            if key_status == KeyStatus::Expired {
                let expired = key.as_ref().expect("expired carries the key");
                return fail(
                    &m,
                    "key_expired",
                    1,
                    &[
                        ("purpose", &m["purpose_custody"].clone()),
                        ("expires", &expired.expires.to_string()),
                    ],
                );
            }
            let key = key.expect("an ok key status carries the key");
            if seal.key_id != key.key_id {
                return fail(&m, "invalid_seal", 1, &[]);
            }
            let Some(opened) =
                crypto::open_sealed(&key.secret, &seal.nonce, &seal.ciphertext, &seal.tag)
            else {
                return fail(&m, "invalid_seal", 1, &[]);
            };
            println!(
                "{}",
                message(
                    &m,
                    "preview_decrypt",
                    &[
                        ("report", &report),
                        ("key_id", &key.key_id),
                        ("expires", &key.expires.to_string()),
                    ]
                )
            );
            let _ = std::io::stdout().flush();
            plaintext = Some(opened);
            action = journal::ACTION_DECRYPT;
            data = serde_json::json!({ "report": report });
            auth = Some(("decrypt_prompt", "decrypt_word"));
        }
        Operation::Show | Operation::Read => unreachable!("handled above"),
    }

    if let Some((prompt_key, word_key)) = auth {
        let _ = std::io::stdout().flush();
        let credential = &config.credentials[&actor];
        if let Err(failure) = confirm_and_authenticate(&m, prompt_key, word_key, credential) {
            return fail(&m, failure.key(), 1, &[]);
        }
    }

    let result = journal::append(
        &config.journal,
        &config.scope,
        config.valid_days,
        events_len,
        action,
        &actor,
        data.clone(),
        publication_write.as_ref(),
    );
    match result {
        Ok(None) => {}
        Ok(Some(journal::Failure::Conflict)) => return fail(&m, "conflict", 1, &[]),
        Ok(Some(journal::Failure::DateWindow)) => return fail(&m, "date_window", 1, &[]),
        Err(_) => {
            let key = if args.op == Operation::Renew {
                "artifact_failed"
            } else {
                "journal_unavailable"
            };
            return fail(&m, key, 1, &[]);
        }
    }

    match args.op {
        Operation::Decrypt => {
            println!("{}", plaintext.expect("decrypted above"));
            println!(
                "{}",
                message(
                    &m,
                    action,
                    &[("report", args.report.as_deref().unwrap_or_default())]
                )
            );
        }
        Operation::Verify => {
            let recipient = args.recipient.as_deref().unwrap_or_default();
            println!(
                "{}",
                message(
                    &m,
                    "challenge",
                    &[
                        ("recipient", recipient),
                        ("challenge", challenge.as_deref().unwrap_or_default())
                    ]
                )
            );
            println!(
                "{}",
                message(
                    &m,
                    "response_path",
                    &[(
                        "path",
                        &config
                            .responses
                            .join(format!("{recipient}.json"))
                            .display()
                            .to_string()
                    )]
                )
            );
            println!("{}", message(&m, action, &[("recipient", recipient)]));
        }
        Operation::Activate => {
            println!(
                "{}",
                message(
                    &m,
                    action,
                    &[("days", &args.retention_days.unwrap_or_default().to_string())]
                )
            );
        }
        Operation::Renew => {
            println!(
                "{}",
                message(
                    &m,
                    action,
                    &[("until", args.until.as_deref().unwrap_or_default())]
                )
            );
        }
        _ => println!("{}", m[action]),
    }
    ExitCode::SUCCESS
}

/// Python `_show`: the full custody evidence page in journal order.
fn show(m: &Messages, config: &Config, day: NaiveDate, state: &journal::State) -> ExitCode {
    println!(
        "{}",
        message(
            m,
            "heading",
            &[("name", &config.name), ("date", &day.to_string())]
        )
    );
    println!("{}", m["boundary"]);
    match &state.activation {
        None => println!("{}", m["activation_none"]),
        Some(activation) => println!(
            "{}",
            message(
                m,
                "activation",
                &[
                    ("time", &activation.time),
                    ("actor", &activation.actor),
                    ("days", &activation.days.to_string()),
                    ("decision", &activation.decision),
                    ("reason", &activation.reason),
                ]
            )
        ),
    }
    match &state.policy {
        None => println!("{}", m["policy_none"]),
        Some(policy) => {
            println!(
                "{}",
                message(
                    m,
                    "policy_saved",
                    &[("time", &policy.time), ("actor", &policy.actor)]
                )
            );
            println!("{}", policy.text);
        }
    }
    let key_states: HashMap<&str, (KeyStatus, Option<Key>)> = KEY_PURPOSES
        .iter()
        .map(|purpose| (*purpose, key_state(config, purpose, day)))
        .collect();
    let (artifact_status, artifact_key) = &key_states["artifact"];
    let (status, data) = publication(config, day, artifact_status, artifact_key.as_ref());
    println!(
        "{}",
        publication_text(m, &status, data.as_ref(), artifact_key.as_ref())
    );
    if status == PublicationStatus::Verified {
        if let (Some(data), Some(policy)) = (data.as_ref(), state.policy.as_ref()) {
            println!(
                "{}",
                m[if data.policy == policy.text {
                    "policy_match"
                } else {
                    "policy_differ"
                }]
            );
        }
    }
    recipient_lines(m, config, day, state, &key_states["verification"]);
    for purpose in KEY_PURPOSES {
        let (status, key) = &key_states[purpose];
        let word = &m[&format!("purpose_{purpose}")];
        match (status, key) {
            (KeyStatus::Unavailable, _) => {
                println!("{}", message(m, "key_unavailable", &[("purpose", word)]))
            }
            (KeyStatus::Expired, Some(key)) => println!(
                "{}",
                message(
                    m,
                    "key_state_expired",
                    &[
                        ("purpose", word),
                        ("key_id", &key.key_id),
                        ("expires", &key.expires.to_string())
                    ]
                )
            ),
            (KeyStatus::Ok, Some(key)) => println!(
                "{}",
                message(
                    m,
                    "key_state",
                    &[
                        ("purpose", word),
                        ("key_id", &key.key_id),
                        ("expires", &key.expires.to_string())
                    ]
                )
            ),
            (_, None) => unreachable!("only unavailable lacks a key"),
        }
    }
    if state.handled.is_empty() {
        println!("{}", m["reports_none"]);
    }
    for (report, time, actor) in &state.handled {
        println!(
            "{}",
            message(
                m,
                "report_handled",
                &[("report", report), ("time", time), ("actor", actor)]
            )
        );
    }
    ExitCode::SUCCESS
}

/// Python `_recipient_lines`: missing, failed, stale and verified stay
/// distinct; an expired or unavailable verification key is reported as such.
fn recipient_lines(
    m: &Messages,
    config: &Config,
    day: NaiveDate,
    state: &journal::State,
    key: &(KeyStatus, Option<Key>),
) {
    if state.challenges.is_empty() {
        println!("{}", m["recipients_none"]);
        return;
    }
    if key.0 == KeyStatus::Unavailable {
        println!(
            "{}",
            message(
                m,
                "key_unavailable",
                &[("purpose", &m["purpose_verification"])]
            )
        );
        return;
    }
    let (status, key) = key;
    let key = key.as_ref().expect("checked above");
    for (recipient, challenge) in &state.challenges {
        if *status == KeyStatus::Expired {
            println!(
                "{}",
                message(
                    m,
                    "recipient_key_expired",
                    &[
                        ("recipient", recipient),
                        ("expires", &key.expires.to_string())
                    ]
                )
            );
            continue;
        }
        let path: PathBuf = config.responses.join(format!("{recipient}.json"));
        match check_response(config, &path, recipient, challenge, &key.secret) {
            Err(ResponseError::NotFound) => {
                println!(
                    "{}",
                    message(m, "recipient_missing", &[("recipient", recipient)])
                )
            }
            Err(ResponseError::Failed) => {
                println!(
                    "{}",
                    message(m, "recipient_failed", &[("recipient", recipient)])
                )
            }
            Ok(responded) => {
                let time = responded.format("%Y-%m-%dT%H:%M:%SZ").to_string();
                let age = (day - responded.date()).num_days();
                if age >= config.valid_days {
                    println!(
                        "{}",
                        message(
                            m,
                            "recipient_stale",
                            &[
                                ("recipient", recipient),
                                ("time", &time),
                                ("days", &config.valid_days.to_string()),
                            ]
                        )
                    );
                } else {
                    println!(
                        "{}",
                        message(
                            m,
                            "recipient_verified",
                            &[("recipient", recipient), ("time", &time)]
                        )
                    );
                }
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn args(values: &[&str]) -> Vec<String> {
        values.iter().map(|value| value.to_string()).collect()
    }

    #[test]
    fn parses_the_contract_surface() {
        let parsed = parse_args(&args(&["solution.json", "show"])).unwrap();
        assert_eq!(parsed.op, Operation::Show);
        assert!(parsed.as_of.is_none());
        let parsed =
            parse_args(&args(&["solution.json", "--as-of", "2026-12-08", "read"])).unwrap();
        assert_eq!(parsed.as_of.as_deref(), Some("2026-12-08"));
        let parsed =
            parse_args(&args(&["solution.json", "policy", "--text", "Some policy"])).unwrap();
        assert_eq!(parsed.text.as_deref(), Some("Some policy"));
        let parsed = parse_args(&args(&[
            "solution.json",
            "activate",
            "--retention-days",
            "30",
            "--decision",
            "d-1",
            "--reason",
            "r",
        ]))
        .unwrap();
        assert_eq!(parsed.retention_days, Some(30));
        let parsed = parse_args(&args(&["solution.json", "renew", "--until=2026-12-10"])).unwrap();
        assert_eq!(parsed.until.as_deref(), Some("2026-12-10"));
    }

    #[test]
    fn rejects_broken_invocations() {
        assert!(matches!(
            parse_args(&args(&["solution.json"])),
            Err(ParseError::Error)
        ));
        assert!(matches!(
            parse_args(&args(&["solution.json", "bogus"])),
            Err(ParseError::Error)
        ));
        assert!(matches!(
            parse_args(&args(&["solution.json", "show", "extra"])),
            Err(ParseError::Error)
        ));
        assert!(matches!(
            parse_args(&args(&["solution.json", "show", "--as-of", "x"])),
            Err(ParseError::Error)
        ));
        assert!(matches!(
            parse_args(&args(&["solution.json", "policy"])),
            Err(ParseError::Error)
        ));
        assert!(matches!(
            parse_args(&args(&["solution.json", "verify"])),
            Err(ParseError::Error)
        ));
        assert!(matches!(
            parse_args(&args(&["solution.json", "verify", "a", "b"])),
            Err(ParseError::Error)
        ));
        assert!(matches!(
            parse_args(&args(&[
                "solution.json",
                "activate",
                "--retention-days",
                "x",
                "--decision",
                "d",
                "--reason",
                "r"
            ])),
            Err(ParseError::Error)
        ));
        assert!(matches!(
            parse_args(&args(&["solution.json", "policy", "--tex", "x"])),
            Err(ParseError::Error)
        ));
        assert!(matches!(
            parse_args(&args(&["solution.json", "policy", "--text"])),
            Err(ParseError::Error)
        ));
        assert!(matches!(
            parse_args(&args(&["--help"])),
            Err(ParseError::Help)
        ));
        assert!(matches!(
            parse_args(&args(&["solution.json", "read", "-h"])),
            Err(ParseError::Help)
        ));
        // argparse takes the last duplicate option.
        let parsed =
            parse_args(&args(&["s.json", "policy", "--text", "a", "--text", "b"])).unwrap();
        assert_eq!(parsed.text.as_deref(), Some("b"));
        // Negative numbers are positionals, other dash tokens are errors.
        let parsed = parse_args(&args(&["s.json", "verify", "-5"])).unwrap();
        assert_eq!(parsed.recipient.as_deref(), Some("-5"));
        assert!(matches!(
            parse_args(&args(&["s.json", "verify", "-x"])),
            Err(ParseError::Error)
        ));
    }
}
