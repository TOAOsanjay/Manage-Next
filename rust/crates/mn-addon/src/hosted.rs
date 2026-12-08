//! Hosted-mode SDK: the addon side of the fixed contract v2.
//!
//! A hosted addon is spawned by the core (`entry… serve --config … --port …`),
//! binds loopback only, and trusts exactly one identity source: the gateway's
//! injected `X-Remote-User`, accepted only when the per-spawn host token
//! matches (constant-time). Browser-supplied identity headers never reach this
//! decision — the gateway strips them before forwarding. Health endpoints are
//! operational (machine-consumed) and carry no identity.

use std::path::PathBuf;
use std::process::ExitCode;
use std::sync::Arc;

use axum::http::{HeaderMap, StatusCode};
use axum::response::IntoResponse;
use axum::routing::get;
use axum::Router;
use subtle::ConstantTimeEq;

/// Header the gateway injects after authenticating the operator.
pub const REMOTE_USER_HEADER: &str = "x-remote-user";
/// Per-spawn secret proving the request came from the hosting core.
pub const HOST_TOKEN_HEADER: &str = "x-mn-host-token";
/// Fixed machine-parsed lifecycle line (protocol, not user-facing copy).
pub const READY_PREFIX: &str = "Ready: http://127.0.0.1:";

/// A hosted-contract violation: bad arguments, missing host token or a
/// request without the gateway's injected identity. One class, one mapping
/// (exit 2 for arguments, 401 for identity); no detail leaks to the client.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct HostedError;

impl std::fmt::Display for HostedError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str("hosted contract violation")
    }
}

impl std::error::Error for HostedError {}

/// The hosted CLI surface: `serve --config PATH --port N`, both required.
pub struct ServeArgs {
    pub config: PathBuf,
    pub port: u16,
}

/// Strict parser; any deviation is an exit-2 class argument error.
pub fn parse_serve_args(args: &[String]) -> Result<ServeArgs, HostedError> {
    let mut config: Option<PathBuf> = None;
    let mut port: Option<u16> = None;
    let mut iter = args.iter();
    while let Some(arg) = iter.next() {
        match arg.as_str() {
            "--config" => {
                let value = iter.next().ok_or(HostedError)?;
                if value.is_empty() || config.is_some() {
                    return Err(HostedError);
                }
                config = Some(PathBuf::from(value));
            }
            "--port" => {
                let value = iter.next().ok_or(HostedError)?;
                if port.is_some() {
                    return Err(HostedError);
                }
                port = Some(value.parse::<u16>().map_err(|_| HostedError)?);
            }
            _ => return Err(HostedError),
        }
    }
    match (config, port) {
        (Some(config), Some(port)) => Ok(ServeArgs { config, port }),
        _ => Err(HostedError),
    }
}

/// The per-spawn host token; a hosted addon without one refuses to start.
pub fn host_token() -> Result<String, HostedError> {
    match std::env::var("MN_HOST_TOKEN") {
        Ok(token) if !token.is_empty() => Ok(token),
        _ => Err(HostedError),
    }
}

/// Authenticate a hosted data request: host token first (constant-time),
/// then the gateway-injected identity. `Err` maps to 401.
pub fn authenticate(headers: &HeaderMap, expected_token: &str) -> Result<String, HostedError> {
    let token = headers
        .get(HOST_TOKEN_HEADER)
        .and_then(|value| value.to_str().ok())
        .unwrap_or("");
    if !bool::from(token.as_bytes().ct_eq(expected_token.as_bytes())) {
        return Err(HostedError);
    }
    let user = headers
        .get(REMOTE_USER_HEADER)
        .and_then(|value| value.to_str().ok())
        .unwrap_or("");
    if user.is_empty() {
        return Err(HostedError);
    }
    Ok(user.to_string())
}

/// Authenticate a hosted data request for a block whose parity contract
/// answers a *missing* identity itself (the read-only reporting blocks return
/// their own 403, exactly like the Python WSGI `create_app`). The host token
/// stays mandatory and constant-time compared; only the injected identity
/// becomes optional, so `Ok(None)` reaches the block's grant check instead of
/// being turned into a transport 401.
pub fn authenticate_optional(
    headers: &HeaderMap,
    expected_token: &str,
) -> Result<Option<String>, HostedError> {
    let token = headers
        .get(HOST_TOKEN_HEADER)
        .and_then(|value| value.to_str().ok())
        .unwrap_or("");
    if !bool::from(token.as_bytes().ct_eq(expected_token.as_bytes())) {
        return Err(HostedError);
    }
    Ok(headers
        .get(REMOTE_USER_HEADER)
        .and_then(|value| value.to_str().ok())
        .filter(|user| !user.is_empty())
        .map(str::to_string))
}

