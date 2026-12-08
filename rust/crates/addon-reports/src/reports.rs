//! CLI adapter: `mn-reports SOLUTION [--as-of YYYY-MM-DD] [--scheduled]
//! [--deliver]`, mirroring `reports.py` argument-for-argument, exit code for
//! exit code (0/1/2) and catalog message for catalog message (EN/NL).
//! Authorization matches the real local account against the solution's exact
//! `readers` list; environment variables can never grant access.

use std::path::Path;
use std::process::ExitCode;

use chrono::{Days, NaiveDate};
use mn_core::catalog::{self, Messages};
use mn_core::format::format_with;
use mn_core::solution::py_strip;
use serde_json::Value;

use crate::delivery::deliver_local;
use crate::producer::{operation_counts, report_date, SourceState};
use crate::solution::{load_report_solution, py_isprintable, ReportSolution};

struct Args {
    solution: String,
    as_of: Option<String>,
    scheduled: bool,
    deliver: bool,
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
            || (rest.contains('.') && rest.bytes().all(|b| b.is_ascii_digit() || b == b'.')))
}

/// argparse parity for the four-argument surface: one positional solution,
/// `--as-of VALUE` (space or `=` form), the `--scheduled`/`--deliver` flags,
/// `-h/--help`, no abbreviations.
fn parse_args(args: &[String]) -> Parse {
    let mut solution: Option<String> = None;
    let mut as_of: Option<String> = None;
    let mut scheduled = false;
    let mut deliver = false;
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
                "--scheduled" => {
                    scheduled = true;
                    continue;
                }
                "--deliver" => {
                    deliver = true;
                    continue;
                }
                "--as-of" => {
                    let Some(value) = iter.next() else {
                        return Parse::Error;
                    };
                    if value.starts_with('-') && !is_negative_number(value) {
                        return Parse::Error;
                    }
                    as_of = Some(value.clone());
                    continue;
                }
                _ => {}
            }
            if let Some(rest) = arg.strip_prefix("--as-of=") {
                as_of = Some(rest.to_string());
                continue;
            }
            if arg.starts_with('-') && !is_negative_number(arg) {
                return Parse::Error;
            }
        }
        if solution.is_some() {
            return Parse::Error;
        }
        solution = Some(arg.clone());
    }
    let Some(solution) = solution else {
        return Parse::Error;
    };
    Parse::Ok(Args {
        solution,
        as_of,
        scheduled,
        deliver,
    })
}

/// The real local account name for this process uid (`pwd.getpwuid` parity),
/// or `None` when the uid has no `/etc/passwd` entry — the same fail-closed
/// direction as Python's `KeyError`.
fn account_name() -> Option<String> {
    let uid = rustix::process::getuid().as_raw().to_string();
    for line in std::fs::read_to_string("/etc/passwd").ok()?.lines() {
        let mut fields = line.split(':');
        let (Some(name), Some(_), Some(found)) = (fields.next(), fields.next(), fields.next())
        else {
            continue;
        };
        if found == uid {
            return Some(name.to_string());
        }
    }
    None
}

/// `json.dumps` string escaping with Python's default `ensure_ascii=True`.
fn dumps_ascii(value: &str) -> String {
    let mut out = String::with_capacity(value.len() + 2);
    out.push('"');
    for ch in value.chars() {
        if ch.is_ascii() {
            match ch {
                '"' => out.push_str("\\\""),
                '\\' => out.push_str("\\\\"),
                '\n' => out.push_str("\\n"),
                '\r' => out.push_str("\\r"),
                '\t' => out.push_str("\\t"),
                c if (c as u32) < 0x20 => out.push_str(&format!("\\u{:04x}", c as u32)),
                c => out.push(c),
            }
        } else {
            let mut buffer = [0u16; 2];
            for unit in ch.encode_utf16(&mut buffer) {
                out.push_str(&format!("\\u{unit:04x}"));
            }
        }
    }
    out.push('"');
    out
}

fn message(messages: &Messages, key: &str, pairs: &[(&str, &str)]) -> String {
    let template = &messages[key];
    format_with(template, pairs).unwrap_or_else(|_| template.clone())
}

/// The delivery endpoint contract: a non-blank printable relative socket
/// path without `..`, or null. Mirrors the `Path(endpoint)` normalization.
fn delivery_endpoint(solution: &ReportSolution) -> Result<Option<String>, ()> {
    match &solution.delivery {
        Value::Null => Ok(None),
        Value::String(text) => {
            if py_strip(text).is_empty() || !py_isprintable(text) {
                return Err(());
            }
            let absolute = text.starts_with('/');
            let mut segments = Vec::new();
            for segment in text.split('/') {
                match segment {
                    "" | "." => {}
                    ".." => return Err(()),
                    other => segments.push(other),
                }
            }
            if absolute || segments.is_empty() {
                return Err(());
            }
            Ok(Some(text.clone()))
        }
        _ => Err(()),
    }
}

