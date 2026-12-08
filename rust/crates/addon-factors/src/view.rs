//! HTTP surface: routing, the form contract, bilingual rendering and the
//! JSON API. Authorization is self-service: the gateway injects the
//! identity, the block serves only that account's own factors, and every
//! change is bound to the state revision (stale forms are refused).
//! Sensitive transitions require a confirmation and the gateway's
//! reauthentication hook; secrets are disclosed exactly once, in the
//! response of the ceremony that created them, and never journaled.

use std::collections::{BTreeMap, HashMap};

use mn_core::catalog::Messages;
use mn_core::escape::html_escape;
use mn_core::format::format_with;
use mn_core::json::dumps_records;
use mn_core::query;
use mn_core::reply::{Reply, Status};
use mn_core::template;

use crate::config::Config;
use crate::state::{
    self, Account, AuthState, Event, EventOutcome, Failure, FreshAuth, Passkey, PasskeyState,
    Revealed, Verb,
};
use crate::store::{self, DirectoryLock};

pub struct Csrf {
    secret: [u8; 32],
}

impl Csrf {
    pub fn new(random: &mut dyn FnMut(&mut [u8])) -> Self {
        let mut secret = [0u8; 32];
        random(&mut secret);
        Self { secret }
    }

    /// Revision-bound token: `hex(HMAC-SHA256(secret, user ‖ 0x00 ‖ revision))`.
    pub fn token(&self, user: &str, revision: &str) -> String {
        use hmac::{Hmac, Mac};
        let mut mac = Hmac::<sha2::Sha256>::new_from_slice(&self.secret).expect("any key length");
        mac.update(user.as_bytes());
        mac.update(&[0u8]);
        mac.update(revision.as_bytes());
        crate::totp::to_hex(&mac.finalize().into_bytes())
    }

    pub fn valid(&self, user: &str, revision: &str, submitted: &str) -> bool {
        use subtle::ConstantTimeEq;
        let hex64 =
            |value: &str| value.len() == 64 && value.bytes().all(|byte| byte.is_ascii_hexdigit());
        hex64(revision)
            && hex64(submitted)
            && bool::from(
                self.token(user, revision)
                    .as_bytes()
                    .ct_eq(submitted.as_bytes()),
            )
    }
}

pub struct Ctx<'a> {
    pub config: &'a Config,
    pub template: &'a str,
    pub en: &'a Messages,
    pub nl: &'a Messages,
    pub csrf: &'a Csrf,
    /// The gateway's reauthentication hook; `None` behind the core gateway
    /// (hosted mode), where sensitive transitions fail closed.
    pub reauth: Option<&'a (dyn Fn(&str) -> bool + Sync)>,
}

pub struct Request<'a> {
    pub method: &'a str,
    pub route: &'a str,
    pub query: &'a str,
    pub remote_user: Option<&'a str>,
    pub body: &'a [u8],
    pub content_type: Option<&'a str>,
}

fn messages<'a>(ctx: &'a Ctx, lang: &str) -> &'a Messages {
    if lang == "nl" {
        ctx.nl
    } else {
        ctx.en
    }
}

fn m<'a>(ctx: &'a Ctx, lang: &str, key: &str) -> &'a str {
    // A missing catalog key is a programming error, exactly like a Python
    // KeyError on the message dict; catalog parity is acceptance-tested.
    messages(ctx, lang)
        .get(key)
        .map(String::as_str)
        .unwrap_or_else(|| panic!("missing catalog key: {key}"))
}

fn text(ctx: &Ctx, lang: &str, key: &str, pairs: &[(&str, &str)]) -> String {
    let template_text = m(ctx, lang, key);
    format_with(template_text, pairs).unwrap_or_else(|_| template_text.to_string())
}

fn plain(status: Status, body: String) -> Reply {
    Reply::new(status, "text/plain", body)
}

fn html(status: Status, body: String) -> Reply {
    Reply::new(status, "text/html", body)
        .with_header("Content-Security-Policy", "form-action 'self'".to_string())
}

fn json(body: String) -> Reply {
    Reply::new(Status::Ok, "application/json", body)
}

/// The form contract: exact field sets per action. `confirm` and `password`
/// are appended by the gate rules below.
fn form_spec(action: &str) -> Option<(&'static [&'static str], bool, bool)> {
    Some(match action {
        "passkey-enroll" => (&["label"][..], true, false),
        "passkey-verify" => (&["passkey", "response"], false, false),
        "passkey-rename" => (&["passkey", "label"], true, false),
        "passkey-remove" => (&["passkey"], true, true),
        "authenticator-enroll" => (&[], true, false),
        "authenticator-verify" => (&["code"], false, false),
        "authenticator-disable" => (&[], true, true),
        "second-factor-enable" => (&[], false, false),
        "second-factor-disable" => (&[], true, true),
        "recovery-replace" => (&[], true, true),
        "challenge-start" => (&[], false, false),
        "challenge-complete" => (&["challenge"], false, true),
        "legacy-disable" => (&[], true, true),
        _ => return None,
    })
}

fn hex_shape(value: &str, len: usize) -> bool {
    value.len() == len && value.bytes().all(|byte| byte.is_ascii_hexdigit())
}

