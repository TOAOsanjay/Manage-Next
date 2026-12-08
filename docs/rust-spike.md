# Rust re-foundation spike (gates G0 + G1)

[Nederlands](rust-spike.nl.md)

This is the bounded first spike of the approved TOAO Rust re-foundation design: it proves the addon pattern on the smallest complete contract before any family is ported. The Python acceptance suite stays the judge — assertions, catalogs, examples and doc contracts are unchanged; only the launch layer adapts. Phase 2 of the re-foundation is under way: families now port to their own isolated addons, the reporting and analytics family among them in `addon-reports` and `addon-analytics`; this document stays the G0+G1 spike record.

## What is in the workspace

The Cargo workspace lives in `rust/`, beside the Python tree (the design's `manage-next/` directory name is taken by the dev launcher file):

| Crate | Role |
| --- | --- |
| `mn-core` | Shared contract primitives: catalog loader, solution config v1 validation and path confinement, `string.Template` substitute, HTML escape, catalog format, query grammar, canonical UTC, JSON projection format, reply headers, tty password read |
| `mn-addon` | Addon SDK: manifest contract v2 (parse/validate, install-time `core_api` range check), the capability/feature-availability model, the hosted adapter (Phase 1), and the shared `parity` launcher scaffold every block CLI is built from |
| `addon-analytics` | Phase 2: the scoped analytics addon — pure typed cores (operations-export producer contract, synthetic aggregate release policy, request/render pipeline) plus the parity launcher and hosted adapter; builds its own binary `mn-analytics` (a separate binary per addon, so updating analytics never redeploys the reports or audit addon) |
| `addon-audit` | The audit-log addon: pure typed core (snapshot validation, selection, stable ordering, content-addressed groups, pagination, bilingual rendering) plus the CLI/HTTP adapter; builds the multi-call binary `mn` |
| `addon-reports` | Phase 2: the reporting and delivery adapters addon — pure typed core (strict date/coverage validation, path confinement, fail-closed producer reads, delivery wire format) plus the CLI adapter (`mn-reports`); the Unix-socket messaging adapter stays synchronous and least-privilege |
| `mn-cluster` | Phase 1: the hosting core — registry, lifecycle, readiness-gated updates with auto-rollback, ceilings/quarantine, decision register, out-of-process supervisor |
| `mn-gateway` | Phase 1: the core edge and binary — identity, addon routing with the circuit breaker, honest absence, operator admin API |
| `addon-probe` | Phase 1: contract-conformance probe for the isolation acceptance (acceptance support, not a product family) |
| `addon-catalog-resources` | Phase 2: the service-catalog and resources family ([#21](https://github.com/TOAOsanjay/Manage-Next/issues/21)) as two isolated addons — `mn-resources` (read-only resource inspection from solution-scoped observations) and `mn-service-catalog` (service health + audited loopback handoff). Pure cores (bounded synthetic-JSON read, field projection and observation states; destination/form/token grammar; flock journal) plus a shared CLI/hosted adapter. Adds the `mn-core` journal (flock + atomic replace) and test-seam primitives |

The toolchain is pinned in `rust/rust-toolchain.toml`; `Cargo.lock` is committed. The flock + atomic-replace journal primitive arrived with the service-catalog handoff (Phase 2); fsync crash-consistency and scrypt confirmation arrive with the next write block (gate G2).

## Build and verify locally

From the project root (no GitHub Actions; all checks are local):

```sh
(cd rust && cargo build && cargo test)
python3 -m unittest discover -s tests -p test_auditlog.py            # Python backend (default)
MN_BACKEND=rust python3 tests/harness.py discover -s tests -p test_auditlog.py   # Rust backend
python3 -m unittest discover -s tests -p test_reports.py              # Python backend (default)
MN_BACKEND=rust python3 tests/harness.py discover -s tests -p test_reports.py     # Rust backend (CLI_BLOCKS remap)
python3 -m unittest discover -s tests -p test_analytics.py            # Python backend (default)
MN_BACKEND=rust python3 tests/harness.py discover -s tests -p test_analytics.py   # Rust backend
python3 -m unittest discover -s tests -p test_reporting_family.py     # Python backend (default)
MN_BACKEND=rust python3 tests/harness.py discover -s tests -p test_reporting_family.py   # Rust backend
```

`cargo test` covers the pure cores with fixed snapshots, exports and timestamps, including byte-parity matrices generated from the real Python blocks (`rust/crates/addon-audit/tests/fixtures/`, and 77 analytics fixtures in `rust/crates/addon-analytics/tests/fixtures/` compared status, content type and body byte for byte).

## The harness adapter

`tests/harness.py` is additive. With `MN_BACKEND=rust` it serves the audit block's `create_app`/`local_login` from the Rust binary (`MN_RUST_BIN`, default `rust/target/debug/mn`): configuration is validated through the binary itself, the launcher runs under a PTY with the password fed at the prompt, and the ready URL is parsed — the test's own HTTP requests then judge Rust end to end (Basic auth, forged identity headers, HTML bytes, JSON, statuses, both languages). Every other `auditlog` primitive is re-exported from the real Python module, so unported blocks keep their exact semantics; run other families on the default backend until they port. Ported CLI blocks are remapped at the `subprocess.Popen` seam (`CLI_BLOCKS`, currently the reports block): an unmodified test spawning `[sys.executable, <block>.py, …]` judges the Rust multi-call binary instead, with `MN_ROOT` injected so the shared catalogs resolve from any working directory.

The service-catalog and resources family (Phase 2) bridges the same way, but through the hosted contract instead of a PTY: their tests call `create_app(config)` in process, so the proxy returns a forwarder that spawns `mn-resources serve`/`mn-service-catalog serve` behind a per-spawn host token and relays each WSGI environ as an HTTP request — `REMOTE_USER` becomes the injected identity, the gateway's request-local password verifier is relayed as a verdict, and an active `unittest.mock.patch` fault is translated to a test-only seam header (honored solely under `MN_TEST_SEAMS=1`). Assertions, catalogs and examples stay untouched.

The stdlib unittest runner has no pre-import hook under `python3 -m`, so the additive runner is the launch seam for the Rust backend; `python3 -m unittest discover ...` remains the default-backend command.

The analytics block has no CLI-shaped test: its judge imports `create_app` and calls the returned WSGI app in process, with an injected clock and a per-request identity. The harness therefore proxies `analytics.create_app` onto one spawned hosted `mn-analytics` per call and plays the core's part — it holds the per-spawn host token, strips every client-supplied identity header, injects the gateway identity, and leaves an absent identity absent so the block's own `403` is what the judge sees. Header names are restored to the contract spelling (hyper writes them lower case) and the status reason phrase is taken from the status code, because the WSGI assertions pin both. The injected clock travels as the `MN_TODAY_UTC` test-only seam.

## Addon contract groundwork (Phase 1 fixes the contract)

- **Manifest v2** (`addon.json`, see `rust/crates/addon-audit/addon.json`): id, semver version, `core_api` range, bilingual name, mounts, exact-name grants, confined storage paths, health endpoints, resource budget, provided ports, core-only requirements. Duplicate keys and path escapes are refused; `core_api` is checked at install, never at runtime.
- **Capability-aware UI contract**: each install exposes `InstallCapabilities` (nodes, control planes, installed addons, base services, kernel/eBPF, CPU/memory). A feature declares a `FeatureRequirement`; the pure evaluation returns availability or concrete reasons, each with an upgrade path (add nodes, expand the control plane, install an addon/base service, eBPF-capable kernel, larger VPS). The manage-app grays out unavailable features with the reason and the upgrade path — never a fake empty state. The model is committed and tested now; live install introspection (Phase 1) and the bilingual UI rendering (Phase 3) are later work.

### Lean 1-VPS keepers for the bootstrap phase

Recorded for Phase 1 (committed direction unless marked): single static binary with a lean release profile (in the workspace today); `current_thread` tokio for small addons; lazy/on-demand addon install; single-replica workloads and tuned resource budgets at 1 control plane; K3s embedded etcd with the expansion path preserved; lightweight/optional base services on 1 VPS with Retina optional on eBPF-capable kernels (honest `absent` otherwise). Speculative until measured at G8: SQLite/Kine ultra-lean datastore (single-writer tradeoff against expansion quorum), zram/swap on small VPS, exact request/limit values.

## Limits of this spike

- The suite's CLI cases hardcode the Python launcher path; the reports block is remapped at the `subprocess.Popen` seam so `tests/test_reports.py` judges Rust unmodified, and the analytics launcher's Rust CLI parity (help, argument/config errors, exit codes 0/1/2, PTY sign-in, Ctrl+C exit 0, both languages) is proven by direct comparison runs recorded with the gate evidence.
- The three `unittest.mock.patch` guards in `tests/test_analytics.py` (on `analytics.operation_counts`, `analytics.LocalAggregateAdapter.read` and `audience_analytics.solution_path`) go inert under the Rust backend, because the patched Python functions are no longer on the request path. The same invariants are re-proven in `cargo test`: authorization precedes any source read, and an expired retention window reads no aggregate source at all.
- The Rust ports keep the JSON-file acceptance contract; no substrate moved to Postgres (that stays a trigger-gated contract change). Mount-aware link rewriting stays portal-phase work: the analytics page's links are root-absolute, as the parity contract requires.
- Addon isolation acceptance (kill/update/partition/malformed manifest) is gate G3, not this spike; Phase 1 proves it — see [the addon contract](addon-contract.md).
- Dependency vendoring and `cargo-deny` are release-engineering work (Phase 4); builds fetch the pinned registry once, test runs are offline.
- No deployment, no VM, no production access.

See [the audit block contract](audit-log.md) for the unchanged acceptance surface and [the addon contract](addon-contract.md) for the Phase-1 core.