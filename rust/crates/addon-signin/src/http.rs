//! The ceremony HTTP surface, shared by the parity CLI launcher and the
//! hosted mode. JSON ceremony outcomes are protocol strings (never
//! translated); text/plain messages are bilingual through the block
//! catalog. Every response carries the unchanged block header contract
//! (Content-Type charset, Content-Length, no-store, nosniff, CSP); this
//! crate adds the honest ceremony statuses 410 (retired link) and 429
//! (shared rate limit, with Retry-After) on top of the classic set.
//!
//! Cross-site defense: every POST whose `Origin` header does not match the
//! request `Host` is refused with 403 before any ceremony logic runs.

use std::collections::HashSet;
use std::sync::Arc;

use axum::body::Body;
use axum::extract::{Request, State};
use axum::http::header::HeaderValue;
use axum::response::Response;
use mn_core::catalog::Messages;
use mn_core::reply::CSP;
use serde_json::{json, Value};

use crate::config;
use crate::service::{Handoff, RequestCode, RoleHint, Service, SignIn, Workspace};
use crate::store::StoreError;

/// POST bodies are ceremony payloads; anything larger is a bad request.
const BODY_LIMIT: usize = 64 * 1024;

pub struct HttpState {
    pub service: Arc<Service>,
    pub en: Messages,
    pub nl: Messages,
    /// The per-spawn host token; `None` in the parity CLI launcher, where
    /// the operator-only `/state` route is not served at all.
    pub token: Option<String>,
}

/// The POST-only ceremony routes.
const POST_ROUTES: &[&str] = &[
    "/code/request",
    "/code/redeem",
    "/authenticator/signin",
    "/recovery/signin",
    "/passkey/challenge",
    "/passkey/assert",
    "/second-factor",
    "/scoped/authenticator",
    "/scoped/recovery",
    "/handoff/issue",
    "/handoff/redeem",
    "/role-hint/redeem",
];

/// The GET-only routes (`/link/…` and hosted `/state` are matched apart).
const GET_ROUTES: &[&str] = &["/", "/workspace"];

pub fn respond(status: u16, mime: &str, body: String, extra: Vec<(&str, String)>) -> Response {
    let mut builder = Response::builder()
        .status(status)
        .header("Content-Type", format!("{mime}; charset=utf-8"))
        .header("Content-Length", body.len().to_string())
        .header("Cache-Control", "no-store")
        .header("X-Content-Type-Options", "nosniff")
        .header("Content-Security-Policy", CSP);
    for (name, value) in extra {
        builder = builder.header(name, value);
    }
    builder.body(Body::from(body)).expect("valid response")
}

fn text(state: &HttpState, lang: &str, status: u16, key: &str) -> Response {
    let messages = if lang == "nl" { &state.nl } else { &state.en };
    respond(status, "text/plain", messages[key].clone(), Vec::new())
}

fn json_reply(status: u16, value: Value, extra: Vec<(&str, String)>) -> Response {
    respond(
        status,
        "application/json",
        serde_json::to_string(&value).expect("serialization"),
        extra,
    )
}

fn denied() -> Response {
    json_reply(401, json!({"outcome": "denied"}), Vec::new())
}

fn rate_limited(retry_after: i64) -> Response {
    json_reply(
        429,
        json!({"outcome": "rate_limited", "retry_after": retry_after}),
        vec![("Retry-After", retry_after.to_string())],
    )
}

fn store_failure(state: &HttpState, lang: &str, error: StoreError) -> Response {
    let _ = error;
    text(state, lang, 503, "http_state")
}

/// The session cookie value, when the request carries one.
fn session_cookie(headers: &axum::http::HeaderMap) -> Option<String> {
    let cookie = headers.get("cookie")?.to_str().ok()?;
    cookie.split(';').find_map(|pair| {
        let (name, value) = pair.trim().split_once('=')?;
        (name == "mn_session" && !value.is_empty()).then(|| value.to_string())
    })
}

