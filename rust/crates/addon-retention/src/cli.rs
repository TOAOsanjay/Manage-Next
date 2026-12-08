//! CLI adapter: argument grammar, authorization gates, the preview-confirm-
//! apply flow and the two-phase disposal. Exit-code grammar (upload_recovery
//! parity): 0 = every target reached or already had its intended state,
//! 1 = denied, refused, unfinished or unavailable, 2 = invalid arguments or
//! solution configuration.

use std::io::Write;
use std::path::{Path, PathBuf};
use std::process::ExitCode;

use crate::actor::actor;
use crate::config::{self, Config, GRANT_DISPOSE};
use crate::confirm::confirm_and_authenticate;
use crate::journal::{self, Event, Outcome, State};
use crate::messages::Messages;
use crate::persist::{write_atomic, DirectoryLock};
use crate::plan::{self, Code, CODES, MAX_TARGETS, PREVIEW_DEFAULT, PREVIEW_LIMIT};
use crate::store;

struct Target {
    id: String,
    revision: usize,
}

enum Command {
    List,
    Show(String),
    Preview {
        limit: i64,
    },
    Dispose {
        targets: Vec<Target>,
        reason: String,
    },
}

struct Args {
    config: PathBuf,
    command: Command,
}

enum Parse {
    Ok(Args),
    Help,
    Error,
}

fn is_hex_id(value: &str) -> bool {
    value.len() == 32
        && value
            .bytes()
            .all(|b| matches!(b, b'0'..=b'9' | b'a'..=b'f'))
}

fn parse_target(value: &str) -> Option<Target> {
    let (id, revision) = value.split_once(':')?;
    if !is_hex_id(id) {
        return None;
    }
    let digits = revision.as_bytes();
    if digits.is_empty()
        || digits.len() > 7
        || !digits.iter().all(u8::is_ascii_digit)
        || digits[0] == b'0'
    {
        return None;
    }
    Some(Target {
        id: id.to_string(),
        revision: revision.parse().ok()?,
    })
}

fn parse_limit(value: &str) -> Option<i64> {
    if !value.bytes().all(|b| b.is_ascii_digit()) || value.is_empty() || value.len() > 3 {
        return None;
    }
    let limit: i64 = value.parse().ok()?;
    (1..=PREVIEW_LIMIT).contains(&limit).then_some(limit)
}

/// argparse-parity parser: no abbreviations, `-h/--help` anywhere, `--` ends
/// flags, `--reason`/`--limit` accept the `=` form.
fn parse_args(args: &[String]) -> Parse {
    let mut iter = args.iter();
    let mut positional_only = false;
    let mut config: Option<String> = None;
    let mut command: Option<String> = None;
    let mut rest: Vec<String> = Vec::new();
    let mut reason: Option<String> = None;
    let mut limit: Option<i64> = None;

    while let Some(arg) = iter.next() {
        if !positional_only {
            match arg.as_str() {
                "-h" | "--help" => return Parse::Help,
                "--" => {
                    positional_only = true;
                    continue;
                }
                "--reason" => {
                    let Some(value) = iter.next() else {
                        return Parse::Error;
                    };
                    if reason.is_some() {
                        return Parse::Error;
                    }
                    reason = Some(value.clone());
                    continue;
                }
                "--limit" => {
                    let Some(value) = iter.next() else {
                        return Parse::Error;
                    };
                    if limit.is_some() {
                        return Parse::Error;
                    }
                    limit = match parse_limit(value) {
                        Some(limit) => Some(limit),
                        None => return Parse::Error,
                    };
                    continue;
                }
                _ => {}
            }
            if let Some(value) = arg.strip_prefix("--reason=") {
                if reason.is_some() {
                    return Parse::Error;
                }
                reason = Some(value.to_string());
                continue;
            }
            if let Some(value) = arg.strip_prefix("--limit=") {
                if limit.is_some() {
                    return Parse::Error;
                }
                limit = match parse_limit(value) {
                    Some(limit) => Some(limit),
                    None => return Parse::Error,
                };
                continue;
            }
            if arg.starts_with('-') && arg.len() > 1 {
                return Parse::Error;
            }
        }
        if config.is_none() {
            config = Some(arg.clone());
        } else if command.is_none() {
            command = Some(arg.clone());
        } else {
            rest.push(arg.clone());
        }
    }

    let (Some(config), Some(command)) = (config, command) else {
        return Parse::Error;
    };
    let config = PathBuf::from(config);
    let parsed = match command.as_str() {
        "list" => {
            if !rest.is_empty() || reason.is_some() || limit.is_some() {
                return Parse::Error;
            }
            Command::List
        }
        "show" => {
            if rest.len() != 1 || reason.is_some() || limit.is_some() {
                return Parse::Error;
            }
            if !is_hex_id(&rest[0]) {
                return Parse::Error;
            }
            Command::Show(rest[0].clone())
        }
        "preview" => {
            if !rest.is_empty() || reason.is_some() {
                return Parse::Error;
            }
            Command::Preview {
                limit: limit.unwrap_or(PREVIEW_DEFAULT),
            }
        }
        "dispose" => {
            let Some(reason) = reason else {
                return Parse::Error;
            };
            if limit.is_some() || rest.is_empty() || rest.len() > MAX_TARGETS {
                return Parse::Error;
            }
            if !config::reason(&reason) {
                return Parse::Error;
            }
            let mut targets = Vec::with_capacity(rest.len());
            let mut seen = std::collections::HashSet::new();
            for item in &rest {
                let Some(target) = parse_target(item) else {
                    return Parse::Error;
                };
                if !seen.insert(target.id.clone()) {
                    return Parse::Error;
                }
                targets.push(target);
            }
            Command::Dispose { targets, reason }
        }
        _ => return Parse::Error,
    };
    Parse::Ok(Args {
        config,
        command: parsed,
    })
}

