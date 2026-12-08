//! The service-catalog block: inspect synthetic service health and authorize
//! exact, solution-owned loopback handoffs. Pure decision logic mirrors Python
//! `service_catalog.py`; the journal write uses `mn_core::journal` (flock +
//! atomic replace). The gateway's request-local password verifier is injected
//! as a closure so the same core serves both the parity CLI (verifier is the
//! launcher's) and the hosted/harness bridge (verifier verdict relayed by the
//! forwarder).

use std::collections::HashSet;
use std::path::{Path, PathBuf};

use mn_core::catalog::Messages;
use mn_core::escape::html_escape;
use mn_core::format::format_with;
use mn_core::journal::{locked_rewrite, JournalError};
use mn_core::json::dumps_string_ascii;
use mn_core::reply::{Reply, Status};
use mn_core::seams::Faults;
use mn_core::solution::load_solution_fields;
use mn_core::template::substitute;
use serde_json::{Map, Value};
use sha2::{Digest, Sha256};
use subtle::ConstantTimeEq;

use crate::inventory::{is_approved_destination, is_resource_id, InventorySource, HEALTH};

pub const FIELDS: [&str; 4] = ["time", "actor", "action", "outcome"];
pub const OUTCOMES: [&str; 2] = ["failed", "success"];
pub const ACTION_PREFIX: &str = "catalog.open:";

pub struct ServiceEntry {
    pub en: String,
    pub nl: String,
    pub destination: String,
    pub openers: HashSet<String>,
}

pub struct CatalogConfig {
    pub name: String, // raw; escaped at render time
    pub readers: HashSet<String>,
    /// Services in configuration insertion order.
    pub services: Vec<(String, ServiceEntry)>,
    pub health: InventorySource,
    pub journal: PathBuf,
    pub secret: [u8; 32],
}

fn random_secret() -> [u8; 32] {
    // Deterministic override for byte-parity fixtures (test seam only).
    if mn_core::seams::seams_enabled() {
        if let Ok(hex) = std::env::var("MN_TEST_TOKEN_SECRET") {
            if let Some(secret) = decode_hex32(&hex) {
                return secret;
            }
        }
    }
    let mut secret = [0u8; 32];
    if let Ok(mut file) = std::fs::File::open("/dev/urandom") {
        use std::io::Read;
        let _ = file.read_exact(&mut secret);
    }
    secret
}

fn decode_hex32(hex: &str) -> Option<[u8; 32]> {
    if hex.len() != 64 {
        return None;
    }
    let bytes = hex.as_bytes();
    let mut out = [0u8; 32];
    for i in 0..32 {
        let hi = (bytes[2 * i] as char).to_digit(16)?;
        let lo = (bytes[2 * i + 1] as char).to_digit(16)?;
        out[i] = ((hi << 4) | lo) as u8;
    }
    Some(out)
}

/// `create_app` parity: validate the catalog manifest and build the state.
pub fn load(config_path: &Path) -> Result<CatalogConfig, String> {
    let config = std::fs::canonicalize(config_path)
        .map_err(|_| "Cannot resolve solution configuration".to_string())?;
    let fields = load_solution_fields(&config, "health", &["services"], &[])
        .map_err(|error| error.to_string())?;
    let solution = fields.solution;
    let services = validate_services(&fields.options[0], &solution.readers)?;
    let health = InventorySource {
        source: solution.source.clone(),
        config: config.clone(),
    };
    let journal = config
        .parent()
        .ok_or_else(|| "Expected a local journal".to_string())?
        .join("catalog-openings.json");
    if journal == config || journal == solution.source {
        return Err("Journal must be separate from configuration and observations".into());
    }
    Ok(CatalogConfig {
        name: solution.name,
        readers: solution.readers,
        services,
        health,
        journal,
        secret: random_secret(),
    })
}

