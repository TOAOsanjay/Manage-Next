//! Out-of-process addon supervisor: spawn bundle entries, gate traffic on
//! readiness, swap routing atomically, roll back on failure, quarantine the
//! update path at the ceiling. The core never imports addon code — addons are
//! child processes reached over loopback HTTP only.

use std::collections::HashMap;
use std::path::{Path, PathBuf};
use std::process::Stdio;
use std::sync::Arc;
use std::time::Duration;

use http_body_util::Full;
use hyper::body::Bytes;
use hyper_util::client::legacy::Client;
use hyper_util::rt::TokioExecutor;
use semver::Version;
use serde::Serialize;
use tokio::io::{AsyncBufReadExt, BufReader};
use tokio::process::{Child, Command};
use tokio::sync::{Mutex, RwLock};

use mn_addon::manifest::Manifest;

use crate::decisions::{self, Register};
use crate::lifecycle::{Absence, Lifecycle, Phase};
use crate::registry::Tuning;

/// The core API version manifests are checked against at install time.
pub const CORE_API: Version = Version::new(0, 1, 0);

/// Where traffic for one addon goes right now (swapped atomically).
#[derive(Clone)]
pub struct RouteEntry {
    pub port: u16,
    pub token: String,
    pub version: Version,
}

/// One addon's observable state (no secrets: no paths, ports or tokens).
#[derive(Serialize)]
pub struct StatusRow {
    pub id: String,
    pub name: Name,
    pub version: Option<String>,
    pub phase: &'static str,
    pub absent_reason: Option<String>,
    pub quarantined: bool,
    pub failures: u32,
}

#[derive(Serialize)]
pub struct Name {
    pub en: String,
    pub nl: String,
}

struct AddonState {
    name: (String, String),
    lifecycle: Lifecycle,
}

pub struct Host {
    pub tuning: Tuning,
    pub register: Register,
    root: PathBuf,
    states: RwLock<HashMap<String, AddonState>>,
    routes: RwLock<HashMap<String, RouteEntry>>,
    pids: Mutex<HashMap<String, u32>>,
    /// The solution stays with the instance across updates.
    solutions: Mutex<HashMap<String, PathBuf>>,
    /// Serializes install/update/unquarantine so candidates never race.
    op_lock: Mutex<()>,
}

fn hex(bytes: &[u8]) -> String {
    bytes.iter().fold(String::new(), |mut out, byte| {
        use std::fmt::Write;
        let _ = write!(out, "{byte:02x}");
        out
    })
}

fn random_token() -> String {
    let mut bytes = [0u8; 32];
    rustix::rand::getrandom(&mut bytes, rustix::rand::GetRandomFlags::empty())
        .expect("system entropy");
    hex(&bytes)
}

fn signal(pid: u32, signal: rustix::process::Signal) {
    if let Some(raw) = rustix::process::Pid::from_raw(pid as i32) {
        let _ = rustix::process::kill_process(raw, signal);
    }
}

fn alive(pid: u32) -> bool {
    // Linux procfs existence check: rustix 1.x has no safe null-signal kill.
    // A zombie still shows here; SIGKILL to it is a harmless no-op and the
    // watcher reaps it promptly.
    std::path::Path::new(&format!("/proc/{pid}")).exists()
}

impl Host {
    pub fn new(tuning: Tuning, register: Register, root: PathBuf) -> Arc<Self> {
        Arc::new(Self {
            tuning,
            register,
            root,
            states: RwLock::new(HashMap::new()),
            routes: RwLock::new(HashMap::new()),
            pids: Mutex::new(HashMap::new()),
            solutions: Mutex::new(HashMap::new()),
            op_lock: Mutex::new(()),
        })
    }

    /// Validate a bundle before any bind: manifest parse, id match,
    /// install-time `core_api` range, entry executable present.
    fn validate_bundle(
        bundle: &Path,
        expected_id: Option<&str>,
    ) -> Result<(Manifest, String), String> {
        let raw = std::fs::read_to_string(bundle.join("addon.json"))
            .map_err(|error| format!("cannot read bundle manifest: {error}"))?;
        let manifest = Manifest::parse(&raw).map_err(|error| error.to_string())?;
        if let Some(expected) = expected_id {
            if manifest.id != expected {
                return Err(format!(
                    "manifest id {} does not match addon {expected}",
                    manifest.id
                ));
            }
        }
        manifest
            .check_core_api(&CORE_API)
            .map_err(|error| error.to_string())?;
        if !bundle.join(&manifest.entry[0]).is_file() {
            return Err(format!("bundle entry {} is missing", manifest.entry[0]));
        }
        Ok((manifest, raw))
    }

