//! CLI adapter: argument parsing and the operation flow, mirroring
//! `participation.py` exactly (message keys, exit codes 0/1/2,
//! stdout/stderr split, preview-then-confirm ordering). The Python
//! acceptance suite is the judge; nothing here may drift from it.

use std::io::{Read, Write};
use std::path::{Component, Path, PathBuf};
use std::process::ExitCode;

use chrono::{NaiveDate, Utc};
use serde_json::{Map, Value};

use crate::config::{Config, Credential};
use crate::crypto;
use crate::journal::{
    self, Invitation, Record, Response, State, CONTENT_LIMIT, GREETING_LIMIT, IMPORT_LIMIT,
    REMINDER_DAYS, RETENTION_DAYS,
};
use crate::messages::{message, Messages};
use crate::text::{as_int, is_hex, is_id, is_text, report_date};

const TEXT_LIMIT: usize = 2000;

// --- Argument parsing ---------------------------------------------------------

#[derive(Debug, PartialEq, Eq, Clone, Copy)]
pub enum Operation {
    Show,
    Design,
    Invite,
    Import,
    Export,
    Remind,
    Respond,
    Submit,
    Calendar,
    Rights,
    Revoke,
    Erase,
}

impl Operation {
    fn parse(token: &str) -> Option<Self> {
        Some(match token {
            "show" => Self::Show,
            "design" => Self::Design,
            "invite" => Self::Invite,
            "import" => Self::Import,
            "export" => Self::Export,
            "remind" => Self::Remind,
            "respond" => Self::Respond,
            "submit" => Self::Submit,
            "calendar" => Self::Calendar,
            "rights" => Self::Rights,
            "revoke" => Self::Revoke,
            "erase" => Self::Erase,
            _ => return None,
        })
    }

    /// Python `MUTATIONS`: never accept `--as-of`.
    fn is_mutation(self) -> bool {
        matches!(self, Self::Design | Self::Invite | Self::Import | Self::Revoke | Self::Erase)
    }

    /// Python `ORGANIZER_OPERATIONS`: require the organizers grant.
    fn is_organizer(self) -> bool {
        matches!(
            self,
            Self::Design | Self::Invite | Self::Import | Self::Export | Self::Remind | Self::Revoke
                | Self::Erase
        )
    }

