# Reporting and analytics family

[Nederlands](reporting-family.nl.md)

This record reconciles the reporting and analytics family ([issue #20](https://github.com/TOAOsanjay/Manage-Next/issues/20)) against the [operation inventory](operation-inventory.md), not against a menu, with its adapter-connection operations ([issue #128](https://github.com/TOAOsanjay/Manage-Next/issues/128)) as the reconciling pass.
It links every recorded in-scope operation to a delivered implementation with local evidence or to a linked delivery issue, and records dispositions for cross-family, domain-only and unapproved operations.
Everything here is a synthetic exercise: no live source, real recipient, real personal data, external sending, production access or spending is involved, and no named service-owner accountability is conferred.

## Recorded scope

The private working inventory records 5 operations under this family's two delivery roles: periodic operational reporting (3) and scoped aggregate analytics (2).
All five carry the destination class *proposed* and a recorded evidence gap; none is retired.
Four further recorded operations link to this family's open delivery issue [#128](https://github.com/TOAOsanjay/Manage-Next/issues/128) but belong to other families' roles; they are listed under dispositions rather than reconciled as this family's delivery.
The row-level reconciliation with the inventory's operation identifiers stays private; the prose below links each operation publicly.
Destinations are provisional classifications from the inventory, not approved operational ownership.
"Delivered" means a synthetic capability with local tests, never approved live behavior.
The family's delivery issues are the periodic operational report ([#71](https://github.com/TOAOsanjay/Manage-Next/issues/71)), scoped aggregate analytics ([#111](https://github.com/TOAOsanjay/Manage-Next/issues/111)), audience and visit analytics ([#154](https://github.com/TOAOsanjay/Manage-Next/issues/154)) and the reporting/delivery adapter connection ([#128](https://github.com/TOAOsanjay/Manage-Next/issues/128)).

## Periodic operational reports from approved producers

Reproducing the latest fully closed UTC period from synthetic operation records, disclosing the calculation source by name, counting totals and failures only under complete validated coverage, distinguishing a known zero from missing, incomplete or failed data, gating scheduled runs to exact period boundaries so a boundary run cannot silently repeat, and refusing an unfinished period are delivered in `reports.py` over the producer contract in `reporting.py` ([#71](https://github.com/TOAOsanjay/Manage-Next/issues/71)), witnessed by `tests/test_reports.py` and `tests/test_reporting_family.py` in two independent solutions (Workshop daily, Library weekly).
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
The boundary is therefore defined; the adapter connection that would exercise it against a live producer stays open in [#128](https://github.com/TOAOsanjay/Manage-Next/issues/128).

## Scoped analytics over operation records

Inspecting the last closed period as of a chosen UTC date, and the daily trend inside it, is delivered in `analytics.py` over the same producer contract ([#111](https://github.com/TOAOsanjay/Manage-Next/issues/111)), witnessed by `tests/test_analytics.py` and `tests/test_reporting_family.py`.
Authorization precedes aggregation: a foreign or absent identity is refused with `403` before any export or aggregate source is opened, a non-`GET` gets `405` with `Allow: GET`, and unknown or repeated selection parameters, a coerced threshold and a future date are `400`.
The disclosure rule is the family's privacy core: a positive daily success or failure count below the configured minimum hides both cells for that day **and** the period totals, so neither the small cell nor its complement can be recovered from the markup.
Thresholds are explicit per solution, there is no default, and a missing, boolean, zero or string threshold is refused at configuration time rather than coerced.
Readers cannot change thresholds, choose overlapping windows or request individual records.
Missing, partially covering and invalid exports are named states with no counts — `503` for missing and failed, never an empty page and never a zero.

## Scoped audience and visit analytics

Inspecting distinct audience members and external visits is delivered in `analytics.py` with `audience_analytics.py` ([#111](https://github.com/TOAOsanjay/Manage-Next/issues/111), [#154](https://github.com/TOAOsanjay/Manage-Next/issues/154)), witnessed by the same tests.
Both metrics come from separate solution-local synthetic exports, each bound to the solution's own name as its scope and to its own metric name, and each counted apart from the operation-record trend: a person can visit more than once, so the visit export also carries a distinct-contributor count and repeat visits cannot lift a small group above the threshold.
A foreign scope, a wrong metric, a wrong period end, a missing or extra field, a boolean count, an inconsistent count/contributor pair, an unreadable file or a path resolving outside the solution is a named failure — never data and never zero.
A period the export does not carry is *incomplete*, distinguished from *failed*.
Retention is measured from the current UTC date rather than the chosen date, and an expired period reads no source at all.
One metric's failure never hides the other, and a complete zero publishes as `0`.
The thresholds and retention in the examples are synthetic-test values only, never production defaults.

## Rust parity port (this reconciliation's implementation evidence)

Both halves of the family are ported to Rust as isolated addons on the stable core, one binary per addon so an update or a crash in one never touches the other or the core:

- **`addon-reports`** (`rust/crates/addon-reports/`, binary `mn-reports`) carries the periodic report and the delivery adapter: pure typed core (strict date and coverage validation, confined solution paths, fail-closed producer reads) plus the CLI and Unix-socket delivery adapters, least-privilege and synchronous — no HTTP surface, no async runtime, no network stack.
- **`addon-analytics`** (`rust/crates/addon-analytics/`, binary `mn-analytics`) carries the scoped analytics page: pure typed cores for the producer contract, the aggregate release policy and the request/render pipeline — no filesystem, no clock, no sockets — plus the parity launcher and the hosted adapter the core spawns.

The unchanged judge passes against both. `MN_BACKEND=rust python3 tests/harness.py discover -s tests -p test_reports.py` runs `tests/test_reports.py` **unmodified** through the additive harness command map (`CLI_BLOCKS`), and `MN_BACKEND=rust python3 tests/harness.py discover -s tests -p test_analytics.py` runs `tests/test_analytics.py` **unmodified** against a spawned hosted `mn-analytics` that the harness drives as the core would: per-spawn host token, client identity headers stripped, gateway identity injected, and an absent identity left absent so the block's own `403` is what the judge sees.
`cargo test` covers both pure cores (period math, validation, confinement, delivery wire format, aggregate release policy, small-group withholding, manifests), and `rust/crates/addon-analytics/tests/parity.rs` compares 77 committed fixtures generated by the real Python `analytics.create_app` — status, content type and exact body bytes.
The shared core changed only additively: a named-catalog loader and a block-catalog merge, a generalized solution-configuration loader, a strict calendar-date primitive, a shared page-link grammar and an exported path-resolution helper in `mn-core`, plus a shared launcher scaffold and an optional-identity hosted authenticator in `mn-addon`.
This is a parity port, not a cutover: `reports.py` and `analytics.py` stay the default backend until the design's cutover gates are met.

## Dispositions

- **Not delivered, split out by this reconciliation.** Automatic catch-up of missed reporting boundaries is recorded in [#235](https://github.com/TOAOsanjay/Manage-Next/issues/235): the delivered command re-runs one named period with `--as-of` and never catches up on its own, so a scheduler that missed several boundaries produces one report and leaves no record of what was skipped. Expiring synthetic aggregate sources past retention is recorded in [#236](https://github.com/TOAOsanjay/Manage-Next/issues/236): the delivered retention window is a read limit, not deletion, and enabling deletion needs an approved retention policy first.
- **Approval-gated automation and disclosure policy.** Live producers and live delivery are domain-only and unapproved; delivery stays disabled until explicitly approved and configured, and no external provider is authorized by anything in this record. The blocks enforce a configured minimum group size and retention window, but who approved that threshold, for which counting unit and when, is a domain-policy decision: no approval record exists, and mapping that control to a named owner and its evidence is [#42](https://github.com/TOAOsanjay/Manage-Next/issues/42).
- **Cross-family rows.** Four recorded operations link to [#128](https://github.com/TOAOsanjay/Manage-Next/issues/128) but belong to other families' roles: participation statistics inspection and the participation telemetry boundary (the latter also [#138](https://github.com/TOAOsanjay/Manage-Next/issues/138)), and service-level and service-timeline sampling (both also [#41](https://github.com/TOAOsanjay/Manage-Next/issues/41)). Operations whose exports feed a report (audit events, catalog operations, incident and signal records) are reconciled in their own family records; this family consumes only the published export contract.
- **Neighbouring reporting that is not this family's.** Financial and tax-preparation reporting, ledger period closing and scoped financial exports belong to the [finance family](finance-family.md); audit event export belongs to [#46](https://github.com/TOAOsanjay/Manage-Next/issues/46); backup and recovery reporting belongs to its own blocks; cross-solution governance aggregation is the design's later governance layer under [#36](https://github.com/TOAOsanjay/Manage-Next/issues/36). None of them is delivered here.
- **External messaging adapters.** Unapproved; tracked under the communication family ([#81](https://github.com/TOAOsanjay/Manage-Next/issues/81), [#165](https://github.com/TOAOsanjay/Manage-Next/issues/165)).
- **Personal checklist state.** Boundary defined above; implementation stays with the notification inbox ([#101](https://github.com/TOAOsanjay/Manage-Next/issues/101)) under the monitoring family record.
- **Retired operations.** The two operations retired by the [decision in #61](https://github.com/TOAOsanjay/Manage-Next/issues/61) belong to delegated access, not to this family; no reporting or analytics operation is retired, and nothing here re-enables a retired operation.
- **Accountability.** No dated acceptance record in which a named service owner accepts accountability exists for any operation in this family. That evidence remains open in [#41](https://github.com/TOAOsanjay/Manage-Next/issues/41) and [#42](https://github.com/TOAOsanjay/Manage-Next/issues/42); this record does not substitute for it.

## Acceptance path proven locally

`tests/test_reporting_family.py` runs the family acceptance path end to end with synthetic records in two independent temporary solutions — Workshop Floor in English on a three-day calendar with a threshold of three, and Stadsbibliotheek in Dutch on a seven-day calendar with a threshold of five. Nothing is shared between them: separate directories, names, scopes, reader grants, exports, aggregate sources, thresholds and retention windows.

- **A report reproduced from synthetic records.** The command prints the period boundaries derived from the solution's own anchor, names the export it calculated from, and reports 13 operations of which 3 failed; the analytics page for the same period reports the same totals and the same daily rows, in the page's own language. A known zero stays a zero, and a day without records is published as `0`.
- **Independent schedules.** A three-day solution skips the day before its boundary and reports on it; a seven-day solution skips and reports on its own dates. A skip is exit `0` on stdout; no closed period is exit `2` on stderr.
- **Fail-closed twins.** Partial coverage, a missing export, an unreadable export and a record outside the declared coverage each produce a named state and no counts, in both blocks and both languages.
- **A small group stays unrecoverable.** Five different success/failure splits that each keep one nonzero count below the threshold render byte-identical pages, with the day's cells and the period totals withheld; the second solution's higher threshold withholds four failures and publishes five.
- **Scoped aggregates.** A foreign-scope aggregate export is a source failure, an expired retention window reads nothing and says so twice on the page, and one metric's failure leaves the other visible.
- **Denial twins.** A foreign identity and no identity at all are both refused with `403` before any source is opened, a forged client identity header never becomes the identity, and the report command denies the real local account when the reader grant names somebody else — without rendering or delivering anything.
- **Delivery opt-in.** With no socket configured, `--deliver` reports disabled and fails; with a socket but no flag, it is a preview and sends nothing; with both, one report is acknowledged and the payload is asserted field by field; a refusal fails the run; and a socket symlinked outside the solution is never contacted.
- **Language parity.** Both languages carry the same facts, and the language switch keeps the selected date.

Run from the project root; no package installation, network access or virtual machine is needed:

```sh
(cd rust && cargo build && cargo test --workspace)
python3 -m unittest discover -s tests -p test_reporting_family.py -v
MN_BACKEND=rust python3 tests/harness.py discover -s tests -p test_reporting_family.py -v
MN_BACKEND=rust python3 tests/harness.py discover -s tests -p test_reports.py -v
MN_BACKEND=rust python3 tests/harness.py discover -s tests -p test_analytics.py -v
```

The block contracts themselves are documented in [operational reports and trends](operational-reports.md).

## Remaining delivery

The independently deliverable operations stay split into linked issues; this record does not bundle them:

- [#128](https://github.com/TOAOsanjay/Manage-Next/issues/128): approved reporting producers, an optional messaging adapter and duplicate-send handling against a live boundary.
- [#235](https://github.com/TOAOsanjay/Manage-Next/issues/235): bounded automatic catch-up of missed reporting periods, found missing by this reconciliation.
- [#236](https://github.com/TOAOsanjay/Manage-Next/issues/236): retention enforced by expiry rather than by a read limit, found missing by this reconciliation.

## Limits

This is a static reconciliation of recorded operations, not a trace of every operation that exists; the inventory is incomplete and unrecorded operations may remain.
Delivered capabilities are synthetic and locally tested, not deployed behavior: no analytics service was contacted, no report left the machine except to a temporary local test socket, and no aggregate export was collected from anywhere.
The retention window limits reads; it does not delete anything.
The report command keeps no delivery history, so a receiver cannot prove what was sent and when, and a missing acknowledgment does not prove non-receipt.
Static inspection and local tests do not prove deployed behavior, permissions or recovery.
No real recipient, contact address, external sending, production access or spending is involved, and no named ownership or policy approval is established by this record.
A closed delivery issue remains a link to a delivered synthetic capability, never acceptance or approved live behavior.
The aggregate counts in [operation-inventory.md](operation-inventory.md) are unchanged.