/// The report wire message, byte-identical to Python's
/// `json.dumps(report)` (default separators, `ensure_ascii=True`).
fn report_payload(
    name: &str,
    start: NaiveDate,
    end: NaiveDate,
    source_name: &str,
    state: SourceState,
    counts: Option<(u64, u64)>,
) -> String {
    let (total, failed) = match counts {
        Some((total, failed)) => (total.to_string(), failed.to_string()),
        None => ("null".to_string(), "null".to_string()),
    };
    format!(
        concat!(
            r#"{{"version": 1, "solution": {}, "period_start": "{}T00:00:00Z", "#,
            r#""period_end": "{}T00:00:00Z", "source": {}, "state": "{}", "#,
            r#""total_operations": {}, "failed_operations": {}}}"#
        ),
        dumps_ascii(name),
        start.format("%Y-%m-%d"),
        end.format("%Y-%m-%d"),
        dumps_ascii(source_name),
        state.catalog_key(),
        total,
        failed
    )
}

/// Launcher entry point; exit codes 0/1/2 exactly like `reports.py`.
pub fn run(args: &[String]) -> ExitCode {
    let lang = match std::env::var("REPORTS_LANG") {
        Ok(value) if value == "nl" => "nl",
        _ => "en",
    };
    let messages = match catalog::project_root()
        .and_then(|root| catalog::load_named(&root, "reports", lang))
    {
        Ok(messages) => messages,
        Err(error) => {
            eprintln!("{error}");
            return ExitCode::from(1);
        }
    };

    let args = match parse_args(args) {
        Parse::Ok(args) => args,
        Parse::Help => {
            println!("{}", messages["help"]);
            return ExitCode::SUCCESS;
        }
        Parse::Error => {
            eprint!("{}\n{}\n", messages["usage"], messages["invalid_arguments"]);
            return ExitCode::from(2);
        }
    };

    // --as-of is validated before the configuration is even opened.
    let as_of = match &args.as_of {
        Some(value) => match report_date(value) {
            Some(date) => date,
            None => {
                eprint!("{}\n{}\n", messages["usage"], messages["invalid_date"]);
                return ExitCode::from(2);
            }
        },
        None => chrono::Utc::now().date_naive(),
    };

    let invalid_solution = || {
        eprintln!("{}", messages["invalid_solution"]);
        ExitCode::from(2)
    };
    let Ok(config) = std::fs::canonicalize(Path::new(&args.solution)) else {
        return invalid_solution();
    };
    let Ok(solution) = load_report_solution(&config) else {
        return invalid_solution();
    };

    // Scoped access: the real local account, checked before any rendering
    // or delivery, and before the remaining option validation.
    let Some(account) = account_name() else {
        return invalid_solution();
    };
    if !solution.readers.contains(&account) {
        eprintln!("{}", messages["denied"]);
        return ExitCode::from(1);
    }

    let Some(anchor) = solution.anchor.as_str().and_then(report_date) else {
        return invalid_solution();
    };
    let Some(period_days) = solution.period_days.as_i64().filter(|days| *days > 0) else {
        return invalid_solution();
    };
    let source_name = match solution
        .source
        .strip_prefix(config.parent().expect("config has a parent"))
        .ok()
        .and_then(|relative| relative.to_str().map(str::to_string))
    {
        Some(name) => name,
        None => return invalid_solution(),
    };
    if !py_isprintable(&solution.name) || !py_isprintable(&source_name) {
        return invalid_solution();
    }
    let endpoint = match delivery_endpoint(&solution) {
        Ok(endpoint) => endpoint,
        Err(()) => return invalid_solution(),
    };

    let elapsed = as_of.signed_duration_since(anchor).num_days();
    if args.scheduled && (elapsed < period_days || elapsed.rem_euclid(period_days) != 0) {
        println!(
            "{}",
            message(&messages, "not_due", &[("name", &solution.name)])
        );
        return ExitCode::SUCCESS;
    }
    if elapsed < period_days {
        eprintln!(
            "{}",
            message(&messages, "no_period", &[("name", &solution.name)])
        );
        return ExitCode::from(2);
    }
    let end = as_of - Days::new(elapsed.rem_euclid(period_days) as u64);
    let start = end - Days::new(period_days as u64);
    let (state, counts) = operation_counts(&config, &solution.source, start, end);

    println!(
        "{}",
        message(&messages, "title", &[("name", &solution.name)])
    );
    println!(
        "{}",
        message(
            &messages,
            "period",
            &[
                ("start", &start.format("%Y-%m-%d").to_string()),
                ("end", &end.format("%Y-%m-%d").to_string()),
            ]
        )
    );
    println!(
        "{}",
        message(&messages, "source", &[("path", &source_name)])
    );
    if let Some((total, failed)) = counts {
        println!(
            "{}",
            message(&messages, "total", &[("count", &total.to_string())])
        );
        println!(
            "{}",
            message(
                &messages,
                "failed_operations",
                &[("count", &failed.to_string())]
            )
        );
    }
    println!("{}", messages[state.catalog_key()]);

    let mut delivery = if endpoint.is_none() {
        "disabled"
    } else {
        "preview"
    };
    if args.deliver {
        if let Some(endpoint) = &endpoint {
            let payload = report_payload(&solution.name, start, end, &source_name, state, counts);
            delivery = match deliver_local(&config, Path::new(endpoint), &payload) {
                Ok(()) => "accepted",
                Err(_) => "delivery_failed",
            };
        }
    }
    println!("{}", messages[delivery]);
    let failed_exit = state != SourceState::Available || (args.deliver && delivery != "accepted");
    ExitCode::from(u8::from(failed_exit))
}