    /// Best-effort id for a decision row when validation failed early.
    fn raw_id(bundle: &Path) -> String {
        std::fs::read_to_string(bundle.join("addon.json"))
            .ok()
            .and_then(|raw| serde_json::from_str::<serde_json::Value>(&raw).ok())
            .and_then(|value| value.get("id").and_then(|id| id.as_str()).map(String::from))
            .unwrap_or_else(|| "unknown".into())
    }

    /// Best-effort localized name for a refused bundle's status row.
    fn raw_name(bundle: &Path, id: &str) -> (String, String) {
        let value = std::fs::read_to_string(bundle.join("addon.json"))
            .ok()
            .and_then(|raw| serde_json::from_str::<serde_json::Value>(&raw).ok());
        let name = value.as_ref().and_then(|value| value.get("name"));
        let field = |lang: &str| {
            name.and_then(|name| name.get(lang))
                .and_then(|text| text.as_str())
                .unwrap_or(id)
                .to_string()
        };
        (field("en"), field("nl"))
    }

    /// Install an addon from a bundle. Refusals are recorded before bind; a
    /// running instance is never touched by a refused candidate.
    pub async fn install(
        self: &Arc<Self>,
        bundle: &Path,
        solution: &Path,
        id_hint: Option<&str>,
    ) -> Result<Version, String> {
        let _op = self.op_lock.lock().await;
        let (manifest, raw) = match Self::validate_bundle(bundle, id_hint) {
            Ok(valid) => valid,
            Err(reason) => {
                let id = id_hint
                    .map(String::from)
                    .unwrap_or_else(|| Self::raw_id(bundle));
                let mut states = self.states.write().await;
                let state = states.entry(id.clone()).or_insert_with(|| AddonState {
                    name: Self::raw_name(bundle, &id),
                    lifecycle: Lifecycle::new(self.tuning.rollback_ceiling),
                });
                if !state.lifecycle.serving() {
                    state.lifecycle.phase = Phase::Absent;
                    state.lifecycle.absence = Some(Absence::ManifestRefused);
                }
                drop(states);
                let raw = std::fs::read_to_string(bundle.join("addon.json")).unwrap_or_default();
                let proposal = decisions::freeze(
                    &id,
                    "refused",
                    None,
                    None,
                    &decisions::manifest_digest(&raw),
                );
                let _ = self.register.record(decisions::Decision::draft(
                    &id,
                    "refused",
                    None,
                    None,
                    proposal,
                    "refused",
                    Some(reason.clone()),
                ));
                return Err(reason);
            }
        };
        let id = manifest.id.clone();
        let mut states = self.states.write().await;
        let state = states.entry(id.clone()).or_insert_with(|| AddonState {
            name: (manifest.name.en.clone(), manifest.name.nl.clone()),
            lifecycle: Lifecycle::new(self.tuning.rollback_ceiling),
        });
        if state.lifecycle.quarantined {
            drop(states);
            let proposal = decisions::freeze(
                &id,
                "refused",
                None,
                Some(&manifest.version.to_string()),
                &decisions::manifest_digest(&raw),
            );
            let _ = self.register.record(decisions::Decision::draft(
                &id,
                "refused",
                None,
                Some(manifest.version.to_string()),
                proposal,
                "refused",
                Some("addon is quarantined".into()),
            ));
            return Err("addon is quarantined; an operator must unquarantine first".into());
        }
        if state.lifecycle.serving() {
            return Err(format!("addon {id} is already installed"));
        }
        state.name = (manifest.name.en.clone(), manifest.name.nl.clone());
        state.lifecycle.install_started();
        drop(states);
        self.solutions
            .lock()
            .await
            .insert(id.clone(), solution.to_path_buf());

        let token = random_token();
        let proposal = decisions::freeze(
            &id,
            "install",
            None,
            Some(&manifest.version.to_string()),
            &decisions::manifest_digest(&raw),
        );
        match self.spawn_child(bundle, &manifest, solution, &token).await {
            Ok((child, port)) => {
                let version = manifest.version.clone();
                self.routes.write().await.insert(
                    id.clone(),
                    RouteEntry {
                        port,
                        token: token.clone(),
                        version: version.clone(),
                    },
                );
                self.pids
                    .lock()
                    .await
                    .insert(id.clone(), child.id().expect("child pid"));
                self.spawn_watcher(id.clone(), token, child);
                let mut states = self.states.write().await;
                if let Some(state) = states.get_mut(&id) {
                    state.lifecycle.install_succeeded(version.clone());
                }
                drop(states);
                let _ = self.register.record(decisions::Decision::draft(
                    &id,
                    "install",
                    None,
                    Some(version.to_string()),
                    proposal,
                    "succeeded",
                    None,
                ));
                Ok(version)
            }
            Err(absence) => {
                let detail = absence.detail();
                let mut states = self.states.write().await;
                let quarantined = if let Some(state) = states.get_mut(&id) {
                    state.lifecycle.candidate_failed(absence)
                } else {
                    false
                };
                drop(states);
                let _ = self.register.record(decisions::Decision::draft(
                    &id,
                    "install",
                    None,
                    Some(manifest.version.to_string()),
                    proposal.clone(),
                    "failed",
                    Some(detail),
                ));
                if quarantined {
                    let _ = self.register.record(decisions::Decision::draft(
                        &id,
                        "quarantine",
                        None,
                        Some(manifest.version.to_string()),
                        proposal,
                        "quarantined",
                        Some("failure ceiling reached".into()),
                    ));
                }
                Err(format!("addon {id} failed to start"))
            }
        }
    }

