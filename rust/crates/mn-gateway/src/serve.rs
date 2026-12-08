//! The core edge: loopback Basic-auth identity, addon routing with the
//! circuit breaker, honest absence responses, and the operator admin API.
//! The gateway injects identity; addons never see browser-supplied headers.

use std::collections::{HashMap, HashSet};
use std::process::ExitCode;
use std::sync::Arc;
use std::time::{SystemTime, UNIX_EPOCH};

use axum::body::Body;
use axum::extract::{Path, Request, State};
use axum::http::{HeaderMap, StatusCode};
use axum::response::Response;
use axum::routing::{any, get, post};
use axum::Router;
use http_body_util::BodyExt;
use hyper::body::Bytes;
use hyper_util::client::legacy::Client;
use hyper_util::rt::TokioExecutor;
use mn_core::catalog::{self, Messages};
use mn_core::format::format_with;
use mn_core::reply::{Reply, Status};
use tokio::sync::RwLock;

use mn_cluster::host::{Host, CORE_API};
use mn_cluster::registry;

use crate::breaker::{Breaker, BreakerConfig, Permit};
use crate::identity;

struct Gateway {
    host: Arc<Host>,
    credentials: HashMap<String, String>,
    operators: HashSet<String>,
    en: Messages,
    nl: Messages,
    breakers: RwLock<HashMap<String, Breaker>>,
    client: Client<hyper_util::client::legacy::connect::HttpConnector, Full<Bytes>>,
}

type Full<B> = http_body_util::Full<B>;

fn now_ms() -> u64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .expect("system clock")
        .as_millis() as u64
}

fn to_response(reply: Reply) -> Response {
    let mut builder = Response::builder().status(reply.status.code());
    for (name, value) in reply.headers() {
        if name.eq_ignore_ascii_case("content-length") {
            continue;
        }
        builder = builder.header(name, value);
    }
    builder
        .body(Body::from(reply.body))
        .expect("valid response")
}

fn json_response(status: StatusCode, value: serde_json::Value) -> Response {
    Response::builder()
        .status(status)
        .header("Content-Type", "application/json; charset=utf-8")
        .header("Cache-Control", "no-store")
        .header("X-Content-Type-Options", "nosniff")
        .body(Body::from(value.to_string()))
        .expect("valid response")
}

impl Gateway {
    fn messages(&self, lang: &str) -> &Messages {
        if lang == "nl" {
            &self.nl
        } else {
            &self.en
        }
    }

    /// Authenticate the operator credentials; `Err` is the 401 challenge.
    fn authenticate(&self, headers: &HeaderMap, query: &str) -> Result<String, Response> {
        let authorization = headers
            .get(axum::http::header::AUTHORIZATION)
            .and_then(|value| value.to_str().ok())
            .unwrap_or("");
        for (user, password) in &self.credentials {
            let expected = format!("{user}:{password}").into_bytes();
            if identity::basic_auth_matches(authorization, &expected) {
                return Ok(user.clone());
            }
        }
        let lang = identity::challenge_language(query);
        let messages = self.messages(lang);
        Err(to_response(
            Reply::new(
                Status::Unauthorized,
                "text/plain",
                messages["core_sign_in"].clone(),
            )
            .with_header(
                "WWW-Authenticate",
                format!(
                    "Basic realm=\"{}\", charset=\"UTF-8\"",
                    messages["core_realm"]
                ),
            ),
        ))
    }

    fn unavailable(&self, lang: &str, addon: &str, reason_key: &str) -> Response {
        let messages = self.messages(lang);
        let body = format_with(
            &messages["addon_absent"],
            &[("addon", addon), ("reason", &messages[reason_key])],
        )
        .unwrap_or_else(|_| messages["addon_absent"].clone());
        to_response(Reply::new(Status::ServiceUnavailable, "text/plain", body))
    }

    async fn breaker_permit(&self, id: &str) -> Permit {
        let mut breakers = self.breakers.write().await;
        let breaker = breakers.entry(id.into()).or_insert_with(|| {
            Breaker::new(BreakerConfig {
                failure_threshold: self.host.tuning.failure_threshold,
                open_ms: self.host.tuning.open_ms,
            })
        });
        breaker.permit(now_ms())
    }