fn now_epoch() -> i64 {
    std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map(|duration| duration.as_secs() as i64)
        .unwrap_or(0)
}

fn state_key(state: State) -> &'static str {
    match state {
        State::Open => "state_open",
        State::Pending => "state_pending",
        State::Disposed => "state_disposed",
    }
}

fn summary(messages: &Messages, id: &str, events: &[Event]) -> String {
    let (category, name, _, _, _) =
        journal::intake(&events[0]).expect("validated records start with an intake");
    messages.format(
        "summary",
        &[
            ("id", id),
            ("name", name),
            ("category", messages.get(category.message_key())),
            ("state", messages.get(state_key(journal::state(events)))),
            ("revision", &events.len().to_string()),
        ],
    )
}

fn heading(messages: &Messages, config: &Config) {
    println!(
        "{}",
        messages.format(
            "heading",
            &[("name", &config.name), ("scope", &config.scope)]
        )
    );
    println!("{}", messages.get("boundary"));
}

fn describe(messages: &Messages, id: &str, events: &[Event]) {
    println!("{}", summary(messages, id, events));
    let (_, _, bytes, closed_at, required) =
        journal::intake(&events[0]).expect("validated records start with an intake");
    println!(
        "{}",
        messages.format("closed_at", &[("closed_at", closed_at)])
    );
    if required {
        println!("{}", messages.get("required_flag"));
    }
    println!(
        "{}",
        messages.format("size", &[("bytes", &bytes.to_string())])
    );
    for event in events {
        match event {
            Event::Intake { .. } => {
                println!(
                    "{}",
                    messages.format("history", &[("action", messages.get("intake"))])
                );
            }
            Event::Dispose {
                reason, outcome, ..
            } => {
                let outcome_key = match outcome {
                    Outcome::Pending => "outcome_pending",
                    Outcome::Disposed => "outcome_disposed",
                };
                let action = format!(
                    "{} ({})",
                    messages.get("dispose"),
                    messages.get(outcome_key)
                );
                println!("{}", messages.format("history", &[("action", &action)]));
                println!("{}", messages.format("reason", &[("reason", reason)]));
            }
        }
    }
}

fn report(messages: &Messages, results: &[(String, Code)]) {
    for (id, code) in results {
        println!(
            "{}",
            messages.format(
                "outcome_line",
                &[("id", id), ("outcome", messages.get(code.message_key()))]
            )
        );
    }
    let parts: Vec<String> = CODES
        .iter()
        .filter_map(|code| {
            let count = results.iter().filter(|(_, item)| item == code).count();
            (count > 0).then(|| format!("{}: {count}", messages.get(code.count_key())))
        })
        .collect();
    println!(
        "{}",
        messages.format("bulk_summary", &[("summary", &parts.join(", "))])
    );
}

fn exit_with(key: &str, messages: &Messages, code: u8) -> ExitCode {
    eprintln!("{}", messages.get(key));
    ExitCode::from(code)
}

