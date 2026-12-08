# Reporting and analytics family

[Nederlands](reporting-family.nl.md)

This record reconciles the reporting and analytics family ([issue #20](https://github.com/TOAOsanjay/Manage-Next/issues/20)) against the [operation inventory](operation-inventory.md), not against a menu, with its adapter-connection operations ([issue #128](https://github.com/TOAOsanjay/Manage-Next/issues/128)) as the reconciling pass. It links every recorded in-scope operation to a delivered implementation with local evidence or to a linked delivery issue, and records dispositions for cross-family, domain-only and unapproved operations. Everything here is a synthetic exercise: no live source, real recipient, external sending, production access or spending is involved, and no named service-owner accountability is conferred.

## Recorded scope

The row-level reconciliation with the inventory's operation identifiers stays private; the prose below links each operation publicly. Destinations are provisional classifications from the inventory, not approved operational ownership. "Delivered" means a synthetic capability with local tests, never approved live behavior. The family's four delivery issues are the periodic operational report ([#71](https://github.com/TOAOsanjay/Manage-Next/issues/71)), scoped aggregate analytics ([#111](https://github.com/TOAOsanjay/Manage-Next/issues/111)), audience and visit analytics ([#154](https://github.com/TOAOsanjay/Manage-Next/issues/154)) and the reporting/delivery adapter connection ([#128](https://github.com/TOAOsanjay/Manage-Next/issues/128)).

## Periodic operational reports from approved producers

Reproducing the latest fully closed UTC period from synthetic operation records, disclosing the calculation source by name, counting totals and failures only under complete validated coverage, distinguishing a known zero from missing, incomplete or failed data, gating scheduled runs to exact period boundaries so a boundary run cannot silently repeat, and refusing an unfinished period are delivered in `reports.py` over the producer contract in `reporting.py` ([#71](https://github.com/TOAOsanjay/Manage-Next/issues/71)), witnessed by `tests/test_reports.py` in two independent solutions (Workshop daily, Library weekly).
An approved producer is any block or operator process that publishes a complete export — `coverage_start`, `coverage_end` and one record per operation with UTC `time` and `outcome` — as a separate solution-local JSON file, published by atomic replacement; the report validates duplicate keys, coverage containment and the outcome vocabulary before any count, and an invalid record fails the whole source instead of degrading into a zero.
Scoped access is enforced before rendering and before delivery: the reader grant matches the real local operating-system account, never an environment variable or caller-supplied name, and a denied run renders nothing and contacts no receiver (`test_denial_does_not_render_or_deliver_and_env_cannot_grant_access`).
Live source coverage is not proven by the synthetic exports and is not delivered; it stays domain-only until an approved connector exists for the source system, mirroring the connector-approval disposition recorded by the monitoring family.

## Optional messaging adapter: delivery routing and integrity

Delivery stays disabled until explicitly approved and configured (`"delivery": null` is the shipped default): an unconfigured solution prints `Delivery: disabled` and contacts no receiver, and `--deliver` on an unconfigured solution exits non-zero without sending.
When configured, routing is confined to a relative Unix stream socket inside the solution directory: absolute paths, `..` traversal and symlink escapes are refused, and a refused route is an honest `Delivery: not confirmed`, never a silent drop (`test_delivery_cannot_follow_a_socket_outside_solution`).
A send is one JSON line — version, solution name, exact period boundaries, named source, source state and the counts (or explicit nulls) — and requires the receiver's `OK` acknowledgment within three seconds; a `NO`, a timeout or a broken connection reports failure and exits non-zero (`test_only_opted_in_solution_contacts_local_receiver`).
Duplicate sends are tested locally: each boundary run re-offers the report and each send needs its own fresh acknowledgment, so a repeated run can never be counted as delivered twice without the receiver agreeing twice.
Delivered in `messaging.py` with `reports.py` ([#71](https://github.com/TOAOsanjay/Manage-Next/issues/71)); external messaging providers (mail, chat, SMS) are not this adapter and stay unapproved under the communication family's provider issues ([#81](https://github.com/TOAOsanjay/Manage-Next/issues/81), [#165](https://github.com/TOAOsanjay/Manage-Next/issues/165)).

## Persistence boundary for personal checklist state

The boundary is defined as follows: the periodic-report connector and its messaging adapter persist **no personal state at all**. The report run is a stateless read of the solution's export; its only write is the one acknowledged JSON line handed to the receiver's own socket.
Personal checklist-style state — per-account read/unread markers on delivered notices — lives solely in the notification inbox block (`notifications.py`, [#101](https://github.com/TOAOsanjay/Manage-Next/issues/101)), persisted per solution as one snapshot file written under a directory lock with atomic replacement, addressed only through the gateway-authenticated account and isolated across accounts and solutions; its local witnesses are `tests/test_notifications.py` and the cross-solution denial sweep in `tests/test_monitoring_family.py`, and its family reconciliation is the [monitoring and incidents record](monitoring-family.md).
The reporting family introduces no second personal store, no per-user report state and no cross-solution read of any personal marker.

## Scoped analytics (delivered neighbors)

Interactive aggregate trends over the same producer contract, with authorization before aggregation, disclosed sources, withheld small groups and the audience/visit adapter boundary are delivered in `analytics.py` and `audience_analytics.py` ([#111](https://github.com/TOAOsanjay/Manage-Next/issues/111), [#154](https://github.com/TOAOsanjay/Manage-Next/issues/154)), witnessed by `tests/test_analytics.py`; the thresholds and retention in the examples are synthetic-test values only, never production defaults.

## Rust parity port (this reconciliation's implementation evidence)

The reporting and delivery adapter block is ported to Rust as the isolated `addon-reports` crate (`rust/crates/addon-reports/`, multi-call `mn reports`): pure typed core (strict date and coverage validation, confined solution paths, fail-closed producer reads) plus the CLI and Unix-socket delivery adapters, least-privilege and synchronous — no HTTP surface, no async runtime, no network stack.
The unchanged judge passes against it: `MN_BACKEND=rust python3 tests/harness.py discover -s tests -p test_reports.py` runs `tests/test_reports.py` **unmodified** through the additive harness command map (`CLI_BLOCKS`), and `cargo test` covers the pure core (period math, validation, confinement, delivery wire format and the manifest). The shared core changed only additively: a named-catalog loader and an exported path-resolution helper in `mn-core`.
This is a parity port, not a cutover: `reports.py` stays the default backend until the design's cutover gates are met.

## Dispositions

- Cross-family rows: operations whose exports feed a report (audit events, catalog operations, incident and signal records) are reconciled in their own family records; this family consumes only the published export contract.
- Live producers and live delivery: domain-only and unapproved; delivery stays disabled until explicitly approved and configured, and no external provider is authorized by anything in this record.
- External messaging adapters: unapproved; tracked under the communication family ([#81](https://github.com/TOAOsanjay/Manage-Next/issues/81), [#165](https://github.com/TOAOsanjay/Manage-Next/issues/165)).
- Personal checklist state: boundary defined above; implementation stays with the notification inbox ([#101](https://github.com/TOAOsanjay/Manage-Next/issues/101)) under the monitoring family record.

## Limits

This is a static reconciliation of recorded operations, not a trace of every operation that exists; the inventory is incomplete and unrecorded operations may remain. Delivered capabilities are synthetic and locally tested, not deployed behavior. No real recipient, contact address, external sending, production access or spending is involved. A closed delivery issue remains a link to a delivered synthetic capability, never acceptance or approved live behavior. No named ownership or policy approval is established by this record. The aggregate counts in [operation-inventory.md](operation-inventory.md) are unchanged.
