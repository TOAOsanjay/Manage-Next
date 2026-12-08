//! Request pipeline and HTML/JSON rendering in the audit UX grammar:
//! route/auth/method/validation order, stable ordering, content-addressed
//! action groups, stale-link 409, page bounds, bilingual link grammar —
//! extended with the producer contract: a `source` filter, the fifth
//! projected field, and per-source estimate and retention disclosure.

use std::collections::{HashMap, HashSet};

use mn_core::catalog::Messages;
use mn_core::escape::html_escape;
use mn_core::format::format;
use mn_core::json::dumps_records;
use mn_core::query::{self, Query};
use mn_core::reply::{Reply, Status};
use mn_core::template::substitute;

use crate::connect::{self, Connected, Row, FIELDS};

pub const PAGE_SIZE: usize = 20;

pub struct Request<'a> {
    pub route: &'a str,
    pub query: &'a str,
    pub method: &'a str,
    pub remote_user: Option<&'a str>,
}

pub struct Context<'a> {
    /// Solution display name, already HTML-escaped.
    pub name: &'a str,
    pub readers: &'a HashSet<String>,
    /// Approved producer ids in declared order.
    pub producers: &'a [String],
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
    let mut map = HashMap::new();
    for (key, value) in pairs {
        map.insert(key.to_string(), value.clone());
    }
    map
}

/// Python `page_link`: lang first when nl, then non-None selection pairs in
/// call order; urlencode then HTML-escape.
fn page_link(lang: &str, selection: &[(&str, Option<String>)]) -> String {
    let mut pairs: Vec<(String, String)> = Vec::new();
    if lang != "en" {
        pairs.push(("lang".to_string(), lang.to_string()));
    }
    for (key, value) in selection {
        if let Some(value) = value {
            pairs.push((key.to_string(), value.clone()));
        }
    }
    if pairs.is_empty() {
        "/".to_string()
    } else {
        format!("/?{}", html_escape(&query::urlencode(&pairs)))
    }
}

fn link(lang: &str, label: &str, selection: &[(&str, Option<String>)]) -> String {
    format!("<a href=\"{}\">{}</a>", page_link(lang, selection), label)
}

fn is_page(value: &str) -> bool {
    let bytes = value.as_bytes();
    (1..=9).contains(&bytes.len())
        && bytes[0] >= b'1'
        && bytes[0] <= b'9'
        && bytes[1..].iter().all(u8::is_ascii_digit)
}

fn is_hex64(value: &str) -> bool {
    value.len() == 64
        && value
            .bytes()
            .all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b))
}

/// The full request pipeline. `load_connected` performs the per-request
/// connect of every approved producer (no caching, no reload of
/// configuration); tests pass fixed bytes through a stub.
pub fn respond(
    request: Request<'_>,
    context: Context<'_>,
    load_connected: impl FnOnce() -> Result<Connected, String>,
) -> Reply {
    let mut parsed = query::parse_qs(request.query, true);
    let language = query::pop(&mut parsed, "lang").unwrap_or_else(|| vec!["en".to_string()]);
    let lang = if language == ["nl"] { "nl" } else { "en" };
    let messages = context.messages(lang);

    if request.route != "/" && request.route != "/api/events" {
        return text_reply(Status::NotFound, &messages["not_found"]);
    }
    match request.remote_user {
        Some(user) if context.readers.contains(user) => {}
        _ => return text_reply(Status::Forbidden, &messages["forbidden"]),
    }
    if request.method != "GET" {
        return text_reply(Status::MethodNotAllowed, &messages["read_only"])
            .with_header("Allow", "GET".to_string());
    }
    if (language != ["en"] && language != ["nl"])
        || parsed.iter().any(|(_, values)| values.len() != 1)
    {
        return text_reply(Status::BadRequest, &messages["invalid_selection"]);
    }

    let mut selection: Query = parsed;
    let outcome = query::pop(&mut selection, "outcome").map(|values| values[0].clone());
    if outcome.as_deref().is_some_and(|value| !connect::OUTCOMES.contains(&value)) {
        return text_reply(Status::BadRequest, &messages["invalid_selection"]);
    }
    let source = query::pop(&mut selection, "source").map(|values| values[0].clone());
    if source
        .as_deref()
        .is_some_and(|value| !context.producers.contains(&value.to_string()))
    {
        return text_reply(Status::BadRequest, &messages["invalid_selection"]);
    }

    let mut group: Option<String> = None;
    let mut snapshot_param: Option<String> = None;
    let mut page = "1".to_string();
    if request.route == "/" {
        group = query::pop(&mut selection, "group").map(|values| values[0].clone());
        snapshot_param = query::pop(&mut selection, "snapshot").map(|values| values[0].clone());
        page = query::pop(&mut selection, "page")
            .map(|values| values[0].clone())
            .unwrap_or_else(|| "1".to_string());
    }
    if !selection.is_empty()
        || !is_page(&page)
        || group.as_deref().is_some_and(|value| !is_hex64(value))
        || snapshot_param
            .as_deref()
            .is_some_and(|value| !is_hex64(value))
    {
        return text_reply(Status::BadRequest, &messages["invalid_selection"]);
    }

    let connected = match load_connected() {
        Ok(connected) => connected,
        // Any unavailable or malformed producer source: 503 to an
        // authorized reader, never a silently partial list.
        Err(_) => return text_reply(Status::ServiceUnavailable, &messages["unavailable"]),
    };

    let mut action: Option<String> = None;
    let revision = connected.revision.clone();
    if request.route == "/" {
        if let Some(expected) = &snapshot_param {
            if *expected != revision {
                return text_reply(Status::Conflict, &messages["snapshot_changed"]);
            }
        }
        if let Some(key) = &group {
            action = connected
                .rows
                .iter()
                .map(|row| row.action.clone())
                .find(|candidate| connect::action_key(&revision, candidate) == *key);
            if action.is_none() {
                return text_reply(Status::NotFound, &messages["group_not_found"]);
            }
        }
    }

    let rows: Vec<&Row> = connected
        .rows
        .iter()
        .filter(|row| {
            outcome
                .as_deref()
                .is_none_or(|outcome| row.outcome == outcome)
                && source
                    .as_deref()
                    .is_none_or(|source| row.source == source)
                && action
                    .as_deref()
                    .is_none_or(|action| row.action == action)
        })
        .collect();

    if request.route == "/api/events" {
        let records: Vec<Vec<(String, String)>> = rows.iter().map(|row| row.record()).collect();
        return Reply::new(Status::Ok, "application/json", dumps_records(&records));
    }

    let page: usize = page.parse().expect("validated page number");
    match render_inspection(
        &context, lang, &rows, &connected, &revision,
        outcome.as_deref(), source.as_deref(), group.as_deref(), action.as_deref(), page,
    ) {
        Some(html) => Reply::new(Status::Ok, "text/html", html),
        None => text_reply(Status::NotFound, &messages["page_not_found"]),
    }
}

