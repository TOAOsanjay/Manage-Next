//! Parity CLI: `mn-ingestion SOLUTION [change] --reason TEXT`.
//!
//! Argument handling mirrors the Python block's argparse surface
//! (`allow_abbrev=False`, custom help/error text, exit codes 0/1/2), and the
//! run flow mirrors `ingestion.py::_run` step for step: operation selection,
//! syntactic validation, configuration, access decision, policy, journal,
//! plan, terminal ceremony, artifact write and the locked atomic record.

use std::io::Write;
use std::path::PathBuf;
use std::process::ExitCode;

use mn_core::catalog::Messages;

use crate::auth;
use crate::config;
use crate::ingest::{self, Change, Operation, Plan};
use crate::messages::message;

pub struct Args {
    pub solution: PathBuf,
    pub pair: Option<String>,
    pub revoke_pairing: Option<String>,
    pub disconnect: Option<String>,
    pub begin: Option<String>,
    pub send: Option<String>,
    pub complete: Option<String>,
    pub abort: Option<String>,
    pub release: Option<String>,
    pub dispose: Option<String>,
    pub watch_add: Option<String>,
    pub watch_assign: Option<String>,
    pub watch_start: Option<String>,
    pub watch_pause: Option<String>,
    pub watch_remove: Option<String>,
    pub watch_autostart: Option<String>,
    pub import_item: Option<String>,
    pub enable_integration: Option<String>,
    pub client: Option<String>,
    pub destination: Option<String>,
    pub chunks: Option<String>,
    pub chunk: Option<String>,
    pub file: Option<String>,
    pub digest: Option<String>,
    pub expires: Option<String>,
    pub consent: Option<String>,
    pub target: Option<String>,
    pub reason: Option<String>,
}

/// An option accessor for the parse tables below.
type Accessor = fn(&Args) -> &Option<String>;

/// The primary (operation-selecting) options, in `_operation` order.
const PRIMARY: [(&str, Accessor); 17] = [
    ("--pair", |args| &args.pair),
    ("--revoke-pairing", |args| &args.revoke_pairing),
    ("--disconnect", |args| &args.disconnect),
    ("--begin", |args| &args.begin),
    ("--send", |args| &args.send),
    ("--complete", |args| &args.complete),
    ("--abort", |args| &args.abort),
    ("--release", |args| &args.release),
    ("--dispose", |args| &args.dispose),
    ("--watch-add", |args| &args.watch_add),
    ("--watch-assign", |args| &args.watch_assign),
    ("--watch-start", |args| &args.watch_start),
    ("--watch-pause", |args| &args.watch_pause),
    ("--watch-remove", |args| &args.watch_remove),
    ("--watch-autostart", |args| &args.watch_autostart),
    ("--import", |args| &args.import_item),
    ("--enable-integration", |args| &args.enable_integration),
];

const PRIMARY_OPERATIONS: [Operation; 17] = [
    Operation::Pair,
    Operation::RevokePairing,
    Operation::Disconnect,
    Operation::Begin,
    Operation::Send,
    Operation::Complete,
    Operation::Abort,
    Operation::Release,
    Operation::Dispose,
    Operation::WatchAdd,
    Operation::WatchAssign,
    Operation::WatchStart,
    Operation::WatchPause,
    Operation::WatchRemove,
    Operation::WatchAutostart,
    Operation::Import,
    Operation::EnableIntegration,
];

/// The modifier options: `(name, accessor, restricted-to operations)`.
const MODIFIERS: [(&str, Accessor, &[Operation]); 10] = [
    (
        "--client",
        |args| &args.client,
        &[
            Operation::Begin,
            Operation::Send,
            Operation::Complete,
            Operation::Abort,
        ],
    ),
    (
        "--destination",
        |args| &args.destination,
        &[
            Operation::Begin,
            Operation::WatchAdd,
            Operation::WatchAssign,
            Operation::Import,
        ],
    ),
    ("--chunks", |args| &args.chunks, &[Operation::Begin]),
    ("--chunk", |args| &args.chunk, &[Operation::Send]),
    ("--file", |args| &args.file, &[Operation::Send]),
    ("--digest", |args| &args.digest, &[Operation::Send]),
    ("--expires", |args| &args.expires, &[Operation::Pair]),
    (
        "--consent",
        |args| &args.consent,
        &[Operation::WatchAutostart],
    ),
    ("--target", |args| &args.target, &[Operation::Import]),
    ("--reason", |args| &args.reason, &[]),
];

