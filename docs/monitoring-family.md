# Monitoring and incidents family

[Nederlands](monitoring-family.nl.md)

This record reconciles the monitoring and incidents family ([issue #22](https://github.com/TOAOsanjay/Manage-Next/issues/22)) against the [operation inventory](operation-inventory.md), not against a menu.
It links every recorded in-scope operation to a delivered implementation with local evidence or to a linked delivery issue, and records dispositions for shared, domain-only and unapproved operations.
Everything here is a synthetic exercise: no live monitoring, real credential, customer data or spending is involved, and no named service-owner accountability is conferred.

## Recorded scope

The private working inventory records 39 operations under this family's three delivery roles: monitoring (22, including the alert register row), incident response (12) and service communications (5).
The row-level reconciliation with the inventory's operation identifiers stays private; the prose below links each operation publicly.
Destinations are provisional classifications from the inventory, not approved operational ownership.
"Delivered" means a synthetic capability with local tests, never approved live behavior.

### Alert and observation sources

Inspecting alerts, silences and source freshness is delivered in `alerts.py` ([#84](https://github.com/TOAOsanjay/Manage-Next/issues/84), connected to the scoped monitoring observation adapter in [#117](https://github.com/TOAOsanjay/Manage-Next/issues/117)), witnessed by `tests/test_alerts.py` and `tests/test_monitoring_family.py`.
The register reads an approved observation from disk and never polls a monitoring service; a firing alert links to an incident only through the solution's own manifest.
Recording aggregated source failures is a machine-producer operation that needs the connector approval tracked in [#155](https://github.com/TOAOsanjay/Manage-Next/issues/155); it is not delivered.
Submitting a minimized client-error signal is not delivered and stays split into [#147](https://github.com/TOAOsanjay/Manage-Next/issues/147), which requires an approved privacy and retention policy before activation.
Temporarily hiding and restoring a local finding belong to the finding-visibility clarification in [#151](https://github.com/TOAOsanjay/Manage-Next/issues/151) under security governance; they are not delivered here.

### Incident response

Inspecting the incident list and detail, creating an incident, recording notes, taking the explicit acknowledge, investigate and resolve transitions, flagging a potential breach, inspecting affected parties and draft notices, and sending an authorized notice to local receivers are delivered in `incident_register.py`, `incidents.py` and `incident_receiver.py` ([#70](https://github.com/TOAOsanjay/Manage-Next/issues/70)), witnessed by `tests/test_incident_register.py` and `tests/test_monitoring_family.py`.
Delivery is local only: reviewed bilingual copy goes to Unix-socket outboxes with idempotency keys, and a lost acknowledgment stays retryable without duplicates.
Deriving incident candidates from operational signals and publishing a proposed incident to the register were outside #70's delivered acceptance; this reconciliation split them into [#216](https://github.com/TOAOsanjay/Manage-Next/issues/216) with a mandatory human decision in front of the register.
Assigning and escalating operational cases is domain-only: assignment authority, escalation deadlines and named service ownership are unapproved and tracked under [service operations](https://github.com/TOAOsanjay/Manage-Next/issues/41).
Ingesting incident-agent notes is a machine-producer operation gated by the same connector approval as source-failure recording ([#155](https://github.com/TOAOsanjay/Manage-Next/issues/155)); it is not delivered.
Acknowledging an incident through a scoped link mutated state on a plain visit in the recorded source; that behavior is unapproved and must never be implemented - the delivered register requires an authenticated, token-bound POST, and opening a link or preview acknowledges nothing.

### Operational signals and notifications

Inspecting signals with their patterns and expiry, and explicitly acknowledging a current signal, are delivered in `signal_register.py` ([#105](https://github.com/TOAOsanjay/Manage-Next/issues/105)), witnessed by `tests/test_signal_register.py` and `tests/test_monitoring_family.py`.
Acknowledgment writes to its own journal and changes no notification, incident or monitoring source; stale, unknown or missing sources and expired signals refuse the write.
Inspecting notifications and marking them read individually or in bulk are delivered per account in `notifications.py` ([#101](https://github.com/TOAOsanjay/Manage-Next/issues/101)), witnessed by `tests/test_notifications.py` and the cross-solution denial sweep in `tests/test_monitoring_family.py`.

### Public service status

Inspecting drafts and published notices, publishing an approved notice, suppressing a proposal and withdrawing a publication are delivered in `service_status.py` ([#121](https://github.com/TOAOsanjay/Manage-Next/issues/121)), witnessed by `tests/test_service_status.py` and `tests/test_monitoring_family.py`.
Creating a notice has a deliberate delivered shape: notices are prepared as proposals in the solution's own source file, and the governed publication decision - with confirmation and fresh authentication - is what brings a notice into the public view; internal incident reasons never render.
Changing a published notice's phase and appending an approved update to it were outside #121's delivered acceptance; this reconciliation split them into [#217](https://github.com/TOAOsanjay/Manage-Next/issues/217).
Reading an approved machine-facing status snapshot and reading the redacted automatic public health feed are not delivered; both stay split into [#184](https://github.com/TOAOsanjay/Manage-Next/issues/184), which requires an approved distribution and disclosure policy before activation.
Inspecting health and source availability as an operational aggregate belongs to [service operations](https://github.com/TOAOsanjay/Manage-Next/issues/41); the synthetic per-service health inspection shipped in the [service catalog](service-catalog.md) ([#78](https://github.com/TOAOsanjay/Manage-Next/issues/78)) is its delivered neighbor, not this family's aggregate.

### Maintenance windows

Creating a window, recording reported progress and cancelling a window are delivered in `maintenance_windows.py` ([#171](https://github.com/TOAOsanjay/Manage-Next/issues/171)), witnessed by `tests/test_maintenance_windows.py`.
None of these actions authorizes or performs maintenance, and a window never publishes itself: public copy needs a separate decision in the status workflow above.

### Status subscriptions

Requesting, confirming and withdrawing a status-update subscription, dispatching eligible notifications and expiring old subscription records are not delivered; all five operations stay split into [#158](https://github.com/TOAOsanjay/Manage-Next/issues/158), which requires an approved consent, delivery and retention policy before activation.

## Dispositions

- **Approval-gated automation.** Assignment and escalation authority (domain-only, [#41](https://github.com/TOAOsanjay/Manage-Next/issues/41)) and machine-producer ingestion of source failures and agent notes ([#155](https://github.com/TOAOsanjay/Manage-Next/issues/155)) are approval steps outside the synthetic blocks. A delivered synthetic capability is never that approval.
- **Unapproved mutation semantics.** Acknowledging an incident by visiting a scoped link mutated state on GET in the recorded source and is explicitly unapproved; the delivered authenticated POST acknowledgment is the approved form, and the link variant must never be implemented.
- **Delivered-shape difference.** Public-status creation is delivered as proposal preparation plus a governed publication decision instead of an in-app create form; this keeps incident metadata out of the renderer and the journal's public copy explicit.
- **Cross-family rows.** Local finding visibility belongs to [#151](https://github.com/TOAOsanjay/Manage-Next/issues/151) (security governance), operational health aggregation to [#41](https://github.com/TOAOsanjay/Manage-Next/issues/41) (service operations), and connector approval to [#155](https://github.com/TOAOsanjay/Manage-Next/issues/155) (service catalog and resources). They are recorded here with their owners, not reconciled as this family's delivery.
- **Retired operations.** The two operations retired by the [decision in #61](https://github.com/TOAOsanjay/Manage-Next/issues/61) belong to access control, not to this family; no monitoring or incidents operation is retired, and nothing here re-enables a retired operation.
- **Accountability.** No dated acceptance record in which a named service owner accepts accountability exists for any operation. That evidence remains open in [#41](https://github.com/TOAOsanjay/Manage-Next/issues/41) and [#42](https://github.com/TOAOsanjay/Manage-Next/issues/42); this record does not substitute for it.

## Acceptance path proven locally

`tests/test_monitoring_family.py` runs the family acceptance path end to end with synthetic data in two independent solution configurations (distinct directories, scopes, identities and grant lists), reusing the delivered blocks without a second monitoring store:

- **Breach to resolution.** A fresh monitoring observation puts an approved service-level check into alerting; the alert register reports the firing alert and links the incident while raw feed metadata stays hidden. The matching operational signal is acknowledged explicitly. A responder creates the incident, acknowledges it, investigates, flags the potential breach and resolves it, each step an audited transition. A bilingual resolution notice is drafted, reviewed against a fresh affected-party source and delivered into both local receiver outboxes, with the per-party outcomes summarized on the page. The recovered observation empties the register - and empty is explicitly not health. The publisher then approves the public bulletin with confirmation and a fresh password; the internal reason never renders, and withdrawal removes both translations.
- **Fail-closed twins.** A stale observation reports the last evidence instead of current state; a missing feed, signal source or affected-party source is unavailable with `503`, never empty-as-healthy; a duplicated approved check makes the whole register unavailable; an expired signal stays visible but refuses acknowledgment; a stale audience source blocks review and send with `409`.
- **Denial twins.** Every grant has its refusal: foreign identities are denied on all five blocks in both directions, missing credentials stop at the gateway with `401`, a token from one solution is worthless on the other, foreign-scope journals and feeds surface as unavailable rather than as data, and reading a block grants no mutation - a plain reader gets no forms and a `403` on a replayed action form.
- **Language parity.** Workshop exercises the full chain in English and Library in Dutch: state words, refusals, delivery summaries and both notice translations are asserted in each language.

Run from the project root with Python 3; no package installation, network access or virtual machine is needed:

```sh
python3 -m unittest discover -s tests -p test_monitoring_family.py -v
```

The block contracts themselves are documented in [alert-register.md](alert-register.md), [incident-register.md](incident-register.md), [operational-signals.md](operational-signals.md), [notification-inbox.md](notification-inbox.md), [service-status.md](service-status.md) and [maintenance-windows.md](maintenance-windows.md).

## Remaining delivery

The independently deliverable operations stay split into linked issues; this record does not bundle them:

- [#147](https://github.com/TOAOsanjay/Manage-Next/issues/147): protected client failure reporting with an approved privacy policy.
- [#158](https://github.com/TOAOsanjay/Manage-Next/issues/158): consent-gated status-update subscriptions with dispatch and expiry.
- [#184](https://github.com/TOAOsanjay/Manage-Next/issues/184): safe distribution of approved status snapshots and the redacted public health feed.
- [#216](https://github.com/TOAOsanjay/Manage-Next/issues/216): reviewed incident candidates derived from operational signals, found missing by this reconciliation.
- [#217](https://github.com/TOAOsanjay/Manage-Next/issues/217): phase changes and appended updates for published notices, found missing by this reconciliation.

## Limits

This is a static reconciliation of recorded operations, not a trace of every operation that exists; the inventory is incomplete and unrecorded operations may remain.
Delivered capabilities are synthetic and locally tested, not deployed behavior; no monitoring service was contacted and no message left the machine.
The incident and signal journals are not tamper-proof.
No production access, real identity or spending was used, and no named ownership or policy approval is established by this record.
The aggregate counts in [operation-inventory.md](operation-inventory.md) are unchanged.