fn build_verb(action: &str, fields: &HashMap<String, String>) -> Option<Verb> {
    let get = |key: &str| fields.get(key).cloned().unwrap_or_default();
    Some(match action {
        "passkey-enroll" => Verb::PasskeyEnroll {
            label: get("label"),
        },
        "passkey-verify" => {
            if !hex_shape(&get("passkey"), 16) || !hex_shape(&get("response"), 64) {
                return None;
            }
            Verb::PasskeyVerify {
                id: get("passkey"),
                response: get("response"),
            }
        }
        "passkey-rename" => {
            if !hex_shape(&get("passkey"), 16) {
                return None;
            }
            Verb::PasskeyRename {
                id: get("passkey"),
                label: get("label"),
            }
        }
        "passkey-remove" => {
            if !hex_shape(&get("passkey"), 16) {
                return None;
            }
            Verb::PasskeyRemove { id: get("passkey") }
        }
        "authenticator-enroll" => Verb::AuthenticatorEnroll,
        "authenticator-verify" => {
            let code = get("code");
            if code.len() != 6 || !code.bytes().all(|byte| byte.is_ascii_digit()) {
                return None;
            }
            Verb::AuthenticatorVerify { code }
        }
        "authenticator-disable" => Verb::AuthenticatorDisable,
        "second-factor-enable" => Verb::SecondFactorEnable,
        "second-factor-disable" => Verb::SecondFactorDisable,
        "recovery-replace" => Verb::RecoveryReplace,
        "challenge-start" => Verb::ChallengeStart,
        "challenge-complete" => {
            if !hex_shape(&get("challenge"), 16) {
                return None;
            }
            Verb::ChallengeComplete {
                id: get("challenge"),
            }
        }
        "legacy-disable" => Verb::LegacyDisable,
        _ => return None,
    })
}

fn failure_status(failure: &Failure) -> Status {
    match failure {
        Failure::UnknownTarget
        | Failure::AlreadyDone
        | Failure::LastRequiredFactor
        | Failure::PolicyRequired
        | Failure::NoActiveFactor
        | Failure::Expired => Status::Conflict,
        Failure::InvalidResponse | Failure::WrongCode | Failure::InvalidLabel => Status::BadRequest,
        Failure::AuthRequired => Status::Forbidden,
        Failure::FreshAuthUnavailable => Status::ServiceUnavailable,
    }
}

pub fn respond(request: &Request, ctx: &Ctx, now: i64, random: &mut dyn FnMut(&mut [u8])) -> Reply {
    // Query parsing first, exactly like the audit contract: the popped
    // `lang` selects the language of every refusal below.
    let mut parsed = query::parse_qs(request.query, true);
    let language = query::pop(&mut parsed, "lang");
    let lang = match &language {
        Some(values) if values.len() == 1 && values[0] == "nl" => "nl",
        _ => "en",
    };

    let known = ["/", "/events", "/api/factors", "/api/events"];
    if !known.contains(&request.route) {
        return plain(Status::NotFound, m(ctx, lang, "not_found").to_string());
    }
    let Some(user) = request.remote_user else {
        return plain(Status::Unauthorized, m(ctx, lang, "sign_in").to_string());
    };
    if !ctx.config.readers.contains(user) {
        return plain(Status::Forbidden, m(ctx, lang, "forbidden").to_string());
    }
    let post_allowed = request.route == "/";
    if request.method != "GET" && !(post_allowed && request.method == "POST") {
        let allow = if post_allowed { "GET, POST" } else { "GET" };
        return plain(
            Status::MethodNotAllowed,
            m(ctx, lang, "invalid_method").to_string(),
        )
        .with_header("Allow", allow.to_string());
    }
    let language_valid = match &language {
        None => true,
        Some(values) => values.len() == 1 && (values[0] == "en" || values[0] == "nl"),
    };
    if !language_valid || !parsed.is_empty() {
        return plain(
            Status::BadRequest,
            m(ctx, lang, "invalid_selection").to_string(),
        );
    }

    if request.method == "POST" {
        return handle_post(request, ctx, lang, user, now, random);
    }
    let (revision, store) = match store::read_store(&ctx.config.factors) {
        Ok(loaded) => loaded,
        Err(_) => {
            return plain(
                Status::ServiceUnavailable,
                m(ctx, lang, "unavailable").to_string(),
            )
        }
    };
    let journal = match store::read_journal(&ctx.config.events) {
        Ok(journal) => journal,
        Err(_) => {
            return plain(
                Status::ServiceUnavailable,
                m(ctx, lang, "unavailable").to_string(),
            )
        }
    };
    let account = store.accounts.get(user).cloned().unwrap_or_default();
    match request.route {
        "/" => html(
            Status::Ok,
            render_page(ctx, lang, user, &revision, &account, now, None, None),
        ),
        "/events" => html(Status::Ok, render_events_page(ctx, lang, user, &journal)),
        "/api/factors" => json(api_factors(user, &account, now)),
        _ => json(api_events(user, &journal)),
    }
}

/// Own events only, newest first; a stable sort preserves the journal order
/// for equal timestamps (the audit ordering contract).
fn own_events_sorted<'j>(user: &str, journal: &'j [Event]) -> Vec<&'j Event> {
    let mut own: Vec<&Event> = journal.iter().filter(|event| event.actor == user).collect();
    own.sort_by(|left, right| right.time.cmp(&left.time));
    own
}