fn validate_services(
    entries: &Value,
    readers: &HashSet<String>,
) -> Result<Vec<(String, ServiceEntry)>, String> {
    let object = entries
        .as_object()
        .ok_or_else(|| "Expected services keyed by ID".to_string())?;
    let mut services = Vec::new();
    for (key, entry) in object {
        if !is_resource_id(key) {
            return Err("Invalid service entry".into());
        }
        let entry = entry
            .as_object()
            .ok_or_else(|| "Invalid service entry".to_string())?;
        let keys: HashSet<&str> = entry.keys().map(String::as_str).collect();
        let required: HashSet<&str> = ["en", "nl", "destination", "openers"].into_iter().collect();
        if keys != required {
            return Err("Invalid service entry".into());
        }
        let name = |lang: &str| -> Result<String, String> {
            entry[lang]
                .as_str()
                .filter(|name| !mn_core::solution::py_strip(name).is_empty())
                .map(str::to_string)
                .ok_or_else(|| "Both service names are required".to_string())
        };
        let en = name("en")?;
        let nl = name("nl")?;
        let destination = entry["destination"]
            .as_str()
            .filter(|url| is_approved_destination(url))
            .ok_or_else(|| "Expected an approved loopback destination".to_string())?
            .to_string();
        let openers_value = entry["openers"]
            .as_array()
            .ok_or_else(|| "Service openers must be readers of this solution".to_string())?;
        let mut openers = HashSet::new();
        for opener in openers_value {
            let opener = opener
                .as_str()
                .filter(|name| readers.contains(*name))
                .ok_or_else(|| "Service openers must be readers of this solution".to_string())?;
            openers.insert(opener.to_string());
        }
        services.push((
            key.clone(),
            ServiceEntry {
                en,
                nl,
                destination,
                openers,
            },
        ));
    }
    Ok(services)
}

/// HMAC-SHA256 (hand-rolled over `sha2`; matches Python `hmac.digest`).
fn hmac_sha256(key: &[u8], message: &[u8]) -> [u8; 32] {
    let mut block = [0u8; 64];
    if key.len() > 64 {
        block[..32].copy_from_slice(&Sha256::digest(key));
    } else {
        block[..key.len()].copy_from_slice(key);
    }
    let mut ipad = [0x36u8; 64];
    let mut opad = [0x5cu8; 64];
    for i in 0..64 {
        ipad[i] ^= block[i];
        opad[i] ^= block[i];
    }
    let mut inner = Sha256::new();
    inner.update(ipad);
    inner.update(message);
    let inner = inner.finalize();
    let mut outer = Sha256::new();
    outer.update(opad);
    outer.update(inner);
    outer.finalize().into()
}

fn hex(bytes: &[u8]) -> String {
    let mut out = String::with_capacity(bytes.len() * 2);
    for byte in bytes {
        out.push_str(&format!("{byte:02x}"));
    }
    out
}

/// `hmac.digest(secret, json.dumps([user, key, destination]).encode('ascii'), 'sha256').hex()`.
pub fn compute_token(secret: &[u8; 32], user: &str, key: &str, destination: &str) -> String {
    let payload = format!(
        "[{}, {}, {}]",
        dumps_string_ascii(user),
        dumps_string_ascii(key),
        dumps_string_ascii(destination)
    );
    hex(&hmac_sha256(secret, payload.as_bytes()))
}

/// The parsed confirmation form (`_decision`).
pub struct Form {
    pub token: String,
    pub confirm: String,
    pub password: String,
}

