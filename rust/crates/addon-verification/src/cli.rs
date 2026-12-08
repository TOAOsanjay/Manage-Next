//! Parity CLI: `mn-verification SOLUTION [--register SUBJECT NAME |
//! --approve SUBJECT | --deny SUBJECT | --grant-exception SUBJECT --expires
//! TIMESTAMP | --revoke-exception SUBJECT] --reason TEXT`.
//!
//! Argument handling mirrors the Python block's argparse surface
//! (`allow_abbrev=False`, custom help/error text, exit codes 0/1/2), and the
//! run flow mirrors `verification.py::_run` step for step: validation, then
//! configuration, then the access decision, then policy, journal, plan,
//! terminal ceremony and the locked atomic record.

use std::path::PathBuf;
use std::process::ExitCode;

use mn_core::catalog::Messages;

use crate::auth;
use crate::config;
use crate::journal;
use crate::messages::message;
use crate::register::{self, Change, Operation};

pub struct Args {
    pub solution: PathBuf,
    pub register: Option<[String; 2]>,
    pub approve: Option<String>,
    pub deny: Option<String>,
    pub grant_exception: Option<String>,
    pub revoke_exception: Option<String>,
    pub expires: Option<String>,
    pub reason: Option<String>,
}

pub enum Parse {
    Ok(Box<Args>),
    Help,
    Error,
}

fn is_negative_number(value: &str) -> bool {
    let Some(rest) = value.strip_prefix('-') else {
        return false;
    };
    !rest.is_empty() && rest.bytes().all(|b| b.is_ascii_digit())
        || (rest.contains('.') && rest.bytes().all(|b| b.is_ascii_digit() || b == b'.'))
}

/// Single-value option names, plus the one two-value option.
const OPTIONS: [&str; 7] = [
    "--register",
    "--approve",
    "--deny",
    "--grant-exception",
    "--revoke-exception",
    "--expires",
    "--reason",
];

fn known_option(arg: &str) -> bool {
    OPTIONS.contains(&arg)
}

/// Take the next argument as an option value: argparse refuses values that
/// look like options (negative numbers excepted).
fn take_value<'a>(iter: &mut impl Iterator<Item = &'a String>) -> Option<&'a String> {
    let value = iter.next()?;
    if value.starts_with('-') && !is_negative_number(value) {
        return None;
    }
    Some(value)
}

pub fn parse_args(args: &[String]) -> Parse {
    let mut parsed = Args {
        solution: PathBuf::new(),
        register: None,
        approve: None,
        deny: None,
        grant_exception: None,
        revoke_exception: None,
        expires: None,
        reason: None,
    };
    let mut have_solution = false;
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
                _ => {}
            }
            if let Some(option) = OPTIONS.iter().find(|option| arg == **option) {
                if option == &"--register" {
                    let Some(first) = take_value(&mut iter) else {
                        return Parse::Error;
                    };
                    let Some(second) = take_value(&mut iter) else {
                        return Parse::Error;
                    };
                    parsed.register = Some([first.clone(), second.clone()]);
                } else {
                    let Some(value) = take_value(&mut iter) else {
                        return Parse::Error;
                    };
                    assign(&mut parsed, option, value.clone());
                }
                continue;
            }
            if let Some((option, rest)) = arg.split_once('=') {
                if known_option(option) {
                    if option == "--register" {
                        // argparse: `--register=X` supplies the first of two values.
                        let Some(second) = take_value(&mut iter) else {
                            return Parse::Error;
                        };
                        parsed.register = Some([rest.to_string(), second.clone()]);
                    } else {
                        assign(&mut parsed, option, rest.to_string());
                    }
                    continue;
                }
            }
            if arg.starts_with('-') && !is_negative_number(arg) {
                return Parse::Error;
            }
        }
        if have_solution {
            return Parse::Error;
        }
        have_solution = true;
        parsed.solution = PathBuf::from(arg);
    }
    if !have_solution {
        return Parse::Error;
    }
    Parse::Ok(Box::new(parsed))
}

