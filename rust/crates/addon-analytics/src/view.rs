//! The analytics request pipeline and rendering (`analytics.py` parity):
//! route/authorization/method/validation order, closed-period arithmetic, the
//! daily trend with small-group withholding, and the separate synthetic
//! aggregate panel.
//!
//! No IO and no clock: an adapter supplies today's date and each source's
//! bytes, so the whole page is testable with fixed inputs.

use std::collections::{HashMap, HashSet};

use chrono::{Days, NaiveDate};
use mn_core::catalog::Messages;
use mn_core::escape::html_escape;
use mn_core::format::format;
use mn_core::query::{self, page_link};
use mn_core::reply::{Reply, Status};
use mn_core::template::substitute;
use mn_core::time::{date_string, report_date};

use crate::aggregate::{self, Metric, Policy, METRICS};
use crate::export::{self, Source, State};

/// Which solution-local source a request needs.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum SourceKind {
    Operations,
    Audience,
    Visits,
}

pub struct Request<'a> {
    pub route: &'a str,
    pub query: &'a str,
    pub method: &'a str,
    pub remote_user: Option<&'a str>,
}

pub struct Context<'a> {
    /// Raw solution name; escaped at render time and the aggregate scope.
    pub name: &'a str,
    pub readers: &'a HashSet<String>,
    /// Solution-relative export path, HTML-escaped, ready for display.
    pub source_label: &'a str,
    pub anchor: NaiveDate,
    pub period_days: i64,
    pub minimum: i64,
    pub policy: Option<&'a Policy>,
    pub template: &'a str,
    pub en: &'a Messages,
    pub nl: &'a Messages,
}

impl<'a> Context<'a> {
    fn messages(&self, lang: &str) -> &'a Messages {
        if lang == "nl" {
            self.nl
        } else {
            self.en
        }
    }
}

fn text_reply(status: Status, message: &str) -> Reply {
    Reply::new(status, "text/plain", message.to_string())
}

fn values(pairs: &[(&str, String)]) -> HashMap<String, String> {
    pairs
        .iter()
        .map(|(key, value)| (key.to_string(), value.clone()))
        .collect()
}

