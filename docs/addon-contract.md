# Addon contract v2 and the stable core (Phase 1, gate G3)

[Nederlands](addon-contract.nl.md)

Phase 1 of the approved Rust re-foundation fixes the addon contract and builds the stable core that hosts addons. The hard rule: **an addon update or failure never takes down the core or another addon.** The core never imports addon code — addons are out-of-process children reached over loopback HTTP only. The Python acceptance suite stays the judge: the 21-test baseline and the audit and reports suites (`MN_BACKEND=rust`) pass with unmodified assertions.

## What is core, what is an addon

| Crate | Role |
| --- | --- |
| `mn-cluster` | The hosting core: solution registry, addon lifecycle (pure state machine), readiness-gated updates with auto-rollback, failure ceilings and quarantine, the decision register, and the out-of-process supervisor. The bootstrap orchestrator layers arrive at gate G4 in this crate. |
| `mn-gateway` | The core edge and binary (`mn-gateway serve`): identity ownership, addon routing with the circuit breaker, honest absence responses, and the operator admin API. |
| `mn-addon` | The addon SDK: manifest v2 parse/validate, the capability model, the hosted adapter (host-token + injected-identity authentication, health routes, loopback serve lifecycle), and the shared `parity` module holding the workstation-launcher scaffold every block CLI is built from (argparse-compatible parsing, bilingual catalog selection, the tty password prompt with `getpass` parity, the loopback constant-time Basic-auth gateway, and the bind / ready-line / graceful-shutdown lifecycle). `addon-audit` and `addon-analytics` are built on that scaffold, so there is one launcher convention rather than a copy per family. |
| `addon-audit` | The audit-log family: unchanged parity CLI plus a hosted mode (`mn audit serve`). |
| `addon-reports` | The reporting and delivery adapters family (Phase 2): parity CLI (`mn-reports`) over the validated operations-export producer contract, with the solution-local Unix-socket delivery adapter; CLI-only, synchronous, least-privilege. |
| `addon-analytics` | The scoped analytics family (Phase 2): pure cores for the operations-export producer contract, the synthetic aggregate release policy and the analytics request/render pipeline, plus the parity launcher (`mn-analytics`) and a hosted mode (`mn-analytics serve`). |
| `addon-probe` | Contract-conformance probe for the isolation acceptance — acceptance support, not a product family. The risks family joins the isolation matrix at gate G2. |
| `addon-verification` | The verification decisions and exceptions family (#123): the first write block — journal (flock/atomic/fsync), scrypt confirmation and the terminal ceremony live in-crate; parity CLI plus a read-only hosted mode (`mn-verification serve`). |
| `addon-signin` | The sign-in and recovery ceremonies family (#130): the ceremony state machine (codes, TOTP, recovery codes, ed25519 passkeys, second factors, scoped sign-in, handoffs, role hints, one shared rate limit) over a flock/atomic time-limited state store; ceremony launcher CLI with scrypt-fresh-auth maintenance subcommands plus a hosted mode (`mn-signin serve`) whose only identity-authorized route is the state-metadata read. |

## Manifest v2 (`addon.json`)

```json
{
  "id": "audit",
  "version": "0.1.0",
  "core_api": "^0.1",
  "name": { "en": "Audit log", "nl": "Auditlog" },
  "routes": ["/a/audit"],
  "grants": { "read": [] },
  "storage": [],
  "health": {},
  "resources": { "cpu_millis": 100, "mem_mib": 32, "port": 0 },
  "provides": [],
  "requires": { "core": ["solution-registry", "identity"] },
  "entry": ["mn", "audit"]
}
```

- `id`: lowercase slug; `version`: independent semver; `core_api`: semver range checked **at install, never at runtime** — incompatible addons are refused before bind.
- `routes`: exactly one mount, `/a/<id>` (Phase 1; the gateway strips the prefix before forwarding).
- `grants`: exact-name lists per action, shape-validated; reader authorization stays the solution config's exact `readers` list (the parity truth). Action grants bind write families at G2.
- `storage`: solution-relative confined paths; `..`, absolute paths and duplicate JSON keys at any depth are refused.
- `health`: liveness `/healthz`, readiness `/readyz` (defaults shown; `{}` accepts them).
- `resources`: cpu/mem budget and the local port (`0` = ephemeral).
- `requires.core`: core services only — never another addon's internals.
- `entry`: bundle-relative argv. The host spawns `entry… serve --config <solution> --port <port>`; the executable must exist before bind.

A **bundle** is a versioned directory: `addon.json` + the entry executable (+ shared data the addon reads from the project root). An update is a new bundle; the host never edits a running instance's files.

## Hosted HTTP contract

- CLI: `<entry…> serve --config PATH --port N` (strict; exit 2 on argument/config errors, exit 1 on bind failure, exit 0 on SIGINT/SIGTERM).
- The addon binds 127.0.0.1 only and prints the fixed machine-parsed line `Ready: http://127.0.0.1:<port>/`.
- `GET /healthz` → 200 while the process lives; `GET /readyz` → 200 when the adapter can serve. Readiness means "can serve": a missing data file stays an honest per-request 503, exactly like the parity contract.
- Identity: the gateway authenticates the operator (loopback Basic auth, constant-time compare, catalog realm), strips **all** browser-supplied identity headers, and injects `X-Remote-User`. The addon accepts that identity only behind the per-spawn `X-MN-Host-Token` (constant-time); without both, 401. Grants then apply: a non-reader gets 403, read-only addons answer non-GET with 405 + `Allow: GET`.
- Optional identity: `addon-analytics` authenticates with `hosted::authenticate_optional`. The per-spawn host token stays mandatory and constant-time compared (no valid token, no block — 401), but the gateway-injected identity may be absent, because the read-only analytics contract answers a missing reader with its own `403`, exactly like the Python WSGI `create_app`. `addon-audit` keeps `hosted::authenticate` and its 401.
- Responses pass through the gateway verbatim (status, headers, body) — including the addon's honest 503s.

## Failure semantics and the circuit breaker

- Addon down → its routes return 503 with the bilingual catalog message naming the addon and the **real** reason (process exit, readiness failure, refused manifest, quarantine, breaker open, starting, never installed). Never a fake empty list. `/status` and `/admin/status` show the same truth.
- The breaker counts **transport failures only** (connect refused, timeout, reset). Any HTTP response from a live addon is a transport success and resets the failure run. After `failure_threshold` consecutive failures it opens for `open_ms`; requests then fail fast with the honest breaker reason. After the cooldown one half-open probe is admitted; success closes, failure re-opens.
- A runtime crash is reaped, recorded as an `exit` decision and shown absent with the exit detail. No auto-restart policy in Phase 1 (a restart loop is a new failure policy needing its own evidence).

## Updates, rollback, ceilings, quarantine

1. The operator stages a new bundle and calls `POST /admin/addons/<id>/update {"bundle": …}`.
2. The host validates the manifest **before bind** (parse, id match, `core_api`, entry present, version differs). Refusals are recorded and the running instance is untouched.
3. The candidate spawns on its own port; the host waits for the ready line and `/readyz` 200 inside `readiness_window_ms`.
4. Ready → the routing table swaps under one write lock (atomic switch); the old process gets SIGTERM and a grace window. Decision row: `update` / `succeeded`.
5. Not ready → the candidate is killed, the last-good version keeps serving, decision row: `update` / `rolled-back` with the reason. Each failure increments the counter.
6. At `rollback_ceiling` failures the **update path** is quarantined: further updates are refused (409) and a `quarantine` decision is recorded. The healthy last-good version keeps serving — quarantine freezes updates, not traffic. With no last-good (failed installs) the addon stays absent.
7. `POST /admin/addons/<id>/unquarantine` is the human exit door: it resets the counter and records the decision.

Every row lands in the **decision register** (`decisions` path from the core registry): append-only JSON, flock single-writer, tmp + fsync + rename + fsync(dir). Each row carries a frozen proposal digest — sha256 over canonical JSON of addon/kind/from/to/manifest-digest — plus the outcome and reason (the ops-decisions T1 pattern).

## Core registry and admin API

`mn-gateway serve --config CORE.json [--port N]` loads the registry (validated before bind, never reloaded):

```json
{
  "version": 1,
  "users": ["workshop-reader", "catalog-reader", "operator"],
  "operators": ["operator"],
  "addons": [
    { "id": "audit", "bundle": "bundles/audit", "solution": "solutions/audit.json" }
  ],
  "decisions": "state/decisions.json",
  "tuning": { "failure_threshold": 3, "open_ms": 5000, "request_timeout_ms": 2000,
              "readiness_window_ms": 5000, "rollback_ceiling": 3, "shutdown_grace_ms": 2000 }
}
```

Passwords are entered per user at the tty (getpass parity); `MN_GATEWAY_CREDENTIALS` is the test-only seam for synthetic loopback acceptance runs. Paths resolve against the config directory; the decisions path is confined (relative, no `..`).

Public: `GET /healthz`, `GET /readyz`, `GET /status` (core + addon states, no secrets), `/a/<id>/…` (authenticated). Operator-only: `GET /admin/status`, `GET /admin/decisions`, `POST /admin/addons` (install), `POST /admin/addons/<id>/update`, `POST /admin/addons/<id>/unquarantine`. A refused install at startup is recorded and shown absent; the core and the other addons still serve.

## Acceptance (gate G3)

```sh
(cd rust && cargo build --workspace && cargo test --workspace)
python3 -m unittest discover -s tests -p test_addon_isolation.py
```

`tests/test_addon_isolation.py` (additive; no existing test modified) proves, with audit + probe as two independent failure domains: identity/grants/forged-header refusal; kill -9 mid-request → core and the other addon serve, failed routes 503 with the real reason and an `exit` decision; failing-readiness update → auto-rollback, last-good serving, decision recorded; healthy update → atomic switch, old process retired; partition → breaker opens, honest absent, half-open recovery; malformed manifests (bad range, duplicate keys, path escape, bad entry, foreign mount) → refused before bind, instance unchanged, no process spawned; startup refusal → core serves the rest; ceiling → quarantine → operator release. `cargo test` covers the pure cores (breaker, lifecycle, registry, manifest, decision register) with fixed clocks.

Test-only seams (siblings of the sanctioned `MN_FAULT_INJECT` pattern): `MN_PROBE_READY_FILE` (readiness fails while the file exists), `MN_PROBE_PARTITION_FILE` (accepted connections held silent — the local analogue of a default-deny partition), `MN_GATEWAY_CREDENTIALS`. `MN_TODAY_UTC=YYYY-MM-DD` (fixes the analytics block's UTC calendar date — the seam the acceptance judge uses for the Python `create_app(config, clock=…)` injection).

## Limits (recorded, not hidden)

- Loopback process boundary only: uid separation and NetworkPolicy partition are cluster shapes, proven at G4 with the coordinated VM. The SYN-drop (connect-timeout) partition variant is not provable on loopback without root; the breaker treats every transport error identically.
- One mount per addon id; multi-instance registries arrive with the portal. Addon HTML links are root-absolute (parity contract); mount-aware link rewriting is portal-phase work — acceptance clients prefix the mount.
- Cookie/CSRF/step-up sessions are gate G7 (D4); Phase 1 owns identity via Basic auth + injection.
- No auto-restart policy; the risks family joins the isolation matrix at G2.

See [the spike record](rust-spike.md) for G0+G1 and [the audit block contract](audit-log.md) for the unchanged acceptance surface.
