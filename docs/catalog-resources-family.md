# Service catalog and resources family

[Nederlands](catalog-resources-family.nl.md)

This record reconciles the service catalog and resources family ([issue #21](https://github.com/TOAOsanjay/Manage-Next/issues/21)) against the [operation inventory](operation-inventory.md), not against a menu.
It links every recorded in-scope operation to a delivered implementation with local evidence or to a linked delivery issue, and records dispositions for shared, domain-only and unapproved operations.
Everything here is a synthetic exercise: no live platform, real credential, customer data, source account or spending is involved, and no named service-owner accountability is conferred.

## Recorded scope

The private working inventory records 50 operations under this family's seven delivery roles: service catalog (2), resource inspection (17), resource inventory (3), storage access (4), storage policy (10), capacity policy (4) and capacity execution (10).
The row-level reconciliation with the inventory's operation identifiers stays private; the prose below links each operation publicly.
Destinations are provisional classifications from the inventory, not approved operational ownership.
"Delivered" means a synthetic capability with local tests, never approved live behavior.

The two delivered read paths now run on both backends: the Python blocks `service_catalog.py` and `resources.py`, and isolated Rust addons `mn-service-catalog` and `mn-resources` (crate `addon-catalog-resources`) on the merged Phase-1 core. The port moves the implementation, not the approval status; the same tests witness both.

### Service catalog

Inspecting management-service health and opening an approved management service are delivered in `service_catalog.py` and the `mn-service-catalog` addon ([#78](https://github.com/TOAOsanjay/Manage-Next/issues/78)), witnessed by `tests/test_service_catalog.py` and `tests/test_catalog_resources_family.py`.
The catalog reads the last health value from the solution's own synthetic observation source and never contacts a service; **Unknown** means no usable observation, not an outage.
Opening is a governed handoff, not a proxy: a service-bound confirmation form posts to the catalog only, requires an explicit confirmation and a re-entered catalog password verified request-locally, and on success returns a `303` to the exact approved loopback destination without forwarding the form or granting a destination session.
Every open decision by a solution reader is recorded in a sibling journal (time, actor, `catalog.open:<service>`, success/failed) that never holds credentials or destination URLs; an unavailable or invalid journal blocks the open. Destinations are confined to `http://127.0.0.1:<port>/` with plain path segments — no hostnames, user info, queries, fragments or encoded paths.

### Resource inspection and observation

Inspecting filtered resource lists and resource details are delivered in `resources.py` and the `mn-resources` addon ([#77](https://github.com/TOAOsanjay/Manage-Next/issues/77), observation adapters in [#115](https://github.com/TOAOsanjay/Manage-Next/issues/115)), witnessed by `tests/test_resources.py` and `tests/test_catalog_resources_family.py`.
The block reads a solution-scoped synthetic inventory (never a live platform) and projects only explicitly approved fields; only resource IDs listed in the solution manifest are visible, and a foreign or unknown ID receives the same honest `404`.

Four further operations are delivered in an approved minimized form that is deliberately not the recorded source's shape:

- Inspecting resource metrics is delivered as approved whole-percentage CPU and memory readings (the `metrics` observation category), which is the family's capacity view; raw metric series are not returned.
- Inspecting diagnostic logs is delivered as approved diagnostic **codes** (`probe_failed`, `capacity_low`, `dependency_unavailable`, `restart_observed`, `ready`), never raw logs or free text.
- Inspecting resource relationships is delivered as the in-scope `depends_on` list only; foreign IDs are dropped before display.
- Inspecting the network-policy matrix is delivered as an ingress/egress `restricted`/`not_restricted` summary, not a full matrix or workload detail.

Storage inspection is partially delivered: storage-kind resources appear in the inventory list and detail with their kind, lifecycle and recorded health, but storage **usage/capacity** detail is not delivered.
Each observation carries an explicit state — absent, stale (older than 300 seconds in the scenario, values hidden), truncated (lists capped at 20 resources, relationship/diagnostic lists at three distinct values) or unavailable (a failed source, without disclosing adapter errors).

The remaining resource-inspection and resource-inventory operations are not delivered; they need an approved observation connector and stay split into [#155](https://github.com/TOAOsanjay/Manage-Next/issues/155) (with [#115](https://github.com/TOAOsanjay/Manage-Next/issues/115) for the adapter contract): firewall policy and scope, recent network denials and live streams, network flow and workload traffic, infrastructure fleet health and costs, object-inventory comparison, orphan identification, storage-cache invalidation, configuration records and relationships, capacity recommendations, feature flags, the scoped operational cockpit, and the background storage/configuration sampling jobs. Several of these are machine-producer or background operations rather than human reads.

### Storage access and storage policy

Browsing object metadata, authorizing short-lived uploads, and inspecting or deciding storage-capacity requests are not delivered; all four stay split into [#98](https://github.com/TOAOsanjay/Manage-Next/issues/98), which requires an approved solution-configured storage adapter and capacity policy before activation. Deciding a capacity request is a domain-only authority.
The ten content-storage accounting operations (inspect, request, roster, account resolution, reserve, settle, release, release-by-scope, import and synchronize) are likewise not delivered; they stay in [#98](https://github.com/TOAOsanjay/Manage-Next/issues/98) (reservation/settlement also [#132](https://github.com/TOAOsanjay/Manage-Next/issues/132), release-by-scope also [#73](https://github.com/TOAOsanjay/Manage-Next/issues/73)), each gated by an approved privacy, quota, deletion or migration policy.

### Capacity policy and capacity execution

Inspecting capacity state, pausing or resuming automatic policy, managing capacity windows and managing capacity proposals are not delivered; all four stay split into [#99](https://github.com/TOAOsanjay/Manage-Next/issues/99). The three mutating operations are domain-only: they exercise real infrastructure authority that is unapproved here.
The ten capacity-execution operations (plan, executor health, release, rejoin, data-grow, data-shrink, infrastructure-profile, traffic-profile, evacuate and restore-placement) are not delivered and are domain-only; they stay split into [#180](https://github.com/TOAOsanjay/Manage-Next/issues/180) (executor health also [#155](https://github.com/TOAOsanjay/Manage-Next/issues/155)). None may be implemented or enabled without approved infrastructure authority; this reconciliation records them, it does not authorize them.

## Dispositions

- **Approval-gated observation.** The resource-inspection and resource-inventory operations beyond the four approved observation categories are machine/connector reads gated by [#155](https://github.com/TOAOsanjay/Manage-Next/issues/155). A delivered synthetic observation is never that connector approval.
- **Domain-only authority.** Storage-capacity decisions ([#98](https://github.com/TOAOsanjay/Manage-Next/issues/98)), capacity-policy mutations ([#99](https://github.com/TOAOsanjay/Manage-Next/issues/99)) and all capacity execution ([#180](https://github.com/TOAOsanjay/Manage-Next/issues/180)) change real infrastructure or grant resources; they are recorded as domain-only and are not delivered.
- **Delivered-shape difference.** Diagnostic logs are delivered as approved codes, relationships as the in-scope dependency list, network policy as a restricted-summary, and metrics as whole percentages. These minimized forms are the approved shape; the raw source forms (logs, full topology, policy matrix, metric series) are not delivered and must not be reconstructed from the block.
- **Cross-family rows.** Operational health/source-availability aggregation and the scoped cockpit belong to [service operations](https://github.com/TOAOsanjay/Manage-Next/issues/41); fleet cost belongs to the finance family; connector approval to [#155](https://github.com/TOAOsanjay/Manage-Next/issues/155). They are recorded here with their owners, not reconciled as this family's delivery.
- **Retired operations.** No service-catalog or resources operation is retired by the [decision in #61](https://github.com/TOAOsanjay/Manage-Next/issues/61) (those two rows are access-control rows); nothing here re-enables a retired operation.
- **Accountability.** No dated acceptance record in which a named service owner accepts accountability exists for any operation. That evidence remains open in [#41](https://github.com/TOAOsanjay/Manage-Next/issues/41) and [#42](https://github.com/TOAOsanjay/Manage-Next/issues/42); this record does not substitute for it.

## Acceptance path proven locally

`tests/test_catalog_resources_family.py` runs the family's example acceptance path end to end with synthetic data in two independent solution configurations (distinct directories, scopes, identities, grants and destinations; Alpha in English, Beta in Dutch), reusing the delivered blocks without a second store, and **without any source account**:

- **Configured service, capacity, storage and transfer.** A reader lists the in-scope resources and sees the configured service and the storage volume; the service detail carries approved capacity (CPU and memory percentages) and the storage detail carries its lifecycle. The catalog index shows the configured service's reported health from the same shared observation source. An opener reviews the exact loopback destination, then authorizes the handoff with an explicit confirmation and a re-entered password, receiving a `303` to the approved destination. A separate auditor identity then reads the opening journal and sees exactly one `catalog.open:<service>` success record — never the password or the destination URL.
- **Denial twins.** Every grant has its refusal: a cross-solution identity and a missing identity are denied on both blocks (`403`, and `401` at the catalog gateway), a plain reader gets no open control and a `403` on the review page, and an auditor grant reaches neither the catalog nor the resources.
- **Fail closed.** A missing shared observation source makes the resource inventory unavailable (`503`, never empty-as-healthy) while the catalog still lists the service with **Unknown** health — an absent observation is not an outage.

Run from the project root with Python 3; no package installation, network access or virtual machine is needed:

```sh
python3 -m unittest discover -s tests -p test_catalog_resources_family.py -v
# Rust backend (the same judge, assertions unchanged):
MN_BACKEND=rust python3 tests/harness.py discover -s tests -p test_catalog_resources_family.py
```

The block contracts themselves are documented in [service-catalog.md](service-catalog.md) and [platform-resources.md](platform-resources.md); the Rust addon workspace and harness adapter in [rust-spike.md](rust-spike.md). Addon isolation (kill/update/partition/malformed-manifest) for the family is witnessed by `tests/test_addon_isolation.py`.

## Remaining delivery

The independently deliverable operations stay split into linked issues; this record does not bundle them:

- [#155](https://github.com/TOAOsanjay/Manage-Next/issues/155): approved operational observation connectors (the resource-inspection and resource-inventory reads beyond the four approved categories).
- [#98](https://github.com/TOAOsanjay/Manage-Next/issues/98): scoped storage access and storage-capacity requests, and content-storage accounting (also [#132](https://github.com/TOAOsanjay/Manage-Next/issues/132), [#73](https://github.com/TOAOsanjay/Manage-Next/issues/73)).
- [#99](https://github.com/TOAOsanjay/Manage-Next/issues/99): safe governance of capacity policy, windows and proposals.
- [#180](https://github.com/TOAOsanjay/Manage-Next/issues/180): gated capacity-change execution (domain-only infrastructure authority).

## Limits

This is a static reconciliation of recorded operations, not a trace of every operation that exists; the inventory is incomplete and unrecorded operations may remain.
Delivered capabilities are synthetic and locally tested, not deployed behavior; no platform, source account or destination service was contacted and nothing left the machine.
The opening journal is not tamper-proof.
The Rust addons are judged by the unchanged Python acceptance suite through the harness adapter; the production session gateway that supplies the request-local password verifier in a hosted cluster is later-phase work.
No production access, real identity or spending was used, and no named ownership or policy approval is established by this record.
The aggregate counts in [operation-inventory.md](operation-inventory.md) are unchanged.