fn api_events(user: &str, journal: &[Event]) -> String {
    let records: Vec<Vec<(String, String)>> = own_events_sorted(user, journal)
        .iter()
        .map(|event| {
            vec![
                ("time".to_string(), event.time.clone()),
                ("actor".to_string(), event.actor.clone()),
                ("action".to_string(), event.action.clone()),
                (
                    "outcome".to_string(),
                    match event.outcome {
                        EventOutcome::Success => "success".to_string(),
                        EventOutcome::Failed => "failed".to_string(),
                    },
                ),
                ("target".to_string(), event.target.clone()),
            ]
        })
        .collect();
    dumps_records(&records)
}

/// The factor projection: state and metadata only. Secrets, nonces,
/// challenge material and recovery digests never leave the block.
fn api_factors(user: &str, account: &Account, now: i64) -> String {
    let passkeys: Vec<serde_json::Value> = account
        .passkeys
        .iter()
        .map(|passkey| {
            serde_json::json!({
                "id": passkey.id,
                "label": passkey.label,
                "state": match passkey.state {
                    PasskeyState::Pending => "pending",
                    PasskeyState::Active => "active",
                    PasskeyState::Revoked => "revoked",
                },
                "created": passkey.created,
            })
        })
        .collect();
    let challenges: Vec<serde_json::Value> = account
        .challenges
        .iter()
        .filter(|challenge| !challenge.used && state::unix(&challenge.expires).unwrap_or(0) > now)
        .map(|challenge| {
            serde_json::json!({
                "id": challenge.id,
                "created": challenge.created,
                "expires": challenge.expires,
            })
        })
        .collect();
    let value = serde_json::json!({
        "account": user,
        "passkeys": passkeys,
        "authenticator": {
            "state": match account.authenticator.state {
                AuthState::None => "none",
                AuthState::Pending => "pending",
                AuthState::Active => "active",
                AuthState::Disabled => "disabled",
            },
            "created": account.authenticator.created,
        },
        "second_factor": account.second_factor,
        "recovery": {
            "count": account.recovery.digests.len(),
            "created": account.recovery.created,
        },
        "legacy_scoped": account.legacy_scoped.as_ref().map(|legacy| {
            serde_json::json!({"enabled": legacy.enabled, "scope": legacy.scope})
        }),
        "challenges": challenges,
    });
    serde_json::to_string(&value).expect("projection serializes")
}

fn parse_form(request: &Request) -> Option<HashMap<String, String>> {
    let content_type = request.content_type.unwrap_or("");
    if !content_type
        .split(';')
        .next()
        .unwrap_or("")
        .trim()
        .eq_ignore_ascii_case("application/x-www-form-urlencoded")
    {
        return None;
    }
    let length = request.body.len();
    if length == 0 || length > 4096 {
        return None;
    }
    let text = std::str::from_utf8(request.body).ok()?;
    let mut fields: HashMap<String, Vec<String>> = HashMap::new();
    for (name, value) in form_urlencoded::parse(text.as_bytes()) {
        fields
            .entry(name.into_owned())
            .or_default()
            .push(value.into_owned());
    }
    fields
        .into_iter()
        .map(|(name, values)| {
            if values.len() == 1 {
                Some((name, values.into_iter().next().expect("single")))
            } else {
                None
            }
        })
        .collect()
}