fn dispose(
    messages: &Messages,
    config: &Config,
    config_path: &Path,
    actor: &str,
    targets: &[Target],
    reason: &str,
) -> ExitCode {
    let Some(policy) = &config.policy else {
        return exit_with("missing_policy", messages, 1);
    };
    let now = now_epoch();
    let records = match journal::read(&config.journal, &config.scope) {
        Ok(records) => records,
        Err(_) => return exit_with("register_unavailable", messages, 1),
    };
    let planned: Vec<(String, Code)> = targets
        .iter()
        .map(|target| {
            (
                target.id.clone(),
                plan::plan(
                    &target.id,
                    journal::find(&records, &target.id),
                    target.revision,
                    policy,
                    now,
                ),
            )
        })
        .collect();
    if !planned.iter().any(|(_, code)| code.is_actionable()) {
        report(messages, &planned);
        return exit_code(&planned);
    }
    let _ = std::io::stdout().flush();
    let operator = &config.operators[actor];
    if let Err(failure) = confirm_and_authenticate(messages, operator) {
        return exit_with(failure.message_key(), messages, 1);
    }

    let dir = config
        .journal
        .parent()
        .expect("journal lives beside the configuration");
    let _lock = match DirectoryLock::acquire(dir) {
        Ok(lock) => lock,
        Err(_) => return exit_with("register_unavailable", messages, 1),
    };
    // Reload everything inside the lock: a configuration that changed (or
    // became invalid) while confirming refuses the action.
    let reloaded = match config::load(config_path) {
        Ok(reloaded) => reloaded,
        Err(_) => return exit_with("register_unavailable", messages, 1),
    };
    if reloaded != *config {
        return exit_with("changed", messages, 1);
    }
    let mut records = match journal::read(&config.journal, &config.scope) {
        Ok(records) => records,
        Err(_) => return exit_with("register_unavailable", messages, 1),
    };
    let now = now_epoch();
    let mut results: Vec<(String, Code)> = targets
        .iter()
        .map(|target| {
            (
                target.id.clone(),
                plan::plan(
                    &target.id,
                    journal::find(&records, &target.id),
                    target.revision,
                    policy,
                    now,
                ),
            )
        })
        .collect();
    if !results.iter().any(|(_, code)| code.is_actionable()) {
        report(messages, &results);
        return exit_code(&results);
    }

    // Phase A: durable intents for every planned disposal.
    let mut intents = 0;
    for (id, code) in &results {
        if *code == Code::Disposed {
            if let Some(events) = journal::find_mut(&mut records, id) {
                events.push(Event::Dispose {
                    actor: actor.to_string(),
                    reason: reason.to_string(),
                    outcome: Outcome::Pending,
                });
                intents += 1;
            }
        }
    }
    if intents > 0 {
        let value = journal::to_value(&config.scope, &records);
        if write_atomic(&config.journal, &value).is_err() {
            return exit_with("register_unavailable", messages, 1);
        }
    }

    // Phase B: remove the payloads. A failing store leaves the intents
    // durable and unfinished; repeating the same command completes them.
    let purge: Vec<String> = results
        .iter()
        .filter(|(_, code)| code.is_actionable())
        .map(|(id, _)| id.clone())
        .collect();
    if !purge.is_empty() {
        let purged = match store::read(&config.store, &config.scope) {
            Ok(mut payloads) => {
                for id in &purge {
                    payloads.remove(id.as_str());
                }
                let value = store::to_value(&config.scope, &payloads);
                write_atomic(&config.store, &value).is_ok()
            }
            Err(_) => false,
        };
        if purged {
            // Finished targets report as disposed, including intents from an
            // earlier interrupted run.
            for (_, code) in results.iter_mut() {
                if code.is_actionable() {
                    *code = Code::Disposed;
                }
            }
        } else {
            for (_, code) in results.iter_mut() {
                if code.is_actionable() {
                    *code = Code::Pending;
                }
            }
            report(messages, &results);
            return exit_code(&results);
        }
    }

    // Phase C: completions.
    for (id, code) in &results {
        if *code == Code::Disposed {
            if let Some(events) = journal::find_mut(&mut records, id) {
                events.push(Event::Dispose {
                    actor: actor.to_string(),
                    reason: reason.to_string(),
                    outcome: Outcome::Disposed,
                });
            }
        }
    }
    let value = journal::to_value(&config.scope, &records);
    if write_atomic(&config.journal, &value).is_err() {
        return exit_with("register_unavailable", messages, 1);
    }
    report(messages, &results);
    exit_code(&results)
}