/// Strict form parse parity: exact content type, 1..8192 bytes, ASCII body,
/// `parse_qs(strict_parsing, keep_blank_values, max_num_fields=3)`, exactly the
/// three single-valued fields. The unit error is the internal "invalid form"
/// signal the caller maps to a 400 (Python `ValueError`).
#[allow(clippy::result_unit_err)]
pub fn parse_form(
    content_type: Option<&str>,
    content_length: usize,
    body: &[u8],
) -> Result<Form, ()> {
    let ctype = content_type.unwrap_or("");
    if ctype.split(';').next().unwrap_or("") != "application/x-www-form-urlencoded" {
        return Err(());
    }
    if !(1..=8192).contains(&content_length) {
        return Err(());
    }
    if body.len() != content_length {
        return Err(());
    }
    if !body.iter().all(|b| b.is_ascii()) {
        return Err(());
    }
    let text = std::str::from_utf8(body).map_err(|_| ())?;
    let fields = parse_qs_strict(text, 3)?;
    let get_one = |name: &str| -> Result<String, ()> {
        let values: Vec<&String> = fields
            .iter()
            .filter(|(key, _)| key == name)
            .flat_map(|(_, values)| values.iter())
            .collect();
        if values.len() == 1 {
            Ok(values[0].clone())
        } else {
            Err(())
        }
    };
    let distinct: HashSet<&str> = fields.iter().map(|(key, _)| key.as_str()).collect();
    let required: HashSet<&str> = ["token", "confirm", "password"].into_iter().collect();
    if distinct != required {
        return Err(());
    }
    Ok(Form {
        token: get_one("token")?,
        confirm: get_one("confirm")?,
        password: get_one("password")?,
    })
}

/// `parse_qs(strict_parsing=True, keep_blank_values=True, max_num_fields=n)`.
fn parse_qs_strict(text: &str, max_fields: usize) -> Result<Vec<(String, Vec<String>)>, ()> {
    if text.is_empty() {
        return Err(());
    }
    let mut out: Vec<(String, Vec<String>)> = Vec::new();
    let mut count = 0usize;
    for pair in text.split('&') {
        if pair.is_empty() {
            return Err(());
        }
        count += 1;
        if count > max_fields {
            return Err(());
        }
        let (name, value) = pair.split_once('=').ok_or(())?;
        let name = unquote_plus(name)?;
        let value = unquote_plus(value)?;
        match out.iter_mut().find(|(key, _)| *key == name) {
            Some((_, values)) => values.push(value),
            None => out.push((name, vec![value])),
        }
    }
    Ok(out)
}

/// `urllib.parse.unquote_plus(s, errors='strict')` over an ASCII string.
fn unquote_plus(input: &str) -> Result<String, ()> {
    let bytes = input.as_bytes();
    let mut out = Vec::with_capacity(bytes.len());
    let mut i = 0;
    while i < bytes.len() {
        match bytes[i] {
            b'+' => {
                out.push(b' ');
                i += 1;
            }
            b'%' => {
                // Python `unquote`: a `%` not followed by two hex digits is
                // left literal; a valid escape decodes to a byte (which the
                // final strict UTF-8 check may still reject).
                let hi = bytes.get(i + 1).and_then(|b| (*b as char).to_digit(16));
                let lo = bytes.get(i + 2).and_then(|b| (*b as char).to_digit(16));
                match (hi, lo) {
                    (Some(hi), Some(lo)) => {
                        out.push(((hi << 4) | lo) as u8);
                        i += 3;
                    }
                    _ => {
                        out.push(b'%');
                        i += 1;
                    }
                }
            }
            b => {
                out.push(b);
                i += 1;
            }
        }
    }
    // errors='strict': invalid UTF-8 is a parse failure.
    String::from_utf8(out).map_err(|_| ())
}

pub struct Request<'a> {
    pub route: &'a str,
    pub query: &'a str,
    pub method: &'a str,
    pub remote_user: Option<&'a str>,
    pub content_type: Option<&'a str>,
    pub content_length: usize,
    pub body: &'a [u8],
    /// The gateway's request-local password verifier (Python
    /// `manage_next.reauthenticate`). `None` means the gateway supplied no
    /// verifier → the open is refused (`auth_required`).
    pub verifier: Option<&'a dyn Fn(&str) -> bool>,
    pub faults: Faults,
}

fn messages<'a>(en: &'a Messages, nl: &'a Messages, lang: &str) -> &'a Messages {
    if lang == "nl" {
        nl
    } else {
        en
    }
}

