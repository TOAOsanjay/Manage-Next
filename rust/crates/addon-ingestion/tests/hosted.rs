//! Hosted-mode contract: identity discipline (host token + injected user),
//! reader grants, the read-only ingestion state, honest 503 on a broken
//! journal and 404 elsewhere. Loopback only, spawned per test.

use std::io::{BufRead, BufReader, Read, Write};
use std::net::TcpStream;
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::time::{Duration, Instant};

const TOKEN: &str = "synthetic-host-token";
const CONFIG: &str = r#"{"version": 1, "name": "Workshop", "mode": "synthetic-test-only", "scope": "synthetic-workshop", "readers": ["workshop-reader"], "operators": {"workshop-reader": "ingester"}, "custodians": {}, "destinations": ["imports/2026"], "targets": [], "limits": {"max_chunks": 4, "max_chunk_bytes": 64}, "storage": "storage", "events": "ingestion-events.json"}"#;
const EVENTS: &str = r#"[{"actor": "workshop-lead", "reason": "Synthetic onboarding pairing", "action": "ingestion.pairing.paired", "client": "client-a", "expires": "2027-06-01T00:00:00Z", "digest": "0000000000000000000000000000000000000000000000000000000000000000", "scope": "synthetic-workshop", "outcome": "success", "time": "2026-07-01T09:00:00Z"}]
"#;

struct Hosted {
    child: Child,
    port: u16,
    dir: PathBuf,
}

impl Hosted {
    fn spawn(name: &str, events: &str) -> Hosted {
        let dir = std::env::temp_dir().join(format!(
            "mn-ingestion-hosted-{}-{}",
            std::process::id(),
            name
        ));
        let _ = std::fs::remove_dir_all(&dir);
        std::fs::create_dir_all(&dir).unwrap();
        std::fs::write(dir.join("ingestion.json"), CONFIG).unwrap();
        std::fs::write(dir.join("ingestion-events.json"), events).unwrap();
        let root = Path::new(env!("CARGO_MANIFEST_DIR"))
            .ancestors()
            .nth(3)
            .expect("project root above rust/crates/addon-ingestion")
            .to_path_buf();
        let mut child = Command::new(env!("CARGO_BIN_EXE_mn-ingestion"))
            .arg("serve")
            .arg("--config")
            .arg(dir.join("ingestion.json"))
            .arg("--port")
            .arg("0")
            .env("MN_HOST_TOKEN", TOKEN)
            .env("MN_ROOT", &root)
            .stdout(Stdio::piped())
            .stderr(Stdio::piped())
            .spawn()
            .expect("spawn mn-ingestion serve");
        let stdout = child.stdout.take().expect("piped stdout");
        let mut lines = BufReader::new(stdout).lines();
        let deadline = Instant::now() + Duration::from_secs(10);
        let port = loop {
            assert!(Instant::now() < deadline, "hosted addon never became ready");
            let line = lines.next().expect("ready line").expect("ready line utf-8");
            if let Some(rest) = line.strip_prefix("Ready: http://127.0.0.1:") {
                break rest.trim_end_matches('/').parse().expect("ready port");
            }
        };
        Hosted { child, port, dir }
    }

    fn request(&self, path: &str, token: Option<&str>, user: Option<&str>) -> (u16, String) {
        let mut stream = TcpStream::connect(("127.0.0.1", self.port)).unwrap();
        stream
            .set_read_timeout(Some(Duration::from_secs(5)))
            .unwrap();
        let mut request =
            format!("GET {path} HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: close\r\n");
        if let Some(token) = token {
            request.push_str(&format!("X-MN-Host-Token: {token}\r\n"));
        }
        if let Some(user) = user {
            request.push_str(&format!("X-Remote-User: {user}\r\n"));
        }
        request.push_str("\r\n");
        stream.write_all(request.as_bytes()).unwrap();
        let mut raw = String::new();
        stream.read_to_string(&mut raw).unwrap();
        let (head, body) = raw.split_once("\r\n\r\n").expect("response split");
        let status: u16 = head
            .lines()
            .next()
            .unwrap()
            .split_whitespace()
            .nth(1)
            .unwrap()
            .parse()
            .unwrap();
        (status, body.to_string())
    }
}

impl Drop for Hosted {
    fn drop(&mut self) {
        let _ = self.child.kill();
        let _ = self.child.wait();
        let _ = std::fs::remove_dir_all(&self.dir);
    }
}

#[test]
fn serves_the_readonly_state_behind_the_host_contract() {
    let hosted = Hosted::spawn("main", EVENTS);
    let (status, body) = hosted.request("/healthz", None, None);
    assert_eq!((status, body.as_str()), (200, "ok\n"));

    // Forged or missing identity never reaches the register.
    let (status, body) = hosted.request("/", None, None);
    assert_eq!(status, 401);
    assert!(body.contains("Sign in to the content ingestion register."));
    let (status, _) = hosted.request("/", Some("wrong-token"), Some("workshop-reader"));
    assert_eq!(status, 401);
    let (status, _) = hosted.request("/", Some(TOKEN), None);
    assert_eq!(status, 401);

    // Grants stay the authorization truth.
    let (status, body) = hosted.request("/", Some(TOKEN), Some("stranger"));
    assert_eq!(status, 403);
    assert!(body.contains("Access denied for this solution or action."));

    let (status, body) = hosted.request("/", Some(TOKEN), Some("workshop-reader"));
    assert_eq!(status, 200);
    assert!(body.contains("Content ingestion — Workshop"));
    assert!(body.contains("A local receipt proves local finalization, never remote retention."));
    assert!(body.contains("client-a: active until 2027-06-01T00:00:00Z"));
    assert!(body.contains("imports/2026"));
    // The token digest never leaks a token; only the digest is journaled.
    assert!(!body.contains("token"));

    // Dutch selection and honest absence elsewhere.
    let (status, body) = hosted.request("/?lang=nl", Some(TOKEN), Some("workshop-reader"));
    assert_eq!(status, 200);
    assert!(body.contains("Inhoudsinname — Workshop"));
    let (status, _) = hosted.request("/pair", Some(TOKEN), Some("workshop-reader"));
    assert_eq!(status, 404);
}

#[test]
fn broken_journal_is_an_honest_503() {
    let hosted = Hosted::spawn("broken", "[{\"scope\": \"synthetic-library\"}]\n");
    let (status, body) = hosted.request("/", Some(TOKEN), Some("workshop-reader"));
    assert_eq!(status, 503);
    assert!(body.contains("Ingestion journal could not be read or recorded."));
    // The adapter still serves health.
    let (status, _) = hosted.request("/healthz", None, None);
    assert_eq!(status, 200);
}