fn session_headers(grant: &crate::service::SessionGrant) -> Vec<(&'static str, String)> {
    vec![(
        "Set-Cookie",
        format!("mn_session={}; HttpOnly; SameSite=Strict; Path=/", grant.session),
    )]
}

fn sign_in_reply(grant: crate::service::SessionGrant) -> Response {
    json_reply(
        200,
        json!({
            "outcome": "signed_in",
            "account": grant.account,
            "scope": grant.scope,
            "workspace": grant.workspace,
            "role_hint": grant.role_hint,
        }),
        session_headers(&grant),
    )
}

fn sign_in_outcome(state: &HttpState, lang: &str, outcome: Result<SignIn, StoreError>) -> Response {
    match outcome {
        Err(error) => store_failure(state, lang, error),
        Ok(SignIn::Session(grant)) => sign_in_reply(grant),
        Ok(SignIn::SecondFactor(challenge)) => {
            json_reply(200, json!({"outcome": "second_factor_required", "challenge": challenge}), Vec::new())
        }
        Ok(SignIn::Denied) => denied(),
        Ok(SignIn::RateLimited(retry)) => rate_limited(retry),
    }
}

/// One parsed ceremony body field: a string of at most `max` characters.
fn field<'a>(body: &'a Value, key: &str, max: usize) -> Option<&'a str> {
    body.get(key)
        .and_then(Value::as_str)
        .filter(|value| !value.is_empty() && value.chars().count() <= max)
}

/// Identity/scope fields must match the register grammar; anything else is
/// a malformed request (400), not a denial — shape errors are uniform and
/// reveal nothing about which identities exist.
fn identifier_field<'a>(state: &HttpState, lang: &str, body: &'a Value, key: &str) -> Result<&'a str, Response> {
    let value = field(body, key, 64).ok_or_else(|| text(state, lang, 400, "http_bad_request"))?;
    if !config::valid_id(value) {
        return Err(text(state, lang, 400, "http_bad_request"));
    }
    Ok(value)
}