/// Liveness and readiness routes. Readiness means "the adapter can serve";
/// per-request data problems stay honest per-request responses, not unready.
pub fn health_routes<S>(readiness: Arc<dyn Fn() -> bool + Send + Sync>) -> Router<S>
where
    S: Clone + Send + Sync + 'static,
{
    Router::new()
        .route("/healthz", get(|| async { "ok\n" }))
        .route(
            "/readyz",
            get(move || {
                let readiness = readiness.clone();
                async move {
                    if readiness() {
                        (StatusCode::OK, "ready\n").into_response()
                    } else {
                        (StatusCode::SERVICE_UNAVAILABLE, "not ready\n").into_response()
                    }
                }
            }),
        )
}

/// Bind loopback, print the ready line, serve until SIGINT/SIGTERM (exit 0).
pub fn run_server(app: Router, port: u16) -> ExitCode {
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
        let listener = match tokio::net::TcpListener::bind(("127.0.0.1", port)).await {
            Ok(listener) => listener,
            Err(error) => {
                eprintln!("Cannot open the local port: {error}");
                return ExitCode::from(1);
            }
        };
        let local = listener.local_addr().expect("bound listener address");
        println!("{READY_PREFIX}{}/", local.port());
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
        match axum::serve(listener, app)
            .with_graceful_shutdown(shutdown)
            .await
        {
            Ok(()) => ExitCode::SUCCESS,
            Err(error) => {
                eprintln!("Server error: {error}");
                ExitCode::from(1)
            }
        }
    })
}

#[cfg(test)]
mod tests {
    use super::{
        authenticate, authenticate_optional, parse_serve_args, HOST_TOKEN_HEADER,
        REMOTE_USER_HEADER,
    };
    use axum::http::HeaderMap;

    fn args(values: &[&str]) -> Vec<String> {
        values.iter().map(|value| value.to_string()).collect()
    }

    #[test]
    fn parses_the_exact_serve_surface() {
        let parsed = parse_serve_args(&args(&["--config", "s.json", "--port", "0"])).unwrap();
        assert_eq!(parsed.port, 0);
        assert_eq!(parsed.config.to_str(), Some("s.json"));
        for bad in [
            vec![],
            vec!["--config", "s.json"],
            vec!["--port", "0"],
            vec!["--config", "", "--port", "0"],
            vec!["--config", "s.json", "--port", "x"],
            vec!["--config", "s.json", "--port", "0", "--extra"],
            vec!["--config", "a", "--config", "b", "--port", "0"],
            vec!["--config", "s.json", "--port", "0", "--port", "1"],
        ] {
            assert!(parse_serve_args(&args(&bad)).is_err(), "accepted {bad:?}");
        }
    }

    #[test]
    fn identity_requires_both_token_and_injected_user() {
        let mut headers = HeaderMap::new();
        headers.insert(HOST_TOKEN_HEADER, "secret".parse().unwrap());
        headers.insert(REMOTE_USER_HEADER, "reader".parse().unwrap());
        assert_eq!(authenticate(&headers, "secret"), Ok("reader".into()));
        assert!(authenticate(&headers, "other").is_err());
        headers.insert(HOST_TOKEN_HEADER, "Secret".parse().unwrap());
        assert!(authenticate(&headers, "secret").is_err());
        headers.remove(HOST_TOKEN_HEADER);
        assert!(authenticate(&headers, "secret").is_err());
        headers.insert(HOST_TOKEN_HEADER, "secret".parse().unwrap());
        headers.remove(REMOTE_USER_HEADER);
        assert!(authenticate(&headers, "secret").is_err());
    }

    #[test]
    fn optional_identity_keeps_the_token_gate_and_allows_absence() {
        let mut headers = HeaderMap::new();
        headers.insert(HOST_TOKEN_HEADER, "secret".parse().unwrap());
        // No injected identity: the block's own grant check decides.
        assert_eq!(authenticate_optional(&headers, "secret"), Ok(None));
        headers.insert(REMOTE_USER_HEADER, "".parse().unwrap());
        assert_eq!(authenticate_optional(&headers, "secret"), Ok(None));
        headers.insert(REMOTE_USER_HEADER, "reader".parse().unwrap());
        assert_eq!(
            authenticate_optional(&headers, "secret"),
            Ok(Some("reader".into()))
        );
        // A wrong or missing token never reaches the block.
        assert!(authenticate_optional(&headers, "other").is_err());
        headers.remove(HOST_TOKEN_HEADER);
        assert!(authenticate_optional(&headers, "secret").is_err());
    }
}
