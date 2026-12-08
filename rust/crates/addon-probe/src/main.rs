//! Contract-conformance probe: the second addon for the G3 isolation
//! acceptance. Acceptance support, not a product family — it implements the
//! full hosted contract v2 (host token + injected identity, exact reader
//! grants, health/readiness, read-only 405) so the core can be judged with two
//! independent failure domains. The real second family (risks) joins at G2.
//!
//! Test-only seams (file flags, siblings of the sanctioned MN_FAULT_INJECT
//! pattern): MN_PROBE_READY_FILE makes /readyz fail while the file exists;
//! MN_PROBE_PARTITION_FILE holds every accepted connection silent while the
//! file exists — the local analogue of a default-deny network partition.

use std::path::PathBuf;
use std::process::ExitCode;
use std::sync::Arc;

use axum::extract::State;
use axum::http::Request;
use axum::response::Response;
use axum::routing::any;
use mn_core::catalog::{self, Messages};
use mn_core::reply::{Reply, Status};
use mn_core::solution::{load_solution, Solution};

struct ProbeState {
    solution: Solution,
    en: Messages,
    nl: Messages,
    token: String,
}

fn main() -> ExitCode {
    let args: Vec<String> = std::env::args().skip(1).collect();
    if args.first().map(String::as_str) != Some("serve") {
        eprintln!("Usage: mn-probe serve --config PATH --port N");
        return ExitCode::from(2);
    }
    run(&args[1..])
}

fn run(args: &[String]) -> ExitCode {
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
    let messages = &en;
    let serve_args = match mn_addon::hosted::parse_serve_args(args) {
        Ok(args) => args,
        Err(_) => {
            eprintln!("{}", messages["cli_arguments"]);
            return ExitCode::from(2);
        }
    };
    let solution = match load_solution(&serve_args.config, "events") {
        Ok(solution) => solution,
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
    let ready_file = std::env::var_os("MN_PROBE_READY_FILE").map(PathBuf::from);
    let partition_file = std::env::var_os("MN_PROBE_PARTITION_FILE").map(PathBuf::from);

    let state = Arc::new(ProbeState {
        solution,
        en,
        nl,
        token,
    });
    let readiness: Arc<dyn Fn() -> bool + Send + Sync> =
        Arc::new(move || !ready_file.as_ref().is_some_and(|path| path.exists()));
    let mut app = mn_addon::hosted::health_routes(readiness)
        .fallback(any(handle))
        .with_state(state);
    if let Some(partition) = partition_file {
        app = app.layer(axum::middleware::from_fn(
            move |request, next: axum::middleware::Next| {
                let partition = partition.clone();
                async move {
                    if partition.exists() {
                        // Established but blackholed: never read, never respond.
                        std::future::pending::<Response>().await
                    } else {
                        next.run(request).await
                    }
                }
            },
        ));
    }
    mn_addon::hosted::run_server(app, serve_args.port)
}

async fn handle(
    State(state): State<Arc<ProbeState>>,
    request: Request<axum::body::Body>,
) -> Response {
    let method = request.method().as_str().to_owned();
    let path = request.uri().path().to_owned();
    let query = request.uri().query().unwrap_or("").to_owned();
    let lang = if mn_core::query::get(&mn_core::query::parse_qs(&query, false), "lang")
        .is_some_and(|values| values == ["nl"])
    {
        "nl"
    } else {
        "en"
    };
    let messages = if lang == "nl" { &state.nl } else { &state.en };

    let user = match mn_addon::hosted::authenticate(request.headers(), &state.token) {
        Ok(user) => user,
        Err(_) => {
            return to_response(Reply::new(
                Status::Unauthorized,
                "text/plain",
                messages["sign_in"].clone(),
            ));
        }
    };
    if !state.solution.readers.contains(&user) {
        return to_response(Reply::new(
            Status::Forbidden,
            "text/plain",
            messages["forbidden"].clone(),
        ));
    }
    if method != "GET" {
        return to_response(
            Reply::new(
                Status::MethodNotAllowed,
                "text/plain",
                messages["read_only"].clone(),
            )
            .with_header("Allow", "GET".into()),
        );
    }
    if path != "/" && path != "/api/echo" {
        return to_response(Reply::new(
            Status::NotFound,
            "text/plain",
            messages["not_found"].clone(),
        ));
    }
    let body = serde_json::json!({
        "addon": "probe",
        "user": user,
        "name": state.solution.name,
    });
    to_response(Reply::new(Status::Ok, "application/json", body.to_string()))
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
        .body(axum::body::Body::from(reply.body))
        .expect("valid response")
}
