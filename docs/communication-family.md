# Communication and moderation family

[Nederlands](communication-family.nl.md)

This record reconciles the communication and moderation family ([issue #18](https://github.com/TOAOsanjay/Manage-Next/issues/18)) against the [operation inventory](operation-inventory.md), not against a menu. It links every recorded in-scope operation to a delivered implementation with local evidence or to a linked delivery issue, and records dispositions for shared, adjacent, domain-only and retired operations. Everything here is a synthetic exercise: no live system, real recipient, external sending, production access or spending is involved, and no named service-owner accountability is conferred.

## Recorded scope

The private working inventory records 325 operations under this family's fifteen delivery roles: campaigns (15), shared-content library (57), content ingestion (53), content processing (5), external engagement (7), generated content (10), legal requests (6), messaging queue and templated delivery (6), mailbox operations (28), messaging workflow (3), moderation (41), participation (48), partner ingestion (34) and publication (12). A further 36 operations owned by other families' roles link to this family's delivery issues; they are listed under dispositions. The row-level reconciliation with the inventory's operation identifiers stays private; the prose below links each operation publicly. Destinations are provisional classifications from the inventory, not approved operational ownership. "Delivered" means a synthetic capability with local tests, never approved live behavior.

### Delivery and campaigns

Previewing a campaign or referral, defining and editing its bilingual copy and audience, submitting and independently approving or rejecting it, delivering an approved revision only to recipients who requested and confirmed a short-lived code for that exact revision, recording per-recipient attempts and journal totals, reading aggregate outcomes with referral totals, distinguishing a missing, stale or invalid measurement export from a real zero, and the recipient-side subscription request, confirmation, opt-out, referral-code redemption and erasure handoff are delivered in `campaigns.py` ([#103](https://github.com/TOAOsanjay/Manage-Next/issues/103)), witnessed by `tests/test_campaigns.py` and `tests/test_communication_family.py`. Recipients are synthetic `test-` fixtures with their own local actor identities; no contact address is stored and nothing is sent externally. Rewards stay denied: approval never issues credit. Product ownership, retention and communications policy remain domain-only preconditions before any activation.

### Publication

Drafting bilingual copy, editing a draft, submitting for review, independent approval or rejection, scheduling at a future UTC time, due-gated dispatch to a local test channel with accept, refuse and fail behaviors, and inspection with both translations are delivered in `publications.py` ([#80](https://github.com/TOAOsanjay/Manage-Next/issues/80)), witnessed by `tests/test_publications.py` and `tests/test_communication_family.py`. Re-dispatching a delivered record and re-delivering the same bilingual copy on the same channel under a second ID are both refused; an early dispatch is refused; a refusal or failure is terminal and produces no receipt. Unscheduling a publication, withdrawing published copy, and configuring or inspecting external provider accounts and connectors are not delivered; they stay split into [#174](https://github.com/TOAOsanjay/Manage-Next/issues/174), whose provider boundary owns cancellation, duplicate prevention, receipts and account visibility, and which requires an approved provider and a named accountable owner before activation.

### Moderation and media review

Inspecting the review queue, protected preview bound to the exact bitmap digest, owner publication consent to one approved destination, independent approval or rejection, dispatch with a local receipt, consent withdrawal including the in-flight conflict, and the four-field audit projection without pixels or receipts are delivered in `media_review.py` ([#125](https://github.com/TOAOsanjay/Manage-Next/issues/125)), witnessed by `tests/test_media_review.py` and `tests/test_communication_family.py`. Rejected items and withdrawn consent withhold content: publication is refused. The wider recorded moderation scope — notice and restriction registers, scoped safety incidents, escalations and holds, participant content reports with device restrictions, participant message moderation, and automated moderation proposals with candidate queues and triage — is not delivered and stays split into [#65](https://github.com/TOAOsanjay/Manage-Next/issues/65); automated safety screening stays in [#189](https://github.com/TOAOsanjay/Manage-Next/issues/189); legal requests and preservation holds stay in [#66](https://github.com/TOAOsanjay/Manage-Next/issues/66). Each requires approved privacy, legal, review or response policy before activation.

### Shared-content library

The library mode of `media_review.py` with `media_library.py` ([#131](https://github.com/TOAOsanjay/Manage-Next/issues/131)) delivers scoped inspection, protected preview, byte-exact download, revocable sharing with recipient permissions, curation by archive and restore with partial bulk failure, publication decisions, and local work planning with rehearsal and reset, witnessed by `tests/test_media_review.py`. The recorded collection, curation-label, rating, offer, rename and replace, delivery-state, share-role, workbook and external-proof operations were outside that delivered scope; they are split into [#224](https://github.com/TOAOsanjay/Manage-Next/issues/224). The recorded participant collections, archives, sharing links, showcase selections, management inspections and the public inspection of approved showcase content are split into [#225](https://github.com/TOAOsanjay/Manage-Next/issues/225). Both were found by this reconciliation with only a closed delivery issue. Deleting library content stays in [#132](https://github.com/TOAOsanjay/Manage-Next/issues/132) under an approved deletion policy.

### Mailbox, queue and templated messaging

The 28 recorded mailbox operations — connecting, reconnecting and disconnecting mailboxes, inspecting folders and messages, read state, flags, moves, archiving, spam marking, deletion, rendering, attachment download, raw view, draft upload and send, folder creation, renaming, deletion and emptying, contact search, sender identity and signature, persistent filters and automatic replies — are not delivered and stay split into [#94](https://github.com/TOAOsanjay/Manage-Next/issues/94), a solution-configured mailbox adapter. Queue inspection with recovery commands, retry and release of quarantined messages, platform mailbox reconciliation and dead-letter recording stay in [#68](https://github.com/TOAOsanjay/Manage-Next/issues/68); authorized templated message delivery stays in [#165](https://github.com/TOAOsanjay/Manage-Next/issues/165), which also aggregates the cross-family notification producers (identity, jobs, domains, erasure); scoped intake provisioning and reconciliation stay in [#136](https://github.com/TOAOsanjay/Manage-Next/issues/136); purging expired message-deduplication records is a retention operation dispositioned to the data lifecycle family below. The delivered local delivery contract — `messaging.py`'s `deliver_local` to a solution-local Unix receiver that must acknowledge — is witnessed by `tests/test_communication_family.py` on the incident receiver: a duplicate same-key delivery acknowledges once and stores once, a conflicting payload under the same key is never acknowledged, and the endpoint cannot escape the solution directory.

### Participation and partner ingestion

The 48 recorded participation operations (access links and code images, sign-in proofs, invitations with capabilities, responses and settings, reminders including automated submission, participant messages, reactions, walls, invitation cards and designs, shared bulk links, satisfaction requests and responses) stay split into [#138](https://github.com/TOAOsanjay/Manage-Next/issues/138). The 34 partner-ingestion operations (device pairing and lifecycle, limited intake links and capabilities, destinations, storage and operations inspection, rentals, preparation, worker processing, disposal and rejection notices) stay in [#136](https://github.com/TOAOsanjay/Manage-Next/issues/136).

### Protected scoped content ingestion

Of the 53 recorded content-ingestion operations ([#132](https://github.com/TOAOsanjay/Manage-Next/issues/132)), the scoped ingestion core is delivered in `ingestion.py` and the isolated Rust addon `rust/crates/addon-ingestion` (binary `mn-ingestion`), witnessed by `tests/test_content_ingestion.py` on both backends and the block contract in [content-ingestion.md](content-ingestion.md): chunked uploads with resume, abort and duplicate-safe completion under per-solution roles and configured chunk/byte bounds; short-lived client pairing with expiry, server-side revocation and the local-disconnect boundary (a cleared local credential never revokes the server-side pairing); intake validation with quarantine and custodian release/disposal under confirmation and fresh authentication; watched-folder selection, destination assignment, start, pause, removal, autostart consent and restart recovery as recorded state (no watcher runs); approved external imports with unapproved-network-target refusal; and the integration activation gate that keeps optional credentials disabled until a policy reference is approved and recorded. Local finalization receipts disclose on every completion and import that a local protocol response does not prove remote retention.
The recorded local editor and plugin integration operations beyond that gate (including the plugin-installation operation shared with [#35](https://github.com/TOAOsanjay/Manage-Next/issues/35)), workbook sync, and transfer-client software with its own live credentials are not delivered: they stay domain-only pending approved adapter policy, mirroring the mailbox and partner-intake dispositions. Live uploads, real devices and network targets remain unauthorized by anything in this record.

### Generated content and image focus

The 10 generated-content operations (policy and consent inspection, sessions, budgeted requests, worker capability, receipt, cancellation and expiry, retention purge) stay in [#142](https://github.com/TOAOsanjay/Manage-Next/issues/142), and the five automated image-focus operations stay in [#186](https://github.com/TOAOsanjay/Manage-Next/issues/186), both requiring approved privacy and processing policy first. The recorded scoped-consent governance stays in [#141](https://github.com/TOAOsanjay/Manage-Next/issues/141); its rows are owned by the identity, data-rights and workspace-settings roles.

### External engagement

Inspecting external mentions, replying, hiding, ignoring, reopening, handing off and escalating mention waves are not delivered; they stay split into [#81](https://github.com/TOAOsanjay/Manage-Next/issues/81), which requires an approved provider adapter.

## Dispositions

- **Shared operations.** Of the 36 operations owned by other families' roles that link to this family's issues: 13 belong to data rights (#52, #141, #165), 11 to the identity block (#130, #138, #141, #165), two each to workspace settings (#69, #124, #165), storage policy (#98, #132) and assistant workflows (#96, #138), and one each to transactions (#103), the reporting block (#138), managed entities (#165), domains (#165), data lifecycle (#136) and privacy policy (#141). Each keeps its owning role's delivery issue; this record does not duplicate their work. The cross-family notification producers (identity data export, job provisioning, domain lifecycle, erasure) are aggregated by the templated-delivery boundary in #165.
- **Domain-only approval steps.** Product ownership, retention and communications policy before campaign activation (#103 delivered a synthetic capability, never that approval); an approved provider and named accountable owner before any external publication (#174); approved privacy, legal and response policies for safety workflows (#65, #66), automated screening (#189), image focus (#186) and generated content (#142); an approved deletion policy for library and message deletion (#94, #132); approved adapter policy for mailbox (#94), partner intake (#136) and participation ingestion (#132, #138); approved consent policy for scoped consent choices (#141). A delivered synthetic capability is never that approval.
- **Adjacent operations owned elsewhere.** Feedback triage operations belong to the support and knowledge family (#19; delivered in `feedback.py`, #102 closed); this family's acceptance path exercises feedback only because issue #18 names it. The notification inbox (#101), notification preferences and mail opt-out (#69) and device notifications (#124) are delivered under the monitoring and workspace-settings families. Purging expired message-deduplication records, whose linked issue closed without it, is dispositioned to the data lifecycle family ([#114](https://github.com/TOAOsanjay/Manage-Next/issues/114)) under an approved retention policy.
- **Retired operations.** Opening a scoped operator context and entering a delegated user context are retired by the [decision in #61](https://github.com/TOAOsanjay/Manage-Next/issues/61) and must never be implemented or enabled; this family's proofs contain no impersonation — every actor acts under its own exact-name grants. The legacy sign-in retirements proposed in [#130](https://github.com/TOAOsanjay/Manage-Next/issues/130) are proposals, not approved retirements.
- **Accountability.** No dated acceptance record in which a named service owner accepts accountability exists for any operation. That evidence remains open in [#41](https://github.com/TOAOsanjay/Manage-Next/issues/41) and [#42](https://github.com/TOAOsanjay/Manage-Next/issues/42); this record does not substitute for it.

## Acceptance path proven locally

`tests/test_communication_family.py` runs the family acceptance path end to end with synthetic recipients and identities in two independent solution configurations (distinct directories, scopes and grant lists), reusing the delivered blocks without a second delivery store:

- **Delivery.** A campaign reaches only recipients who requested and confirmed their short-lived code; an unconfirmed recipient and an opted-out recipient are excluded; a repeat dispatch is refused as a recorded duplicate; the erasure handoff stays allowlist-gated and rewards stay denied; the same consent path runs in Dutch with Dutch prompts and totals. Confirmation codes and passphrases appear in no transcript or journal.
- **Publication.** Bilingual copy passes independent review, a due-gated dispatch records a local receipt, an early dispatch is refused, re-dispatch and same-copy re-delivery under a second ID are refused, and a workshop identity is denied on the library configuration in Dutch.
- **Moderation.** Digest-bound consent plus independent approval publishes with a receipt; a rejected item and withdrawn consent withhold publication; the audit projection stays four fields wide without bitmap bytes; a workshop reviewer is denied on the library queue in Dutch.
- **Feedback.** A member submission discards the attachment name, only reviewers reach the inbox, the decision appears in the content-free audit projection, delivery links only to independent passing evidence, a library reviewer is denied on the workshop inbox, and the Dutch page renders Dutch labels.
- **Messaging and notification surfaces.** `deliver_local` acknowledges a delivered message exactly once per idempotency key, never acknowledges a conflicting payload, and cannot address a socket outside the solution; the notification inbox serves each granted account bilingually, keeps read state per account, and denies a foreign identity.
- **Content ingestion.** Two independent solutions never leak across the scope boundary; pairing needs confirmation and fresh authentication and its token never reaches the journal; expired, revoked and disconnected pairings authorize nothing; uploads resume across restarts, refuse duplicate conflicting chunks, quarantine on intake digest mismatch and finalize with a local receipt; watched folders assign only approved destinations and restart duplicate-safe; imports refuse unapproved network targets; the integration gate stays closed without a policy reference; dependency failures are honest and change nothing — in English and Dutch, on the Python block and the Rust addon.

Run from the project root with Python 3; no package installation or network access is needed:

```sh
python3 -m unittest discover -s tests -p test_communication_family.py -v
python3 -m unittest discover -s tests -p test_campaigns.py -v
python3 -m unittest discover -s tests -p test_publications.py -v
python3 -m unittest discover -s tests -p test_media_review.py -v
python3 -m unittest discover -s tests -p test_feedback.py -v
python3 -m unittest discover -s tests -p test_notifications.py -v
python3 -m unittest discover -s tests -p test_content_ingestion.py -v
MN_BACKEND=rust python3 tests/harness.py discover -s tests -p test_content_ingestion.py
```

The block contracts themselves are documented in [campaigns.md](campaigns.md), [publications.md](publications.md), [media-review.md](media-review.md), [feedback.md](feedback.md), [notification-inbox.md](notification-inbox.md) and [content-ingestion.md](content-ingestion.md).

## Remaining delivery

The independently deliverable operations stay split into linked issues; this record does not bundle them:

- [#65](https://github.com/TOAOsanjay/Manage-Next/issues/65): moderation decisions — registers, notices, restrictions, safety workflow and participant reporting.
- [#66](https://github.com/TOAOsanjay/Manage-Next/issues/66): legal requests and preservation holds.
- [#68](https://github.com/TOAOsanjay/Manage-Next/issues/68): message queue inspection and recovery.
- [#81](https://github.com/TOAOsanjay/Manage-Next/issues/81): external engagement behind an approved provider adapter.
- [#94](https://github.com/TOAOsanjay/Manage-Next/issues/94): scoped mailbox operations.
- [#136](https://github.com/TOAOsanjay/Manage-Next/issues/136): protected partner content intake.
- [#138](https://github.com/TOAOsanjay/Manage-Next/issues/138): protected participation workflows.
- [#141](https://github.com/TOAOsanjay/Manage-Next/issues/141): governed scoped consent choices.
- [#142](https://github.com/TOAOsanjay/Manage-Next/issues/142): governed generated-content requests.
- [#165](https://github.com/TOAOsanjay/Manage-Next/issues/165): protected templated message delivery.
- [#174](https://github.com/TOAOsanjay/Manage-Next/issues/174): approved publication providers, unscheduling and withdrawal.
- [#186](https://github.com/TOAOsanjay/Manage-Next/issues/186): governed automated image-focus processing.
- [#189](https://github.com/TOAOsanjay/Manage-Next/issues/189): governed automated safety screening.
- [#224](https://github.com/TOAOsanjay/Manage-Next/issues/224): remaining shared-content library governance, found by this reconciliation.
- [#225](https://github.com/TOAOsanjay/Manage-Next/issues/225): participant collection, archive and showcase governance, found by this reconciliation.

## Limits

This is a static reconciliation of recorded operations, not a trace of every operation that exists; the inventory is incomplete and unrecorded operations may remain. Delivered capabilities are synthetic and locally tested, not deployed behavior. No real recipient, contact address, external sending, production access or spending is involved. A closed delivery issue remains a link to a delivered synthetic capability, never acceptance or approved live behavior. No named ownership or policy approval is established by this record. The aggregate counts in [operation-inventory.md](operation-inventory.md) are unchanged.