#[cfg(test)]
mod tests {
    use super::{dumps_ascii, is_negative_number, parse_args, report_payload, Parse};
    use crate::producer::{report_date, SourceState};

    fn argv(args: &[&str]) -> Vec<String> {
        args.iter().map(|arg| arg.to_string()).collect()
    }

    #[test]
    fn parses_the_documented_surface() {
        let args = parse_args(&argv(&["report.json"])).unwrap_args();
        assert_eq!(args.solution, "report.json");
        assert!(args.as_of.is_none());
        assert!(!args.scheduled && !args.deliver);
        let args = parse_args(&argv(&[
            "report.json",
            "--as-of",
            "2026-07-07",
            "--scheduled",
            "--deliver",
        ]))
        .unwrap_args();
        assert_eq!(args.as_of.as_deref(), Some("2026-07-07"));
        assert!(args.scheduled && args.deliver);
        let args = parse_args(&argv(&["--as-of=2026-07-07", "report.json"])).unwrap_args();
        assert_eq!(args.as_of.as_deref(), Some("2026-07-07"));
        // The last --as-of wins, like argparse.
        let args = parse_args(&argv(&[
            "r.json",
            "--as-of",
            "2026-07-07",
            "--as-of",
            "2026-07-08",
        ]))
        .unwrap_args();
        assert_eq!(args.as_of.as_deref(), Some("2026-07-08"));
        // "--" switches to positional-only.
        let args = parse_args(&argv(&["--", "--scheduled"])).unwrap_args();
        assert_eq!(args.solution, "--scheduled");
    }

    #[test]
    fn refuses_broken_invocations() {
        for args in [
            &[][..],
            &["a.json", "b.json"],
            &["--as-of"],
            &["--as-of", "--deliver", "a.json"],
            &["--sched", "a.json"],
            &["-x", "a.json"],
            &["--deliver=1", "a.json"],
        ] {
            assert!(
                matches!(parse_args(&argv(args)), Parse::Error),
                "accepted {args:?}"
            );
        }
        assert!(matches!(parse_args(&argv(&["--help"])), Parse::Help));
        assert!(matches!(parse_args(&argv(&["a.json", "-h"])), Parse::Help));
    }

    #[test]
    fn negative_numbers_are_values_not_options() {
        assert!(is_negative_number("-1"));
        assert!(is_negative_number("-1.5"));
        assert!(!is_negative_number("-x"));
        assert!(!is_negative_number("-"));
        // argparse passes a negative-looking value through to --as-of,
        // where the strict date contract refuses it.
        let args = parse_args(&argv(&["a.json", "--as-of", "-1"])).unwrap_args();
        assert!(report_date(&args.as_of.unwrap()).is_none());
    }

    #[test]
    fn payload_matches_python_json_dumps_bytes() {
        let payload = report_payload(
            "Wörkshop ✓",
            report_date("2026-07-06").unwrap(),
            report_date("2026-07-07").unwrap(),
            "ops.json",
            SourceState::Available,
            Some((2, 1)),
        );
        assert_eq!(
            payload,
            r#"{"version": 1, "solution": "W\u00f6rkshop \u2713", "period_start": "2026-07-06T00:00:00Z", "period_end": "2026-07-07T00:00:00Z", "source": "ops.json", "state": "available", "total_operations": 2, "failed_operations": 1}"#
        );
        let payload = report_payload(
            "Sample",
            report_date("2026-07-06").unwrap(),
            report_date("2026-07-13").unwrap(),
            "ops.json",
            SourceState::Incomplete,
            None,
        );
        assert!(payload.ends_with(
            r#""state": "incomplete", "total_operations": null, "failed_operations": null}"#
        ));
    }

    #[test]
    fn string_escaping_matches_python() {
        assert_eq!(dumps_ascii("plain"), r#""plain""#);
        assert_eq!(dumps_ascii("q\"uote \\ \n\t"), r#""q\"uote \\ \n\t""#);
        assert_eq!(dumps_ascii("\u{1}"), r#""\u0001""#);
        assert_eq!(dumps_ascii("\u{1F600}"), r#""\ud83d\ude00""#);
    }

    trait UnwrapArgs {
        fn unwrap_args(self) -> super::Args;
    }
    impl UnwrapArgs for Parse {
        fn unwrap_args(self) -> super::Args {
            match self {
                Parse::Ok(args) => args,
                _ => panic!("expected Ok"),
            }
        }
    }
}
