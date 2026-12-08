# Security policy, risk and audit family

[Nederlands](security-family.nl.md)

This record reconciles the security-policy, risk and audit family ([issue #23](https://github.com/TOAOsanjay/Manage-Next/issues/23)) against the [operation inventory](operation-inventory.md), not against a menu. It links every recorded in-scope operation to a delivered implementation with local evidence or to a linked delivery issue, and records dispositions for shared, domain-only and retired operations. Everything here is a synthetic exercise: no live system, real credential, customer data or spending is involved, and no named service-owner accountability is conferred.

## Recorded scope

The private working inventory records 34 operations under this family's five delivery roles: audit block (6), secrets management (10, including two certificate-custody operations shared with the domain lifecycle), emergency access (3), risk register (8) and security governance (7). The row-level reconciliation with the inventory's operation identifiers stays private; the prose below links each operation publicly. Destinations are provisional classifications from the inventory, not approved operational ownership. "Delivered" means a synthetic capability with local tests, never approved live behavior.

### Audit block

Filtering and paging audit events, expanding grouped action detail, and reading filtered summaries with sampled source estimates are delivered in `auditlog.py` ([#47](https://github.com/TOAOsanjay/Manage-Next/issues/47)), witnessed by `tests/test_auditlog.py` and `tests/test_security_family.py`. Producer coverage for those three read operations is delivered as the isolated Rust addon `audit-producers` (`rust/crates/addon-audit-producers`, [#127](https://github.com/TOAOsanjay/Manage-Next/issues/127)): it connects approved synthetic producers under a named audit owner and per-producer contract and decision references, projects every event to exactly `time`, `actor`, `action`, `outcome` plus a server-assigned `source`, discloses sampled estimates and connect-time retention boundaries per source, and answers any unavailable source with `503` instead of a partial list. It has no Python module, leaves `auditlog.py` unchanged, and is witnessed by `tests/test_audit_producers.py` plus its own `cargo test` suite. Confirming and exporting a filtered selection is not delivered and stays split into [#46](https://github.com/TOAOsanjay/Manage-Next/issues/46). Previewing or expiring selected machine events after archival, and expiring eligible audit records under an approved policy, are not delivered and stay split into [#50](https://github.com/TOAOsanjay/Manage-Next/issues/50).

### Secrets management

Inspecting masked secret metadata, creating a secret, rotating a secret, revoking a version and reporting a compromise are not delivered; they stay split into [#55](https://github.com/TOAOsanjay/Manage-Next/issues/55). Importing an existing secret into an approved store additionally requires a migration authority that is not approved; it stays in #55 with that explicit precondition. Reporting secret-management health metadata and submitting a scoped machine secret inventory require approved machine identities and stay in #55; the health-metadata observation also needs the connector approval in [#155](https://github.com/TOAOsanjay/Manage-Next/issues/155). Creating a certificate-provider account key when absent and storing a validated certificate and key split their custody contract (#55) from the domain lifecycle flow ([#90](https://github.com/TOAOsanjay/Manage-Next/issues/90)); neither is delivered.

### Emergency access

Inspecting emergency access and the sealed state, requesting time-limited emergency access, and recovering a sealed service are not delivered; they stay split into [#56](https://github.com/TOAOsanjay/Manage-Next/issues/56), which requires approved control ownership and recovery policy before activation.

### Risk register

Inspecting the register and risk details, creating a risk, editing details, linking and unlinking evidence references, reassessing with a review date, and recording time-bounded acceptance are delivered in `risks.py` ([#91](https://github.com/TOAOsanjay/Manage-Next/issues/91)), witnessed by `tests/test_risks.py` and `tests/test_security_family.py`. Links are bounded evidence references to configured solution-local sources; the supplier register (`suppliers.py`) traces supplier-to-risk references. Formal reassessment and acceptance authority remains with [#41](https://github.com/TOAOsanjay/Manage-Next/issues/41) and [#42](https://github.com/TOAOsanjay/Manage-Next/issues/42); the register records an operator-supplied decision reference, never the approval itself. Closing or reopening a risk was not in #91's delivered scope; this reconciliation found the gap and split it into [#206](https://github.com/TOAOsanjay/Manage-Next/issues/206).

### Security governance

Inspecting disclosure policy and custody evidence, updating the desired policy, initiating recipient verification, decrypting an authorized protected report, renewing a verified public artifact, and reading a signed public artifact are delivered in `disclosure.py` ([#112](https://github.com/TOAOsanjay/Manage-Next/issues/112)), witnessed by `tests/test_disclosure.py`; the same acceptance file also judges the Rust addon `rust/crates/addon-disclosure` through the harness adapter (`MN_BACKEND=rust`). Saving a desired policy neither publishes it nor verifies custody; custody activation requires the control owner's typed confirmation and fresh passphrase, and the custody and publication approval itself remains a domain-only step. Inspecting security posture and findings belongs to the security governance family ([#42](https://github.com/TOAOsanjay/Manage-Next/issues/42)), not to this family's delivery.

## Dispositions

- **Shared operations.** The two certificate-custody operations split their custody contract (#55) from the domain lifecycle flow (#90); neither issue duplicates the other's work. Secret health-metadata reporting also needs the observation-connector approval in #155.
- **Domain-only approval steps.** Migration authority for secret import (#55), emergency control ownership and recovery policy (#56), disclosure custody and publication approval (#112), audit retention policy with legal holds (#50), risk closure policy (#206) and formal risk acceptance authority (#41, #42) are approval steps outside the synthetic blocks. A delivered synthetic capability is never that approval.
- **Adjacent operations owned elsewhere.** Security posture and findings inspection belongs to #42. Removing expired audit source metadata is audit-adjacent but owned by the data lifecycle family ([#114](https://github.com/TOAOsanjay/Manage-Next/issues/114)). Reading public policy and accessibility disclosures belongs to [#141](https://github.com/TOAOsanjay/Manage-Next/issues/141). The remaining retention operations (analytics, communications, finance, personal exports, device restrictions, feedback) belong to their own families (#114, [#51](https://github.com/TOAOsanjay/Manage-Next/issues/51), [#65](https://github.com/TOAOsanjay/Manage-Next/issues/65), [#102](https://github.com/TOAOsanjay/Manage-Next/issues/102)) and are not reconciled here.
- **Retired operations.** Opening a scoped operator context and entering a delegated user context are retired by the [decision in #61](https://github.com/TOAOsanjay/Manage-Next/issues/61) and must never be implemented or enabled; this family's least-privilege proof contains no impersonation. The legacy sign-in retirements proposed in [#130](https://github.com/TOAOsanjay/Manage-Next/issues/130) are proposals, not approved retirements.
- **Accountability.** No dated acceptance record in which a named service owner accepts accountability exists for any operation. That evidence remains open in #41 and #42; this record does not substitute for it.

## Acceptance path proven locally

`tests/test_security_family.py` runs the family acceptance path end to end with synthetic identities in two independent solution configurations (distinct directories, scopes and grant lists), reusing the delivered blocks without a second policy engine:

- **Least privilege.** Exact-name grants at both layers: an audit reader reads, an unlisted identity receives `403` (and `401` without sign-in), an empty `readers` array grants nobody, and a listed reader can only use `GET`. On the register, a reader is not an editor or acceptor; a read grant in one solution grants nothing in the other, and a workshop identity is refused on the library app and CLI.
- **Secret redaction.** Acceptance passphrases are stored only as salted scrypt verifiers and appear in no journal, CLI output, terminal transcript, audit page or API response. The audit API projects exactly `time`, `actor`, `action` and `outcome`, never the journal's scope, risk or decision data. Evidence URLs with embedded credentials are refused as unavailable and never displayed.
- **Audit visibility.** The risk journal is served through the audit viewer as a snapshot: risk decisions appear as events with their actor, filterable by outcome, groupable by action and counted across the whole selection. The failed-attempt filter stays inside each solution's own snapshot.
- **Producer coverage.** The audit producers addon connects independent synthetic producers into one scoped view: an unlisted identity receives `403`, unrelated producer fields never appear in the page or API, each row carries its server-assigned source, per-source estimates stay separate, retention-boundary exclusions are disclosed, a foreign or stale group key answers `409`/`404`, and an unavailable source answers `503`, in both languages. Activation requires the named audit owner and the per-producer contract and decision references; without them the launcher refuses the configuration before any credential prompt.
- **Fresh authentication and language parity.** Acceptance requires the typed confirmation word and the passphrase in a real terminal, in English (`ACCEPT`) and Dutch (`ACCEPTEREN`); a wrong passphrase or a missing terminal leaves the journal unchanged. Denials, summaries and page labels are asserted in both languages.

Run from the project root with Python 3; no package installation or network access is needed. The producer acceptance additionally needs the local Rust addon build shown in its command block:

```sh
python3 -m unittest discover -s tests -p test_security_family.py -v
python3 -m unittest discover -s tests -p test_auditlog.py -v
python3 -m unittest discover -s tests -p test_risks.py -v
( cd rust && cargo build -p addon-audit-producers && cargo test -p addon-audit-producers )
python3 -m unittest discover -s tests -p test_audit_producers.py -v
python3 -m unittest discover -s tests -p test_disclosure.py -v
```

The disclosure suite also runs against the Rust backend after `(cd rust && cargo build --workspace)`:

```sh
MN_BACKEND=rust python3 tests/harness.py discover -s tests -p test_disclosure.py -v
```

The block contracts themselves are documented in [audit-log.md](audit-log.md), [risk-register.md](risk-register.md) and [vulnerability-disclosure.md](vulnerability-disclosure.md).

## Remaining delivery

The independently deliverable operations stay split into linked issues; this record does not bundle them:

- [#46](https://github.com/TOAOsanjay/Manage-Next/issues/46): bounded audit exports with confirmation, fresh authentication and masking.
- [#50](https://github.com/TOAOsanjay/Manage-Next/issues/50): configurable audit retention with holds, preview and verified archive.
- [#55](https://github.com/TOAOsanjay/Manage-Next/issues/55): secret metadata and lifecycle without exposing values.
- [#56](https://github.com/TOAOsanjay/Manage-Next/issues/56): controlled emergency access and sealed-service recovery.
- [#206](https://github.com/TOAOsanjay/Manage-Next/issues/206): risk closure and reopening, found missing by this reconciliation.

## Limits

This is a static reconciliation of recorded operations, not a trace of every operation that exists; the inventory is incomplete and unrecorded operations may remain. Delivered capabilities are synthetic and locally tested, not deployed behavior. The risk journal is not tamper-proof. The producer addon's revision makes source changes visible but is not tamper-proof storage; its retention boundary comes from the approved producer contract and is not the retention policy of #50. No production access, real identity, secret value or spending was used, and no named ownership or policy approval is established by this record. The aggregate counts in [operation-inventory.md](operation-inventory.md) are unchanged.