fn all_options() -> impl Iterator<Item = &'static str> {
    PRIMARY
        .iter()
        .map(|(name, _)| *name)
        .chain(MODIFIERS.iter().map(|(name, _, _)| *name))
}

fn known_option(arg: &str) -> bool {
    all_options().any(|option| option == arg)
}

fn is_negative_number(value: &str) -> bool {
    let Some(rest) = value.strip_prefix('-') else {
        return false;
    };
    !rest.is_empty() && rest.bytes().all(|b| b.is_ascii_digit())
        || (rest.contains('.') && rest.bytes().all(|b| b.is_ascii_digit() || b == b'.'))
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

pub enum Parse {
    Ok(Box<Args>),
    Help,
    Error,
}

pub fn parse_args(args: &[String]) -> Parse {
    let mut parsed = Args {
        solution: PathBuf::new(),
        pair: None,
        revoke_pairing: None,
        disconnect: None,
        begin: None,
        send: None,
        complete: None,
        abort: None,
        release: None,
        dispose: None,
        watch_add: None,
        watch_assign: None,
        watch_start: None,
        watch_pause: None,
        watch_remove: None,
        watch_autostart: None,
        import_item: None,
        enable_integration: None,
        client: None,
        destination: None,
        chunks: None,
        chunk: None,
        file: None,
        digest: None,
        expires: None,
        consent: None,
        target: None,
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
            if known_option(arg) {
                let Some(value) = take_value(&mut iter) else {
                    return Parse::Error;
                };
                assign(&mut parsed, arg, value.clone());
                continue;
            }
            if let Some((option, rest)) = arg.split_once('=') {
                if known_option(option) {
                    assign(&mut parsed, option, rest.to_string());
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
    let slot = match option {
        "--pair" => &mut parsed.pair,
        "--revoke-pairing" => &mut parsed.revoke_pairing,
        "--disconnect" => &mut parsed.disconnect,
        "--begin" => &mut parsed.begin,
        "--send" => &mut parsed.send,
        "--complete" => &mut parsed.complete,
        "--abort" => &mut parsed.abort,
        "--release" => &mut parsed.release,
        "--dispose" => &mut parsed.dispose,
        "--watch-add" => &mut parsed.watch_add,
        "--watch-assign" => &mut parsed.watch_assign,
        "--watch-start" => &mut parsed.watch_start,
        "--watch-pause" => &mut parsed.watch_pause,
        "--watch-remove" => &mut parsed.watch_remove,
        "--watch-autostart" => &mut parsed.watch_autostart,
        "--import" => &mut parsed.import_item,
        "--enable-integration" => &mut parsed.enable_integration,
        "--client" => &mut parsed.client,
        "--destination" => &mut parsed.destination,
        "--chunks" => &mut parsed.chunks,
        "--chunk" => &mut parsed.chunk,
        "--file" => &mut parsed.file,
        "--digest" => &mut parsed.digest,
        "--expires" => &mut parsed.expires,
        "--consent" => &mut parsed.consent,
        "--target" => &mut parsed.target,
        "--reason" => &mut parsed.reason,
        _ => return,
    };
    *slot = Some(value);
}

fn language() -> &'static str {
    match std::env::var("INGESTION_LANG") {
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
            // Byte parity with the Python block's argparse exit: exactly one
            // trailing newline after the invalid-arguments line.
            eprintln!(
                "{}\n{}",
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

/// `_operation`: exactly one selected primary option.
fn selected_operation(args: &Args) -> Result<Option<(Operation, String)>, ()> {
    let mut selected: Vec<(Operation, String)> = PRIMARY
        .iter()
        .zip(PRIMARY_OPERATIONS)
        .filter_map(|((_, accessor), operation)| {
            accessor(args)
                .as_ref()
                .map(|value| (operation, value.clone()))
        })
        .collect();
    match selected.len() {
        0 => Ok(None),
        1 => Ok(Some(selected.remove(0))),
        _ => Err(()),
    }
}

/// `_restricted`: option exclusivity — every modifier belongs to exactly one
/// operation shape (`--digest` is the one optional modifier, `--reason` is
/// handled separately).
fn restricted(args: &Args, operation: Operation) -> bool {
    MODIFIERS.iter().all(|(name, accessor, allowed)| {
        let present = accessor(args).is_some();
        if *name == "--reason" {
            return true;
        }
        if present && !allowed.contains(&operation) {
            return false;
        }
        if *name != "--digest" {
            return (allowed.contains(&operation)) == present;
        }
        true
    })
}

/// `_valid`: syntactic validation (state- and policy-dependent checks live
/// in the plan).
fn valid(operation: Operation, args: &Args, primary: &str) -> bool {
    use Operation as Op;
    let Some(reason) = args.reason.as_deref() else {
        return false;
    };
    if !ingest::is_text(reason, 200) || !ingest::is_identifier(primary) {
        return false;
    }
    (match operation {
        Op::Pair => args
            .expires
            .as_deref()
            .is_some_and(mn_core::time::is_canonical_utc),
        Op::Begin | Op::Send | Op::Complete | Op::Abort => {
            args.client.as_deref().is_some_and(ingest::is_identifier)
        }
        _ => true,
    }) && match operation {
        Op::Begin => {
            args.chunks
                .as_deref()
                .is_some_and(|chunks| ingest::is_count(chunks, 1, ingest::MAX_CHUNKS_LIMIT as u128))
                && args
                    .destination
                    .as_deref()
                    .is_some_and(ingest::is_destination)
        }
        Op::Send => {
            args.chunk
                .as_deref()
                .is_some_and(|chunk| ingest::is_count(chunk, 0, 2u128.pow(63)))
                && args
                    .file
                    .as_deref()
                    .is_some_and(|file| ingest::is_text(file, 4096))
                && args.digest.as_deref().map(ingest::is_hex64).unwrap_or(true)
        }
        Op::WatchAdd | Op::WatchAssign => args
            .destination
            .as_deref()
            .is_some_and(ingest::is_destination),
        Op::Import => {
            args.destination
                .as_deref()
                .is_some_and(ingest::is_destination)
                && args.target.as_deref().is_some_and(ingest::is_target)
        }
        Op::WatchAutostart => args
            .consent
            .as_deref()
            .is_some_and(|consent| ingest::is_text(consent, 200)),
        _ => true,
    }
}

/// Write one artifact (credential file or receipt): mkdir -p, temp file,
/// fsync, chmod, atomic rename — `ingestion.py::_write_json_atomic`.
fn write_artifact(
    dir: &std::path::Path,
    name: &str,
    payload: &[(String, String)],
    mode: rustix::fs::Mode,
) -> Result<(), String> {
    std::fs::create_dir_all(dir).map_err(|error| error.to_string())?;
    let temp = dir.join(format!(
        ".ingestion-{}-{}.tmp",
        std::process::id(),
        std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .map_err(|error| error.to_string())?
            .as_nanos()
    ));
    let mut body = crate::jsonfmt::dump_object(payload);
    body.push('\n');
    let owned = rustix::fs::open(
        &temp,
        rustix::fs::OFlags::WRONLY | rustix::fs::OFlags::CREATE | rustix::fs::OFlags::EXCL,
        rustix::fs::Mode::RUSR | rustix::fs::Mode::WUSR,
    )
    .map_err(|error| {
        let _ = std::fs::remove_file(&temp);
        error.to_string()
    })?;
    let mut file = std::fs::File::from(owned);
    let written = (|| -> Result<(), String> {
        file.write_all(body.as_bytes())
            .map_err(|error| error.to_string())?;
        file.flush().map_err(|error| error.to_string())?;
        file.sync_all().map_err(|error| error.to_string())?;
        Ok(())
    })();
    drop(file);
    if let Err(error) = written {
        let _ = std::fs::remove_file(&temp);
        return Err(error);
    }
    if let Err(error) = rustix::fs::chmod(&temp, mode) {
        let _ = std::fs::remove_file(&temp);
        return Err(error.to_string());
    }
    if let Err(error) = std::fs::rename(&temp, dir.join(name)) {
        let _ = std::fs::remove_file(&temp);
        return Err(error.to_string());
    }
    Ok(())
}

/// The `_run` flow. `Err(key)` is an exit-1 refusal printed on stderr;
/// argument and configuration failures return exit 2 directly, like Python.
fn execute(args: &Args, messages: &Messages) -> Result<ExitCode, &'static str> {
    let selected = match selected_operation(args) {
        Err(()) => return Ok(error(messages, "invalid_change", ExitCode::from(2))),
        Ok(selected) => selected,
    };
    if selected.is_none() != args.reason.is_none() {
        return Ok(error(messages, "invalid_change", ExitCode::from(2)));
    }
    // Syntactic validation precedes the access decision, like the Python block.
    if let Some((operation, primary)) = &selected {
        if !restricted(args, *operation) || !valid(*operation, args, primary) {
            return Ok(error(messages, "invalid_change", ExitCode::from(2)));
        }
    }
    let loaded = match config::load(&args.solution) {
        Ok(loaded) => loaded,
        Err(_) => return Ok(error(messages, "invalid_solution", ExitCode::from(2))),
    };
    let Some(actor) = auth::actor() else {
        return Ok(error(messages, "invalid_solution", ExitCode::from(2)));
    };
    // The access decision comes before the policy checks, like the Python block.
    let role_ok = loaded
        .operators
        .as_object()
        .and_then(|operators| operators.get(&actor))
        .and_then(serde_json::Value::as_str)
        .is_some_and(|role| {
            selected
                .as_ref()
                .map(|(operation, _)| operation.role() == role)
                .unwrap_or(true)
        });
    if !loaded.readers.contains(&actor) || (selected.is_some() && !role_ok) {
        return Err("denied");
    }
    let solution = match config::check_policy(loaded) {
        Ok(solution) => solution,
        Err(_) => return Ok(error(messages, "invalid_solution", ExitCode::from(2))),
    };
    // The configured chunk bound is policy, checked once the policy is known.
    if let Some((Operation::Begin, _)) = selected {
        let bounded = args
            .chunks
            .as_deref()
            .is_some_and(|chunks| ingest::is_count(chunks, 1, solution.limits.max_chunks as u128));
        if !bounded {
            return Ok(error(messages, "invalid_change", ExitCode::from(2)));
        }
    }
    let loaded_journal = match crate::journal::read(&solution) {
        Ok(loaded) => loaded,
        Err(_) => return Err("journal_unavailable"),
    };
    let state = match ingest::fold(&loaded_journal.events) {
        Ok(state) => state,
        Err(_) => return Err("journal_unavailable"),
    };
    let now = auth::now();
    let Some((operation, primary)) = selected else {
        println!(
            "{}",
            mn_core::format::format_with(message(messages, "title"), &[("name", &solution.name)])
                .unwrap_or_default()
        );
        println!("{}", message(messages, "boundary"));
        if state.is_empty() {
            println!("{}", message(messages, "empty"));
        }
        print!("{}", ingest::render_body(messages, &solution, &state, &now));
        return Ok(ExitCode::SUCCESS);
    };

    let change = Change {
        operation,
        primary: &primary,
        client: args.client.as_deref(),
        destination: args.destination.as_deref(),
        chunks: args.chunks.as_deref(),
        chunk: args.chunk.as_deref(),
        file: args.file.as_deref(),
        digest: args.digest.as_deref(),
        expires: args.expires.as_deref(),
        consent: args.consent.as_deref(),
        target: args.target.as_deref(),
        reason: args.reason.as_deref().expect("reason validated present"),
    };
    let planned = match ingest::plan(messages, &solution, &change, &state, &now) {
        Plan::Error(key) => return Err(key),
        Plan::Noop(line) => {
            println!("{line}");
            return Ok(ExitCode::SUCCESS);
        }
        Plan::Record(planned) => planned,
    };

    if let Some(preview) = &planned.preview {
        let Some((_, credential)) = solution.custodians.iter().find(|(user, _)| *user == actor)
        else {
            return Err("denied");
        };
        println!(
            "{}",
            mn_core::format::format_with(message(messages, "title"), &[("name", &solution.name)])
                .unwrap_or_default()
        );
        println!("{}", message(messages, "boundary"));
        println!("{preview}");
        println!(
            "{}",
            mn_core::format::format_with(message(messages, "reason"), &[("reason", change.reason)])
                .unwrap_or_default()
        );
        std::io::stdout().flush().ok();
        auth::confirm_and_authenticate(messages, credential)?;
    }

    // The artifact is written before the journal record; a conflict removes it again.
    if let Some(ingest::Side::Pre {
        receipt,
        ref dir,
        ref name,
        ref payload,
        mode,
        ..
    }) = planned.side
    {
        if write_artifact(dir, name, payload, mode).is_err() {
            return Err(if receipt {
                "receipt_failed"
            } else {
                "credential_failed"
            });
        }
    }
    let records: Vec<_> = planned
        .additions
        .iter()
        .map(|event| crate::journal::new_record(&solution, event, &actor, &now))
        .collect();
    let recorded = match crate::journal::record(&solution, &records, loaded_journal.raw.len()) {
        Ok(true) => true,
        Ok(false) => false,
        Err(_) => {
            cleanup(&planned);
            return Err("journal_unavailable");
        }
    };
    if !recorded {
        cleanup(&planned);
        return Err("conflict");
    }
    if let Some(ingest::Side::Post { ref path }) = planned.side {
        match std::fs::remove_file(path) {
            Ok(()) => {}
            Err(error) if error.kind() == std::io::ErrorKind::NotFound => {}
            Err(_) => return Err("credential_failed"),
        }
    }
    for line in &planned.lines {
        if planned.code == 0 {
            println!("{line}");
        } else {
            eprintln!("{line}");
        }
    }
    Ok(ExitCode::from(planned.code))
}

fn cleanup(planned: &ingest::Planned) {
    if let Some(ingest::Side::Pre { ref cleanup, .. }) = planned.side {
        let _ = std::fs::remove_file(cleanup);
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
                assert!(parsed.pair.is_none() && parsed.reason.is_none());
            }
            _ => panic!("expected parse"),
        }
        match parse_args(&args(&[
            "solution.json",
            "--pair",
            "client-a",
            "--expires",
            "2027-01-01T00:00:00Z",
            "--reason",
            "Synthetic",
        ])) {
            Parse::Ok(parsed) => {
                assert_eq!(parsed.pair.as_deref(), Some("client-a"));
                assert_eq!(parsed.expires.as_deref(), Some("2027-01-01T00:00:00Z"));
                assert_eq!(parsed.reason.as_deref(), Some("Synthetic"));
            }
            _ => panic!("expected parse"),
        }
        match parse_args(&args(&[
            "solution.json",
            "--send",
            "up-x",
            "--client",
            "client-a",
            "--chunk",
            "0",
            "--file",
            "chunk.bin",
            "--digest=00",
        ])) {
            Parse::Ok(parsed) => {
                assert_eq!(parsed.send.as_deref(), Some("up-x"));
                assert_eq!(parsed.client.as_deref(), Some("client-a"));
                assert_eq!(parsed.chunk.as_deref(), Some("0"));
                assert_eq!(parsed.file.as_deref(), Some("chunk.bin"));
                assert_eq!(parsed.digest.as_deref(), Some("00"));
            }
            _ => panic!("expected parse"),
        }
        match parse_args(&args(&[
            "solution.json",
            "--import",
            "item-one",
            "--target",
            "https://synthetic.example/imports",
            "--destination",
            "imports/2026",
            "--reason=x",
        ])) {
            Parse::Ok(parsed) => {
                assert_eq!(parsed.import_item.as_deref(), Some("item-one"));
                assert_eq!(
                    parsed.target.as_deref(),
                    Some("https://synthetic.example/imports")
                );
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
            vec!["a.json", "--pair"],
            vec!["a.json", "--pair", "client-a", "--reason"],
            vec!["a.json", "--pai", "client-a"],
            vec!["a.json", "--send", "--reason"],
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