fn assign(parsed: &mut Args, option: &str, value: String) {
    match option {
        "--approve" => parsed.approve = Some(value),
        "--deny" => parsed.deny = Some(value),
        "--grant-exception" => parsed.grant_exception = Some(value),
        "--revoke-exception" => parsed.revoke_exception = Some(value),
        "--expires" => parsed.expires = Some(value),
        "--reason" => parsed.reason = Some(value),
        _ => {}
    }
}

fn language() -> &'static str {
    match std::env::var("VERIFICATION_LANG") {
        Ok(value) if value == "nl" => "nl",
        _ => "en",
    }
}

pub fn run(args: &[String]) -> ExitCode {
    let root = match mn_core::catalog::project_root() {
        Ok(root) => root,
        Err(error) => {
            eprintln!("{error}");
            return ExitCode::from(1);
        }
    };
    let lang = language();
    let messages = match crate::messages::load(&root, lang) {
        Ok(messages) => messages,
        Err(error) => {
            eprintln!("{error}");
            return ExitCode::from(1);
        }
    };
    let args = match parse_args(args) {
        Parse::Ok(args) => args,
        Parse::Help => {
            println!("{}", message(&messages, "help"));
            return ExitCode::SUCCESS;
        }
        Parse::Error => {
            eprintln!(
                "{}\n{}\n",
                message(&messages, "usage"),
                message(&messages, "invalid_arguments")
            );
            return ExitCode::from(2);
        }
    };
    match execute(&args, &messages) {
        Ok(code) => code,
        Err(key) => error(&messages, key, ExitCode::from(1)),
    }
}

fn error(messages: &Messages, key: &str, code: ExitCode) -> ExitCode {
    eprintln!("{}", message(messages, key));
    code
}

/// The `_run` flow. `Err(key)` is an exit-1 refusal printed on stderr;
/// argument and configuration failures return exit 2 directly, like Python.
fn execute(args: &Args, messages: &Messages) -> Result<ExitCode, &'static str> {
    let operation = match selected_operation(args) {
        Err(()) => return Ok(error(messages, "invalid_change", ExitCode::from(2))),
        Ok(operation) => operation,
    };
    if operation.is_none() != args.reason.is_none() || !valid(operation, args) {
        return Ok(error(messages, "invalid_change", ExitCode::from(2)));
    }
    let loaded = match config::load(&args.solution) {
        Ok(loaded) => loaded,
        Err(_) => return Ok(error(messages, "invalid_solution", ExitCode::from(2))),
    };
    let Some(actor) = auth::actor() else {
        return Ok(error(messages, "invalid_solution", ExitCode::from(2)));
    };
    // The access decision comes before the policy checks, like the Python block.
    let is_reviewer = loaded
        .reviewers
        .as_object()
        .is_some_and(|reviewers| reviewers.contains_key(&actor));
    if !loaded.readers.contains(&actor) || (operation.is_some() && !is_reviewer) {
        return Err("denied");
    }
    let solution = match config::check_policy(loaded) {
        Ok(solution) => solution,
        Err(_) => return Ok(error(messages, "invalid_solution", ExitCode::from(2))),
    };
    let loaded_journal = match journal::read(&solution) {
        Ok(loaded) => loaded,
        Err(_) => return Err("journal_unavailable"),
    };
    let register = match register::fold(&loaded_journal.events) {
        Ok(register) => register,
        Err(_) => return Err("journal_unavailable"),
    };
    let now = auth::now();
    if operation.is_none() {
        show(messages, &solution, &register, &now);
        return Ok(ExitCode::SUCCESS);
    }
    let operation = operation.expect("change operation selected");
    let reason = args.reason.as_deref().expect("reason validated present");
    let change = match change(operation, args, reason) {
        Some(change) => change,
        None => return Ok(error(messages, "invalid_change", ExitCode::from(2))),
    };
    let (additions, preview) = register::plan(messages, &change, &register, &now)?;
    println!("{}", title(messages, &solution.name));
    println!("{}", message(messages, "boundary"));
    println!("{preview}");
    println!(
        "{}",
        mn_core::format::format_with(message(messages, "reason"), &[("reason", reason)])
            .unwrap_or_default()
    );
    std::io::Write::flush(&mut std::io::stdout()).ok();
    let credential = &solution
        .reviewers
        .iter()
        .find(|(user, _)| *user == actor)
        .expect("reviewer membership checked above")
        .1;
    auth::confirm_and_authenticate(messages, credential)?;
    let records: Vec<_> = additions
        .iter()
        .map(|event| journal::new_record(&solution, event, &actor, reason, &now))
        .collect();
    match journal::record(&solution, &records, loaded_journal.raw.len()) {
        Ok(true) => {}
        Ok(false) => return Err("conflict"),
        Err(_) => return Err("journal_unavailable"),
    }
    println!("{}", message(messages, "recorded"));
    Ok(ExitCode::SUCCESS)
}