/// The full request pipeline (Python `application`). Health and journal IO are
/// performed here (per request, no caching), exactly like the Python block.
pub fn respond(
    request: &Request<'_>,
    config: &CatalogConfig,
    template: &str,
    en: &Messages,
    nl: &Messages,
    now: &str,
) -> Reply {
    let lang = if request.query == "lang=nl" {
        "nl"
    } else {
        "en"
    };
    let m = messages(en, nl, lang);
    let suffix = if lang == "nl" { "?lang=nl" } else { "" };
    let user = request.remote_user;

    // 403 (reader) → 400 (query) → 404 (route) → 405 (method) → handle.
    let reader_ok = user.is_some_and(|user| config.readers.contains(user));
    if !reader_ok {
        return text(Status::Forbidden, &m["forbidden"]);
    }
    let user = user.expect("reader present");
    if !request.query.is_empty() && request.query != "lang=en" && request.query != "lang=nl" {
        return text(Status::BadRequest, &m["invalid_selection"]);
    }
    let key = request.route.strip_prefix("/open/");
    if request.route != "/" {
        let valid = match key {
            Some(key) => config.services.iter().any(|(id, _)| id == key),
            None => false,
        };
        if !valid {
            return text(Status::NotFound, &m["not_found"]);
        }
    }
    let is_index = request.route == "/";
    if request.method != "GET" && !(request.route != "/" && request.method == "POST") {
        let allow = if is_index { "GET" } else { "GET, POST" };
        return text(Status::MethodNotAllowed, &m["invalid_method"])
            .with_header("Allow", allow.to_string());
    }

    let mut policy = "form-action 'none'".to_string();
    let mut title = m["title"].clone();
    let content: String;

    if is_index {
        let rows = config.health.read().unwrap_or_default();
        let mut parts = String::new();
        for (service, entry) in &config.services {
            let state = rows
                .get(service)
                .and_then(Value::as_object)
                .filter(|row| row.get("kind").and_then(Value::as_str) == Some("service"))
                .and_then(|row| row.get("health").and_then(Value::as_str))
                .filter(|health| HEALTH.contains(health))
                .unwrap_or("unknown");
            let label = html_escape(if lang == "nl" { &entry.nl } else { &entry.en });
            let review = if entry.openers.contains(user) {
                format!(
                    "<p><a href=\"/open/{service}{suffix}\">{}</a></p>",
                    format_with(&m["review"], &[("service", &label)]).unwrap_or_default()
                )
            } else {
                String::new()
            };
            parts.push_str(&format!(
                "<section><h2>{label}</h2><p>{}: {}</p>{review}</section>",
                m["reported"], m[state]
            ));
        }
        content = if parts.is_empty() {
            format!("<p>{}</p>", m["empty"])
        } else {
            parts
        };
    } else {
        let key = key.expect("validated route");
        let (_, entry) = config
            .services
            .iter()
            .find(|(id, _)| id == key)
            .expect("service exists");
        let destination = &entry.destination;
        let allowed = entry.openers.contains(user);
        let token = compute_token(&config.secret, user, key, destination);

        if request.method == "POST" {
            return post_open(
                request,
                config,
                m,
                user,
                key,
                destination,
                &token,
                allowed,
                now,
            );
        }

        // GET review.
        if !allowed {
            return text(Status::Forbidden, &m["forbidden"]);
        }
        title = format_with(
            &m["review"],
            &[(
                "service",
                &html_escape(if lang == "nl" { &entry.nl } else { &entry.en }),
            )],
        )
        .unwrap_or_default();
        policy = format!("form-action 'self' {destination}");
        content = format!(
            "<p><a href=\"/{suffix}\">{}</a></p><p>{}: <code>{destination}</code></p>\
             <form method=\"post\" action=\"{route}{suffix}\"><fieldset><legend>{}</legend>\
             <input type=\"hidden\" name=\"token\" value=\"{token}\"><label><input type=\"checkbox\" required name=\"confirm\" value=\"yes\"> {}</label>\
             <label>{} <input type=\"password\" name=\"password\" autocomplete=\"current-password\" required></label>\
             <button type=\"submit\">{}</button></fieldset></form>",
            m["back"],
            m["destination"],
            m["before_open"],
            m["confirm"],
            m["password"],
            m["open"],
            route = request.route,
        );
    }

    let other = if lang == "nl" { "en" } else { "nl" };
    let other_messages = messages(en, nl, other);
    let values: std::collections::HashMap<String, String> = [
        ("lang", lang.to_string()),
        ("title", title),
        ("name", html_escape(&config.name)),
        ("content", content),
        ("route", request.route.to_string()),
        ("other", other.to_string()),
        ("other_name", other_messages["language_name"].clone()),
    ]
    .into_iter()
    .map(|(k, v)| (k.to_string(), v))
    .collect();
    let html = substitute(template, &values).expect("service_view template placeholders");
    Reply::new(Status::Ok, "text/html", html)
        .with_header("Content-Security-Policy", policy)
        .with_header("Referrer-Policy", "no-referrer".to_string())
}