fn handle_post(
    request: &Request,
    ctx: &Ctx,
    lang: &str,
    user: &str,
    now: i64,
    random: &mut dyn FnMut(&mut [u8]),
) -> Reply {
    let invalid = || {
        html(
            Status::BadRequest,
            render_message_page(ctx, lang, "invalid_form"),
        )
    };
    let Some(fields) = parse_form(request) else {
        return invalid();
    };
    let action = fields.get("action").map(String::as_str).unwrap_or("");
    let Some((extra, needs_confirm, needs_password)) = form_spec(action) else {
        return invalid();
    };
    let mut required: Vec<&str> = vec!["action", "account", "csrf", "revision"];
    required.extend_from_slice(extra);
    if needs_confirm {
        required.push("confirm");
    }
    if needs_password {
        required.push("password");
    }
    let exact =
        fields.len() == required.len() && required.iter().all(|key| fields.contains_key(*key));
    if !exact {
        return invalid();
    }
    let Some(verb) = build_verb(action, &fields) else {
        return invalid();
    };

    // One lock covers the whole read-modify-write transaction.
    let directory = ctx.config.factors.parent().expect("solution directory");
    let _lock = match DirectoryLock::acquire(directory) {
        Ok(lock) => lock,
        Err(_) => {
            return plain(
                Status::ServiceUnavailable,
                m(ctx, lang, "unavailable").to_string(),
            )
        }
    };
    let (revision, mut store) = match store::read_store(&ctx.config.factors) {
        Ok(loaded) => loaded,
        Err(_) => {
            return plain(
                Status::ServiceUnavailable,
                m(ctx, lang, "unavailable").to_string(),
            )
        }
    };
    let mut journal = match store::read_journal(&ctx.config.events) {
        Ok(journal) => journal,
        Err(_) => {
            return plain(
                Status::ServiceUnavailable,
                m(ctx, lang, "unavailable").to_string(),
            )
        }
    };

    let form_revision = fields.get("revision").cloned().unwrap_or_default();
    if form_revision != revision {
        return html(
            Status::Conflict,
            render_page(
                ctx,
                lang,
                user,
                &revision,
                &store.accounts.get(user).cloned().unwrap_or_default(),
                now,
                Some("stale_form"),
                None,
            ),
        );
    }
    let csrf = fields.get("csrf").cloned().unwrap_or_default();
    if !ctx.csrf.valid(user, &revision, &csrf) {
        return html(
            Status::Forbidden,
            render_page(
                ctx,
                lang,
                user,
                &revision,
                &store.accounts.get(user).cloned().unwrap_or_default(),
                now,
                Some("invalid_csrf"),
                None,
            ),
        );
    }
    let account_field = fields.get("account").cloned().unwrap_or_default();
    if account_field.trim().is_empty() {
        return invalid();
    }
    if account_field != user {
        // Cross-account changes are refused and audited (without secrets).
        journal.push(Event {
            time: state::stamp(now),
            actor: user.to_string(),
            action: format!("{}cross_account", state::ACTION_PREFIX),
            outcome: EventOutcome::Failed,
            target: account_field,
            data: BTreeMap::new(),
        });
        if write_journal(ctx, &journal).is_err() {
            return storage_failure(ctx, lang);
        }
        return html(
            Status::Forbidden,
            render_page(
                ctx,
                lang,
                user,
                &revision,
                &store.accounts.get(user).cloned().unwrap_or_default(),
                now,
                Some("fail_cross_account"),
                None,
            ),
        );
    }
    if needs_confirm && fields.get("confirm").map(String::as_str) != Some("yes") {
        return html(
            Status::Forbidden,
            render_page(
                ctx,
                lang,
                user,
                &revision,
                &store.accounts.get(user).cloned().unwrap_or_default(),
                now,
                Some("confirm_required"),
                None,
            ),
        );
    }
    let fresh = if !needs_password {
        FreshAuth::Ok
    } else {
        let password = fields.get("password").cloned().unwrap_or_default();
        match ctx.reauth {
            None => FreshAuth::Unavailable,
            Some(verify) if !password.is_empty() && verify(&password) => FreshAuth::Ok,
            Some(_) => FreshAuth::Failed,
        }
    };

    let account = store.accounts.entry(user.to_string()).or_default();
    let outcome = state::apply(&verb, account, &ctx.config.policy, now, fresh, random);
    state::collect_challenges(account, now);

    let wrote = !outcome.events.is_empty() || outcome.result.is_ok();
    let mut new_revision = revision.clone();
    if wrote {
        for draft in &outcome.events {
            journal.push(Event {
                time: state::stamp(now),
                actor: user.to_string(),
                action: format!("{}{}", state::ACTION_PREFIX, draft.action),
                outcome: draft.outcome,
                target: draft.target.clone(),
                data: draft
                    .data
                    .iter()
                    .map(|(key, value)| (key.to_string(), value.clone()))
                    .collect(),
            });
        }
        let store_value = match serde_json::to_value(&store) {
            Ok(value) => value,
            Err(_) => {
                return plain(
                    Status::ServiceUnavailable,
                    m(ctx, lang, "unavailable").to_string(),
                )
            }
        };
        let raw_store = store::pretty_json(&store_value);
        if store::write_atomic(&ctx.config.factors, &raw_store).is_err() {
            return storage_failure(ctx, lang);
        }
        if write_journal(ctx, &journal).is_err() {
            return storage_failure(ctx, lang);
        }
        new_revision = state::sha256_hex(raw_store.as_bytes());
    }

    let account_view = store.accounts.get(user).cloned().unwrap_or_default();
    match &outcome.result {
        Ok(revealed) => {
            let banner = format!("done_{}", verb.action());
            html(
                Status::Ok,
                render_page(
                    ctx,
                    lang,
                    user,
                    &new_revision,
                    &account_view,
                    now,
                    Some(&banner),
                    Some(revealed),
                ),
            )
        }
        Err(failure) => {
            let banner = format!("fail_{}", failure.reason());
            html(
                failure_status(failure),
                render_page(
                    ctx,
                    lang,
                    user,
                    &new_revision,
                    &account_view,
                    now,
                    Some(&banner),
                    None,
                ),
            )
        }
    }
}

fn write_journal(ctx: &Ctx, journal: &[Event]) -> Result<(), store::StoreError> {
    let value =
        serde_json::to_value(journal).map_err(|_| store::StoreError::Io("journal".into()))?;
    store::write_atomic(&ctx.config.events, &store::pretty_json(&value))
}

/// Any storage problem on a write path is one refusal class: 503 to the
/// authorized account, never a partial or empty page.
fn storage_failure(ctx: &Ctx, lang: &str) -> Reply {
    plain(
        Status::ServiceUnavailable,
        m(ctx, lang, "unavailable").to_string(),
    )
}

fn render_message_page(ctx: &Ctx, lang: &str, key: &str) -> String {
    // A form that cannot be parsed carries no trustworthy revision; the page
    // asks the visitor to reopen the factor view.
    render_shell(
        ctx,
        lang,
        "/",
        &format!("<p role=\"status\">{}</p>", html_escape(m(ctx, lang, key))),
    )
}