    fn takes_positional(self) -> bool {
        matches!(self, Self::Invite | Self::Remind | Self::Revoke | Self::Erase)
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
    pub greeting: Option<String>,
    pub reminder_days: Option<i64>,
    pub design_feedback: String,
    pub design_calendar: String,
    pub retention_days: i64,
    pub participant: Option<String>,
    pub days: Option<i64>,
    pub source: Option<String>,
    pub content: bool,
    pub token: Option<String>,
    pub consent: bool,
    pub respond_message: Option<String>,
    pub respond_feedback: Option<String>,
    pub text: Option<String>,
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

fn int_value(value: Option<String>) -> Result<i64, ParseError> {
    value
        .ok_or(ParseError::Error)?
        .trim()
        .parse::<i64>()
        .map_err(|_| ParseError::Error)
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

    let mut greeting = None;
    let mut reminder_days: Option<i64> = None;
    let mut design_feedback = "off".to_string();
    let mut design_calendar = "off".to_string();
    let mut retention_days: i64 = 90;
    let mut participant = None;
    let mut days: Option<i64> = None;
    let mut source = None;
    let mut content = false;
    let mut token = None;
    let mut consent = false;
    let mut respond_message = None;
    let mut respond_feedback = None;
    let mut text = None;
    while let Some(arg) = carry.take().or_else(|| iter.next()) {
        if arg == "-h" || arg == "--help" {
            return Err(ParseError::Help);
        }
        if !arg.starts_with('-') || (op.takes_positional() && is_negative_number(arg)) {
            match op {
                _ if op.takes_positional() && participant.is_none() => {
                    participant = Some(arg.clone())
                }
                _ => return Err(ParseError::Error),
            }
            continue;
        }
        let matched = match op {
            Operation::Design => {
                if let Some(value) = option_value(arg, "--greeting", &mut iter)? {
                    greeting = Some(value);
                    true
                } else if let Some(value) = option_value(arg, "--reminder-days", &mut iter)? {
                    reminder_days = Some(int_value(Some(value))?);
                    true
                } else if let Some(value) = option_value(arg, "--feedback", &mut iter)? {
                    if value != "on" && value != "off" {
                        return Err(ParseError::Error);
                    }
                    design_feedback = value;
                    true
                } else if let Some(value) = option_value(arg, "--calendar", &mut iter)? {
                    if value != "on" && value != "off" {
                        return Err(ParseError::Error);
                    }
                    design_calendar = value;
                    true
                } else if let Some(value) = option_value(arg, "--retention-days", &mut iter)? {
                    retention_days = int_value(Some(value))?;
                    true
                } else {
                    false
                }
            }
            Operation::Invite => {
                if let Some(value) = option_value(arg, "--days", &mut iter)? {
                    days = Some(int_value(Some(value))?);
                    true
                } else {
                    false
                }
            }
            Operation::Import => {
                if let Some(value) = option_value(arg, "--source", &mut iter)? {
                    source = Some(value);
                    true
                } else {
                    false
                }
            }
            Operation::Export => {
                if arg == "--content" {
                    content = true;
                    true
                } else {
                    false
                }
            }
            Operation::Respond => {
                if let Some(value) = option_value(arg, "--token", &mut iter)? {
                    token = Some(value);
                    true
                } else if arg == "--consent" {
                    consent = true;
                    true
                } else if let Some(value) = option_value(arg, "--message", &mut iter)? {
                    respond_message = Some(value);
                    true
                } else if let Some(value) = option_value(arg, "--feedback", &mut iter)? {
                    respond_feedback = Some(value);
                    true
                } else {
                    false
                }
            }
            Operation::Submit => {
                if let Some(value) = option_value(arg, "--token", &mut iter)? {
                    token = Some(value);
                    true
                } else if let Some(value) = option_value(arg, "--text", &mut iter)? {
                    text = Some(value);
                    true
                } else {
                    false
                }
            }
            Operation::Calendar | Operation::Rights => {
                if let Some(value) = option_value(arg, "--token", &mut iter)? {
                    token = Some(value);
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
        Operation::Show | Operation::Remind | Operation::Revoke | Operation::Erase => {
            !op.takes_positional() || participant.is_some()
        }
        Operation::Design => greeting.is_some() && reminder_days.is_some(),
        Operation::Invite => participant.is_some() && days.is_some(),
        Operation::Import => source.is_some(),
        Operation::Export => true,
        Operation::Respond | Operation::Calendar | Operation::Rights => token.is_some(),
        Operation::Submit => token.is_some() && text.is_some(),
    };
    if !valid {
        return Err(ParseError::Error);
    }
    Ok(Args {
        solution,
        as_of,
        op,
        greeting,
        reminder_days,
        design_feedback,
        design_calendar,
        retention_days,
        participant,
        days,
        source,
        content,
        token,
        consent,
        respond_message,
        respond_feedback,
        text,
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
        Some(std::ffi::CStr::from_ptr((*entry).pw_name).to_string_lossy().into_owned())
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
/// fast answer can never be echoed into a transcript.
fn read_passphrase(prompt: &str) -> Result<String, AuthFailure> {
    use rustix::termios::{tcgetattr, tcsetattr, LocalModes, OptionalActions};
    let fd = rustix::fs::open("/dev/tty", rustix::fs::OFlags::RDWR, rustix::fs::Mode::empty())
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
    confirm_prompt: &str,
    confirm_word: &str,
    password_prompt: &str,
    credential: &Credential,
) -> Result<(), AuthFailure> {
    let fd = rustix::fs::open("/dev/tty", rustix::fs::OFlags::RDWR, rustix::fs::Mode::empty())
        .map_err(|_| AuthFailure::TerminalRequired)?;
    let mut tty = std::fs::File::from(fd);
    eprint!("{confirm_prompt} ");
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
    if word != confirm_word {
        return Err(AuthFailure::NotConfirmed);
    }
    let secret = read_passphrase(password_prompt)?;
    if secret.is_empty() || secret.chars().count() > 1024 {
        return Err(AuthFailure::AuthFailed);
    }
    if crypto::scrypt_ok(&secret, &credential.salt, &credential.verifier) {
        Ok(())
    } else {
        Err(AuthFailure::AuthFailed)
    }
}

fn random_token() -> String {
    let mut bytes = [0u8; 32];
    rustix::rand::getrandom(&mut bytes[..], rustix::rand::GetRandomFlags::empty())
        .expect("the kernel provides getrandom");
    crypto::to_hex(&bytes)
}

// --- Register helpers ---------------------------------------------------------------

/// Python `_holder`: the participant whose open capability matches the
/// token. A revoked or erased capability is unknown, exactly like a foreign
/// token — refusal must not explain which link once existed.
fn holder<'a>(state: &'a State, token: &str) -> Option<(&'a String, &'a Invitation)> {
    let digest = crypto::token_digest(token);
    state.invitations.iter().find_map(|(participant, record)| {
        if state.revoked.contains(participant) || state.erased.contains(participant) {
            return None;
        }
        (record.token_digest == digest).then_some((participant, record))
    })
}

/// Python `_open_invitation`: unrevoked, unresponded, unexpired link.
fn open_invitation(state: &State, participant: &str, day: NaiveDate) -> bool {
    match state.invitations.get(participant) {
        Some(record) => {
            !state.revoked.contains(participant)
                && !state.erased.contains(participant)
                && !state.responses.contains_key(participant)
                && day <= record.expires_date
        }
        None => false,
    }
}

fn state_word_key(state: &State, participant: &str, day: NaiveDate) -> &'static str {
    if state.erased.contains(participant) {
        return "state_erased";
    }
    if state.revoked.contains(participant) {
        return "state_revoked";
    }
    if let Some(response) = state.responses.get(participant) {
        return if response.consent {
            "state_consented"
        } else {
            "state_declined"
        };
    }
    if let Some(record) = state.invitations.get(participant) {
        if record.expires_date < day {
            return "state_expired";
        }
    }
    "state_invited"
}

fn content_path(config: &Config, participant: &str, filename: &str) -> PathBuf {
    config.submissions.join(participant).join(filename)
}

/// Python `_load_content` + `_participant_content`: gather the stored
/// private content; a missing or invalid file is an honest unavailable
/// state, never silently dropped.
fn participant_content(
    config: &Config,
    participant: &str,
    response: Option<&Response>,
    submission_count: usize,
) -> Result<Map<String, Value>, ()> {
    let mut content = Map::new();
    if let Some(response) = response {
        if response.has_message {
            let text = load_content(config, &content_path(config, participant, "message.json"))?;
            content.insert("message".into(), Value::String(text));
        }
        if response.has_feedback {
            let text = load_content(config, &content_path(config, participant, "feedback.json"))?;
            content.insert("feedback".into(), Value::String(text));
        }
    }
    let mut submissions = Vec::new();
    for index in 1..=submission_count {
        let path = content_path(config, participant, &format!("{index}.json"));
        submissions.push(Value::String(load_content(config, &path)?));
    }
    content.insert("submissions".into(), Value::Array(submissions));
    Ok(content)
}

fn load_content(config: &Config, path: &Path) -> Result<String, ()> {
    let resolved = journal::solution_path(path, &config.config_path, &config.root).ok_or(())?;
    let value = journal::read_json_file(&resolved).map_err(|_| ())?;
    let fields = value.as_object().ok_or(())?;
    let expected = ["version", "scope", "participant", "time", "kind", "text"];
    if fields.len() != expected.len() || !expected.iter().all(|key| fields.contains_key(*key)) {
        return Err(());
    }
    if as_int(&fields["version"]) != Some(1)
        || !fields["participant"].as_str().is_some_and(is_id)
        || !matches!(
            fields["kind"].as_str(),
            Some("message") | Some("feedback") | Some("submission")
        )
        || !fields["text"].as_str().is_some_and(|t| is_text(t, CONTENT_LIMIT as usize))
    {
        return Err(());
    }
    let time = fields["time"].as_str().ok_or(())?;
    crate::text::instant(time).ok_or(())?;
    Ok(fields["text"].as_str().unwrap_or_default().to_string())
}

fn response_value(response: &Response) -> Value {
    let mut value = Map::new();
    value.insert("time".into(), Value::String(response.time.clone()));
    value.insert("consent".into(), Value::Bool(response.consent));
    value.insert("has_message".into(), Value::Bool(response.has_message));
    value.insert("has_feedback".into(), Value::Bool(response.has_feedback));
    Value::Object(value)
}

// --- Output ---------------------------------------------------------------------------

fn fail(m: &Messages, key: &str, code: u8, values: &[(&str, &str)]) -> ExitCode {
    eprintln!("{}", message(m, key, values));
    ExitCode::from(code)
}

fn show(m: &Messages, config: &Config, day: NaiveDate, state: &State) -> ExitCode {
    println!(
        "{}",
        message(
            m,
            "heading",
            &[("name", &config.name), ("date", &day.to_string())]
        )
    );
    println!("{}", m["boundary"]);
    match &state.design {
        None => println!("{}", m["design_none"]),
        Some(design) => {
            println!(
                "{}",
                message(
                    m,
                    "design_saved",
                    &[
                        ("time", &design.time),
                        ("actor", &design.actor),
                        (
                            "feedback",
                            &m[if design.feedback { "word_on" } else { "word_off" }].clone(),
                        ),
                        (
                            "calendar",
                            &m[if design.calendar { "word_on" } else { "word_off" }].clone(),
                        ),
                        ("reminder_days", &design.reminder_days.to_string()),
                        ("retention_days", &design.retention_days.to_string()),
                    ]
                )
            );
            println!("{}", design.greeting);
        }
    }
    if state.participants.is_empty() {
        println!("{}", m["invitations_none"]);
    }
    let mut participants = state.participants.clone();
    participants.sort();
    for participant in participants {
        let word = &m[state_word_key(state, &participant, day)].clone();
        match state.invitations.get(&participant) {
            _ if state.erased.contains(&participant) => println!(
                "{}",
                message(
                    m,
                    "row_closed",
                    &[("participant", &participant), ("state", word)]
                )
            ),
            None => println!(
                "{}",
                message(
                    m,
                    "row_closed",
                    &[("participant", &participant), ("state", word)]
                )
            ),
            Some(record) => println!(
                "{}",
                message(
                    m,
                    "row",
                    &[
                        ("participant", &participant),
                        ("state", word),
                        ("expires", &record.expires),
                        (
                            "reminders",
                            &state.reminders.get(&participant).map_or(0, Vec::len).to_string(),
                        ),
                        (
                            "submissions",
                            &state.submissions.get(&participant).map_or(0, Vec::len).to_string(),
                        ),
                    ]
                )
            ),
        }
    }
    ExitCode::SUCCESS
}

/// Python `_export_rows`: the minimized register projection; `content`
/// adds the private participant text (ceremony-gated).
fn export_rows(
    m: &Messages,
    config: &Config,
    day: NaiveDate,
    state: &State,
    with_content: bool,
) -> Result<Vec<Value>, ExitCode> {
    let mut participants = state.participants.clone();
    participants.sort();
    let mut rows = Vec::new();
    for participant in participants {
        if state.erased.contains(&participant) {
            let mut row = Map::new();
            row.insert("participant".into(), Value::String(participant.clone()));
            row.insert("state".into(), Value::String("erased".into()));
            rows.push(Value::Object(row));
            continue;
        }
        let record = state.invitations.get(&participant);
        let response = state.responses.get(&participant);
        let submissions = state.submissions.get(&participant).map(Vec::as_slice).unwrap_or(&[]);
        let state_word = if state.revoked.contains(&participant) {
            "revoked"
        } else if let Some(response) = response {
            if response.consent {
                "consented"
            } else {
                "declined"
            }
        } else if let Some(record) = record {
            if record.expires_date < day {
                "expired"
            } else {
                "invited"
            }
        } else {
            "closed"
        };
        let mut row = Map::new();
        row.insert("participant".into(), Value::String(participant.clone()));
        row.insert("state".into(), Value::String(state_word.into()));
        row.insert(
            "invitation".into(),
            match record {
                None => Value::Null,
                Some(record) => {
                    let mut invitation = Map::new();
                    invitation.insert("issued".into(), Value::String(record.issued.clone()));
                    invitation.insert("expires".into(), Value::String(record.expires.clone()));
                    invitation.insert("origin".into(), Value::String(record.origin.clone()));
                    Value::Object(invitation)
                }
            },
        );
        row.insert(
            "response".into(),
            match response {
                None => Value::Null,
                Some(response) => response_value(response),
            },
        );
        row.insert(
            "reminders".into(),
            Value::Array(
                state
                    .reminders
                    .get(&participant)
                    .map(|days| {
                        days.iter()
                            .map(|day| Value::String(day.to_string()))
                            .collect()
                    })
                    .unwrap_or_default(),
            ),
        );
        row.insert(
            "submissions".into(),
            Value::Array(
                submissions
                    .iter()
                    .map(|submission| {
                        let mut value = Map::new();
                        value.insert("time".into(), Value::String(submission.time.clone()));
                        value.insert("digest".into(), Value::String(submission.digest.clone()));
                        value.insert("size".into(), Value::from(submission.size));
                        Value::Object(value)
                    })
                    .collect(),
            ),
        );
        if with_content {
            let content = participant_content(config, &participant, response, submissions.len())
                .map_err(|_| fail(m, "storage_unavailable", 1, &[]))?;
            row.insert("content".into(), Value::Object(content));
        }
        rows.push(Value::Object(row));
    }
    Ok(rows)
}

// --- Entry point --------------------------------------------------------------------

pub fn run(arguments: &[String]) -> ExitCode {
    let lang = match std::env::var("PARTICIPATION_LANG") {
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
    let m = match crate::messages::load_block(&root, "participation", lang) {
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
    if args.op.is_mutation() && args.as_of.is_some() {
        return fail(&m, "invalid_arguments", 2, &[]);
    }
    if args.op.takes_positional()
        && !args.participant.as_deref().is_some_and(is_id)
        && matches!(args.op, Operation::Invite | Operation::Remind | Operation::Revoke | Operation::Erase)
    {
        return fail(&m, "invalid_participant", 2, &[]);
    }
    if args.op == Operation::Design {
        let greeting = args.greeting.as_deref().unwrap_or_default();
        let reminder_days = args.reminder_days.unwrap_or_default();
        let retention_days = args.retention_days;
        if !is_text(greeting, GREETING_LIMIT)
            || !REMINDER_DAYS.contains(&reminder_days)
            || !RETENTION_DAYS.contains(&retention_days)
        {
            return fail(&m, "invalid_design", 2, &[]);
        }
    }
    if matches!(
        args.op,
        Operation::Respond | Operation::Submit | Operation::Calendar | Operation::Rights
    ) && !args.token.as_deref().is_some_and(|token| is_hex(token, 64))
    {
        return fail(&m, "invalid_arguments", 2, &[]);
    }
    if args.op == Operation::Import {
        let source = Path::new(args.source.as_deref().unwrap_or_default());
        let text_ok = args
            .source
            .as_deref()
            .is_some_and(|value| is_text(value, 200));
        if !text_ok
            || source.is_absolute()
            || source
                .components()
                .any(|part| part == Component::ParentDir)
        {
            return fail(&m, "invalid_arguments", 2, &[]);
        }
    }
    for (value, limit) in [
        (args.respond_message.as_deref(), TEXT_LIMIT),
        (args.respond_feedback.as_deref(), TEXT_LIMIT),
        (args.text.as_deref(), CONTENT_LIMIT as usize),
    ] {
        if let Some(value) = value {
            if !is_text(value, limit) {
                return fail(&m, "invalid_text", 2, &[("limit", &limit.to_string())]);
            }
        }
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

    if args.op.is_organizer() && !config.organizers.contains(&actor) {
        return fail(&m, "denied", 1, &[]);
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

    if args.op == Operation::Rights {
        let token = args.token.as_deref().expect("validated");
        let Some((participant, record)) = holder(&state, token) else {
            return fail(&m, "unknown_token", 1, &[]);
        };
        if record.expires_date < day {
            return fail(&m, "link_expired", 1, &[("expires", &record.expires)]);
        }
        let response = state.responses.get(participant);
        let submission_count = state
            .submissions
            .get(participant)
            .map_or(0, Vec::len);
        let content = match participant_content(&config, participant, response, submission_count) {
            Ok(content) => content,
            Err(()) => return fail(&m, "storage_unavailable", 1, &[]),
        };
        let mut payload = Map::new();
        payload.insert("participant".into(), Value::String(participant.clone()));
        payload.insert("scope".into(), Value::String(config.scope.clone()));
        let mut invitation = Map::new();
        invitation.insert("issued".into(), Value::String(record.issued.clone()));
        invitation.insert("expires".into(), Value::String(record.expires.clone()));
        invitation.insert("origin".into(), Value::String(record.origin.clone()));
        payload.insert("invitation".into(), Value::Object(invitation));
        payload.insert(
            "response".into(),
            match response {
                None => Value::Null,
                Some(response) => response_value(response),
            },
        );
        payload.insert(
            "reminders".into(),
            Value::Array(
                state
                    .reminders
                    .get(participant)
                    .map(|days| {
                        days.iter()
                            .map(|day| Value::String(day.to_string()))
                            .collect()
                    })
                    .unwrap_or_default(),
            ),
        );
        payload.insert("content".into(), Value::Object(content));
        match journal::dumps_pretty(&Value::Object(payload)) {
            Some(text) => println!("{text}"),
            None => return fail(&m, "storage_unavailable", 1, &[]),
        }
        return ExitCode::SUCCESS;
    }

    let mut records: Vec<Record>;
    let mut content_ops: Vec<journal::ContentOp> = Vec::new();
    let success: Box<dyn FnOnce(&Messages) -> ExitCode>;

    match args.op {
        Operation::Respond | Operation::Submit | Operation::Calendar => {
            let token = args.token.as_deref().expect("validated");
            let Some((participant, record)) = holder(&state, token) else {
                return fail(&m, "unknown_token", 1, &[]);
            };
            if record.expires_date < day {
                return fail(&m, "link_expired", 1, &[("expires", &record.expires)]);
            }
            let participant = participant.clone();
            let response = state.responses.get(&participant).cloned();
            match args.op {
                Operation::Respond => {
                    if response.is_some() {
                        return fail(&m, "duplicate_response", 1, &[]);
                    }
                    if args.respond_feedback.is_some()
                        && !state.design.as_ref().is_some_and(|design| design.feedback)
                    {
                        return fail(&m, "feedback_closed", 1, &[]);
                    }
                    let has_message = args.respond_message.is_some();
                    let has_feedback = args.respond_feedback.is_some();
                    let time_text = Utc::now().format("%Y-%m-%dT%H:%M:%SZ").to_string();
                    if let Some(text) = &args.respond_message {
                        content_ops.push(journal::ContentOp::Store {
                            path: content_path(&config, &participant, "message.json"),
                            scope: config.scope.clone(),
                            participant: participant.clone(),
                            time: time_text.clone(),
                            kind: "message",
                            text: text.clone(),
                        });
                    }
                    if let Some(text) = &args.respond_feedback {
                        content_ops.push(journal::ContentOp::Store {
                            path: content_path(&config, &participant, "feedback.json"),
                            scope: config.scope.clone(),
                            participant: participant.clone(),
                            time: time_text.clone(),
                            kind: "feedback",
                            text: text.clone(),
                        });
                    }
                    records = vec![Record {
                        action: journal::ACTION_RESPONDED,
                        actor: actor.clone(),
                        data: serde_json::json!({
                            "participant": participant,
                            "consent": args.consent,
                            "has_message": has_message,
                            "has_feedback": has_feedback,
                        }),
                    }];
                    let name = participant.clone();
                    success = Box::new(move |m: &Messages| {
                        println!(
                            "{}",
                            message(m, journal::ACTION_RESPONDED, &[("participant", &name)])
                        );
                        ExitCode::SUCCESS
                    });
                }
                Operation::Submit => {
                    let Some(response) = response.as_ref() else {
                        return fail(&m, "no_response", 1, &[]);
                    };
                    if !response.consent {
                        return fail(&m, "consent_required", 1, &[]);
                    }
                    let text = args.text.as_deref().expect("validated");
                    let digest = crypto::to_hex(&crypto::sha256(text.as_bytes()));
                    let size = text.chars().count() as i64;
                    let index = state.submissions.get(&participant).map_or(0, Vec::len) + 1;
                    let time_text = Utc::now().format("%Y-%m-%dT%H:%M:%SZ").to_string();
                    content_ops.push(journal::ContentOp::Store {
                        path: content_path(&config, &participant, &format!("{index}.json")),
                        scope: config.scope.clone(),
                        participant: participant.clone(),
                        time: time_text,
                        kind: "submission",
                        text: text.to_string(),
                    });
                    records = vec![Record {
                        action: journal::ACTION_SUBMITTED,
                        actor: actor.clone(),
                        data: serde_json::json!({
                            "participant": participant,
                            "digest": digest,
                            "size": size,
                        }),
                    }];
                    let name = participant.clone();
                    success = Box::new(move |m: &Messages| {
                        println!(
                            "{}",
                            message(
                                m,
                                journal::ACTION_SUBMITTED,
                                &[
                                    ("participant", &name),
                                    ("size", &size.to_string()),
                                ]
                            )
                        );
                        ExitCode::SUCCESS
                    });
                }
                _ => {
                    let Some(response) = response.as_ref() else {
                        return fail(&m, "no_response", 1, &[]);
                    };
                    if !response.consent {
                        return fail(&m, "consent_required", 1, &[]);
                    }
                    if !state.design.as_ref().is_some_and(|design| design.calendar) {
                        return fail(&m, "calendar_closed", 1, &[]);
                    }
                    records = vec![Record {
                        action: journal::ACTION_CALENDAR,
                        actor: actor.clone(),
                        data: serde_json::json!({ "participant": participant }),
                    }];
                    let name = participant.clone();
                    let solution_name = config.name.clone();
                    success = Box::new(move |m: &Messages| {
                        println!("{}", message(m, "calendar_text", &[("name", &solution_name)]));
                        println!(
                            "{}",
                            message(m, journal::ACTION_CALENDAR, &[("participant", &name)])
                        );
                        ExitCode::SUCCESS
                    });
                }
            }
        }
        Operation::Design => {
            let design = DesignValues {
                greeting: args.greeting.clone().expect("validated"),
                feedback: args.design_feedback == "on",
                calendar: args.design_calendar == "on",
                reminder_days: args.reminder_days.expect("validated"),
                retention_days: args.retention_days,
            };
            if let Some(current) = &state.design {
                if current.greeting == design.greeting
                    && current.feedback == design.feedback
                    && current.calendar == design.calendar
                    && current.reminder_days == design.reminder_days
                    && current.retention_days == design.retention_days
                {
                    return fail(&m, "unchanged", 1, &[]);
                }
            }
            records = vec![Record {
                action: journal::ACTION_DESIGN,
                actor: actor.clone(),
                data: serde_json::json!({
                    "greeting": design.greeting,
                    "feedback": design.feedback,
                    "calendar": design.calendar,
                    "reminder_days": design.reminder_days,
                    "retention_days": design.retention_days,
                }),
            }];
            success = Box::new(|m: &Messages| {
                println!("{}", m[journal::ACTION_DESIGN]);
                ExitCode::SUCCESS
            });
        }
        Operation::Invite | Operation::Import => {
            if state.design.is_none() {
                return fail(&m, "not_designed", 1, &[]);
            }
            struct Entry {
                participant: String,
                days: i64,
            }
            let entries: Vec<Entry>;
            let origin: &str;
            if args.op == Operation::Invite {
                let days = args.days.expect("validated");
                if !(1..=config.valid_days).contains(&days) {
                    return fail(&m, "invalid_days", 2, &[("limit", &config.valid_days.to_string())]);
                }
                let participant = args.participant.clone().expect("validated");
                if open_invitation(&state, &participant, day) {
                    return fail(&m, "duplicate_invitation", 1, &[("participant", &participant)]);
                }
                entries = vec![Entry { participant, days }];
                origin = "invite";
            } else {
                let source = args.source.as_deref().expect("validated");
                let path = config.root.join(source);
                let Ok(resolved) = std::fs::canonicalize(&path) else {
                    return fail(&m, "invalid_import", 1, &[]);
                };
                let Some(confined) = journal::solution_path(&resolved, &config.config_path, &config.root)
                else {
                    return fail(&m, "invalid_import", 1, &[]);
                };
                let Ok(value) = journal::read_json_file(&confined) else {
                    return fail(&m, "invalid_import", 1, &[]);
                };
                let Some(items) = value.as_array() else {
                    return fail(&m, "invalid_import", 1, &[]);
                };
                if items.is_empty() || items.len() > IMPORT_LIMIT {
                    return fail(&m, "invalid_import", 1, &[]);
                }
                let mut parsed = Vec::new();
                for item in items {
                    let Some(fields) = item.as_object() else {
                        return fail(&m, "invalid_import", 1, &[]);
                    };
                    if fields.len() != 2
                        || !fields.contains_key("participant")
                        || !fields.contains_key("days")
                    {
                        return fail(&m, "invalid_import", 1, &[]);
                    }
                    let Some(participant) = fields["participant"].as_str().filter(|p| is_id(p))
                    else {
                        return fail(&m, "invalid_import", 1, &[]);
                    };
                    let Some(days) = as_int(&fields["days"]) else {
                        return fail(&m, "invalid_import", 1, &[]);
                    };
                    parsed.push(Entry {
                        participant: participant.to_string(),
                        days,
                    });
                }
                entries = parsed;
                origin = "import";
            }
            let mut seen = std::collections::HashSet::new();
            for entry in &entries {
                if !(1..=config.valid_days).contains(&entry.days) {
                    return if args.op == Operation::Import {
                        fail(&m, "invalid_import", 1, &[])
                    } else {
                        fail(&m, "invalid_days", 2, &[("limit", &config.valid_days.to_string())])
                    };
                }
                if !seen.insert(entry.participant.clone())
                    || open_invitation(&state, &entry.participant, day)
                {
                    return if args.op == Operation::Import {
                        fail(&m, "invalid_import", 1, &[])
                    } else {
                        fail(
                            &m,
                            "duplicate_invitation",
                            1,
                            &[("participant", &entry.participant)],
                        )
                    };
                }
            }
            let mut issued: Vec<(String, String, String)> = Vec::new();
            records = Vec::new();
            for entry in &entries {
                let token = random_token();
                let expires = (now.date_naive()
                    + chrono::Duration::days(entry.days))
                .to_string();
                records.push(Record {
                    action: journal::ACTION_ISSUED,
                    actor: actor.clone(),
                    data: serde_json::json!({
                        "participant": entry.participant,
                        "days": entry.days,
                        "expires": expires,
                        "token_digest": crypto::token_digest(&token),
                        "origin": origin,
                    }),
                });
                issued.push((entry.participant.clone(), expires, token));
            }
            let is_import = args.op == Operation::Import;
            let single = args.participant.clone().unwrap_or_default();
            success = Box::new(move |m: &Messages| {
                for (participant, expires, token) in &issued {
                    println!(
                        "{}",
                        message(
                            m,
                            "token_issued",
                            &[("participant", participant), ("expires", expires)]
                        )
                    );
                    println!("{}", message(m, "token_line", &[("token", token)]));
                }
                println!("{}", m["token_hint"]);
                if is_import {
                    println!(
                        "{}",
                        message(m, "imported", &[("count", &issued.len().to_string())])
                    );
                } else {
                    println!(
                        "{}",
                        message(m, journal::ACTION_ISSUED, &[("participant", &single)])
                    );
                }
                ExitCode::SUCCESS
            });
        }
        Operation::Remind => {
            let Some(design) = state.design.as_ref() else {
                return fail(&m, "not_designed", 1, &[]);
            };
            let participant = args.participant.clone().expect("validated");
            if !open_invitation(&state, &participant, day) {
                return fail(&m, "not_active", 1, &[("participant", &participant)]);
            }
            let interval = design.reminder_days;
            let sent = state.reminders.get(&participant);
            if let Some(last) = sent.and_then(|days| days.last()) {
                if (day - *last).num_days() < interval {
                    return fail(
                        &m,
                        "rate_limited",
                        1,
                        &[
                            ("participant", &participant),
                            ("time", &last.to_string()),
                            ("days", &interval.to_string()),
                        ],
                    );
                }
            }
            let count = sent.map_or(0, Vec::len);
            let key = crypto::reminder_key(&config.scope, &participant, count);
            let time_text = now.format("%Y-%m-%dT%H:%M:%SZ").to_string();
            // Python `json.dumps(message)`: default separators ", " and ": ".
            let payload = format!(
                "{{\"version\": 1, \"kind\": \"participation-reminder\", \"scope\": {}, \
                 \"participant\": {}, \"idempotency_key\": {}, \"time\": {}}}",
                serde_json_field(&config.scope),
                serde_json_field(&participant),
                serde_json_field(&key),
                serde_json_field(&time_text),
            );
            if crate::delivery::deliver_local(&config.config_path, &config.root, &config.endpoint, &payload)
                .is_err()
            {
                return fail(&m, "messaging_unavailable", 1, &[]);
            }
            records = vec![Record {
                action: journal::ACTION_REMINDED,
                actor: actor.clone(),
                data: serde_json::json!({
                    "participant": participant,
                    "idempotency_key": key,
                }),
            }];
            let name = participant.clone();
            success = Box::new(move |m: &Messages| {
                println!(
                    "{}",
                    message(m, journal::ACTION_REMINDED, &[("participant", &name)])
                );
                ExitCode::SUCCESS
            });
        }
        Operation::Export => {
            if args.content {
                println!(
                    "{}",
                    message(
                        &m,
                        "preview_export",
                        &[("participants", &state.participants.len().to_string())]
                    )
                );
                let _ = std::io::stdout().flush();
                let Some(credential) = config.credentials.get(&actor) else {
                    return fail(&m, "auth_failed", 1, &[]);
                };
                if let Err(failure) = confirm_and_authenticate(
                    &m["export_prompt"],
                    &m["export_word"],
                    &m["password"],
                    credential,
                ) {
                    return fail(&m, failure.key(), 1, &[]);
                }
            }
            let rows = match export_rows(&m, &config, day, &state, args.content) {
                Ok(rows) => rows,
                Err(code) => return code,
            };
            records = vec![Record {
                action: journal::ACTION_EXPORTED,
                actor: actor.clone(),
                data: serde_json::json!({ "content": args.content }),
            }];
            let included = args.content;
            success = Box::new(move |m: &Messages| {
                match journal::dumps_pretty(&Value::Array(rows)) {
                    Some(text) => println!("{text}"),
                    None => return fail(m, "storage_unavailable", 1, &[]),
                }
                let word = &m[if included { "word_on" } else { "word_off" }].clone();
                eprintln!(
                    "{}",
                    message(m, journal::ACTION_EXPORTED, &[("content", word)])
                );
                ExitCode::SUCCESS
            });
        }
        Operation::Revoke => {
            let participant = args.participant.clone().expect("validated");
            if !state.invitations.contains_key(&participant)
                || state.revoked.contains(&participant)
                || state.erased.contains(&participant)
            {
                return fail(&m, "not_active", 1, &[("participant", &participant)]);
            }
            records = vec![Record {
                action: journal::ACTION_REVOKED,
                actor: actor.clone(),
                data: serde_json::json!({ "participant": participant }),
            }];
            let name = participant.clone();
            success = Box::new(move |m: &Messages| {
                println!(
                    "{}",
                    message(m, journal::ACTION_REVOKED, &[("participant", &name)])
                );
                ExitCode::SUCCESS
            });
        }
        Operation::Erase => {
            let participant = args.participant.clone().expect("validated");
            if !state.participants.contains(&participant) {
                return fail(&m, "unknown_participant", 1, &[("participant", &participant)]);
            }
            if state.erased.contains(&participant) {
                return fail(&m, "already_erased", 1, &[("participant", &participant)]);
            }
            println!(
                "{}",
                message(&m, "preview_erase", &[("participant", &participant)])
            );
            let _ = std::io::stdout().flush();
            let Some(credential) = config.credentials.get(&actor) else {
                return fail(&m, "auth_failed", 1, &[]);
            };
            let prompt = message(&m, "erase_prompt", &[("participant", &participant)]);
            if let Err(failure) =
                confirm_and_authenticate(&prompt, &m["erase_word"], &m["password"], credential)
            {
                return fail(&m, failure.key(), 1, &[]);
            }
            content_ops.push(journal::ContentOp::RemoveDir {
                path: config.submissions.join(&participant),
            });
            records = vec![Record {
                action: journal::ACTION_ERASED,
                actor: actor.clone(),
                data: serde_json::json!({ "participant": participant }),
            }];
            let name = participant.clone();
            success = Box::new(move |m: &Messages| {
                println!(
                    "{}",
                    message(m, journal::ACTION_ERASED, &[("participant", &name)])
                );
                ExitCode::SUCCESS
            });
        }
        Operation::Show | Operation::Rights => unreachable!("handled above"),
    }

    // Python: a failed content write (`after is not None`) is
    // `storage_failed`; anything else is the unavailable journal.
    let has_content_ops = !content_ops.is_empty()
        || matches!(args.op, Operation::Erase);
    match journal::append(
        &config.journal,
        &config.scope,
        config.valid_days,
        events_len,
        records,
        content_ops,
    ) {
        Ok(Some(journal::Failure::Conflict)) => fail(&m, "conflict", 1, &[]),
        Ok(None) => success(&m),
        Err(_) => {
            if has_content_ops {
                fail(&m, "storage_failed", 1, &[])
            } else {
                fail(&m, "journal_unavailable", 1, &[])
            }
        }
    }
}

struct DesignValues {
    greeting: String,
    feedback: bool,
    calendar: bool,
    reminder_days: i64,
    retention_days: i64,
}

/// A JSON string field rendered with Python `json.dumps` default escaping.
fn serde_json_field(value: &str) -> String {
    mn_core::json::dumps_string(value)
}