    async fn breaker_record(&self, id: &str, success: bool) {
        let mut breakers = self.breakers.write().await;
        if let Some(breaker) = breakers.get_mut(id) {
            if success {
                breaker.record_success();
            } else {
                breaker.record_failure(now_ms());
            }
        }
    }

    async fn addon_status_json(&self) -> serde_json::Value {
        let breakers = self.breakers.read().await;
        let rows = self.host.status().await;
        serde_json::Value::Array(
            rows.into_iter()
                .map(|row| {
                    let breaker = breakers
                        .get(&row.id)
                        .map(|b| b.state().as_str())
                        .unwrap_or("closed");
                    let mut value = serde_json::to_value(&row).expect("serializable row");
                    value["breaker"] = breaker.into();
                    value
                })
                .collect(),
        )
    }
}

async fn healthz() -> Response {
    to_response(Reply::new(Status::Ok, "text/plain", "ok\n".into()))
}

async fn status(State(gateway): State<Arc<Gateway>>) -> Response {
    let value = serde_json::json!({
        "core": {"version": CORE_API.to_string(), "phase": "serving"},
        "addons": gateway.addon_status_json().await,
    });
    json_response(StatusCode::OK, value)
}

async fn proxy(State(gateway): State<Arc<Gateway>>, request: Request) -> Response {
    let query = request.uri().query().unwrap_or("").to_owned();
    let lang = identity::challenge_language(&query);
    let user = match gateway.authenticate(request.headers(), &query) {
        Ok(user) => user,
        Err(challenge) => return challenge,
    };
    let path = request.uri().path().to_owned();
    let Some(remainder) = path.strip_prefix("/a/") else {
        return to_response(Reply::new(
            Status::NotFound,
            "text/plain",
            gateway.messages(lang)["addon_unknown"].clone(),
        ));
    };
    let (id, rest) = remainder.split_once('/').unwrap_or((remainder, ""));
    if id.is_empty() || !gateway.host.known(id).await {
        return to_response(Reply::new(
            Status::NotFound,
            "text/plain",
            gateway.messages(lang)["addon_unknown"].clone(),
        ));
    }
    let Some(route) = gateway.host.route(id).await else {
        let reason = gateway.host.reason_key(id).await.unwrap_or("reason_never");
        let name = gateway.host.name(id).await.unwrap_or_default();
        let display = if lang == "nl" { name.1 } else { name.0 };
        return gateway.unavailable(lang, &display, reason);
    };
    if gateway.breaker_permit(id).await == Permit::Reject {
        let name = gateway.host.name(id).await.unwrap_or_default();
        let display = if lang == "nl" { name.1 } else { name.0 };
        return gateway.unavailable(lang, &display, "reason_breaker");
    }

    let method = request.method().clone();
    let headers = identity::forward_headers(request.headers(), &user, &route.token);
    let body = match request.into_body().collect().await {
        Ok(collected) => collected.to_bytes(),
        Err(_) => {
            gateway.breaker_record(id, false).await;
            let name = gateway.host.name(id).await.unwrap_or_default();
            let display = if lang == "nl" { name.1 } else { name.0 };
            return gateway.unavailable(lang, &display, "reason_timeout");
        }
    };
    let upstream_path = if rest.is_empty() {
        "/".to_string()
    } else {
        format!("/{rest}")
    };
    let uri_string = if query.is_empty() {
        format!("http://127.0.0.1:{}{upstream_path}", route.port)
    } else {
        format!("http://127.0.0.1:{}{upstream_path}?{query}", route.port)
    };
    let mut builder = Request::builder().method(method).uri(uri_string);
    *builder.headers_mut().expect("headers") = headers;
    let upstream = builder
        .body(Full::new(body))
        .expect("valid upstream request");
    let timeout = std::time::Duration::from_millis(gateway.host.tuning.request_timeout_ms);
    match tokio::time::timeout(timeout, gateway.client.request(upstream)).await {
        Ok(Ok(response)) => {
            gateway.breaker_record(id, true).await;
            let (parts, body) = response.into_parts();
            let bytes = match body.collect().await {
                Ok(collected) => collected.to_bytes(),
                Err(_) => {
                    gateway.breaker_record(id, false).await;
                    let name = gateway.host.name(id).await.unwrap_or_default();
                    let display = if lang == "nl" { name.1 } else { name.0 };
                    return gateway.unavailable(lang, &display, "reason_timeout");
                }
            };
            let mut builder = Response::builder().status(parts.status);
            for (name, value) in &parts.headers {
                let lower = name.as_str().to_ascii_lowercase();
                if matches!(
                    lower.as_str(),
                    "connection"
                        | "keep-alive"
                        | "transfer-encoding"
                        | "upgrade"
                        | "content-length"
                ) {
                    continue;
                }
                builder = builder.header(name, value);
            }
            builder.body(Body::from(bytes)).expect("valid response")
        }
        _ => {
            gateway.breaker_record(id, false).await;
            let name = gateway.host.name(id).await.unwrap_or_default();
            let display = if lang == "nl" { name.1 } else { name.0 };
            gateway.unavailable(lang, &display, "reason_timeout")
        }
    }
}