    /// Update a serving addon to a new bundle version. Readiness gate before
    /// the atomic swap; failure rolls back to the serving last-good version.
    pub async fn update(self: &Arc<Self>, id: &str, bundle: &Path) -> Result<Version, String> {
        let _op = self.op_lock.lock().await;
        let (from, solution) = {
            let states = self.states.read().await;
            let Some(state) = states.get(id) else {
                return Err(format!("unknown addon: {id}"));
            };
            if state.lifecycle.quarantined {
                let proposal = decisions::freeze(
                    id,
                    "refused",
                    Some(
                        &state
                            .lifecycle
                            .version
                            .clone()
                            .expect("version")
                            .to_string(),
                    ),
                    None,
                    "",
                );
                let _ = self.register.record(decisions::Decision::draft(
                    id,
                    "refused",
                    state.lifecycle.version.as_ref().map(|v| v.to_string()),
                    None,
                    proposal,
                    "refused",
                    Some("addon is quarantined".into()),
                ));
                return Err("addon is quarantined; an operator must unquarantine first".into());
            }
            if !state.lifecycle.serving() {
                return Err(format!("addon {id} is absent; install it first"));
            }
            (
                state.lifecycle.version.clone().expect("serving version"),
                self.solution_path(id).await,
            )
        };
        let (manifest, raw) = match Self::validate_bundle(bundle, Some(id)) {
            Ok(valid) => valid,
            Err(reason) => {
                let raw = std::fs::read_to_string(bundle.join("addon.json")).unwrap_or_default();
                let proposal = decisions::freeze(
                    id,
                    "refused",
                    Some(&from.to_string()),
                    None,
                    &decisions::manifest_digest(&raw),
                );
                let _ = self.register.record(decisions::Decision::draft(
                    id,
                    "refused",
                    Some(from.to_string()),
                    None,
                    proposal,
                    "refused",
                    Some(reason.clone()),
                ));
                return Err(reason);
            }
        };
        if manifest.version == from {
            let proposal = decisions::freeze(
                id,
                "refused",
                Some(&from.to_string()),
                Some(&manifest.version.to_string()),
                &decisions::manifest_digest(&raw),
            );
            let _ = self.register.record(decisions::Decision::draft(
                id,
                "refused",
                Some(from.to_string()),
                Some(manifest.version.to_string()),
                proposal,
                "refused",
                Some("same version".into()),
            ));
            return Err("bundle version equals the serving version".into());
        }
        let Some(solution) = solution else {
            return Err(format!("addon {id} has no recorded solution"));
        };
        self.states
            .write()
            .await
            .get_mut(id)
            .expect("state")
            .lifecycle
            .update_started();
        let token = random_token();
        let proposal = decisions::freeze(
            id,
            "update",
            Some(&from.to_string()),
            Some(&manifest.version.to_string()),
            &decisions::manifest_digest(&raw),
        );
        match self.spawn_child(bundle, &manifest, &solution, &token).await {
            Ok((child, port)) => {
                let version = manifest.version.clone();
                let old_pid = {
                    let mut routes = self.routes.write().await;
                    routes.insert(
                        id.into(),
                        RouteEntry {
                            port,
                            token: token.clone(),
                            version: version.clone(),
                        },
                    );
                    let mut pids = self.pids.lock().await;
                    pids.insert(id.into(), child.id().expect("child pid"))
                };
                self.spawn_watcher(id.into(), token, child);
                if let Some(old_pid) = old_pid {
                    signal(old_pid, rustix::process::Signal::TERM);
                    let grace = self.tuning.shutdown_grace_ms;
                    tokio::spawn(async move {
                        tokio::time::sleep(Duration::from_millis(grace)).await;
                        if alive(old_pid) {
                            signal(old_pid, rustix::process::Signal::KILL);
                        }
                    });
                }
                let mut states = self.states.write().await;
                if let Some(state) = states.get_mut(id) {
                    state.lifecycle.update_succeeded(version.clone());
                }
                drop(states);
                let _ = self.register.record(decisions::Decision::draft(
                    id,
                    "update",
                    Some(from.to_string()),
                    Some(version.to_string()),
                    proposal,
                    "succeeded",
                    None,
                ));
                Ok(version)
            }
            Err(absence) => {
                let detail = absence.detail();
                let mut states = self.states.write().await;
                let quarantined = if let Some(state) = states.get_mut(id) {
                    state.lifecycle.candidate_failed(absence)
                } else {
                    false
                };
                drop(states);
                let _ = self.register.record(decisions::Decision::draft(
                    id,
                    "update",
                    Some(from.to_string()),
                    Some(manifest.version.to_string()),
                    proposal.clone(),
                    "rolled-back",
                    Some(detail.clone()),
                ));
                if quarantined {
                    let _ = self.register.record(decisions::Decision::draft(
                        id,
                        "quarantine",
                        Some(from.to_string()),
                        Some(manifest.version.to_string()),
                        proposal,
                        "quarantined",
                        Some("failure ceiling reached".into()),
                    ));
                }
                Err(format!("addon {id} update rolled back: {detail}"))
            }
        }
    }

