//! Parity CLI: `mn-partner-intake SOLUTION [--pair-device DEVICE ORG |
//! --revoke-device DEVICE | --issue-link LINK ORG SOURCE --expires TIMESTAMP
//! [--uses N] | --revoke-link LINK | --submit LINK --device DEVICE
//! --capability TOKEN --content PATH | --prepare ITEM | --process ITEM |
//! --rent ITEM | --return ITEM | --reject ITEM | --dispose ITEM] --reason
//! TEXT`.
//!
//! Argument handling mirrors the sibling write block's argparse surface
//! (`allow_abbrev=False`, custom help/error text, exit codes 0/1/2), and the
//! run flow mirrors it step for step: validation, then configuration, then
//! the access decision, then policy, journal, plan, terminal ceremony and
//! the locked atomic record. A submission authenticates with the link's
//! capability token instead of the ceremony; the token is shown exactly
//! once at issue time and only its digest is ever stored.

use std::path::{Path, PathBuf};
use std::process::ExitCode;

use mn_core::catalog::Messages;

use crate::auth;
use crate::config;
use crate::intake::{self, Change, Operation, CONTENT_LIMIT, USES_LIMIT};
use crate::journal;
use crate::messages::message;
use crate::storage;

pub struct Args {
    pub solution: PathBuf,
    pub pair_device: Option<[String; 2]>,
    pub revoke_device: Option<String>,
    pub issue_link: Option<[String; 3]>,
    pub revoke_link: Option<String>,
    pub submit: Option<String>,
    pub prepare: Option<String>,
    pub process: Option<String>,
    pub rent: Option<String>,
    pub return_item: Option<String>,
    pub reject: Option<String>,
    pub dispose: Option<String>,
    pub expires: Option<String>,
    pub uses: Option<String>,
    pub device: Option<String>,
    pub capability: Option<String>,
    pub content: Option<String>,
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

/// The eleven change options plus the six modifier options.
const OPTIONS: [&str; 17] = [
    "--pair-device",
    "--revoke-device",
    "--issue-link",
    "--revoke-link",
    "--submit",
    "--prepare",
    "--process",
    "--rent",
    "--return",
    "--reject",
    "--dispose",
    "--expires",
    "--uses",
    "--device",
    "--capability",
    "--content",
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

fn empty_args() -> Args {
    Args {
        solution: PathBuf::new(),
        pair_device: None,
        revoke_device: None,
        issue_link: None,
        revoke_link: None,
        submit: None,
        prepare: None,
        process: None,
        rent: None,
        return_item: None,
        reject: None,
        dispose: None,
        expires: None,
        uses: None,
        device: None,
        capability: None,
        content: None,
        reason: None,
    }
}

pub fn parse_args(args: &[String]) -> Parse {
    let mut parsed = empty_args();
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
                if !assign(&mut parsed, option, &mut iter) {
                    return Parse::Error;
                }
                continue;
            }
            if let Some((option, rest)) = arg.split_once('=') {
                if known_option(option) {
                    // `--option=value` supplies the first value; the
                    // multi-value options take the rest from the iterator.
                    let count = match option {
                        "--pair-device" => 2,
                        "--issue-link" => 3,
                        _ => 1,
                    };
                    let mut values = vec![rest.to_string()];
                    for _ in 1..count {
                        let Some(value) = take_value(&mut iter) else {
                            return Parse::Error;
                        };
                        values.push(value.clone());
                    }
                    assign_values(&mut parsed, option, values);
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

/// Assign one parsed option, pulling its values from `iter`. `false` means
/// a missing or option-looking value: a parse error.
fn assign<'a>(
    parsed: &mut Args,
    option: &str,
    iter: &mut impl Iterator<Item = &'a String>,
) -> bool {
    let count = match option {
        "--pair-device" => 2,
        "--issue-link" => 3,
        _ => 1,
    };
    let mut values = Vec::with_capacity(count);
    for _ in 0..count {
        let Some(value) = take_value(iter) else {
            return false;
        };
        values.push(value.clone());
    }
    assign_values(parsed, option, values);
    true
}

fn assign_values(parsed: &mut Args, option: &str, values: Vec<String>) {
    let mut iter = values.into_iter();
    let mut one = || iter.next().expect("value count checked by the caller");
    match option {
        "--pair-device" => {
            let first = one();
            let second = one();
            parsed.pair_device = Some([first, second]);
        }
        "--issue-link" => {
            let first = one();
            let second = one();
            let third = one();
            parsed.issue_link = Some([first, second, third]);
        }
        _ => {
            let value = one();
            assign_single(parsed, option, value);
        }
    }
}

fn assign_single(parsed: &mut Args, option: &str, value: String) {
    match option {
        "--revoke-device" => parsed.revoke_device = Some(value),
        "--revoke-link" => parsed.revoke_link = Some(value),
        "--submit" => parsed.submit = Some(value),
        "--prepare" => parsed.prepare = Some(value),
        "--process" => parsed.process = Some(value),
        "--rent" => parsed.rent = Some(value),
        "--return" => parsed.return_item = Some(value),
        "--reject" => parsed.reject = Some(value),
        "--dispose" => parsed.dispose = Some(value),
        "--expires" => parsed.expires = Some(value),
        "--uses" => parsed.uses = Some(value),
        "--device" => parsed.device = Some(value),
        "--capability" => parsed.capability = Some(value),
        "--content" => parsed.content = Some(value),
        "--reason" => parsed.reason = Some(value),
        _ => {}
    }
}

fn language() -> &'static str {
    match std::env::var("PARTNER_INTAKE_LANG") {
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

/// `_operation`: exactly one selected change, `Ok(None)` for a read,
/// `Err(())` for the multiple-operations refusal.
fn selected_operation(args: &Args) -> Result<Option<Operation>, ()> {
    let selected: Vec<Operation> = [
        args.pair_device.as_ref().map(|_| Operation::PairDevice),
        args.revoke_device.as_ref().map(|_| Operation::RevokeDevice),
        args.issue_link.as_ref().map(|_| Operation::IssueLink),
        args.revoke_link.as_ref().map(|_| Operation::RevokeLink),
        args.submit.as_ref().map(|_| Operation::Submit),
        args.prepare.as_ref().map(|_| Operation::Prepare),
        args.process.as_ref().map(|_| Operation::Process),
        args.rent.as_ref().map(|_| Operation::Rent),
        args.return_item.as_ref().map(|_| Operation::Return),
        args.reject.as_ref().map(|_| Operation::Reject),
        args.dispose.as_ref().map(|_| Operation::Dispose),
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

/// Static argument validation (exit 2 class): modifiers only with their own
/// operation, identifier shapes, a canonical future-checkable expiry, a
/// decimal budget in 1..=100 and a printable reason.
fn valid(operation: Option<Operation>, args: &Args) -> bool {
    let Some(operation) = operation else {
        // A read carries no modifier and no reason.
        return args.reason.is_none()
            && args.expires.is_none()
            && args.uses.is_none()
            && args.device.is_none()
            && args.capability.is_none()
            && args.content.is_none();
    };
    let Some(reason) = args.reason.as_deref() else {
        return false;
    };
    if !intake::is_text(reason, 200) {
        return false;
    }
    let issue_only = matches!(operation, Operation::IssueLink);
    let submit_only = matches!(operation, Operation::Submit);
    if (args.expires.is_some() || args.uses.is_some()) && !issue_only {
        return false;
    }
    if (args.device.is_some() || args.capability.is_some() || args.content.is_some())
        && !submit_only
    {
        return false;
    }
    if issue_only && args.expires.is_none() {
        return false;
    }
    if submit_only && (args.device.is_none() || args.capability.is_none() || args.content.is_none())
    {
        return false;
    }
    if let Some(expires) = &args.expires {
        if !mn_core::time::is_canonical_utc(expires) {
            return false;
        }
    }
    if let Some(uses) = &args.uses {
        let parsed = uses.parse::<u32>();
        if !matches!(parsed, Ok(value) if (1..=USES_LIMIT).contains(&value)) {
            return false;
        }
    }
    let identifier = |value: &Option<String>| value.as_deref().is_some_and(intake::is_identifier);
    match operation {
        Operation::PairDevice => match &args.pair_device {
            Some([device, org]) => intake::is_identifier(device) && intake::is_identifier(org),
            None => false,
        },
        Operation::RevokeDevice => identifier(&args.revoke_device),
        Operation::IssueLink => match &args.issue_link {
            Some([link, org, source]) => {
                intake::is_identifier(link)
                    && intake::is_identifier(org)
                    && intake::is_identifier(source)
            }
            None => false,
        },
        Operation::RevokeLink => identifier(&args.revoke_link),
        Operation::Submit => {
            identifier(&args.submit)
                && identifier(&args.device)
                && args
                    .capability
                    .as_deref()
                    .is_some_and(|token| intake::is_text(token, 200))
                && args.content.as_deref().is_some_and(|path| !path.is_empty())
        }
        Operation::Prepare => identifier(&args.prepare),
        Operation::Process => identifier(&args.process),
        Operation::Rent => identifier(&args.rent),
        Operation::Return => identifier(&args.return_item),
        Operation::Reject => identifier(&args.reject),
        Operation::Dispose => identifier(&args.dispose),
    }
}

/// Read the synthetic content file: a regular file of at most 1 MiB.
fn read_content(path: &str) -> Result<Vec<u8>, &'static str> {
    let metadata = std::fs::metadata(Path::new(path)).map_err(|_| "content_unreadable")?;
    if !metadata.is_file() {
        return Err("content_unreadable");
    }
    if metadata.len() > CONTENT_LIMIT {
        return Err("content_too_large");
    }
    std::fs::read(Path::new(path)).map_err(|_| "content_unreadable")
}

fn random_token() -> String {
    let mut bytes = [0u8; 16];
    auth::random_bytes(&mut bytes);
    bytes.iter().map(|byte| format!("{byte:02x}")).collect()
}

/// The `_run` flow. `Err(key)` is an exit-1 refusal printed on stderr;
/// argument and configuration failures return exit 2 directly.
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
    // The access decision comes before the policy checks. Management changes
    // need an operator grant; a submission needs reader access and, later,
    // the link's capability token.
    let is_operator = loaded
        .operators
        .as_object()
        .is_some_and(|operators| operators.contains_key(&actor));
    let management = operation.is_some_and(|operation| !operation.is_submit());
    if !loaded.readers.contains(&actor) || (management && !is_operator) {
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
    let workspace = match intake::fold(&loaded_journal.events, &solution.organizations) {
        Ok(workspace) => workspace,
        Err(_) => return Err("journal_unavailable"),
    };
    let now = auth::now();
    let Some(operation) = operation else {
        show(messages, &solution, &workspace, &now);
        return Ok(ExitCode::SUCCESS);
    };
    let reason = args.reason.as_deref().expect("reason validated present");

    // Submission-only inputs: the content digest and the fresh link token.
    let content = match operation {
        Operation::Submit => Some(read_content(
            args.content.as_deref().expect("content validated present"),
        )?),
        _ => None,
    };
    let digest = content.as_deref().map(intake::sha256_hex);
    let token = match operation {
        Operation::IssueLink => Some(random_token()),
        _ => None,
    };
    let capability_digest = token
        .as_deref()
        .map(|token| intake::sha256_hex(token.as_bytes()));

    let change = Change {
        operation,
        subject: match operation {
            Operation::PairDevice | Operation::RevokeDevice => args
                .pair_device
                .as_ref()
                .map(|[device, _]| device.as_str())
                .or(args.revoke_device.as_deref()),
            Operation::IssueLink | Operation::RevokeLink => args
                .issue_link
                .as_ref()
                .map(|[link, _, _]| link.as_str())
                .or(args.revoke_link.as_deref()),
            Operation::Submit => args.submit.as_deref(),
            Operation::Prepare => args.prepare.as_deref(),
            Operation::Process => args.process.as_deref(),
            Operation::Rent => args.rent.as_deref(),
            Operation::Return => args.return_item.as_deref(),
            Operation::Reject => args.reject.as_deref(),
            Operation::Dispose => args.dispose.as_deref(),
        }
        .expect("the selected operation carries its subject"),
        organization: args
            .pair_device
            .as_ref()
            .map(|[_, org]| org.as_str())
            .or_else(|| args.issue_link.as_ref().map(|[_, org, _]| org.as_str())),
        source: args
            .issue_link
            .as_ref()
            .map(|[_, _, source]| source.as_str()),
        expires: args.expires.as_deref(),
        uses: args
            .uses
            .as_deref()
            .map(|uses| uses.parse::<u32>().unwrap_or(1))
            .or(match operation {
                Operation::IssueLink => Some(1),
                _ => None,
            }),
        device: args.device.as_deref(),
        capability: args.capability.as_deref(),
        capability_digest: capability_digest.as_deref(),
        digest: digest.as_deref(),
        size: content.as_ref().map(|bytes| bytes.len() as u64),
        reason,
    };
    let (additions, preview) =
        intake::plan(messages, &change, &workspace, &solution.organizations, &now)?;
    println!("{}", title(messages, &solution.name));
    println!("{}", message(messages, "boundary"));
    println!("{preview}");
    println!(
        "{}",
        mn_core::format::format_with(message(messages, "reason"), &[("reason", reason)])
            .unwrap_or_default()
    );
    std::io::Write::flush(&mut std::io::stdout()).ok();
    if !operation.is_submit() {
        let credential = &solution
            .operators
            .iter()
            .find(|(user, _)| *user == actor)
            .expect("operator membership checked above")
            .1;
        auth::confirm_and_authenticate(messages, credential)?;
    }
    let records: Vec<_> = additions
        .iter()
        .map(|event| journal::new_record(&solution, event, &actor, reason, &now))
        .collect();
    // A submission stores the content before the journal record and removes
    // it again when the record does not land: the journal stays the single
    // truth and an interrupted submission leaves no orphan behind.
    if let (Operation::Submit, Some(bytes), Some(digest)) = (operation, &content, &digest) {
        storage::write(&solution.storage, digest, bytes).map_err(|_| "storage_unavailable")?;
        match journal::record(&solution, &records, loaded_journal.raw.len()) {
            Ok(true) => {}
            Ok(false) => {
                let _ = storage::remove(&solution.storage, digest);
                return Err("conflict");
            }
            Err(_) => {
                let _ = storage::remove(&solution.storage, digest);
                return Err("journal_unavailable");
            }
        }
    } else {
        match journal::record(&solution, &records, loaded_journal.raw.len()) {
            Ok(true) => {}
            Ok(false) => return Err("conflict"),
            Err(_) => return Err("journal_unavailable"),
        }
        // Disposal frees the stored content after its record landed; a
        // removal failure names the orphan instead of hiding it.
        if operation == Operation::Dispose {
            let digest = additions[0]
                .digest
                .clone()
                .or_else(|| {
                    workspace
                        .item(change.subject)
                        .map(|item| item.digest.clone())
                })
                .expect("the disposed item is in the workspace");
            if storage::remove(&solution.storage, &digest).is_err() {
                return Err("storage_remove_failed");
            }
        }
    }
    println!("{}", message(messages, "recorded"));
    if let (Operation::IssueLink, Some(token)) = (operation, &token) {
        println!(
            "{}",
            mn_core::format::format_with(
                message(messages, "capability_once"),
                &[("id", change.subject), ("token", token)]
            )
            .unwrap_or_default()
        );
    }
    Ok(ExitCode::SUCCESS)
}

fn title(messages: &Messages, name: &str) -> String {
    mn_core::format::format_with(message(messages, "title"), &[("name", name)]).unwrap_or_default()
}

fn show(
    messages: &Messages,
    solution: &config::Solution,
    workspace: &intake::Workspace,
    now: &str,
) {
    println!("{}", title(messages, &solution.name));
    println!("{}", message(messages, "boundary"));
    print!(
        "{}",
        intake::render_body(messages, workspace, &solution.organizations, now)
    );
}

#[cfg(test)]
mod tests {
    use super::{is_negative_number, parse_args, selected_operation, valid, Parse};
    use crate::intake::Operation;
    use std::path::Path;

    fn args(values: &[&str]) -> Vec<String> {
        values.iter().map(|value| value.to_string()).collect()
    }

    #[test]
    fn parses_the_contract_surface() {
        match parse_args(&args(&["solution.json"])) {
            Parse::Ok(parsed) => {
                assert_eq!(parsed.solution, Path::new("solution.json"));
                assert!(parsed.pair_device.is_none() && parsed.reason.is_none());
            }
            _ => panic!("expected parse"),
        }
        match parse_args(&args(&[
            "solution.json",
            "--pair-device",
            "cam-a",
            "org-a",
            "--reason",
            "Synthetic",
        ])) {
            Parse::Ok(parsed) => {
                assert_eq!(parsed.pair_device, Some(["cam-a".into(), "org-a".into()]));
                assert_eq!(parsed.reason.as_deref(), Some("Synthetic"));
            }
            _ => panic!("expected parse"),
        }
        match parse_args(&args(&[
            "solution.json",
            "--issue-link",
            "link-a",
            "org-a",
            "studio",
            "--expires",
            "2027-01-01T00:00:00Z",
            "--uses=3",
            "--reason=x",
        ])) {
            Parse::Ok(parsed) => {
                assert_eq!(
                    parsed.issue_link,
                    Some(["link-a".into(), "org-a".into(), "studio".into()])
                );
                assert_eq!(parsed.expires.as_deref(), Some("2027-01-01T00:00:00Z"));
                assert_eq!(parsed.uses.as_deref(), Some("3"));
                assert_eq!(parsed.reason.as_deref(), Some("x"));
            }
            _ => panic!("expected parse"),
        }
        match parse_args(&args(&[
            "solution.json",
            "--submit",
            "link-a",
            "--device",
            "cam-a",
            "--capability",
            "token",
            "--content",
            "file.bin",
            "--reason",
            "Synthetic",
        ])) {
            Parse::Ok(parsed) => {
                assert_eq!(parsed.submit.as_deref(), Some("link-a"));
                assert_eq!(parsed.device.as_deref(), Some("cam-a"));
                assert_eq!(parsed.capability.as_deref(), Some("token"));
                assert_eq!(parsed.content.as_deref(), Some("file.bin"));
            }
            _ => panic!("expected parse"),
        }
        // `--pair-device=value` supplies the first of two values.
        match parse_args(&args(&[
            "solution.json",
            "--pair-device=cam-a",
            "org-a",
            "--reason",
            "x",
        ])) {
            Parse::Ok(parsed) => {
                assert_eq!(parsed.pair_device, Some(["cam-a".into(), "org-a".into()]));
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
            vec!["a.json", "--submit"],
            vec!["a.json", "--pair-device", "only-one", "--reason", "x"],
            vec!["a.json", "--pair-devid", "cam-a", "org-a"],
            vec!["a.json", "--pair-device", "--reason"],
            vec!["a.json", "--reason", "--submit"],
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

    #[test]
    fn static_validation_enforces_the_option_contract() {
        let parsed = |values: &[&str]| match parse_args(&args(values)) {
            Parse::Ok(parsed) => parsed,
            _ => panic!("expected parse of {values:?}"),
        };
        let check = |values: &[&str]| -> bool {
            let parsed = parsed(values);
            let operation = selected_operation(&parsed).unwrap();
            operation.is_none() == parsed.reason.is_none() && valid(operation, &parsed)
        };
        assert!(check(&["a.json"]));
        assert!(check(&[
            "a.json",
            "--pair-device",
            "cam-a",
            "org-a",
            "--reason",
            "x"
        ]));
        // A read carries no reason and no modifier.
        assert!(!check(&["a.json", "--reason", "x"]));
        assert!(!check(&["a.json", "--device", "cam-a"]));
        // A change always carries a reason.
        assert!(!check(&["a.json", "--revoke-device", "cam-a"]));
        // Modifiers belong to their own operation only.
        assert!(!check(&[
            "a.json",
            "--revoke-device",
            "cam-a",
            "--expires",
            "2027-01-01T00:00:00Z",
            "--reason",
            "x"
        ]));
        assert!(!check(&[
            "a.json",
            "--prepare",
            "item-a",
            "--content",
            "f",
            "--reason",
            "x"
        ]));
        // Issue needs a canonical expiry; the budget stays in 1..=100.
        assert!(!check(&[
            "a.json",
            "--issue-link",
            "link-a",
            "org-a",
            "studio",
            "--reason",
            "x"
        ]));
        assert!(!check(&[
            "a.json",
            "--issue-link",
            "link-a",
            "org-a",
            "studio",
            "--expires",
            "tomorrow",
            "--reason",
            "x"
        ]));
        assert!(!check(&[
            "a.json",
            "--issue-link",
            "link-a",
            "org-a",
            "studio",
            "--expires",
            "2027-01-01T00:00:00Z",
            "--uses",
            "0",
            "--reason",
            "x"
        ]));
        assert!(!check(&[
            "a.json",
            "--issue-link",
            "link-a",
            "org-a",
            "studio",
            "--expires",
            "2027-01-01T00:00:00Z",
            "--uses",
            "101",
            "--reason",
            "x"
        ]));
        assert!(check(&[
            "a.json",
            "--issue-link",
            "link-a",
            "org-a",
            "studio",
            "--expires",
            "2027-01-01T00:00:00Z",
            "--uses",
            "100",
            "--reason",
            "x"
        ]));
        // Submit needs its three modifiers and identifier shapes.
        assert!(!check(&[
            "a.json",
            "--submit",
            "link-a",
            "--device",
            "cam-a",
            "--capability",
            "t",
            "--reason",
            "x"
        ]));
        assert!(!check(&[
            "a.json",
            "--submit",
            "Link-A",
            "--device",
            "cam-a",
            "--capability",
            "t",
            "--content",
            "f",
            "--reason",
            "x"
        ]));
        // Two operations are refused at the selection step.
        let two = parsed(&[
            "a.json",
            "--prepare",
            "item-a",
            "--reject",
            "item-b",
            "--reason",
            "x",
        ]);
        assert!(selected_operation(&two).is_err());
        assert_eq!(
            selected_operation(&parsed(&[
                "a.json",
                "--submit",
                "link-a",
                "--device",
                "d",
                "--capability",
                "t",
                "--content",
                "f",
                "--reason",
                "x"
            ]))
            .unwrap(),
            Some(Operation::Submit)
        );
    }
}