fn title(messages: &Messages, name: &str) -> String {
    mn_core::format::format_with(message(messages, "title"), &[("name", name)]).unwrap_or_default()
}

fn show(
    messages: &Messages,
    solution: &config::Solution,
    register: &register::Register,
    now: &str,
) {
    println!("{}", title(messages, &solution.name));
    println!("{}", message(messages, "boundary"));
    if register.subjects.is_empty() {
        println!("{}", message(messages, "empty"));
    }
    print!("{}", register::render_body(messages, register, now));
}

/// `_operation`: exactly one selected change, `Ok(None)` for a read,
/// `Err(())` for the multiple-operations refusal.
fn selected_operation(args: &Args) -> Result<Option<Operation>, ()> {
    let selected: Vec<Operation> = [
        args.register.as_ref().map(|_| Operation::Register),
        args.approve.as_ref().map(|_| Operation::Approve),
        args.deny.as_ref().map(|_| Operation::Deny),
        args.grant_exception.as_ref().map(|_| Operation::Grant),
        args.revoke_exception.as_ref().map(|_| Operation::Revoke),
    ]
    .into_iter()
    .flatten()
    .collect();
    match selected.len() {
        0 => Ok(None),
        1 => Ok(Some(selected[0])),
        _ => Err(()),
    }
}

fn change<'a>(operation: Operation, args: &'a Args, reason: &'a str) -> Option<Change<'a>> {
    match operation {
        Operation::Register => {
            let [subject, name] = args.register.as_ref()?;
            Some(Change {
                operation,
                subject,
                name: Some(name),
                expires: None,
                reason,
            })
        }
        Operation::Approve => Some(Change {
            operation,
            subject: args.approve.as_deref()?,
            name: None,
            expires: None,
            reason,
        }),
        Operation::Deny => Some(Change {
            operation,
            subject: args.deny.as_deref()?,
            name: None,
            expires: None,
            reason,
        }),
        Operation::Grant => Some(Change {
            operation,
            subject: args.grant_exception.as_deref()?,
            name: None,
            expires: Some(args.expires.as_deref()?),
            reason,
        }),
        Operation::Revoke => Some(Change {
            operation,
            subject: args.revoke_exception.as_deref()?,
            name: None,
            expires: None,
            reason,
        }),
    }
}