    /// Operator exit door from quarantine (human-mandatory change discipline).
    pub async fn unquarantine(&self, id: &str) -> Result<(), String> {
        let _op = self.op_lock.lock().await;
        let mut states = self.states.write().await;
        let Some(state) = states.get_mut(id) else {
            return Err(format!("unknown addon: {id}"));
        };
        if !state.lifecycle.quarantined {
            return Ok(());
        }
        state.lifecycle.unquarantine();
        let version = state.lifecycle.version.as_ref().map(|v| v.to_string());
        drop(states);
        let proposal = decisions::freeze(id, "unquarantine", version.as_deref(), None, "");
        let _ = self.register.record(decisions::Decision::draft(
            id,
            "unquarantine",
            version,
            None,
            proposal,
            "recorded",
            None,
        ));
        Ok(())
    }

    pub async fn route(&self, id: &str) -> Option<RouteEntry> {
        self.routes.read().await.get(id).cloned()
    }

    pub async fn status(&self) -> Vec<StatusRow> {
        let states = self.states.read().await;
        let mut rows: Vec<StatusRow> = states
            .iter()
            .map(|(id, state)| StatusRow {
                id: id.clone(),
                name: Name {
                    en: state.name.0.clone(),
                    nl: state.name.1.clone(),
                },
                version: state.lifecycle.version.as_ref().map(|v| v.to_string()),
                phase: state.lifecycle.phase.as_str(),
                absent_reason: state.lifecycle.absence.as_ref().map(|a| a.detail()),
                quarantined: state.lifecycle.quarantined,
                failures: state.lifecycle.failures,
            })
            .collect();
        rows.sort_by(|a, b| a.id.cmp(&b.id));
        rows
    }

