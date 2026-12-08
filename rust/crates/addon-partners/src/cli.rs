//! Parity CLI: `mn-partners SOLUTION [operation] --reason TEXT`.
//!
//! Argument handling mirrors the sibling blocks' argparse-style surface
//! (`allow_abbrev=False`, custom help/error text, exit codes 0/1/2), and
//! the run flow mirrors the verification CLI step for step: validation,
//! configuration, access decision, policy, journal, plan, terminal
//! ceremony and the locked atomic record.

use std::path::PathBuf;
use std::process::ExitCode;

use mn_core::catalog::Messages;
use mn_core::time::is_canonical_utc;

use crate::auth;
use crate::config;
use crate::devices;
use crate::journal;
use crate::messages::message;
use crate::workspace::{self, Change, Operation, Role};

/// The operation options and their positional value counts.
const OPERATIONS: [(&str, usize); 14] = [
    ("--register-room", 2),
    ("--register-group", 2),
    ("--assign", 4),
    ("--unassign", 1),
    ("--issue-grant", 2),
    ("--revoke-grant", 1),
    ("--pair-device", 3),
    ("--complete-pairing", 1),
    ("--display-command", 2),
    ("--physical-command", 2),
    ("--submit-handoff", 3),
    ("--review-handoff", 2),
    ("--open-incident", 3),
    ("--close-incident", 1),
];

/// Auxiliary single-value options.
const AUX_OPTIONS: [&str; 5] = ["--org", "--room", "--expires", "--as", "--reason"];