/// Operator gate: authenticated AND in the exact operator list.
fn operator(gateway: &Gateway, headers: &HeaderMap, query: &str) -> Result<String, Response> {
    let user = gateway.authenticate(headers, query)?;
    if gateway.operators.contains(&user) {
        Ok(user)
    } else {
        let lang = identity::challenge_language(query);
        Err(to_response(Reply::new(
            Status::Forbidden,
            "text/plain",
            gateway.messages(lang)["core_forbidden"].clone(),
        )))
    }
}

async fn admin_status(State(gateway): State<Arc<Gateway>>, request: Request) -> Response {
    let query = request.uri().query().unwrap_or("");
    if let Err(denied) = operator(&gateway, request.headers(), query) {
        return denied;
    }
    let value = serde_json::json!({
        "core": {"version": CORE_API.to_string(), "phase": "serving"},
        "addons": gateway.addon_status_json().await,
    });
    json_response(StatusCode::OK, value)
}

async fn admin_decisions(State(gateway): State<Arc<Gateway>>, request: Request) -> Response {
    let query = request.uri().query().unwrap_or("");
    if let Err(denied) = operator(&gateway, request.headers(), query) {
        return denied;
    }
    match gateway.host.register.load() {
        Ok(decisions) => json_response(
            StatusCode::OK,
            serde_json::to_value(decisions).expect("serializable decisions"),
        ),
        Err(error) => json_response(
            StatusCode::INTERNAL_SERVER_ERROR,
            serde_json::json!({"error": error}),
        ),
    }
}

async fn admin_install(State(gateway): State<Arc<Gateway>>, request: Request) -> Response {
    let query = request.uri().query().unwrap_or("").to_owned();
    if let Err(denied) = operator(&gateway, request.headers(), &query) {
        return denied;
    }
    let body = match request.into_body().collect().await {
        Ok(collected) => collected.to_bytes(),
        Err(_) => {
            return json_response(
                StatusCode::BAD_REQUEST,
                serde_json::json!({"error": "unreadable body"}),
            )
        }
    };
    let value: serde_json::Value = match serde_json::from_slice(&body) {
        Ok(value) => value,
        Err(error) => {
            return json_response(
                StatusCode::BAD_REQUEST,
                serde_json::json!({"error": error.to_string()}),
            )
        }
    };
    let (Some(bundle), Some(solution)) = (
        value.get("bundle").and_then(|v| v.as_str()),
        value.get("solution").and_then(|v| v.as_str()),
    ) else {
        return json_response(
            StatusCode::BAD_REQUEST,
            serde_json::json!({"error": "bundle and solution are required"}),
        );
    };
    match gateway
        .host
        .install(
            std::path::Path::new(bundle),
            std::path::Path::new(solution),
            None,
        )
        .await
    {
        Ok(version) => json_response(
            StatusCode::OK,
            serde_json::json!({"version": version.to_string()}),
        ),
        Err(error) => json_response(StatusCode::CONFLICT, serde_json::json!({"error": error})),
    }
}