    /// The honest user-facing reason key when an addon is not serving.
    pub async fn reason_key(&self, id: &str) -> Option<&'static str> {
        let states = self.states.read().await;
        let state = states.get(id)?;
        if state.lifecycle.serving() {
            return None;
        }
        if state.lifecycle.quarantined {
            return Some("reason_quarantined");
        }
        if state.lifecycle.phase == Phase::Starting {
            return Some("reason_starting");
        }
        Some(
            state
                .lifecycle
                .absence
                .as_ref()
                .map(|a| a.catalog_key())
                .unwrap_or("reason_never"),
        )
    }

    /// The localized manifest name for user-facing absence messages.
    pub async fn name(&self, id: &str) -> Option<(String, String)> {
        self.states
            .read()
            .await
            .get(id)
            .map(|state| state.name.clone())
    }

    pub async fn known(&self, id: &str) -> bool {
        self.states.read().await.contains_key(id)
    }

    /// Terminate every hosted addon (SIGTERM, then SIGKILL after the grace).
    pub async fn shutdown(&self) {
        let pids: Vec<u32> = self.pids.lock().await.values().copied().collect();
        for pid in &pids {
            signal(*pid, rustix::process::Signal::TERM);
        }
        tokio::time::sleep(Duration::from_millis(self.tuning.shutdown_grace_ms)).await;
        for pid in &pids {
            if alive(*pid) {
                signal(*pid, rustix::process::Signal::KILL);
            }
        }
    }

    async fn solution_path(&self, id: &str) -> Option<PathBuf> {
        // The solution stays with the instance across updates; the host
        // remembers it from install time.
        self.solutions.lock().await.get(id).cloned()
    }

    async fn spawn_child(
        &self,
        bundle: &Path,
        manifest: &Manifest,
        solution: &Path,
        token: &str,
    ) -> Result<(Child, u16), Absence> {
        let mut command = Command::new(bundle.join(&manifest.entry[0]));
        command.args(&manifest.entry[1..]);
        command
            .arg("serve")
            .arg("--config")
            .arg(solution)
            .arg("--port")
            .arg(manifest.resources.port.to_string());
        command
            .env("MN_ROOT", &self.root)
            .env("MN_HOST_TOKEN", token)
            .stdin(Stdio::null())
            .stdout(Stdio::piped())
            .stderr(Stdio::inherit())
            .kill_on_drop(true);
        let mut child = command.spawn().map_err(|_| Absence::Exited {
            code: None,
            signal: None,
        })?;
        let stdout = child.stdout.take().expect("piped stdout");
        let window = Duration::from_millis(self.tuning.readiness_window_ms);
        let outcome = tokio::time::timeout(window, async {
            let mut lines = BufReader::new(stdout).lines();
            let port = loop {
                match lines.next_line().await {
                    Ok(Some(line)) => {
                        if let Some(rest) = line.strip_prefix(mn_addon::hosted::READY_PREFIX) {
                            if let Ok(port) = rest.trim_end_matches('/').parse::<u16>() {
                                break port;
                            }
                        }
                    }
                    _ => {
                        return Err(Absence::Exited {
                            code: None,
                            signal: None,
                        })
                    }
                }
            };
            let client: Client<_, Full<Bytes>> = Client::builder(TokioExecutor::new()).build_http();
            loop {
                let uri: hyper::Uri = format!("http://127.0.0.1:{port}/readyz")
                    .parse()
                    .expect("valid probe URI");
                let response = client
                    .get(uri)
                    .await
                    .map_err(|_| Absence::ReadinessTimeout)?;
                if response.status() == hyper::StatusCode::OK {
                    return Ok(port);
                }
                tokio::time::sleep(Duration::from_millis(50)).await;
            }
        })
        .await;
        match outcome {
            Ok(Ok(port)) => Ok((child, port)),
            Ok(Err(absence)) => {
                let _ = child.start_kill();
                let _ = child.wait().await;
                Err(absence)
            }
            Err(_) => {
                let _ = child.start_kill();
                let _ = child.wait().await;
                Err(Absence::ReadinessTimeout)
            }
        }
    }

    fn spawn_watcher(self: &Arc<Self>, id: String, token: String, mut child: Child) {
        let host = self.clone();
        tokio::spawn(async move {
            let status = child.wait().await;
            // A superseded candidate (rolled back or swapped) exits quietly.
            let current = host.routes.read().await.get(&id).map(|r| r.token.clone());
            if current.as_deref() != Some(token.as_str()) {
                return;
            }
            host.routes.write().await.remove(&id);
            host.pids.lock().await.remove(&id);
            let (code, signal) = match status {
                Ok(status) => (
                    status.code(),
                    std::os::unix::process::ExitStatusExt::signal(&status),
                ),
                Err(_) => (None, None),
            };
            let mut states = host.states.write().await;
            if let Some(state) = states.get_mut(&id) {
                state.lifecycle.process_exited(code, signal);
                let detail = state
                    .lifecycle
                    .absence
                    .as_ref()
                    .map(|a| a.detail())
                    .unwrap_or_default();
                let version = state.lifecycle.version.as_ref().map(|v| v.to_string());
                drop(states);
                let proposal = decisions::freeze(&id, "exit", version.as_deref(), None, "");
                let _ = host.register.record(decisions::Decision::draft(
                    &id,
                    "exit",
                    version,
                    None,
                    proposal,
                    "recorded",
                    Some(detail),
                ));
            }
        });
    }
}