pub async fn handle(State(state): State<Arc<HttpState>>, request: Request) -> Response {
    let method = request.method().clone();
    let path = request.uri().path().to_owned();
    let query = request.uri().query().unwrap_or("").to_owned();
    let headers = request.headers().clone();

    // Language selection (the audit grammar): ?lang=en|nl, default en.
    let mut lang = "en";
    for pair in query.split('&').filter(|pair| !pair.is_empty()) {
        let (key, value) = pair.split_once('=').unwrap_or((pair, ""));
        if key == "lang" {
            match value {
                "en" => lang = "en",
                "nl" => lang = "nl",
                _ => return text(&state, "en", 400, "http_bad_request"),
            }
        }
    }

    // Cross-site defense on every state-changing request: a browser
    // sending Origin must match the Host it is talking to.
    if method == axum::http::Method::POST {
        if let Some(origin) = headers.get("origin").and_then(|value| value.to_str().ok()) {
            let host = headers
                .get("host")
                .and_then(|value| value.to_str().ok())
                .unwrap_or("");
            if origin != format!("http://{host}") {
                return text(&state, lang, 403, "http_cross_site");
            }
        }
    }

    let now = crate::crypto::now_epoch();
    let service = &state.service;

    // Retired sign-in links: one uniform safe response for every id —
    // retired-listed and unknown alike — and never a session.
    if path == "/link" || path.starts_with("/link/") {
        return match method {
            axum::http::Method::GET => text(&state, lang, 410, "http_retired"),
            _ => method_not_allowed(&state, lang, "GET"),
        };
    }

    // Operator-only state inspection lives in the hosted mode alone; the
    // parity CLI exposes it through the `state` subcommand instead.
    if path == "/state" {
        if method != axum::http::Method::GET {
            return method_not_allowed(&state, lang, "GET");
        }
        let Some(token) = &state.token else {
            return text(&state, lang, 404, "http_not_found");
        };
        let user = match mn_addon::hosted::authenticate(&headers, token) {
            Ok(user) => user,
            Err(_) => return text(&state, lang, 401, "sign_in"),
        };
        let authorized: &HashSet<String> = &service.config.readers;
        if !authorized.contains(&user) && !service.config.operators.contains_key(&user) {
            return text(&state, lang, 403, "http_forbidden");
        }
        return match service.state() {
            Ok(records) => json_reply(200, Value::Array(records), Vec::new()),
            Err(error) => store_failure(&state, lang, error),
        };
    }

    match method {
        axum::http::Method::GET => {
            if POST_ROUTES.contains(&path.as_str()) {
                return method_not_allowed(&state, lang, "POST");
            }
            match path.as_str() {
                "/" => json_reply(
                    200,
                    json!({"name": service.config.name, "methods": service.hints()}),
                    Vec::new(),
                ),
                "/workspace" => {
                    let Some(session) = session_cookie(&headers) else {
                        return denied();
                    };
                    match service.open_workspace(&session, now) {
                        Err(error) => store_failure(&state, lang, error),
                        Ok(Workspace::Open { account, scope, workspace }) => json_reply(
                            200,
                            json!({"account": account, "scope": scope, "workspace": workspace}),
                            Vec::new(),
                        ),
                        Ok(Workspace::Denied) => denied(),
                    }
                }
                _ => text(&state, lang, 404, "http_not_found"),
            }
        }
        axum::http::Method::POST => {
            if !POST_ROUTES.contains(&path.as_str()) {
                if GET_ROUTES.contains(&path.as_str()) || path == "/state" {
                    return method_not_allowed(&state, lang, "GET");
                }
                return text(&state, lang, 404, "http_not_found");
            }
            let bytes = match axum::body::to_bytes(request.into_body(), BODY_LIMIT).await {
                Ok(bytes) => bytes,
                Err(_) => return text(&state, lang, 400, "http_bad_request"),
            };
            let raw = match std::str::from_utf8(&bytes) {
                Ok(raw) => raw,
                Err(_) => return text(&state, lang, 400, "http_bad_request"),
            };
            if mn_core::json::check_unique_keys(raw).is_err() {
                return text(&state, lang, 400, "http_bad_request");
            }
            let body: Value = match serde_json::from_str(raw) {
                Ok(Value::Object(body)) => Value::Object(body),
                _ => return text(&state, lang, 400, "http_bad_request"),
            };
            ceremony(&state, lang, &path, &body, &headers, now)
        }
        _ => {
            if POST_ROUTES.contains(&path.as_str()) {
                return method_not_allowed(&state, lang, "POST");
            }
            if GET_ROUTES.contains(&path.as_str()) || path == "/state" || path.starts_with("/link") {
                return method_not_allowed(&state, lang, "GET");
            }
            text(&state, lang, 404, "http_not_found")
        }
    }
}

fn method_not_allowed(state: &HttpState, lang: &str, allow: &str) -> Response {
    let mut reply = text(state, lang, 405, "http_method");
    reply.headers_mut().insert(
        "Allow",
        HeaderValue::from_str(allow).expect("static allow value"),
    );
    reply
}