/// One render call carries the whole page context; grouping it into a
/// struct would only move the eight values behind another name.
#[allow(clippy::too_many_arguments)]
fn render_page(
    ctx: &Ctx,
    lang: &str,
    user: &str,
    revision: &str,
    account: &Account,
    now: i64,
    banner: Option<&str>,
    revealed: Option<&Revealed>,
) -> String {
    let mut content = String::new();
    if let Some(key) = banner {
        content.push_str(&format!(
            "<section class=\"banner\"><p role=\"status\">{}</p>{}</section>",
            html_escape(m(ctx, lang, key)),
            render_revealed(ctx, lang, revealed),
        ));
    }
    content.push_str(&format!("<p>{}</p>", html_escape(m(ctx, lang, "help"))));
    content.push_str(&render_passkeys(ctx, lang, user, revision, account, now));
    content.push_str(&render_authenticator(ctx, lang, user, revision, account));
    content.push_str(&render_second_factor(ctx, lang, user, revision, account));
    content.push_str(&render_recovery(ctx, lang, user, revision, account));
    content.push_str(&render_challenges(ctx, lang, user, revision, account, now));
    content.push_str(&render_legacy(ctx, lang, user, revision, account));
    content.push_str(&format!(
        "<section><p><a href=\"{}\">{}</a></p></section>",
        other_url(ctx, lang, "/events"),
        html_escape(m(ctx, lang, "view_events")),
    ));
    render_shell(ctx, lang, "/", &content)
}

fn render_revealed(ctx: &Ctx, lang: &str, revealed: Option<&Revealed>) -> String {
    let Some(revealed) = revealed else {
        return String::new();
    };
    let warning = html_escape(m(ctx, lang, "once_warning"));
    let row = |label_key: &str, value: &str| {
        format!(
            "<p><strong>{}</strong> <code>{}</code></p>",
            html_escape(m(ctx, lang, label_key)),
            html_escape(value)
        )
    };
    let inner = match revealed {
        Revealed::Nothing => return String::new(),
        Revealed::PasskeyCredential {
            id,
            secret,
            nonce,
            expires,
        } => format!(
            "{}{}{}{}<p>{}</p>",
            row("id_label", id),
            row("secret_label", secret),
            row("nonce_label", nonce),
            row("expires_label", expires),
            html_escape(m(ctx, lang, "passkey_attest_help")),
        ),
        Revealed::AuthenticatorSecret { secret_b32 } => format!(
            "{}<p>{}</p>",
            row("secret_label", secret_b32),
            html_escape(m(ctx, lang, "authenticator_enroll_help")),
        ),
        Revealed::RecoveryCodes { codes } => {
            let items: String = codes
                .iter()
                .map(|code| format!("<li><code>{}</code></li>", html_escape(code)))
                .collect();
            format!("<ol class=\"codes\">{items}</ol>")
        }
        Revealed::ChallengeId { id, expires } => {
            format!(
                "{}{}",
                row("challenge_id_label", id),
                row("expires_label", expires)
            )
        }
    };
    format!("<div class=\"revealed\">{inner}<p>{warning}</p></div>")
}

fn form_open(ctx: &Ctx, lang: &str) -> String {
    format!(
        "<form method=\"post\" action=\"{}\">",
        page_url(ctx, lang, "/")
    )
}

fn hidden_fields(ctx: &Ctx, lang: &str, user: &str, revision: &str, action: &str) -> String {
    let _ = lang;
    let token = ctx.csrf.token(user, revision);
    format!(
        "<input type=\"hidden\" name=\"action\" value=\"{}\">\
         <input type=\"hidden\" name=\"account\" value=\"{}\">\
         <input type=\"hidden\" name=\"revision\" value=\"{}\">\
         <input type=\"hidden\" name=\"csrf\" value=\"{}\">",
        html_escape(action),
        html_escape(user),
        html_escape(revision),
        token
    )
}

fn confirm_box(ctx: &Ctx, lang: &str) -> String {
    format!(
        "<p><label><input type=\"checkbox\" name=\"confirm\" value=\"yes\" required> {}</label></p>",
        html_escape(m(ctx, lang, "confirm"))
    )
}

fn password_field(ctx: &Ctx, lang: &str, id: &str) -> String {
    format!(
        "<p><label for=\"{id}\">{}</label>\
         <input id=\"{id}\" type=\"password\" name=\"password\" autocomplete=\"current-password\" required></p>",
        html_escape(m(ctx, lang, "password"))
    )
}

fn submit(ctx: &Ctx, lang: &str, label_key: &str) -> String {
    format!(
        "<button type=\"submit\">{}</button></form>",
        html_escape(m(ctx, lang, label_key))
    )
}

fn render_passkeys(
    ctx: &Ctx,
    lang: &str,
    user: &str,
    revision: &str,
    account: &Account,
    now: i64,
) -> String {
    let mut out = format!(
        "<section aria-labelledby=\"passkeys\"><h2 id=\"passkeys\">{}</h2>",
        html_escape(m(ctx, lang, "passkeys"))
    );
    if account.passkeys.is_empty() {
        out.push_str(&format!(
            "<p>{}</p>",
            html_escape(m(ctx, lang, "no_passkeys"))
        ));
    } else {
        out.push_str(&format!(
            "<div class=\"scroll\" tabindex=\"0\" role=\"region\" aria-label=\"{}\"><table><thead><tr>\
             <th scope=\"col\">{}</th><th scope=\"col\">{}</th><th scope=\"col\">{}</th>\
             <th scope=\"col\">{}</th><th scope=\"col\">{}</th></tr></thead><tbody>",
            html_escape(m(ctx, lang, "passkeys")),
            html_escape(m(ctx, lang, "col_label")),
            html_escape(m(ctx, lang, "col_state")),
            html_escape(m(ctx, lang, "col_created")),
            html_escape(m(ctx, lang, "col_id")),
            html_escape(m(ctx, lang, "col_actions")),
        ));
        let mut identifiers = 0usize;
        for passkey in &account.passkeys {
            out.push_str(&format!(
                "<tr><td>{}</td><td>{}</td><td><time>{}</time></td><td><code>{}</code></td><td>",
                html_escape(&passkey.label),
                html_escape(m(ctx, lang, state_name(passkey.state))),
                html_escape(&passkey.created),
                html_escape(&passkey.id),
            ));
            out.push_str(&passkey_row_forms(
                ctx,
                lang,
                user,
                revision,
                passkey,
                now,
                &mut identifiers,
            ));
            out.push_str("</td></tr>");
        }
        out.push_str("</tbody></table></div>");
    }
    // Enrollment form.
    enroll_form(&mut out, ctx, lang, user, revision);
    out.push_str("</section>");
    out
}