/// `_valid`: identifier subjects, printable names and reasons, canonical
/// expiry for grants, `--expires` only with `--grant-exception`.
fn valid(operation: Option<Operation>, args: &Args) -> bool {
    let Some(operation) = operation else {
        return true;
    };
    let Some(reason) = args.reason.as_deref() else {
        return false;
    };
    if !register::is_text(reason, 200) {
        return false;
    }
    if args.expires.is_some() != matches!(operation, Operation::Grant) {
        return false;
    }
    match operation {
        Operation::Register => match &args.register {
            Some([subject, name]) => {
                register::is_identifier(subject) && register::is_text(name, 200)
            }
            None => false,
        },
        Operation::Approve => args.approve.as_deref().is_some_and(register::is_identifier),
        Operation::Deny => args.deny.as_deref().is_some_and(register::is_identifier),
        Operation::Grant => {
            args.grant_exception
                .as_deref()
                .is_some_and(register::is_identifier)
                && args
                    .expires
                    .as_deref()
                    .is_some_and(mn_core::time::is_canonical_utc)
        }
        Operation::Revoke => args
            .revoke_exception
            .as_deref()
            .is_some_and(register::is_identifier),
    }
}

#[cfg(test)]
mod tests {
    use super::{is_negative_number, parse_args, Parse};
    use std::path::Path;

    fn args(values: &[&str]) -> Vec<String> {
        values.iter().map(|value| value.to_string()).collect()
    }

    #[test]
    fn parses_the_contract_surface() {
        match parse_args(&args(&["solution.json"])) {
            Parse::Ok(parsed) => {
                assert_eq!(parsed.solution, Path::new("solution.json"));
                assert!(parsed.register.is_none() && parsed.reason.is_none());
            }
            _ => panic!("expected parse"),
        }
        match parse_args(&args(&[
            "solution.json",
            "--register",
            "ada-v",
            "Ada",
            "--reason",
            "Synthetic",
        ])) {
            Parse::Ok(parsed) => {
                assert_eq!(parsed.register, Some(["ada-v".into(), "Ada".into()]));
                assert_eq!(parsed.reason.as_deref(), Some("Synthetic"));
            }
            _ => panic!("expected parse"),
        }
        match parse_args(&args(&[
            "solution.json",
            "--grant-exception",
            "ada-v",
            "--expires",
            "2027-01-01T00:00:00Z",
            "--reason=x",
        ])) {
            Parse::Ok(parsed) => {
                assert_eq!(parsed.grant_exception.as_deref(), Some("ada-v"));
                assert_eq!(parsed.expires.as_deref(), Some("2027-01-01T00:00:00Z"));
                assert_eq!(parsed.reason.as_deref(), Some("x"));
            }
            _ => panic!("expected parse"),
        }
    }

    #[test]
    fn help_wins_and_errors_exit_two() {
        assert!(matches!(parse_args(&args(&["--help"])), Parse::Help));
        assert!(matches!(
            parse_args(&args(&["-h", "--unknown"])),
            Parse::Help
        ));
        for bad in [
            vec![],
            vec!["--unknown"],
            vec!["a.json", "b.json"],
            vec!["a.json", "--approve"],
            vec!["a.json", "--register", "only-one", "--reason", "x"],
            vec!["a.json", "--approv", "ada-v"],
            vec!["a.json", "--approve", "--reason"],
        ] {
            assert!(
                matches!(parse_args(&args(&bad)), Parse::Error),
                "accepted {bad:?}"
            );
        }
    }

    #[test]
    fn negative_numbers_are_values_like_argparse() {
        assert!(is_negative_number("-1"));
        assert!(is_negative_number("-1.5"));
        assert!(!is_negative_number("-x"));
        match parse_args(&args(&["-1"])) {
            Parse::Ok(parsed) => assert_eq!(parsed.solution, Path::new("-1")),
            _ => panic!("negative number should be a positional"),
        }
        // Option values that look like options are refused.
        assert!(matches!(
            parse_args(&args(&["a.json", "--reason", "-x"])),
            Parse::Error
        ));
        assert!(matches!(
            parse_args(&args(&["a.json", "--reason", "-1"])),
            Parse::Ok(_)
        ));
    }

    #[test]
    fn double_dash_forces_positionals() {
        match parse_args(&args(&["--", "--weird-name.json"])) {
            Parse::Ok(parsed) => assert_eq!(parsed.solution, Path::new("--weird-name.json")),
            _ => panic!("expected positional after --"),
        }
    }
}