fn ceremony(
    state: &HttpState,
    lang: &str,
    path: &str,
    body: &Value,
    headers: &axum::http::HeaderMap,
    now: i64,
) -> Response {
    let service = &state.service;
    let id = |key: &str| identifier_field(state, lang, body, key);
    match path {
        "/code/request" => {
            let Ok(identity) = id("identity") else {
                return text(state, lang, 400, "http_bad_request");
            };
            match service.request_code(identity, now) {
                Err(error) => store_failure(state, lang, error),
                Ok(RequestCode::Sent) => json_reply(200, json!({"outcome": "sent"}), Vec::new()),
                Ok(RequestCode::RateLimited(retry)) => rate_limited(retry),
                Ok(RequestCode::DeliveryUnavailable) => text(state, lang, 503, "http_unavailable"),
            }
        }
        "/code/redeem" => {
            let (Ok(identity), Some(code)) = (id("identity"), field(body, "code", 64)) else {
                return text(state, lang, 400, "http_bad_request");
            };
            sign_in_outcome(state, lang, service.redeem_code(identity, code, now))
        }
        "/authenticator/signin" => {
            let (Ok(identity), Some(code)) = (id("identity"), field(body, "code", 64)) else {
                return text(state, lang, 400, "http_bad_request");
            };
            sign_in_outcome(state, lang, service.authenticator_signin(identity, code, now))
        }
        "/recovery/signin" => {
            let (Ok(identity), Some(code)) = (id("identity"), field(body, "code", 128)) else {
                return text(state, lang, 400, "http_bad_request");
            };
            sign_in_outcome(state, lang, service.recovery_signin(identity, code, now))
        }
        "/passkey/challenge" => {
            let Ok(identity) = id("identity") else {
                return text(state, lang, 400, "http_bad_request");
            };
            match service.passkey_challenge(identity, now) {
                Err(error) => store_failure(state, lang, error),
                Ok(Ok(challenge)) => json_reply(200, json!({"challenge": challenge}), Vec::new()),
                Ok(Err(retry)) => rate_limited(retry),
            }
        }
        "/passkey/assert" => {
            let (Ok(identity), Some(challenge), Some(assertion)) = (
                id("identity"),
                field(body, "challenge", 64),
                field(body, "assertion", 128),
            ) else {
                return text(state, lang, 400, "http_bad_request");
            };
            sign_in_outcome(state, lang, service.passkey_assert(identity, challenge, assertion, now))
        }
        "/second-factor" => {
            let (Ok(identity), Some(challenge), Some(code)) = (
                id("identity"),
                field(body, "challenge", 64),
                field(body, "code", 128),
            ) else {
                return text(state, lang, 400, "http_bad_request");
            };
            sign_in_outcome(state, lang, service.second_factor(identity, challenge, code, now))
        }
        "/scoped/authenticator" => {
            let (Ok(scope), Ok(identity), Some(code)) =
                (id("scope"), id("identity"), field(body, "code", 64))
            else {
                return text(state, lang, 400, "http_bad_request");
            };
            sign_in_outcome(state, lang, service.scoped_authenticator(scope, identity, code, now))
        }
        "/scoped/recovery" => {
            let (Ok(scope), Ok(identity), Some(code)) =
                (id("scope"), id("identity"), field(body, "code", 128))
            else {
                return text(state, lang, 400, "http_bad_request");
            };
            sign_in_outcome(state, lang, service.scoped_recovery(scope, identity, code, now))
        }
        "/handoff/issue" => {
            let Ok(scope) = id("scope") else {
                return text(state, lang, 400, "http_bad_request");
            };
            let Some(session) = session_cookie(headers) else {
                return denied();
            };
            match service.issue_handoff(&session, scope, now) {
                Err(error) => store_failure(state, lang, error),
                Ok(Handoff::Issued(token)) => {
                    json_reply(200, json!({"outcome": "issued", "handoff": token}), Vec::new())
                }
                Ok(Handoff::Denied) => denied(),
                Ok(Handoff::NotAMember) => json_reply(403, json!({"outcome": "not_a_member"}), Vec::new()),
            }
        }
        "/handoff/redeem" => {
            let Some(token) = field(body, "handoff", 512) else {
                return text(state, lang, 400, "http_bad_request");
            };
            sign_in_outcome(state, lang, service.redeem_handoff(token, now))
        }
        "/role-hint/redeem" => {
            let Some(hint) = field(body, "hint", 512) else {
                return text(state, lang, 400, "http_bad_request");
            };
            match service.redeem_role_hint(hint, now) {
                Err(error) => store_failure(state, lang, error),
                Ok(RoleHint::Nav { identity, role, navigation }) => json_reply(
                    200,
                    json!({"identity": identity, "role": role, "navigation": navigation}),
                    Vec::new(),
                ),
                Ok(RoleHint::Denied) => denied(),
                Ok(RoleHint::RateLimited(retry)) => rate_limited(retry),
            }
        }
        _ => text(state, lang, 404, "http_not_found"),
    }
}