fn exit_code(results: &[(String, Code)]) -> ExitCode {
    if results.iter().all(|(_, code)| code.is_noop()) {
        ExitCode::SUCCESS
    } else {
        ExitCode::from(1)
    }
}

pub fn run(args: &[String]) -> ExitCode {
    let lang = if std::env::var("DATA_RETENTION_LANG").as_deref() == Ok("nl") {
        "nl"
    } else {
        "en"
    };
    let root = match crate::messages::project_root() {
        Ok(root) => root,
        Err(error) => {
            eprintln!("{error}");
            return ExitCode::from(1);
        }
    };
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
            println!("{}", messages.get("help"));
            return ExitCode::SUCCESS;
        }
        Parse::Error => {
            eprintln!(
                "{}\n{}",
                messages.get("invalid_arguments"),
                messages.get("help")
            );
            return ExitCode::from(2);
        }
    };

    let Ok(resolved) = std::fs::canonicalize(&args.config) else {
        return exit_with("invalid_solution", &messages, 2);
    };
    let config = match config::load(&resolved) {
        Ok(config) => config,
        Err(_) => return exit_with("invalid_solution", &messages, 2),
    };
    let Some(actor) = actor() else {
        return exit_with("invalid_solution", &messages, 2);
    };
    if !config.readers.contains(&actor) {
        return exit_with("denied", &messages, 1);
    }

    match &args.command {
        Command::List => {
            let records = match journal::read(&config.journal, &config.scope) {
                Ok(records) => records,
                Err(_) => return exit_with("register_unavailable", &messages, 1),
            };
            heading(&messages, &config);
            if records.is_empty() {
                println!("{}", messages.get("empty"));
            } else {
                let mut sorted: Vec<&(String, Vec<Event>)> = records.iter().collect();
                sorted.sort_by(|a, b| a.0.cmp(&b.0));
                for (id, events) in sorted {
                    println!("{}", summary(&messages, id, events));
                }
            }
            ExitCode::SUCCESS
        }
        Command::Show(id) => {
            let records = match journal::read(&config.journal, &config.scope) {
                Ok(records) => records,
                Err(_) => return exit_with("register_unavailable", &messages, 1),
            };
            let Some(events) = journal::find(&records, id) else {
                return exit_with("unknown", &messages, 1);
            };
            heading(&messages, &config);
            describe(&messages, id, events);
            ExitCode::SUCCESS
        }
        Command::Preview { limit } => {
            if !config.granted(&actor, GRANT_DISPOSE) {
                return exit_with("denied", &messages, 1);
            }
            let records = match journal::read(&config.journal, &config.scope) {
                Ok(records) => records,
                Err(_) => return exit_with("register_unavailable", &messages, 1),
            };
            heading(&messages, &config);
            let Some(policy) = &config.policy else {
                return exit_with("missing_policy", &messages, 1);
            };
            let preview = plan::selection(&records, policy, now_epoch(), *limit);
            println!(
                "{}",
                messages.format("preview_note", &[("limit", &limit.to_string())])
            );
            if preview.ids.is_empty() {
                println!("{}", messages.get("preview_empty"));
            } else {
                for id in &preview.ids {
                    let events = journal::find(&records, id).expect("selection comes from records");
                    println!("{}", summary(&messages, id, events));
                }
            }
            println!(
                "{}",
                messages.format(
                    "excluded",
                    &[
                        ("held", &preview.held.to_string()),
                        ("required", &preview.required.to_string()),
                        ("not_due", &preview.not_due.to_string()),
                    ]
                )
            );
            ExitCode::SUCCESS
        }
        Command::Dispose { targets, reason } => {
            if !config.granted(&actor, GRANT_DISPOSE) {
                return exit_with("denied", &messages, 1);
            }
            // Pre-confirmation inspection output (upload_recovery parity):
            // heading, action line and every target as just observed.
            let records = match journal::read(&config.journal, &config.scope) {
                Ok(records) => records,
                Err(_) => return exit_with("register_unavailable", &messages, 1),
            };
            heading(&messages, &config);
            println!(
                "{}",
                messages.format("preview", &[("action", messages.get("dispose"))])
            );
            for target in targets {
                match journal::find(&records, &target.id) {
                    Some(events) => println!("{}", summary(&messages, &target.id, events)),
                    None => println!(
                        "{}",
                        messages.format(
                            "outcome_line",
                            &[("id", &target.id), ("outcome", messages.get("unknown"))]
                        )
                    ),
                }
            }
            drop(records);
            dispose(&messages, &config, &resolved, &actor, targets, reason)
        }
    }
}