/// The full request pipeline. `sources` performs the per-request reads (no
/// caching, no reload of configuration); `today` is the UTC calendar date the
/// block's clock reports.
pub fn respond(
    request: Request<'_>,
    context: Context<'_>,
    today: NaiveDate,
    sources: &dyn Fn(SourceKind) -> Source,
) -> Reply {
    let mut parsed = query::parse_qs(request.query, true);
    let language = query::pop(&mut parsed, "lang").unwrap_or_else(|| vec!["en".to_string()]);
    let lang = if language == ["nl"] { "nl" } else { "en" };
    let messages = context.messages(lang);

    if request.route != "/" {
        return text_reply(Status::NotFound, &messages["not_found"]);
    }
    // Authorization precedes every read: an unauthorized request never opens
    // an export or an aggregate source.
    match request.remote_user {
        Some(user) if context.readers.contains(user) => {}
        _ => return text_reply(Status::Forbidden, &messages["forbidden"]),
    }
    if request.method != "GET" {
        return text_reply(Status::MethodNotAllowed, &messages["read_only"])
            .with_header("Allow", "GET".to_string());
    }

    let dates = query::pop(&mut parsed, "as_of").unwrap_or_else(|| vec![date_string(today)]);
    if !parsed.is_empty() || (language != ["en"] && language != ["nl"]) || dates.len() != 1 {
        return text_reply(Status::BadRequest, &messages["invalid_selection"]);
    }
    let Some(as_of) = report_date(&dates[0]) else {
        return text_reply(Status::BadRequest, &messages["invalid_selection"]);
    };
    if as_of > today {
        return text_reply(Status::BadRequest, &messages["invalid_selection"]);
    }

    let elapsed = (as_of - context.anchor).num_days();
    let mut status = Status::Ok;
    let mut heading = messages["period"].clone();
    let mut aggregate_results = format!(
        "<p>{}</p>",
        messages[if context.policy.is_none() {
            "aggregate_unconfigured"
        } else {
            "no_period"
        }]
    );
    let results;
    if elapsed < context.period_days {
        results = format!("<p>{}</p>", messages["no_period"]);
    } else {
        let end = as_of - Days::new((elapsed % context.period_days) as u64);
        let start = end - Days::new(context.period_days as u64);
        heading = format(
            &messages["range"],
            &values(&[("start", date_string(start)), ("end", date_string(end))]),
        )
        .expect("range placeholders");
        let counts = export::operation_counts(sources(SourceKind::Operations), start, end, true);
        match counts.buckets {
            Some(buckets) => results = render_trend(&buckets, start, context.minimum, messages),
            None => {
                results = format!("<p>{}</p>", messages[counts.state.key()]);
                // Incomplete coverage is a 200 with an explanation; a missing
                // or unreadable export is unavailable, never an empty page.
                if matches!(counts.state, State::Missing | State::Failed) {
                    status = Status::ServiceUnavailable;
                }
            }
        }
        if let Some(policy) = context.policy {
            let metrics = aggregate::read(policy, context.name, start, end, today, &|slot| {
                sources(if slot == 0 {
                    SourceKind::Audience
                } else {
                    SourceKind::Visits
                })
            });
            let mut panel = String::from("<dl>");
            for (metric, state) in METRICS.iter().zip(metrics) {
                let value = match state {
                    Metric::Available(count) => count.to_string(),
                    other => messages[&format!("aggregate_{}", other.state_key())].clone(),
                };
                panel.push_str(&format!("<dt>{}</dt><dd>{value}</dd>", messages[*metric]));
            }
            panel.push_str("</dl>");
            aggregate_results = panel;
        }
    }

    let policy_note = match context.policy {
        Some(policy) => format!(
            "<p>{}</p>",
            format(
                &messages["aggregate_rule"],
                &values(&[
                    ("minimum", policy.minimum.to_string()),
                    ("days", policy.retention.to_string()),
                ]),
            )
            .expect("aggregate_rule placeholders")
        ),
        None => String::new(),
    };

    let other = if lang == "nl" { "en" } else { "nl" };
    let mut replacements: HashMap<String, String> = messages
        .iter()
        .map(|(key, value)| (key.clone(), value.clone()))
        .collect();
    for (key, value) in [
        ("lang", lang.to_string()),
        ("name", html_escape(context.name)),
        ("as_of", date_string(as_of)),
        ("today", date_string(today)),
        ("heading", heading),
        ("results", results),
        ("source_label", context.source_label.to_string()),
        ("aggregate_results", aggregate_results),
        ("aggregate_policy_note", policy_note),
        (
            "rule",
            format(
                &messages["rule"],
                &values(&[("minimum", context.minimum.to_string())]),
            )
            .expect("rule placeholders"),
        ),
        ("other", other.to_string()),
        (
            "other_href",
            page_link(other, &[("as_of", Some(date_string(as_of)))]),
        ),
        (
            "other_label",
            context.messages(other)["language_name"].clone(),
        ),
    ] {
        replacements.insert(key.to_string(), value);
    }
    let page = substitute(context.template, &replacements)
        .expect("the analytics template is covered by the merged catalog");
    Reply::new(status, "text/html", page)
}

/// The daily trend table. A positive daily success or failure count below the
/// threshold hides both counts for that day *and* the period totals, so
/// neither the small cell nor its complement can be recovered.
fn render_trend(
    buckets: &[(u64, u64)],
    start: NaiveDate,
    minimum: i64,
    messages: &Messages,
) -> String {
    let mut rows = String::new();
    let mut total = 0u64;
    let mut failed = 0u64;
    let mut withheld = false;
    for (index, (count, failures)) in buckets.iter().enumerate() {
        let day = start + Days::new(index as u64);
        let cells = if small_group(*failures, minimum) || small_group(count - failures, minimum) {
            withheld = true;
            format!("<td colspan=\"2\">{}</td>", messages["withheld"])
        } else {
            total += count;
            failed += failures;
            format!("<td>{count}</td><td>{failures}</td>")
        };
        rows.push_str(&format!(
            "<tr><th scope=\"row\">{}</th>{cells}</tr>",
            date_string(day)
        ));
    }
    let summary = if withheld {
        messages["period_withheld"].clone()
    } else {
        format(
            &messages["totals"],
            &values(&[("total", total.to_string()), ("failed", failed.to_string())]),
        )
        .expect("totals placeholders")
    };
    format!(
        "<p><strong>{summary}</strong></p><details><summary>{trend}</summary><table><caption>{caption}</caption><thead><tr><th scope=\"col\">{day}</th><th scope=\"col\">{operations}</th><th scope=\"col\">{failures}</th></tr></thead><tbody>{rows}</tbody></table></details>",
        trend = messages["trend"],
        caption = messages["caption"],
        day = messages["day"],
        operations = messages["operations"],
        failures = messages["failures"],
    )
}

/// Python `0 < n < minimum`.
fn small_group(count: u64, minimum: i64) -> bool {
    count > 0 && (count as i64) < minimum
}