pub struct Args {
    pub solution: PathBuf,
    pub operation: Option<(&'static str, Vec<String>)>,
    pub org: Option<String>,
    pub room: Option<String>,
    pub expires: Option<String>,
    pub as_account: Option<String>,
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

fn option_arity(name: &str) -> Option<usize> {
    if let Some((_, arity)) = OPERATIONS.iter().find(|(option, _)| *option == name) {
        return Some(*arity);
    }
    if AUX_OPTIONS.contains(&name) {
        return Some(1);
    }
    None
}

/// Take the next argument as an option value: values that look like options
/// are refused (negative numbers excepted), like argparse.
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
        operation: None,
        org: None,
        room: None,
        expires: None,
        as_account: None,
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
            let (name, inline) = match arg.split_once('=') {
                Some((name, rest)) if option_arity(name).is_some() => (name, Some(rest)),
                _ => (arg.as_str(), None),
            };
            if let Some(arity) = option_arity(name) {
                let mut values = Vec::with_capacity(arity);
                if let Some(first) = inline {
                    values.push(first.to_string());
                }
                while values.len() < arity {
                    let Some(value) = take_value(&mut iter) else {
                        return Parse::Error;
                    };
                    values.push(value.clone());
                }
                if assign(&mut parsed, name, values).is_err() {
                    return Parse::Error;
                }
                continue;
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

/// Store one parsed option; a second operation option is a parse error,
/// exactly like a duplicated mutually-exclusive group in argparse.
fn assign(parsed: &mut Args, name: &str, values: Vec<String>) -> Result<(), ()> {
    if OPERATIONS.iter().any(|(option, _)| *option == name) {
        if parsed.operation.is_some() {
            return Err(());
        }
        let operation = OPERATIONS
            .iter()
            .find(|(option, _)| *option == name)
            .expect("found above")
            .0;
        parsed.operation = Some((operation, values));
        return Ok(());
    }
    // Auxiliary options are single-valued and may not repeat.
    let slot = match name {
        "--org" => &mut parsed.org,
        "--room" => &mut parsed.room,
        "--expires" => &mut parsed.expires,
        "--as" => &mut parsed.as_account,
        "--reason" => &mut parsed.reason,
        _ => return Err(()),
    };
    if slot.is_some() {
        return Err(());
    }
    *slot = values.into_iter().next();
    Ok(())
}

fn language() -> &'static str {
    match std::env::var("PARTNERS_LANG") {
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

/// Map the parsed operation name onto the typed operation.
fn operation_of(name: &str) -> Operation {
    match name {
        "--register-room" => Operation::RegisterRoom,
        "--register-group" => Operation::RegisterGroup,
        "--assign" => Operation::Assign,
        "--unassign" => Operation::Unassign,
        "--issue-grant" => Operation::IssueGrant,
        "--revoke-grant" => Operation::RevokeGrant,
        "--pair-device" => Operation::PairDevice,
        "--complete-pairing" => Operation::CompletePairing,
        "--display-command" => Operation::DisplayCommand,
        "--physical-command" => Operation::PhysicalCommand,
        "--submit-handoff" => Operation::SubmitHandoff,
        "--review-handoff" => Operation::ReviewHandoff,
        "--open-incident" => Operation::OpenIncident,
        _ => Operation::CloseIncident,
    }
}

/// Operations that read the local device adapter: the workspace view and
/// every command or pairing request that acts on a device.
fn needs_devices(operation: Option<Operation>) -> bool {
    match operation {
        None => true,
        Some(operation) => {
            matches!(
                operation,
                Operation::PairDevice | Operation::DisplayCommand | Operation::PhysicalCommand
            )
        }
    }
}

/// The `_run` flow. `Err(key)` is an exit-1 refusal printed on stderr;
/// argument and configuration failures return exit 2 directly.
fn execute(args: &Args, messages: &Messages) -> Result<ExitCode, &'static str> {
    let selected = args
        .operation
        .as_ref()
        .map(|(name, values)| (operation_of(name), values.as_slice()));
    if let Some((operation, values)) = selected {
        if !valid(operation, values, args) {
            return Ok(error(messages, "invalid_change", ExitCode::from(2)));
        }
    } else if args.reason.is_some()
        || args.org.is_some()
        || args.room.is_some()
        || args.expires.is_some()
        || args.as_account.is_some()
    {
        return Ok(error(messages, "invalid_change", ExitCode::from(2)));
    }
    let loaded = match config::load(&args.solution) {
        Ok(loaded) => loaded,
        Err(_) => return Ok(error(messages, "invalid_solution", ExitCode::from(2))),
    };
    let Some(actor) = auth::actor() else {
        return Ok(error(messages, "invalid_solution", ExitCode::from(2)));
    };
    // The access decision comes before the policy checks, like the sibling blocks.
    let is_reviewer = loaded
        .reviewers
        .as_object()
        .is_some_and(|reviewers| reviewers.contains_key(&actor));
    if !loaded.readers.contains(&actor) || (selected.is_some() && !is_reviewer) {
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
    let workspace = match workspace::fold(&loaded_journal.events) {
        Ok(workspace) => workspace,
        Err(_) => return Err("journal_unavailable"),
    };
    let adapter = if needs_devices(selected.map(|(operation, _)| operation)) {
        match devices::read(&solution.devices) {
            Ok(devices) => Some(devices),
            Err(_) => return Err("devices_unavailable"),
        }
    } else {
        None
    };
    let now = auth::now();
    let Some((operation, values)) = selected else {
        show(
            messages,
            &solution,
            &workspace,
            adapter.as_deref().unwrap_or(&[]),
            &now,
        );
        return Ok(ExitCode::SUCCESS);
    };
    let reason = args.reason.as_deref().expect("reason validated present");
    let change = build_change(operation, values, args, reason);
    let plan = workspace::plan(messages, &change, &workspace, adapter.as_deref(), &now)?;
    println!("{}", title(messages, &solution.name));
    println!("{}", message(messages, "boundary"));
    println!("{}", plan.preview);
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
    let records: Vec<_> = plan
        .additions
        .iter()
        .map(|planned| journal::new_record(&solution, planned, &actor, reason, &now))
        .collect();
    match journal::record(&solution, &records, loaded_journal.raw.len()) {
        Ok(true) => {}
        Ok(false) => return Err("conflict"),
        Err(_) => return Err("journal_unavailable"),
    }
    for (device, reached) in &plan.results {
        println!(
            "{}",
            mn_core::format::format_with(
                message(
                    messages,
                    if *reached {
                        "result_reached"
                    } else {
                        "result_unavailable"
                    }
                ),
                &[("device", device)],
            )
            .unwrap_or_default()
        );
    }
    match plan.done {
        "recorded" => println!("{}", message(messages, "recorded")),
        "partial" => {
            let reached = plan.results.iter().filter(|(_, ok)| *ok).count();
            println!(
                "{}",
                mn_core::format::format_with(
                    message(messages, "partial"),
                    &[
                        ("reached", &reached.to_string()),
                        ("total", &plan.results.len().to_string()),
                    ],
                )
                .unwrap_or_default()
            );
            return Ok(ExitCode::from(1));
        }
        _ => {
            println!("{}", message(messages, "device_offline"));
            return Ok(ExitCode::from(1));
        }
    }
    Ok(ExitCode::SUCCESS)
}

fn title(messages: &Messages, name: &str) -> String {
    mn_core::format::format_with(message(messages, "title"), &[("name", name)]).unwrap_or_default()
}

fn show(
    messages: &Messages,
    solution: &config::Solution,
    workspace: &workspace::Workspace,
    devices: &[devices::Device],
    now: &str,
) {
    println!("{}", title(messages, &solution.name));
    println!("{}", message(messages, "boundary"));
    if workspace.units.is_empty()
        && workspace.grants.is_empty()
        && workspace.assignments.is_empty()
        && workspace.pairings.is_empty()
        && workspace.handoffs.is_empty()
        && workspace.incidents.is_empty()
        && devices.is_empty()
    {
        println!("{}", message(messages, "empty"));
    }
    print!(
        "{}",
        workspace::render_body(messages, workspace, devices, now)
    );
}

/// Structural validation of one operation with its auxiliary flags; every
/// violation is the exit-2 `invalid_change` class.
fn valid(operation: Operation, values: &[String], args: &Args) -> bool {
    let Some(reason) = args.reason.as_deref() else {
        return false;
    };
    if !workspace::is_text(reason, 200) {
        return false;
    }
    let id = |value: &str| workspace::is_identifier(value);
    let text = |value: &str| workspace::is_text(value, 200);
    // Organization and partner identity: required together with the scoped
    // and grant operations, refused everywhere else.
    let needs_org = operation.is_scoped()
        || matches!(operation, Operation::IssueGrant | Operation::RevokeGrant);
    if needs_org != args.org.is_some() {
        return false;
    }
    if let Some(org) = &args.org {
        if !id(org) {
            return false;
        }
    }
    if operation.is_scoped() != args.as_account.is_some() {
        return false;
    }
    if let Some(partner) = &args.as_account {
        if !id(partner) {
            return false;
        }
    }
    // --room/--expires are the optional grant bounds and nothing else.
    let issue = matches!(operation, Operation::IssueGrant);
    if !issue && (args.room.is_some() || args.expires.is_some()) {
        return false;
    }
    if args.room.as_deref().is_some_and(|room| !id(room)) {
        return false;
    }
    if args
        .expires
        .as_deref()
        .is_some_and(|expires| !is_canonical_utc(expires))
    {
        return false;
    }
    match operation {
        Operation::RegisterRoom | Operation::RegisterGroup => match values {
            [unit, name] => id(unit) && text(name),
            _ => false,
        },
        Operation::Assign => match values {
            [item, kind, target, name] => {
                id(item)
                    && workspace_choice(kind, &["resource", "display", "staff"])
                    && id(target)
                    && text(name)
            }
            _ => false,
        },
        Operation::Unassign => matches!(values, [item] if id(item)),
        Operation::IssueGrant => match values {
            [account, role] => id(account) && Role::parse(role).is_some(),
            _ => false,
        },
        Operation::RevokeGrant => matches!(values, [account] if id(account)),
        Operation::PairDevice => match values {
            [device, room, expires] => id(device) && id(room) && is_canonical_utc(expires),
            _ => false,
        },
        Operation::CompletePairing => matches!(values, [device] if id(device)),
        Operation::DisplayCommand => match values {
            [command, room] => workspace_choice(command, &["on", "off"]) && id(room),
            _ => false,
        },
        Operation::PhysicalCommand => match values {
            [command, device] => workspace_choice(command, &["lock", "unlock"]) && id(device),
            _ => false,
        },
        Operation::SubmitHandoff => match values {
            [shift, room, summary] => id(shift) && id(room) && text(summary),
            _ => false,
        },
        Operation::ReviewHandoff => match values {
            [shift, decision] => id(shift) && workspace_choice(decision, &["approve", "reject"]),
            _ => false,
        },
        Operation::OpenIncident => match values {
            [incident, room, summary] => id(incident) && id(room) && text(summary),
            _ => false,
        },
        Operation::CloseIncident => matches!(values, [incident] if id(incident)),
    }
}

fn workspace_choice(value: &str, choices: &[&str]) -> bool {
    choices.contains(&value)
}

/// Build the typed change from the validated parse.
fn build_change<'a>(
    operation: Operation,
    values: &'a [String],
    args: &'a Args,
    reason: &'a str,
) -> Change<'a> {
    let value = |index: usize| values.get(index).map(String::as_str);
    let mut change = Change {
        operation,
        reason,
        id: None,
        name: None,
        kind: None,
        target: None,
        partner: args.as_account.as_deref(),
        account: None,
        org: args.org.as_deref(),
        role: None,
        room: None,
        expires: None,
        command: None,
        decision: None,
        summary: None,
    };
    match operation {
        Operation::RegisterRoom | Operation::RegisterGroup => {
            change.id = value(0);
            change.name = value(1);
        }
        Operation::Assign => {
            change.id = value(0);
            change.kind = value(1);
            change.target = value(2);
            change.name = value(3);
        }
        Operation::Unassign | Operation::CompletePairing | Operation::CloseIncident => {
            change.id = value(0);
        }
        Operation::IssueGrant => {
            change.account = value(0);
            change.role = value(1);
            change.room = args.room.as_deref();
            change.expires = args.expires.as_deref();
        }
        Operation::RevokeGrant => {
            change.account = value(0);
        }
        Operation::PairDevice => {
            change.id = value(0);
            change.room = value(1);
            change.expires = value(2);
        }
        Operation::DisplayCommand => {
            change.command = value(0);
            change.room = value(1);
        }
        Operation::PhysicalCommand => {
            change.command = value(0);
            change.id = value(1);
        }
        Operation::SubmitHandoff => {
            change.id = value(0);
            change.room = value(1);
            change.summary = value(2);
        }
        Operation::ReviewHandoff => {
            change.id = value(0);
            change.decision = match value(1) {
                Some("approve") => Some("approved"),
                _ => Some("rejected"),
            };
        }
        Operation::OpenIncident => {
            change.id = value(0);
            change.room = value(1);
            change.summary = value(2);
        }
    }
    change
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
                assert!(parsed.operation.is_none() && parsed.reason.is_none());
            }
            _ => panic!("expected parse"),
        }
        match parse_args(&args(&[
            "solution.json",
            "--assign",
            "cart-1",
            "resource",
            "room-hall",
            "Cart",
            "--reason",
            "Synthetic",
        ])) {
            Parse::Ok(parsed) => {
                let (operation, values) = parsed.operation.expect("operation");
                assert_eq!(operation, "--assign");
                assert_eq!(values, ["cart-1", "resource", "room-hall", "Cart"]);
                assert_eq!(parsed.reason.as_deref(), Some("Synthetic"));
            }
            _ => panic!("expected parse"),
        }
        match parse_args(&args(&[
            "solution.json",
            "--issue-grant",
            "ada",
            "operator",
            "--org",
            "north-org",
            "--room=room-hall",
            "--expires",
            "2027-01-01T00:00:00Z",
            "--as",
            "ignored-check",
            "--reason=x",
        ])) {
            Parse::Ok(parsed) => {
                let (operation, values) = parsed.operation.expect("operation");
                assert_eq!(operation, "--issue-grant");
                assert_eq!(values, ["ada", "operator"]);
                assert_eq!(parsed.org.as_deref(), Some("north-org"));
                assert_eq!(parsed.room.as_deref(), Some("room-hall"));
                assert_eq!(parsed.expires.as_deref(), Some("2027-01-01T00:00:00Z"));
                assert_eq!(parsed.as_account.as_deref(), Some("ignored-check"));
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
            vec!["a.json", "--unassign"],
            vec![
                "a.json",
                "--unassign",
                "cart-1",
                "--assign",
                "x",
                "y",
                "z",
                "w",
            ],
            vec!["a.json", "--unassi", "cart-1"],
            vec!["a.json", "--reason", "x", "--reason", "y"],
            vec!["a.json", "--assign", "only", "three", "values"],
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