fn enroll_form(out: &mut String, ctx: &Ctx, lang: &str, user: &str, revision: &str) {
    out.push_str(&form_open(ctx, lang));
    out.push_str(&hidden_fields(ctx, lang, user, revision, "passkey-enroll"));
    out.push_str(&format!(
        "<p><label for=\"passkey-label\">{}</label>\
         <input id=\"passkey-label\" name=\"label\" maxlength=\"64\" required></p>",
        html_escape(m(ctx, lang, "label_prompt"))
    ));
    out.push_str(&confirm_box(ctx, lang));
    out.push_str(&submit(ctx, lang, "enroll_passkey"));
}

fn state_name(state: PasskeyState) -> &'static str {
    match state {
        PasskeyState::Pending => "state_pending",
        PasskeyState::Active => "state_active",
        PasskeyState::Revoked => "state_revoked",
    }
}

fn passkey_row_forms(
    ctx: &Ctx,
    lang: &str,
    user: &str,
    revision: &str,
    passkey: &Passkey,
    now: i64,
    identifiers: &mut usize,
) -> String {
    let mut out = String::new();
    match passkey.state {
        PasskeyState::Revoked => {}
        PasskeyState::Pending => {
            let expired = passkey
                .challenge
                .as_ref()
                .is_some_and(|challenge| state::unix(&challenge.expires).unwrap_or(0) <= now);
            if expired {
                out.push_str(&format!(
                    "<p>{}</p>",
                    html_escape(m(ctx, lang, "fail_expired"))
                ));
            } else {
                // Verify form.
                *identifiers += 1;
                let id = format!("response-{}", identifiers);
                out.push_str(&form_open(ctx, lang));
                out.push_str(&hidden_fields(ctx, lang, user, revision, "passkey-verify"));
                out.push_str(&format!(
                    "<input type=\"hidden\" name=\"passkey\" value=\"{}\">",
                    html_escape(&passkey.id)
                ));
                out.push_str(&format!(
                    "<p><label for=\"{id}\">{}</label>\
                     <input id=\"{id}\" name=\"response\" pattern=\"[0-9a-f]{{64}}\" maxlength=\"64\" required></p>",
                    html_escape(m(ctx, lang, "response_prompt"))
                ));
                out.push_str(&submit(ctx, lang, "verify_passkey"));
            }
            // Rename form.
            *identifiers += 1;
            let id = format!("rename-{}", identifiers);
            out.push_str(&form_open(ctx, lang));
            out.push_str(&hidden_fields(ctx, lang, user, revision, "passkey-rename"));
            out.push_str(&format!(
                "<input type=\"hidden\" name=\"passkey\" value=\"{}\">",
                html_escape(&passkey.id)
            ));
            out.push_str(&format!(
                "<p><label for=\"{id}\">{}</label>\
                 <input id=\"{id}\" name=\"label\" maxlength=\"64\" value=\"{}\" required></p>",
                html_escape(m(ctx, lang, "label_prompt")),
                html_escape(&passkey.label)
            ));
            out.push_str(&confirm_box(ctx, lang));
            out.push_str(&submit(ctx, lang, "rename_passkey"));
        }
        PasskeyState::Active => {
            // Rename form.
            *identifiers += 1;
            let id = format!("rename-{}", identifiers);
            out.push_str(&form_open(ctx, lang));
            out.push_str(&hidden_fields(ctx, lang, user, revision, "passkey-rename"));
            out.push_str(&format!(
                "<input type=\"hidden\" name=\"passkey\" value=\"{}\">",
                html_escape(&passkey.id)
            ));
            out.push_str(&format!(
                "<p><label for=\"{id}\">{}</label>\
                 <input id=\"{id}\" name=\"label\" maxlength=\"64\" value=\"{}\" required></p>",
                html_escape(m(ctx, lang, "label_prompt")),
                html_escape(&passkey.label)
            ));
            out.push_str(&confirm_box(ctx, lang));
            out.push_str(&submit(ctx, lang, "rename_passkey"));
        }
    }
    if passkey.state != PasskeyState::Revoked {
        // Remove form (sensitive).
        out.push_str(&form_open(ctx, lang));
        out.push_str(&hidden_fields(ctx, lang, user, revision, "passkey-remove"));
        out.push_str(&format!(
            "<input type=\"hidden\" name=\"passkey\" value=\"{}\">",
            html_escape(&passkey.id)
        ));
        out.push_str(&confirm_box(ctx, lang));
        *identifiers += 1;
        out.push_str(&password_field(
            ctx,
            lang,
            &format!("password-{}", identifiers),
        ));
        out.push_str(&submit(ctx, lang, "remove_passkey"));
    }
    out
}