async fn admin_update(
    State(gateway): State<Arc<Gateway>>,
    Path(id): Path<String>,
    request: Request,
) -> Response {
    let query = request.uri().query().unwrap_or("").to_owned();
    if let Err(denied) = operator(&gateway, request.headers(), &query) {
        return denied;
    }
    let body = match request.into_body().collect().await {
        Ok(collected) => collected.to_bytes(),
        Err(_) => {
            return json_response(
                StatusCode::BAD_REQUEST,
                serde_json::json!({"error": "unreadable body"}),
            )
        }
    };
    let value: serde_json::Value = match serde_json::from_slice(&body) {
        Ok(value) => value,
        Err(error) => {
            return json_response(
                StatusCode::BAD_REQUEST,
                serde_json::json!({"error": error.to_string()}),
            )
        }
    };
    let Some(bundle) = value.get("bundle").and_then(|v| v.as_str()) else {
        return json_response(
            StatusCode::BAD_REQUEST,
            serde_json::json!({"error": "bundle is required"}),
        );
    };
    match gateway.host.update(&id, std::path::Path::new(bundle)).await {
        Ok(version) => json_response(
            StatusCode::OK,
            serde_json::json!({"version": version.to_string()}),
        ),
        Err(error) if error.starts_with("unknown addon") => {
            json_response(StatusCode::NOT_FOUND, serde_json::json!({"error": error}))
        }
        Err(error) => json_response(StatusCode::CONFLICT, serde_json::json!({"error": error})),
    }
}

async fn admin_unquarantine(
    State(gateway): State<Arc<Gateway>>,
    Path(id): Path<String>,
    request: Request,
) -> Response {
    let query = request.uri().query().unwrap_or("").to_owned();
    if let Err(denied) = operator(&gateway, request.headers(), &query) {
        return denied;
    }
    match gateway.host.unquarantine(&id).await {
        Ok(()) => json_response(StatusCode::OK, serde_json::json!({"unquarantined": id})),
        Err(error) => json_response(StatusCode::NOT_FOUND, serde_json::json!({"error": error})),
    }
}

fn router(gateway: Arc<Gateway>) -> Router {
    Router::new()
        .route("/healthz", get(healthz))
        .route("/readyz", get(healthz))
        .route("/status", get(status))
        .route("/a/{*all}", any(proxy))
        .route("/admin/status", get(admin_status))
        .route("/admin/decisions", get(admin_decisions))
        .route("/admin/addons", post(admin_install))
        .route("/admin/addons/{id}/update", post(admin_update))
        .route("/admin/addons/{id}/unquarantine", post(admin_unquarantine))
        .with_state(gateway)
}

struct Args {
    config: std::path::PathBuf,
    port: u16,
}

fn parse_args(args: &[String]) -> Result<Args, ()> {
    if args.first().map(String::as_str) != Some("serve") {
        return Err(());
    }
    let mut config = None;
    let mut port: u16 = 8080;
    let mut seen_port = false;
    let mut iter = args[1..].iter();
    while let Some(arg) = iter.next() {
        match arg.as_str() {
            "--config" => {
                let value = iter.next().ok_or(())?;
                if value.is_empty() || config.is_some() {
                    return Err(());
                }
                config = Some(std::path::PathBuf::from(value));
            }
            "--port" => {
                let value = iter.next().ok_or(())?;
                if seen_port {
                    return Err(());
                }
                seen_port = true;
                port = value.parse().map_err(|_| ())?;
            }
            _ => return Err(()),
        }
    }
    match config {
        Some(config) => Ok(Args { config, port }),
        None => Err(()),
    }
}

