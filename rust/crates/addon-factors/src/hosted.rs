//! Hosted-mode adapter: `mn-factors serve --config … --port …`, spawned by
//! the core host. The gateway owns authentication; this adapter trusts only
//! the injected identity behind the per-spawn host token. The parity CLI's
//! reauthentication hook does not exist behind the core gateway yet
//! (portal-phase step-up), so sensitive transitions fail closed with 503
//! instead of weakening the fresh-authentication requirement.

use std::process::ExitCode;
use std::sync::Arc;

use axum::extract::State;
use axum::http::Request as AxumRequest;
use axum::response::Response;
use axum::routing::any;
use mn_core::catalog::Messages;
use mn_core::reply::{Reply, Status};

use crate::config::{self, Config};
use crate::factors::{challenge_language, to_response};
use crate::view::{self, Csrf, Ctx, Request as ViewRequest};

struct HostedState {
    config: Config,
    template: String,
    en: Messages,
    nl: Messages,
    token: String,
    csrf: Csrf,
}

pub fn run(args: &[String]) -> ExitCode {
    let root = match mn_core::catalog::project_root() {
        Ok(root) => root,
        Err(error) => {
            eprintln!("{error}");
            return ExitCode::from(1);
        }
    };
    let (en, nl) = match crate::load_catalogs(&root) {
        Ok(catalogs) => catalogs,
        Err(error) => {
            eprintln!("{error}");
            return ExitCode::from(1);
        }
    };
    let lang = std::env::var("AUTH_FACTORS_LANG").unwrap_or_else(|_| "en".to_string());
    if lang != "en" && lang != "nl" {
        eprintln!("{}\n{}", en["cli_language"], nl["cli_language"]);
        return ExitCode::from(2);
    }
    let messages = if lang == "nl" { &nl } else { &en };

    let serve_args = match mn_addon::hosted::parse_serve_args(args) {
        Ok(args) => args,
        Err(_) => {
            eprintln!("{}", messages["cli_arguments"]);
            return ExitCode::from(2);
        }
    };
    let config = match config::load_config(&serve_args.config) {
        Ok(config) => config,
        Err(_) => {
            eprintln!(
                "{}",
                mn_core::format::format_with(&messages["cli_config"], &[("version", "1")])
                    .unwrap_or_else(|_| messages["cli_config"].clone())
            );
            return ExitCode::from(2);
        }
    };
    let template = match std::fs::read_to_string(root.join("auth_factors.html")) {
        Ok(template) => template,
        Err(_) => {
            eprintln!("{}", messages["cli_config"]);
            return ExitCode::from(2);
        }
    };
    let token = match mn_addon::hosted::host_token() {
        Ok(token) => token,
        Err(_) => {
            eprintln!("Hosted mode requires MN_HOST_TOKEN from the core.");
            return ExitCode::from(1);
        }
    };

    let mut random = crate::random_bytes;
    let state = Arc::new(HostedState {
        config,
        template,
        en,
        nl,
        token,
        csrf: Csrf::new(&mut random),
    });
    // Readiness means the adapter can serve; missing or invalid storage
    // stays an honest per-request 503, exactly like the parity contract.
    let readiness: Arc<dyn Fn() -> bool + Send + Sync> = Arc::new(|| true);
    let app = mn_addon::hosted::health_routes(readiness)
        .fallback(any(handle))
        .with_state(state);
    mn_addon::hosted::run_server(app, serve_args.port)
}

async fn handle(
    State(state): State<Arc<HostedState>>,
    request: AxumRequest<axum::body::Body>,
) -> Response {
    let method = request.method().as_str().to_owned();
    let path = request.uri().path().to_owned();
    let query_string = request.uri().query().unwrap_or("").to_owned();
    let content_type = request
        .headers()
        .get(axum::http::header::CONTENT_TYPE)
        .and_then(|value| value.to_str().ok())
        .map(str::to_owned);

    let user = match mn_addon::hosted::authenticate(request.headers(), &state.token) {
        Ok(user) => user,
        Err(_) => {
            let lang = challenge_language(&query_string);
            let messages = if lang == "nl" { &state.nl } else { &state.en };
            return to_response(Reply::new(
                Status::Unauthorized,
                "text/plain",
                messages["sign_in"].clone(),
            ));
        }
    };

    let body = axum::body::to_bytes(request.into_body(), 64 * 1024)
        .await
        .unwrap_or_default();

    let ctx = Ctx {
        config: &state.config,
        template: &state.template,
        en: &state.en,
        nl: &state.nl,
        csrf: &state.csrf,
        // No reauthentication hook behind the core gateway: sensitive
        // transitions fail closed (503) instead of skipping fresh auth.
        reauth: None,
    };
    let view_request = ViewRequest {
        route: &path,
        query: &query_string,
        method: &method,
        remote_user: Some(&user),
        body: &body,
        content_type: content_type.as_deref(),
    };
    let now = crate::now();
    let mut random = crate::random_bytes;
    let reply = view::respond(&view_request, &ctx, now, &mut random);
    to_response(reply)
}