#[allow(clippy::too_many_arguments)]
fn post_open(
    request: &Request<'_>,
    config: &CatalogConfig,
    m: &Messages,
    user: &str,
    key: &str,
    destination: &str,
    token: &str,
    allowed: bool,
    now: &str,
) -> Reply {
    let mut status = Status::Forbidden;
    let mut reason = "forbidden";
    if allowed {
        match parse_form(request.content_type, request.content_length, request.body) {
            Err(()) => {
                status = Status::BadRequest;
                reason = "invalid_form";
            }
            Ok(form) => {
                let reauth_ok = match request.verifier {
                    Some(verify) if !form.password.is_empty() => verify(&form.password),
                    _ => false,
                };
                if !bool::from(token.as_bytes().ct_eq(form.token.as_bytes())) {
                    reason = "invalid_form"; // status stays 403
                } else if form.confirm != "yes" {
                    status = Status::BadRequest;
                    reason = "invalid_form";
                } else if !reauth_ok {
                    reason = "auth_required"; // status stays 403
                } else {
                    status = Status::SeeOther;
                }
            }
        }
    }
    let opened = status == Status::SeeOther;
    let outcome = if opened { "success" } else { "failed" };
    if let Err(_error) = record_open(&config.journal, user, key, outcome, now, request.faults) {
        return text(Status::ServiceUnavailable, &m["audit_unavailable"]);
    }
    if !opened {
        return text(status, m[reason].as_str());
    }
    Reply::new(Status::SeeOther, "text/plain", String::new())
        .with_header("Location", destination.to_string())
        .with_header("Referrer-Policy", "no-referrer".to_string())
}

/// `_record`: validate the existing journal, append the decision, write
/// atomically under the directory lock. Any failure is the ValueError/OSError
/// class the caller maps to a 503.
fn record_open(
    journal: &Path,
    actor: &str,
    key: &str,
    outcome: &str,
    now: &str,
    faults: Faults,
) -> Result<(), JournalError> {
    let action = format!("{ACTION_PREFIX}{key}");
    let actor = actor.to_string();
    let now = now.to_string();
    locked_rewrite(journal, faults.replace_eio, move |value| {
        let events = value
            .as_array()
            .ok_or_else(|| JournalError::Invalid("Expected a catalog journal".into()))?;
        for event in events {
            if !valid_event(event, &action) {
                return Err(JournalError::Invalid("Invalid catalog event".into()));
            }
        }
        let mut updated = events.clone();
        let mut record = Map::new();
        record.insert("time".into(), Value::String(now));
        record.insert("actor".into(), Value::String(actor));
        record.insert("action".into(), Value::String(action));
        record.insert("outcome".into(), Value::String(outcome.to_string()));
        updated.push(Value::Object(record));
        Ok(Value::Array(updated))
    })
}

/// Validate one existing journal event (all but the freshly appended one).
fn valid_event(event: &Value, _action: &str) -> bool {
    let Some(object) = event.as_object() else {
        return false;
    };
    let keys: HashSet<&str> = object.keys().map(String::as_str).collect();
    let required: HashSet<&str> = FIELDS.into_iter().collect();
    if keys != required {
        return false;
    }
    for field in FIELDS {
        match object[field].as_str() {
            Some(value) if !value.is_empty() => {}
            _ => return false,
        }
    }
    if !OUTCOMES.contains(&object["outcome"].as_str().unwrap_or("")) {
        return false;
    }
    let action = object["action"].as_str().unwrap_or("");
    let Some(id) = action.strip_prefix(ACTION_PREFIX) else {
        return false;
    };
    if !is_resource_id(id) {
        return false;
    }
    let time = object["time"].as_str().unwrap_or("");
    chrono::NaiveDateTime::parse_from_str(time, "%Y-%m-%dT%H:%M:%SZ").is_ok()
}