fn render_authenticator(
    ctx: &Ctx,
    lang: &str,
    user: &str,
    revision: &str,
    account: &Account,
) -> String {
    let mut out = format!(
        "<section aria-labelledby=\"authenticator\"><h2 id=\"authenticator\">{}</h2><p>{}</p>",
        html_escape(m(ctx, lang, "authenticator")),
        html_escape(m(ctx, lang, auth_state_name(account.authenticator.state))),
    );
    match account.authenticator.state {
        AuthState::None | AuthState::Disabled => {
            out.push_str(&form_open(ctx, lang));
            out.push_str(&hidden_fields(
                ctx,
                lang,
                user,
                revision,
                "authenticator-enroll",
            ));
            out.push_str(&confirm_box(ctx, lang));
            out.push_str(&submit(ctx, lang, "enroll_authenticator"));
        }
        AuthState::Pending => {
            out.push_str(&form_open(ctx, lang));
            out.push_str(&hidden_fields(
                ctx,
                lang,
                user,
                revision,
                "authenticator-verify",
            ));
            out.push_str(&format!(
                "<p><label for=\"totp-code\">{}</label>\
                 <input id=\"totp-code\" name=\"code\" inputmode=\"numeric\" pattern=\"[0-9]{{6}}\" maxlength=\"6\" autocomplete=\"one-time-code\" required></p>",
                html_escape(m(ctx, lang, "code_prompt"))
            ));
            out.push_str(&submit(ctx, lang, "verify_authenticator"));
            out.push_str(&sensitive_form(
                ctx,
                lang,
                user,
                revision,
                "authenticator-disable",
                "disable_authenticator",
                0,
            ));
        }
        AuthState::Active => {
            if let Some(created) = &account.authenticator.created {
                out.push_str(&format!("<p><time>{}</time></p>", html_escape(created)));
            }
            out.push_str(&sensitive_form(
                ctx,
                lang,
                user,
                revision,
                "authenticator-disable",
                "disable_authenticator",
                1,
            ));
        }
    }
    out.push_str("</section>");
    out
}

fn auth_state_name(state: AuthState) -> &'static str {
    match state {
        AuthState::None => "auth_none",
        AuthState::Pending => "auth_pending",
        AuthState::Active => "auth_active",
        AuthState::Disabled => "auth_disabled",
    }
}

fn sensitive_form(
    ctx: &Ctx,
    lang: &str,
    user: &str,
    revision: &str,
    action: &str,
    label_key: &str,
    identifier: usize,
) -> String {
    format!(
        "{}{}{}{}{}",
        form_open(ctx, lang),
        hidden_fields(ctx, lang, user, revision, action),
        confirm_box(ctx, lang),
        password_field(ctx, lang, &format!("password-{action}-{identifier}")),
        submit(ctx, lang, label_key),
    )
}

fn render_second_factor(
    ctx: &Ctx,
    lang: &str,
    user: &str,
    revision: &str,
    account: &Account,
) -> String {
    let mut out = format!(
        "<section aria-labelledby=\"second-factor\"><h2 id=\"second-factor\">{}</h2><p>{}</p>",
        html_escape(m(ctx, lang, "second_factor")),
        html_escape(m(
            ctx,
            lang,
            if account.second_factor {
                "second_factor_on"
            } else {
                "second_factor_off"
            }
        )),
    );
    if account.second_factor {
        out.push_str(&sensitive_form(
            ctx,
            lang,
            user,
            revision,
            "second-factor-disable",
            "disable_second_factor",
            0,
        ));
    } else {
        out.push_str(&form_open(ctx, lang));
        out.push_str(&hidden_fields(
            ctx,
            lang,
            user,
            revision,
            "second-factor-enable",
        ));
        out.push_str(&submit(ctx, lang, "enable_second_factor"));
    }
    out.push_str("</section>");
    out
}

fn render_recovery(ctx: &Ctx, lang: &str, user: &str, revision: &str, account: &Account) -> String {
    let status = if account.recovery.digests.is_empty() {
        m(ctx, lang, "recovery_none")
    } else {
        &text(
            ctx,
            lang,
            "recovery_count",
            &[
                ("count", &account.recovery.digests.len().to_string()),
                ("created", account.recovery.created.as_deref().unwrap_or("")),
            ],
        )
    };
    let mut out = format!(
        "<section aria-labelledby=\"recovery\"><h2 id=\"recovery\">{}</h2><p>{}</p>",
        html_escape(m(ctx, lang, "recovery")),
        html_escape(status),
    );
    out.push_str(&sensitive_form(
        ctx,
        lang,
        user,
        revision,
        "recovery-replace",
        "replace_recovery",
        0,
    ));
    out.push_str("</section>");
    out
}