/// CLI entry point; exit codes 0/1/2 like the block launchers.
pub fn run(args: &[String]) -> ExitCode {
    let root = match catalog::project_root() {
        Ok(root) => root,
        Err(error) => {
            eprintln!("{error}");
            return ExitCode::from(1);
        }
    };
    let en = match catalog::load(&root, "en") {
        Ok(messages) => messages,
        Err(error) => {
            eprintln!("{error}");
            return ExitCode::from(1);
        }
    };
    let nl = match catalog::load(&root, "nl") {
        Ok(messages) => messages,
        Err(error) => {
            eprintln!("{error}");
            return ExitCode::from(1);
        }
    };
    if args.iter().any(|arg| arg == "-h" || arg == "--help") {
        let lang = std::env::var("MANAGE_NEXT_LANG").unwrap_or_else(|_| "en".into());
        let messages = if lang == "nl" { &nl } else { &en };
        print!("{}", messages["core_cli_help"]);
        return ExitCode::SUCCESS;
    }
    let lang = std::env::var("MANAGE_NEXT_LANG").unwrap_or_else(|_| "en".into());
    if lang != "en" && lang != "nl" {
        eprintln!("{}\n{}", en["core_cli_language"], nl["core_cli_language"]);
        return ExitCode::from(2);
    }
    let messages = if lang == "nl" { &nl } else { &en };
    let args = match parse_args(args) {
        Ok(args) => args,
        Err(()) => {
            eprintln!("{}", messages["core_cli_arguments"]);
            return ExitCode::from(2);
        }
    };
    let config = match registry::load(&args.config) {
        Ok(config) => config,
        Err(error) => {
            eprintln!("{} ({error})", messages["core_cli_config"]);
            return ExitCode::from(2);
        }
    };

    // Credentials: tty intake per user (getpass parity). MN_GATEWAY_CREDENTIALS
    // is the test-only seam for synthetic loopback acceptance runs.
    let mut credentials: HashMap<String, String> = HashMap::new();
    if let Ok(raw) = std::env::var("MN_GATEWAY_CREDENTIALS") {
        let map: serde_json::Value = match serde_json::from_str(&raw) {
            Ok(value) => value,
            Err(_) => {
                eprintln!("{}", messages["core_cli_credentials"]);
                return ExitCode::from(2);
            }
        };
        for user in &config.users {
            match map.get(user).and_then(|v| v.as_str()) {
                Some(password) if !password.is_empty() => {
                    credentials.insert(user.clone(), password.to_string());
                }
                _ => {
                    eprintln!("{}", messages["core_cli_credentials"]);
                    return ExitCode::from(2);
                }
            }
        }
    } else {
        for user in &config.users {
            let password = match mn_core::tty::read_password(&messages["cli_password"]) {
                Ok(password) => password,
                Err(_) => {
                    eprintln!("{}", messages["cli_terminal"]);
                    return ExitCode::from(2);
                }
            };
            if password.is_empty() {
                eprintln!("{}", messages["cli_credentials"]);
                return ExitCode::from(2);
            }
            credentials.insert(user.clone(), password);
        }
    }

    // Owned copies: the catalogs move into the gateway state below.
    let cli_bind = messages["cli_bind"].clone();
    let cli_ready = messages["core_cli_ready"].clone();

    let runtime = match tokio::runtime::Builder::new_current_thread()
        .enable_all()
        .build()
    {
        Ok(runtime) => runtime,
        Err(error) => {
            eprintln!("Cannot start the runtime: {error}");
            return ExitCode::from(1);
        }
    };
    runtime.block_on(async move {
        let host = Host::new(
            config.tuning.clone(),
            mn_cluster::decisions::Register::new(config.decisions.clone()),
            root.clone(),
        );
        for entry in &config.addons {
            if let Err(error) = host
                .install(&entry.bundle, &entry.solution, Some(&entry.id))
                .await
            {
                eprintln!("Addon {} refused: {error}", entry.id);
            }
        }
        let listener = match tokio::net::TcpListener::bind(("127.0.0.1", args.port)).await {
            Ok(listener) => listener,
            Err(_) => {
                eprintln!("{cli_bind}");
                host.shutdown().await;
                return ExitCode::from(1);
            }
        };
        let local = listener.local_addr().expect("bound listener address");
        let gateway = Arc::new(Gateway {
            host: host.clone(),
            credentials,
            operators: config.operators.clone(),
            en,
            nl,
            breakers: RwLock::new(HashMap::new()),
            client: Client::builder(TokioExecutor::new()).build_http(),
        });
        let url = format!("http://{local}/");
        println!(
            "{}",
            format_with(&cli_ready, &[("url", &url)]).unwrap_or(cli_ready)
        );
        let shutdown = async {
            let ctrl_c = tokio::signal::ctrl_c();
            let mut terminate =
                tokio::signal::unix::signal(tokio::signal::unix::SignalKind::terminate())
                    .expect("SIGTERM handler");
            tokio::select! {
                _ = ctrl_c => {},
                _ = terminate.recv() => {},
            }
        };
        let result = axum::serve(listener, router(gateway))
            .with_graceful_shutdown(shutdown)
            .await;
        host.shutdown().await;
        match result {
            Ok(()) => ExitCode::SUCCESS,
            Err(error) => {
                eprintln!("Server error: {error}");
                ExitCode::from(1)
            }
        }
    })
}