fn text(status: Status, message: &str) -> Reply {
    Reply::new(status, "text/plain", message.to_string())
}

/// The service-catalog block server: config + template + merged catalogs.
pub struct Server {
    config: CatalogConfig,
    template: String,
    en: Messages,
    nl: Messages,
}

impl crate::adapter::BlockServer for Server {
    const LANG_VAR: &'static str = "CATALOG_LANG";
    const CATALOG_BLOCK: &'static str = "catalog";

    fn new(root: &Path, config_path: &Path) -> Result<Self, String> {
        let config = load(config_path)?;
        let template = std::fs::read_to_string(root.join("service_view.html"))
            .map_err(|_| "Cannot read the service catalog template".to_string())?;
        let en = mn_core::catalog::load_block(root, "catalog", "en").map_err(|e| e.to_string())?;
        let nl = mn_core::catalog::load_block(root, "catalog", "nl").map_err(|e| e.to_string())?;
        Ok(Server {
            config,
            template,
            en,
            nl,
        })
    }

    fn handle(&self, ctx: &crate::adapter::RequestContext) -> Reply {
        let request = Request {
            route: ctx.path,
            query: ctx.query,
            method: ctx.method,
            remote_user: ctx.remote_user,
            content_type: ctx.content_type,
            content_length: ctx.content_length,
            body: ctx.body,
            verifier: ctx.verifier,
            faults: ctx.faults,
        };
        let now = chrono::Utc::now().format("%Y-%m-%dT%H:%M:%SZ").to_string();
        respond(
            &request,
            &self.config,
            &self.template,
            &self.en,
            &self.nl,
            &now,
        )
    }
}

#[cfg(test)]
mod tests {
    use super::{compute_token, hex, hmac_sha256, parse_form, unquote_plus};
    use mn_core::seams::Faults;

    #[test]
    fn hmac_matches_a_known_vector() {
        // RFC 4231 test case 2: key="Jefe", data="what do ya want for nothing?"
        let mac = hmac_sha256(b"Jefe", b"what do ya want for nothing?");
        assert_eq!(
            hex(&mac),
            "5bdcc146bf60754e6a042426089575c75a003f089d2739839dec58b964ec3843"
        );
    }

    #[test]
    fn token_is_stable_for_fixed_secret() {
        let secret = [7u8; 32];
        let a = compute_token(
            &secret,
            "catalog-operator",
            "library-index",
            "http://127.0.0.1:18781/",
        );
        let b = compute_token(
            &secret,
            "catalog-operator",
            "library-index",
            "http://127.0.0.1:18781/",
        );
        assert_eq!(a, b);
        assert_eq!(a.len(), 64);
        // Identity/service/destination binding.
        assert_ne!(
            a,
            compute_token(&secret, "other", "library-index", "http://127.0.0.1:18781/")
        );
        assert_ne!(
            a,
            compute_token(
                &secret,
                "catalog-operator",
                "second",
                "http://127.0.0.1:18781/"
            )
        );
        assert_ne!(
            a,
            compute_token(
                &secret,
                "catalog-operator",
                "library-index",
                "http://127.0.0.1:18782/"
            )
        );
    }

    #[test]
    fn unquote_plus_matches_python() {
        assert_eq!(unquote_plus("a+b").unwrap(), "a b");
        assert_eq!(unquote_plus("a%2Fb").unwrap(), "a/b");
        assert!(unquote_plus("%ff").is_err()); // invalid UTF-8, errors='strict'
        assert_eq!(unquote_plus("%zz").unwrap(), "%zz"); // invalid escape stays literal
    }

    fn form(body: &str) -> (usize, Vec<u8>) {
        (body.len(), body.as_bytes().to_vec())
    }