fn render_challenges(
    ctx: &Ctx,
    lang: &str,
    user: &str,
    revision: &str,
    account: &Account,
    now: i64,
) -> String {
    let mut out = format!(
        "<section aria-labelledby=\"challenges\"><h2 id=\"challenges\">{}</h2>",
        html_escape(m(ctx, lang, "challenges"))
    );
    let open: Vec<&state::FreshChallenge> = account
        .challenges
        .iter()
        .filter(|challenge| !challenge.used && state::unix(&challenge.expires).unwrap_or(0) > now)
        .collect();
    if open.is_empty() {
        out.push_str(&format!(
            "<p>{}</p>",
            html_escape(m(ctx, lang, "no_challenges"))
        ));
    } else {
        out.push_str("<ul>");
        for challenge in &open {
            out.push_str(&format!(
                "<li><code>{}</code> · {} <time>{}</time></li>",
                html_escape(&challenge.id),
                html_escape(m(ctx, lang, "expires_label")),
                html_escape(&challenge.expires),
            ));
        }
        out.push_str("</ul>");
        // Complete form for the newest open challenge.
        if let Some(challenge) = open.last() {
            out.push_str(&form_open(ctx, lang));
            out.push_str(&hidden_fields(
                ctx,
                lang,
                user,
                revision,
                "challenge-complete",
            ));
            out.push_str(&format!(
                "<input type=\"hidden\" name=\"challenge\" value=\"{}\">",
                html_escape(&challenge.id)
            ));
            out.push_str(&password_field(ctx, lang, "password-challenge"));
            out.push_str(&submit(ctx, lang, "complete_challenge"));
        }
    }
    out.push_str(&form_open(ctx, lang));
    out.push_str(&hidden_fields(ctx, lang, user, revision, "challenge-start"));
    out.push_str(&submit(ctx, lang, "start_challenge"));
    out.push_str("</section>");
    out
}

fn render_legacy(ctx: &Ctx, lang: &str, user: &str, revision: &str, account: &Account) -> String {
    let mut out = format!(
        "<section aria-labelledby=\"legacy\"><h2 id=\"legacy\">{}</h2>",
        html_escape(m(ctx, lang, "legacy"))
    );
    match &account.legacy_scoped {
        Some(legacy) if legacy.enabled => {
            out.push_str(&format!(
                "<p>{} <code>{}</code></p>",
                html_escape(m(ctx, lang, "legacy_enabled")),
                html_escape(&legacy.scope)
            ));
            out.push_str(&sensitive_form(
                ctx,
                lang,
                user,
                revision,
                "legacy-disable",
                "disable_legacy",
                0,
            ));
        }
        Some(legacy) => {
            out.push_str(&format!(
                "<p>{} <code>{}</code></p>",
                html_escape(m(ctx, lang, "legacy_disabled")),
                html_escape(&legacy.scope)
            ));
        }
        None => {
            out.push_str(&format!(
                "<p>{}</p>",
                html_escape(m(ctx, lang, "legacy_none"))
            ));
        }
    }
    out.push_str("</section>");
    out
}

fn render_events_page(ctx: &Ctx, lang: &str, user: &str, journal: &[Event]) -> String {
    let events = own_events_sorted(user, journal);
    let mut content = format!(
        "<p><a href=\"{}\">{}</a></p>",
        page_url(ctx, lang, "/"),
        html_escape(m(ctx, lang, "back"))
    );
    if events.is_empty() {
        content.push_str(&format!(
            "<p>{}</p>",
            html_escape(m(ctx, lang, "no_events"))
        ));
    } else {
        content.push_str(&format!(
            "<div class=\"scroll\" tabindex=\"0\" role=\"region\" aria-label=\"{}\"><table><thead><tr>\
             <th scope=\"col\">{}</th><th scope=\"col\">{}</th><th scope=\"col\">{}</th>\
             <th scope=\"col\">{}</th></tr></thead><tbody>",
            html_escape(m(ctx, lang, "events_heading")),
            html_escape(m(ctx, lang, "col_time")),
            html_escape(m(ctx, lang, "col_action")),
            html_escape(m(ctx, lang, "col_outcome")),
            html_escape(m(ctx, lang, "col_target")),
        ));
        for event in events {
            let outcome = match event.outcome {
                EventOutcome::Success => m(ctx, lang, "success"),
                EventOutcome::Failed => m(ctx, lang, "failed"),
            };
            content.push_str(&format!(
                "<tr><td><time>{}</time></td><td><code>{}</code></td><td>{}</td><td>{}</td></tr>",
                html_escape(&event.time),
                html_escape(&event.action),
                html_escape(outcome),
                html_escape(&event.target),
            ));
        }
        content.push_str("</tbody></table></div>");
    }
    render_shell_titled(ctx, lang, "/events", &content, "events_heading")
}

/// Page URL preserving the language selection.
fn page_url(ctx: &Ctx, lang: &str, route: &str) -> String {
    let _ = ctx;
    if lang == "nl" {
        format!("{route}?lang=nl")
    } else {
        route.to_string()
    }
}

/// Language-switch target for the footer.
fn other_url(ctx: &Ctx, lang: &str, route: &str) -> String {
    let _ = ctx;
    if lang == "nl" {
        route.to_string()
    } else {
        format!("{route}?lang=nl")
    }
}

fn render_shell(ctx: &Ctx, lang: &str, route: &str, content: &str) -> String {
    render_shell_titled(ctx, lang, route, content, "heading")
}

fn render_shell_titled(
    ctx: &Ctx,
    lang: &str,
    route: &str,
    content: &str,
    title_key: &str,
) -> String {
    let other = if lang == "nl" { "en" } else { "nl" };
    let mut values = HashMap::new();
    values.insert("lang".to_string(), lang.to_string());
    values.insert("title".to_string(), m(ctx, lang, title_key).to_string());
    values.insert("name".to_string(), html_escape(&ctx.config.name));
    values.insert("content".to_string(), content.to_string());
    values.insert("other".to_string(), other.to_string());
    values.insert("other_url".to_string(), other_url(ctx, lang, route));
    values.insert(
        "other_label".to_string(),
        html_escape(m(ctx, other, "language_name")),
    );
    let rendered = template::substitute(ctx.template, &values);
    rendered.unwrap_or_else(|_| m(ctx, lang, "heading").to_string())
}
