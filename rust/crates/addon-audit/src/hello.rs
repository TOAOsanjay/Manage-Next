//! G0 probe: a minimal loopback axum server with clean Ctrl+C shutdown.

use std::process::ExitCode;

use axum::routing::get;
use axum::Router;

pub fn run(args: &[String]) -> ExitCode {
    let mut port: u16 = 8080;
    let mut iter = args.iter();
    while let Some(arg) = iter.next() {
        match arg.as_str() {
            "--port" => match iter.next().and_then(|value| value.parse::<u16>().ok()) {
                Some(value) => port = value,
                None => {
                    eprintln!("Invalid --port value.");
                    return ExitCode::from(2);
                }
            },
            "-h" | "--help" => {
                println!("Usage: mn hello [--port PORT]");
                return ExitCode::SUCCESS;
            }
            other => {
                eprintln!("Unknown argument: {other}.");
                return ExitCode::from(2);
            }
        }
    }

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
        let app = Router::new().route("/", get(|| async { "Hello from Manage-Next (Rust).\n" }));
        println!("Hello: http://{local}/");
        let shutdown = async {
            let ctrl_c = tokio::signal::ctrl_c();
            #[cfg(unix)]
            let mut terminate =
                tokio::signal::unix::signal(tokio::signal::unix::SignalKind::terminate())
                    .expect("SIGTERM handler");
            #[cfg(unix)]
            tokio::select! {
                _ = ctrl_c => {},
                _ = terminate.recv() => {},
            }
            #[cfg(not(unix))]
            ctrl_c.await.expect("Ctrl+C handler");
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
