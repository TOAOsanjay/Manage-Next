//! Hosted-mode contract: identity discipline (host token + injected user),
//! reader grants, the read-only workspace view, honest 503 on a broken
//! journal or device adapter and 404 elsewhere. Loopback only, spawned per
//! test.

use std::io::{BufRead, BufReader, Read, Write};
use std::net::TcpStream;
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::time::{Duration, Instant};

const TOKEN: &str = "synthetic-host-token";
const CONFIG: &str = r#"{"version": 1, "name": "Workshop", "mode": "synthetic-test-only", "scope": "synthetic-workshop", "readers": ["workshop-reader"], "reviewers": {}, "events": "partner-operations-events.json", "devices": "partner-operations-devices.json"}"#;
const EVENTS: &str = r#"[{"actor": "workshop-lead", "reason": "Synthetic onboarding", "action": "partner.unit.registered", "unit": "room-hall", "kind": "room", "name": "Hall", "scope": "synthetic-workshop", "outcome": "success", "time": "2026-07-01T09:00:00Z"}]
"#;
const DEVICES: &str = r#"[{"id": "display-north", "kind": "display", "online": false}]
"#;

struct Hosted {
    child: Child,
    port: u16,
    dir: PathBuf,
}

impl Hosted {
    fn spawn(name: &str, events: &str, devices: &str) -> Hosted {
        let dir = std::env::temp_dir().join(format!(
            "mn-partners-hosted-{}-{}",
            std::process::id(),
            name
        ));
        let _ = std::fs::remove_dir_all(&dir);
        std::fs::create_dir_all(&dir).unwrap();
        std::fs::write(dir.join("partner-operations.json"), CONFIG).unwrap();
        std::fs::write(dir.join("partner-operations-events.json"), events).unwrap();
        std::fs::write(dir.join("partner-operations-devices.json"), devices).unwrap();
        let root = Path::new(env!("CARGO_MANIFEST_DIR"))
            .ancestors()
            .nth(3)
            .expect("project root above rust/crates/addon-partners")
            .to_path_buf();
        let mut child = Command::new(env!("CARGO_BIN_EXE_mn-partners"))
            .arg("serve")
            .arg("--config")
            .arg(dir.join("partner-operations.json"))
            .arg("--port")
            .arg("0")
            .env("MN_HOST_TOKEN", TOKEN)
            .env("MN_ROOT", &root)
            .stdout(Stdio::piped())
            .stderr(Stdio::piped())
            .spawn()
            .expect("spawn mn-partners serve");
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
fn serves_the_readonly_workspace_behind_the_host_contract() {
    let hosted = Hosted::spawn("main", EVENTS, DEVICES);
    let (status, body) = hosted.request("/healthz", None, None);
    assert_eq!((status, body.as_str()), (200, "ok\n"));

    // Forged or missing identity never reaches the workspace.
    let (status, body) = hosted.request("/", None, None);
    assert_eq!(status, 401);
    assert!(body.contains("Sign in to the partner workspace."));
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
    assert!(body.contains("Partner operations — Workshop"));
    assert!(body.contains("Recorded commands never activate physical controls."));
    assert!(body.contains("room-hall: Hall (registered 2026-07-01T09:00:00Z)"));
    assert!(body.contains("display-north: display, unpaired, offline"));

    // Dutch selection and honest absence elsewhere.
    let (status, body) = hosted.request("/?lang=nl", Some(TOKEN), Some("workshop-reader"));
    assert_eq!(status, 200);
    assert!(body.contains("Partnerhandelingen — Workshop"));
    assert!(body.contains("display-north (scherm): niet gekoppeld, niet verbonden"));
    let (status, _) = hosted.request("/act", Some(TOKEN), Some("workshop-reader"));
    assert_eq!(status, 404);
}

#[test]
fn broken_storage_is_an_honest_503() {
    let hosted = Hosted::spawn(
        "broken-journal",
        "[{\"scope\": \"synthetic-library\"}]\n",
        DEVICES,
    );
    let (status, body) = hosted.request("/", Some(TOKEN), Some("workshop-reader"));
    assert_eq!(status, 503);
    assert!(body.contains("Partner journal could not be read or recorded."));
    // The adapter still serves health.
    let (status, _) = hosted.request("/healthz", None, None);
    assert_eq!(status, 200);

    let hosted = Hosted::spawn("broken-adapter", EVENTS, "{}\n");
    let (status, body) = hosted.request("/", Some(TOKEN), Some("workshop-reader"));
    assert_eq!(status, 503);
    // A broken adapter is reported as the unavailable storage it is.
    assert!(body.contains("could not be read"));
    let (status, _) = hosted.request("/healthz", None, None);
    assert_eq!(status, 200);
}