#[allow(clippy::too_many_arguments)]
fn render_inspection(
    context: &Context<'_>,
    lang: &str,
    rows: &[&Row],
    connected: &Connected,
    revision: &str,
    outcome: Option<&str>,
    source: Option<&str>,
    group: Option<&str>,
    action: Option<&str>,
    page: usize,
) -> Option<String> {
    let messages = context.messages(lang);
    let pages = std::cmp::max(1, rows.len().div_ceil(PAGE_SIZE));
    if page > pages {
        return None;
    }

    let selection_key = match outcome {
        None => "all_events",
        Some("failed") => "failed_attempts",
        Some(_) => "successful_attempts",
    };
    let mut selection = messages[selection_key].clone();
    if let Some(action) = group.and(action) {
        selection = format(
            &messages["group_selection"],
            &values(&[("action", html_escape(action)), ("selection", selection)]),
        )
        .expect("group_selection placeholders");
    }

    let group_owned = group.map(str::to_string);
    let outcome_owned = outcome.map(str::to_string);
    let source_owned = source.map(str::to_string);
    let revision_owned = Some(revision.to_string());
    // Group links pin the revision only while grouped, exactly like the
    // audit grammar; action links always pin it.
    let pinned = || {
        if group.is_some() {
            revision_owned.clone()
        } else {
            None
        }
    };

    let mut filters: Vec<String> = Vec::new();
    for (value, key) in [
        (None, "show_all"),
        (Some("failed"), "show_failed"),
        (Some("success"), "show_success"),
    ] {
        if value != outcome {
            filters.push(link(
                lang,
                &messages[key],
                &[
                    ("outcome", value.map(str::to_string)),
                    ("source", source_owned.clone()),
                    ("group", group_owned.clone()),
                    ("snapshot", pinned()),
                ],
            ));
        }
    }
    // Source chips: "All sources" plus every approved producer id except
    // the active one, keeping the outcome and group selection.
    if source.is_some() {
        filters.push(link(
            lang,
            &messages["all_sources"],
            &[
                ("outcome", outcome_owned.clone()),
                ("group", group_owned.clone()),
                ("snapshot", pinned()),
            ],
        ));
    }
    for id in context.producers {
        if source == Some(id.as_str()) {
            continue;
        }
        filters.push(link(
            lang,
            &html_escape(id),
            &[
                ("outcome", outcome_owned.clone()),
                ("source", Some(id.clone())),
                ("group", group_owned.clone()),
                ("snapshot", pinned()),
            ],
        ));
    }
    if group.is_some() {
        filters.insert(
            0,
            link(
                lang,
                &messages["back_to_events"],
                &[
                    ("outcome", outcome_owned.clone()),
                    ("source", source_owned.clone()),
                    ("snapshot", revision_owned.clone()),
                ],
            ),
        );
    }

    let failures = rows.iter().filter(|row| row.outcome == "failed").count();
    let exact = format(
        &messages["exact_summary"],
        &values(&[
            ("total", rows.len().to_string()),
            ("failed", failures.to_string()),
            ("success", (rows.len() - failures).to_string()),
        ]),
    )
    .expect("exact_summary placeholders");
    let mut summary = format!("<p>{exact}</p>");
    // Estimate provenance: disclosed separately per sampled source, never
    // merged into one number.
    for state in &connected.sources {
        if let Some(interval) = state.sample_every {
            let matched = rows
                .iter()
                .filter(|row| row.source == state.id)
                .count() as u64;
            let estimate = format(
                &messages["estimated_summary"],
                &values(&[
                    ("source", html_escape(&state.id)),
                    ("total", (matched * interval).to_string()),
                    ("interval", interval.to_string()),
                ]),
            )
            .expect("estimated_summary placeholders");
            summary.push_str(&format!("<p>{estimate}</p>"));
        }
    }
    // Retention boundary provenance: connect-time exclusions per source.
    for state in &connected.sources {
        if let Some(boundary) = &state.retained_from {
            let retained = format(
                &messages["retained_summary"],
                &values(&[
                    ("source", html_escape(&state.id)),
                    ("excluded", state.excluded.to_string()),
                    ("boundary", html_escape(boundary)),
                ]),
            )
            .expect("retained_summary placeholders");
            summary.push_str(&format!("<p>{retained}</p>"));
        }
    }

    let start = (page - 1) * PAGE_SIZE;
    let visible = &rows[start..std::cmp::min(start + PAGE_SIZE, rows.len())];
    let result = if !visible.is_empty() {
        let mut cells = String::new();
        for row in visible {
            let mut action_text = html_escape(&row.action);
            if group.is_none() {
                action_text = link(
                    lang,
                    &action_text,
                    &[
                        ("outcome", outcome_owned.clone()),
                        ("source", source_owned.clone()),
                        ("group", Some(connect::action_key(revision, &row.action))),
                        ("snapshot", revision_owned.clone()),
                    ],
                );
            }
            let time = row.time.replace('T', " ");
            let time = &time[..time.len() - 1];
            cells.push_str(&format!(
                "<tr><td>{}</td><td>{}</td><td>{}</td><td>{}</td><td>{}</td></tr>",
                time,
                html_escape(&row.actor),
                action_text,
                messages[&row.outcome],
                html_escape(&row.source)
            ));
        }
        let headers: String = FIELDS
            .iter()
            .map(|field| format!("<th scope=\"col\">{}</th>", messages[*field]))
            .collect();
        format!(
            "<div class=\"scroll\" tabindex=\"0\" role=\"region\" aria-labelledby=\"selection\"><table><thead><tr>{headers}</tr></thead><tbody>{cells}</tbody></table></div>"
        )
    } else {
        let empty_key = if outcome == Some("failed") && group.is_none() {
            "no_failures"
        } else if outcome.is_some() || group.is_some() || source.is_some() {
            "no_matches"
        } else {
            "no_events"
        };
        format!("<p>{}</p>", messages[empty_key])
    };

    let mut pagination = String::new();
    if pages > 1 {
        let mut controls: Vec<String> = Vec::new();
        if page > 1 {
            controls.push(link(
                lang,
                &messages["previous_page"],
                &[
                    ("outcome", outcome_owned.clone()),
                    ("source", source_owned.clone()),
                    ("group", group_owned.clone()),
                    ("page", Some((page - 1).to_string())),
                    ("snapshot", revision_owned.clone()),
                ],
            ));
        }
        controls.push(
            format(
                &messages["page_position"],
                &values(&[("page", page.to_string()), ("pages", pages.to_string())]),
            )
            .expect("page_position placeholders"),
        );
        if page < pages {
            controls.push(link(
                lang,
                &messages["next_page"],
                &[
                    ("outcome", outcome_owned.clone()),
                    ("source", source_owned.clone()),
                    ("group", group_owned.clone()),
                    ("page", Some((page + 1).to_string())),
                    ("snapshot", revision_owned.clone()),
                ],
            ));
        }
        pagination = format!(
            "<nav aria-label=\"{}\">{}</nav>",
            messages["pagination"],
            controls.join(" ")
        );
    }

    let other = if lang == "nl" { "en" } else { "nl" };
    let other_href = page_link(
        other,
        &[
            ("outcome", outcome_owned),
            ("source", source_owned),
            ("group", group_owned),
            (
                "page",
                if page > 1 {
                    Some(page.to_string())
                } else {
                    None
                },
            ),
            (
                "snapshot",
                if group.is_some() || pages > 1 {
                    revision_owned
                } else {
                    None
                },
            ),
        ],
    );

    let mut replacements = HashMap::new();
    for (key, value) in [
        ("name", context.name.to_string()),
        ("lang", lang.to_string()),
        ("title", messages["audit_producers"].clone()),
        ("selection", selection),
        ("filters_label", messages["filters"].clone()),
        ("filters", filters.join(" ")),
        ("summary_label", messages["summary"].clone()),
        ("summary", summary),
        ("result", result),
        ("pagination", pagination),
        ("other", other.to_string()),
        (
            "other_label",
            context.messages(other)["language_name"].clone(),
        ),
        ("other_href", other_href),
    ] {
        replacements.insert(key.to_string(), value);
    }
    substitute(context.template, &replacements).ok()
}
