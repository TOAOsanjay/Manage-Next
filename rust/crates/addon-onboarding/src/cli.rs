//! CLI adapter: argument grammar, authorization gates, the inspect-confirm-
//! record flow for advances and skips. Exit-code grammar (retention parity):
//! 0 = the intended state was recorded or already reached, 1 = denied,
//! refused, unfinished or unavailable, 2 = invalid arguments or solution
//! configuration.

use std::io::Write;
use std::path::{Path, PathBuf};
use std::process::ExitCode;

use crate::actor::actor;
use crate::config::{self, Config, Plan, Step, GRANT_ADVANCE};
use crate::confirm::confirm_and_authenticate;
use crate::journal::{self, Event, Outcome, Progress, State};
use crate::messages::Messages;
use crate::persist::{write_atomic, DirectoryLock};
use crate::plan::{self, Code};

struct Target {
    id: String,
    revision: usize,
}

enum Command {
    List,
    Show(String),
    Next,
    Advance {
        target: Target,
        outcome: Outcome,
        reason: String,
    },
    Skip {
        target: Target,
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

fn parse_target(value: &str) -> Option<Target> {
    let (id, revision) = value.split_once(':')?;
    if !config::hex_id(id) {
        return None;
    }
    let digits = revision.as_bytes();
    // Revision 0 is the untouched step; no other leading zeros.
    let well_formed = digits == [b'0']
        || (!digits.is_empty()
            && digits.len() <= 7
            && digits.iter().all(u8::is_ascii_digit)
            && digits[0] != b'0');
    if !well_formed {
        return None;
    }
    Some(Target {
        id: id.to_string(),
        revision: revision.parse().ok()?,
    })
}

/// argparse-parity parser: no abbreviations, `-h/--help` anywhere, `--` ends
/// flags, `--outcome`/`--reason` accept the `=` form.
fn parse_args(args: &[String]) -> Parse {
    let mut iter = args.iter();
    let mut positional_only = false;
    let mut config: Option<String> = None;
    let mut command: Option<String> = None;
    let mut rest: Vec<String> = Vec::new();
    let mut outcome: Option<String> = None;
    let mut reason: Option<String> = None;

    while let Some(arg) = iter.next() {
        if !positional_only {
            match arg.as_str() {
                "-h" | "--help" => return Parse::Help,
                "--" => {
                    positional_only = true;
                    continue;
                }
                "--outcome" => {
                    let Some(value) = iter.next() else {
                        return Parse::Error;
                    };
                    if outcome.is_some() {
                        return Parse::Error;
                    }
                    outcome = Some(value.clone());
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
                _ => {}
            }
            if let Some(value) = arg.strip_prefix("--outcome=") {
                if outcome.is_some() {
                    return Parse::Error;
                }
                outcome = Some(value.to_string());
                continue;
            }
            if let Some(value) = arg.strip_prefix("--reason=") {
                if reason.is_some() {
                    return Parse::Error;
                }
                reason = Some(value.to_string());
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
    let take_target = |rest: &mut Vec<String>| -> Option<Target> {
        if rest.len() != 1 {
            return None;
        }
        parse_target(&rest.remove(0))
    };
    let parsed = match command.as_str() {
        "list" | "next" => {
            if !rest.is_empty() || reason.is_some() || outcome.is_some() {
                return Parse::Error;
            }
            if command == "list" {
                Command::List
            } else {
                Command::Next
            }
        }
        "show" => {
            if rest.len() != 1 || reason.is_some() || outcome.is_some() {
                return Parse::Error;
            }
            if !config::hex_id(&rest[0]) {
                return Parse::Error;
            }
            Command::Show(rest.remove(0))
        }
        "advance" => {
            let (Some(reason), Some(outcome)) = (reason, outcome) else {
                return Parse::Error;
            };
            if !config::reason(&reason) {
                return Parse::Error;
            }
            let parsed_outcome = match outcome.as_str() {
                "completed" => Outcome::Completed,
                "failed" => Outcome::Failed,
                _ => return Parse::Error,
            };
            let Some(target) = take_target(&mut rest) else {
                return Parse::Error;
            };
            Command::Advance {
                target,
                outcome: parsed_outcome,
                reason,
            }
        }
        "skip" => {
            let Some(reason) = reason else {
                return Parse::Error;
            };
            if outcome.is_some() || !config::reason(&reason) {
                return Parse::Error;
            }
            let Some(target) = take_target(&mut rest) else {
                return Parse::Error;
            };
            Command::Skip { target, reason }
        }
        _ => return Parse::Error,
    };
    Parse::Ok(Args {
        config,
        command: parsed,
    })
}

fn state_key(state: State) -> &'static str {
    match state {
        State::Todo => "state_todo",
        State::Failed => "state_failed",
        State::Done => "state_done",
        State::Skipped => "state_skipped",
    }
}

fn summary(messages: &Messages, step: &Step, events: Option<&Vec<Event>>) -> String {
    let empty = Vec::new();
    let events = events.unwrap_or(&empty);
    messages.format(
        "summary",
        &[
            ("id", &step.id),
            ("name", &step.name),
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

fn describe(messages: &Messages, plan: &Plan, step: &Step, progress: &Progress) {
    let events = journal::find(progress, &step.id);
    println!("{}", summary(messages, step, events));
    if step.sensitive {
        println!("{}", messages.get("sensitive_flag"));
    }
    if step.skippable {
        println!("{}", messages.get("skippable_flag"));
    }
    if step.requires.is_empty() {
        println!("{}", messages.get("requires_none"));
    } else {
        let parts: Vec<String> = step
            .requires
            .iter()
            .map(|id| {
                let prerequisite = plan.find(id).expect("plan prerequisites resolve");
                format!(
                    "{} ({})",
                    prerequisite.name,
                    messages.get(state_key(plan::step_state(progress, id)))
                )
            })
            .collect();
        println!(
            "{}",
            messages.format("requires_line", &[("steps", &parts.join(", "))])
        );
    }
    for event in events.into_iter().flatten() {
        let action_key = match event {
            Event::Attempt {
                outcome: Outcome::Completed,
                ..
            } => "attempt_completed",
            Event::Attempt {
                outcome: Outcome::Failed,
                ..
            } => "attempt_failed",
            Event::Skip { .. } => "skip_word",
        };
        println!(
            "{}",
            messages.format("history", &[("action", messages.get(action_key))])
        );
        let reason = match event {
            Event::Attempt { reason, .. } | Event::Skip { reason, .. } => reason,
        };
        println!("{}", messages.format("reason", &[("reason", reason)]));
    }
}

fn report(messages: &Messages, id: &str, code: Code) {
    println!(
        "{}",
        messages.format(
            "outcome_line",
            &[("id", id), ("outcome", messages.get(code.message_key()))]
        )
    );
}

fn exit_with(key: &str, messages: &Messages, code: u8) -> ExitCode {
    eprintln!("{}", messages.get(key));
    ExitCode::from(code)
}

/// The shared inspect-confirm-record flow behind `advance` and `skip`.
/// `action_key` names the action in the pre-confirmation output; `ceremony`
/// gates sensitive completions and every skip; `event` builds the journal
/// record once the decision is final.
fn record(
    messages: &Messages,
    config: &Config,
    config_path: &Path,
    plan: &Plan,
    actor: &str,
    target: &Target,
    action_key: &str,
    ceremony: bool,
    decide: impl Fn(&Step, &Progress) -> Code,
    event: impl Fn(&str) -> Event,
) -> ExitCode {
    // Pre-confirmation inspection output (retention parity): heading, action
    // line and the target as just observed.
    let progress = match journal::read(&config.journal, &config.scope, &plan.ids()) {
        Ok(progress) => progress,
        Err(_) => return exit_with("register_unavailable", messages, 1),
    };
    heading(messages, config);
    println!(
        "{}",
        messages.format("preview", &[("action", messages.get(action_key))])
    );
    let Some(step) = plan.find(&target.id) else {
        report(messages, &target.id, Code::Unknown);
        return ExitCode::from(1);
    };
    println!(
        "{}",
        summary(messages, step, journal::find(&progress, &step.id))
    );
    let code = decide(step, &progress);
    if !code.is_write() {
        report(messages, &target.id, code);
        return if code.is_success() {
            ExitCode::SUCCESS
        } else {
            ExitCode::from(1)
        };
    }
    if ceremony {
        let _ = std::io::stdout().flush();
        let operator = &config.operators[actor];
        if let Err(failure) = confirm_and_authenticate(messages, operator) {
            return exit_with(failure.message_key(), messages, 1);
        }
    }

    let dir = config
        .journal
        .parent()
        .expect("journal lives beside the configuration");
    let _lock = match DirectoryLock::acquire(dir) {
        Ok(lock) => lock,
        Err(_) => return exit_with("register_unavailable", messages, 1),
    };
    // Reload everything inside the lock: a configuration or plan that changed
    // (or became invalid) while confirming refuses the action.
    let reloaded = match config::load(config_path) {
        Ok(reloaded) => reloaded,
        Err(_) => return exit_with("register_unavailable", messages, 1),
    };
    if reloaded != *config {
        report(messages, &target.id, Code::Changed);
        return ExitCode::from(1);
    }
    let mut progress = match journal::read(&config.journal, &config.scope, &plan.ids()) {
        Ok(progress) => progress,
        Err(_) => return exit_with("register_unavailable", messages, 1),
    };
    let code = decide(step, &progress);
    if !code.is_write() {
        report(messages, &target.id, code);
        return if code.is_success() {
            ExitCode::SUCCESS
        } else {
            ExitCode::from(1)
        };
    }
    journal::find_or_insert(&mut progress, &step.id).push(event(actor));
    let value = journal::to_value(&config.scope, &progress);
    if write_atomic(&config.journal, &value).is_err() {
        return exit_with("register_unavailable", messages, 1);
    }
    report(messages, &target.id, code);
    ExitCode::SUCCESS
}

pub fn run(args: &[String]) -> ExitCode {
    let lang = if std::env::var("SOLUTION_ONBOARDING_LANG").as_deref() == Ok("nl") {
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

    // Every command works from the approved plan: without it there is no
    // workflow to track, and the register stays closed.
    let Some(plan) = config.plan.clone() else {
        return exit_with("missing_plan", &messages, 1);
    };

    match &args.command {
        Command::List => {
            let progress = match journal::read(&config.journal, &config.scope, &plan.ids()) {
                Ok(progress) => progress,
                Err(_) => return exit_with("register_unavailable", &messages, 1),
            };
            heading(&messages, &config);
            for step in &plan.steps {
                println!(
                    "{}",
                    summary(&messages, step, journal::find(&progress, &step.id))
                );
            }
            ExitCode::SUCCESS
        }
        Command::Show(id) => {
            let Some(step) = plan.find(id) else {
                return exit_with("unknown", &messages, 1);
            };
            let progress = match journal::read(&config.journal, &config.scope, &plan.ids()) {
                Ok(progress) => progress,
                Err(_) => return exit_with("register_unavailable", &messages, 1),
            };
            heading(&messages, &config);
            describe(&messages, &plan, step, &progress);
            ExitCode::SUCCESS
        }
        Command::Next => {
            if !config.granted(&actor, GRANT_ADVANCE) {
                return exit_with("denied", &messages, 1);
            }
            let progress = match journal::read(&config.journal, &config.scope, &plan.ids()) {
                Ok(progress) => progress,
                Err(_) => return exit_with("register_unavailable", &messages, 1),
            };
            heading(&messages, &config);
            println!("{}", messages.get("next_note"));
            let (ready, waiting, finished) = plan::selection(&plan, &progress);
            if ready.is_empty() {
                println!("{}", messages.get("next_empty"));
            } else {
                for step in ready {
                    println!(
                        "{}",
                        summary(&messages, step, journal::find(&progress, &step.id))
                    );
                }
            }
            println!(
                "{}",
                messages.format(
                    "excluded",
                    &[
                        ("waiting", &waiting.to_string()),
                        ("finished", &finished.to_string()),
                    ]
                )
            );
            ExitCode::SUCCESS
        }
        Command::Advance {
            target,
            outcome,
            reason,
        } => {
            if !config.granted(&actor, GRANT_ADVANCE) {
                return exit_with("denied", &messages, 1);
            }
            let ceremony = plan
                .find(&target.id)
                .is_some_and(|step| plan::requires_ceremony(*outcome, step));
            let action_key = match outcome {
                Outcome::Completed => "action_completed",
                Outcome::Failed => "action_failed",
            };
            let outcome = *outcome;
            let reason = reason.clone();
            record(
                &messages,
                &config,
                &resolved,
                &plan,
                &actor,
                target,
                action_key,
                ceremony,
                |step, progress| {
                    plan::decide_advance(
                        step,
                        journal::find(progress, &step.id),
                        target.revision,
                        outcome,
                        progress,
                    )
                },
                |actor| Event::Attempt {
                    actor: actor.to_string(),
                    outcome,
                    reason: reason.clone(),
                },
            )
        }
        Command::Skip { target, reason } => {
            if !config.granted(&actor, GRANT_ADVANCE) {
                return exit_with("denied", &messages, 1);
            }
            let reason = reason.clone();
            record(
                &messages,
                &config,
                &resolved,
                &plan,
                &actor,
                target,
                "action_skip",
                true,
                |step, progress| {
                    plan::decide_skip(step, journal::find(progress, &step.id), target.revision, progress)
                },
                |actor| Event::Skip {
                    actor: actor.to_string(),
                    reason: reason.clone(),
                },
            )
        }
    }
}