    #[test]
    fn parse_form_accepts_exactly_three_single_valued_fields() {
        let (len, body) = form("token=abc&confirm=yes&password=pw");
        let parsed = parse_form(Some("application/x-www-form-urlencoded"), len, &body).unwrap();
        assert_eq!(parsed.token, "abc");
        assert_eq!(parsed.confirm, "yes");
        assert_eq!(parsed.password, "pw");
    }

    #[test]
    fn parse_form_rejects_bad_shapes() {
        // Wrong content type.
        let (len, body) = form("token=a&confirm=yes&password=p");
        assert!(parse_form(Some("text/plain"), len, &body).is_err());
        // Too many fields (max_num_fields=3).
        let (len, body) = form("token=a&confirm=yes&password=p&x=1");
        assert!(parse_form(Some("application/x-www-form-urlencoded"), len, &body).is_err());
        // Missing field.
        let (len, body) = form("token=a&password=p");
        assert!(parse_form(Some("application/x-www-form-urlencoded"), len, &body).is_err());
        // Duplicate field.
        let (len, body) = form("token=a&token=b&confirm=yes&password=p");
        assert!(parse_form(Some("application/x-www-form-urlencoded"), len, &body).is_err());
        // Zero size.
        assert!(parse_form(Some("application/x-www-form-urlencoded"), 0, b"").is_err());
        // Length mismatch.
        assert!(parse_form(Some("application/x-www-form-urlencoded"), 5, b"abcd").is_err());
        // Charset suffix is allowed on the content type.
        let (len, body) = form("token=a&confirm=yes&password=p");
        assert!(parse_form(
            Some("application/x-www-form-urlencoded; charset=utf-8"),
            len,
            &body
        )
        .is_ok());
    }

    #[test]
    fn faults_default_is_inert() {
        assert_eq!(
            Faults::default(),
            Faults {
                replace_eio: false,
                observer_read: false
            }
        );
    }

    #[test]
    fn record_open_appends_valid_events_and_refuses_corrupt_journals() {
        let dir = std::env::temp_dir().join(format!("mn-catalog-journal-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&dir);
        std::fs::create_dir_all(&dir).unwrap();
        let journal = dir.join("catalog-openings.json");
        let now = "2026-03-01T12:00:00Z";
        // Missing journal → IO error, nothing created.
        assert!(
            super::record_open(&journal, "op", "svc", "success", now, Faults::default()).is_err()
        );
        assert!(!journal.exists());
        // Valid empty journal → append one success event.
        std::fs::write(&journal, "[]").unwrap();
        super::record_open(&journal, "op", "svc", "success", now, Faults::default()).unwrap();
        let events: serde_json::Value =
            serde_json::from_str(&std::fs::read_to_string(&journal).unwrap()).unwrap();
        let list = events.as_array().unwrap();
        assert_eq!(list.len(), 1);
        assert_eq!(list[0]["action"], "catalog.open:svc");
        assert_eq!(list[0]["outcome"], "success");
        assert_eq!(list[0]["actor"], "op");
        assert_eq!(list[0]["time"], now);
        // Corrupt journals are refused and left byte-identical.
        for raw in [
            "{",
            "{}",
            "[{}]",
            "[{\"time\":\"t\",\"actor\":\"a\",\"action\":\"bad\",\"outcome\":\"success\"}]",
        ] {
            std::fs::write(&journal, raw).unwrap();
            assert!(
                super::record_open(&journal, "op", "svc", "failed", now, Faults::default())
                    .is_err(),
                "accepted {raw}"
            );
            assert_eq!(std::fs::read_to_string(&journal).unwrap(), raw);
        }
        // The injected replace fault leaves the journal untouched.
        std::fs::write(&journal, "[]").unwrap();
        let faults = Faults {
            replace_eio: true,
            observer_read: false,
        };
        assert!(super::record_open(&journal, "op", "svc", "success", now, faults).is_err());
        assert_eq!(std::fs::read_to_string(&journal).unwrap(), "[]");
        std::fs::remove_dir_all(&dir).unwrap();
    }
}
