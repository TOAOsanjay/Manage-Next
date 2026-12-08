# Support and knowledge family

[Nederlands](support-family.nl.md)

This record reconciles the support and knowledge family ([issue #19](https://github.com/TOAOsanjay/Manage-Next/issues/19)) against the [operation inventory](operation-inventory.md), not against a menu. It links every recorded in-scope operation to a delivered implementation with local evidence or to a linked delivery issue, and records dispositions for shared, domain-only and retired operations. Everything here is a synthetic exercise: no real case, requester, production access or spending is involved, and no named service-owner accountability is conferred.

## Recorded scope

The private working inventory records 39 operations under this family's three delivery roles: the support case workflow (23), the support knowledge block (6) and the feedback workflow (10). Two further recorded operations linked to this family's delivery issues are owned by other roles and appear under dispositions. The row-level reconciliation with the inventory's operation identifiers stays private; the prose below links each operation publicly. Destinations are provisional classifications from the inventory, not approved operational ownership. "Delivered" means a synthetic capability with local tests, never approved live behavior.

### Support case workflow

Inspecting and filtering the case queue with sensitive content kept out of the list view, inspecting case details with messages, links and history, creating a case with CSRF and revision binding, changing the status through an explicit transition map, assigning and unassigning, adding internal notes, linking related work inside the same solution, composing an outbound message, and sending it through the local receiver with fresh authentication and audited delivery attempts are delivered in `support_case_register.py`, `support_cases.py` and `support_case_receiver.py` ([#63](https://github.com/TOAOsanjay/Manage-Next/issues/63)), witnessed by `tests/test_support_cases.py` and `tests/test_support_family.py`. Response and assignment policy approvals remain domain-only.

Changing a case's priority, changing its classification, reassigning its associated scope and linking related work to multiple open cases in bulk are not delivered; they were outside #63's delivered scope and stay split into [#219](https://github.com/TOAOsanjay/Manage-Next/issues/219) with approved response, isolation and bulk policies as explicit preconditions.

Accepting inbound support messages through a signed integration adapter with scope-bound signatures and idempotent request identifiers, the rate-limited public contact entry with one bounded rolling window per solution, inspecting a requester-visible conversation and adding a requester reply through an expiring, revocable capability token are delivered in `support_intake.py` ([#92](https://github.com/TOAOsanjay/Manage-Next/issues/92)), witnessed by `tests/test_support_cases.py` and `tests/test_support_family.py`. Listing a signed-in requester's own cases and submitting a signed-in support request are not delivered — the delivered requester access is capability-token based, not session based; they stay split into [#220](https://github.com/TOAOsanjay/Manage-Next/issues/220).

Inspecting channel configuration and support availability is delivered as the queue's configured destination versus the last local delivery observation, never presented as a live measurement (`tests/test_support_family.py`, both languages). Public contact availability is delivered as the admission state of the contact entry: a spent budget reports the localized rate-limit state with a retry hint. Processing support intake and outbound messages through a mailbox, and processing support messages through an external channel, are not delivered; they require approved messaging adapters and the mailbox capability of [#94](https://github.com/TOAOsanjay/Manage-Next/issues/94) and stay split into [#221](https://github.com/TOAOsanjay/Manage-Next/issues/221).

Previewing and purging expired closed cases with policy-configured retention, legal holds, bounded batches, interrupted-cleanup resumption and related-data cleanup including requester credentials is delivered in `support_retention.py` ([#93](https://github.com/TOAOsanjay/Manage-Next/issues/93)), witnessed by `tests/test_support_cases.py`. An approved service-specific retention policy remains a domain-only prerequisite; the fixture's `synthetic-test-only` approval is never a production policy.

### Support knowledge

Reading audience-filtered articles and response templates through HTML and API (customer, internal and editor audiences with publication states), creating, editing, publishing and unpublishing entries with per-solution editor grants, CSRF and revision binding, bilingual content and markup-safe storage, and reusing a published template as a case answer are delivered in `knowledge.py` ([#64](https://github.com/TOAOsanjay/Manage-Next/issues/64)), witnessed by `tests/test_knowledge.py` and `tests/test_support_family.py`.

Reading an authorized documentation publication and downloading its snapshot with scoped readers, a digest-pinned approved snapshot, path-traversal refusal and no shared caching are delivered in `documentation.py` ([#157](https://github.com/TOAOsanjay/Manage-Next/issues/157)), witnessed by `tests/test_documentation.py`. The documentation publication is separate from customer support articles; a snapshot digest identifies a publication, not live operational status.

### Feedback workflow

Inspecting feedback and proposal lists and detail as a reviewer, submitting feedback through an authenticated member surface and a public surface with a solution-wide quota that survives restart and fails closed on its flag, deciding a proposal with a recorded classification where concurrent conflicting decisions have exactly one winner, recording delivery only against current, passing and independently verified evidence, and audited decisions are delivered in `feedback.py` and `feedback_store.py` ([#102](https://github.com/TOAOsanjay/Manage-Next/issues/102)), witnessed by `tests/test_feedback.py`. Review-policy approval remains domain-only.

Revealing submitter contact details, inspecting submitted attachment content and purging expired feedback metadata are not delivered: the delivered intake collects no contact details and redacts attachments at submission (only a flag is journaled). They stay split into [#222](https://github.com/TOAOsanjay/Manage-Next/issues/222) with an approved privacy policy as an explicit precondition; the delivered allowlisted-fixture erasure with fresh authorization belongs to the data-rights work ([#52](https://github.com/TOAOsanjay/Manage-Next/issues/52)). Marking feedback as spam and restoring it as a separate reversible operation is not delivered — the delivered decision records a classification alongside the human decision; it stays split into [#223](https://github.com/TOAOsanjay/Manage-Next/issues/223), which needs no external approval. Processing feedback intake and completion notifications through a mailbox is not delivered and stays split into #221 together with the support adapter operations.

## Dispositions

- **Shared operations.** Purging expired message-deduplication records is owned by the messaging workflow role: the support side is delivered — intake deduplication is derived per case and dies with it, and the retention purge removes posts, messages and requester credentials (witnessed by `tests/test_support_cases.py`) — while the platform-wide purge stays with the messaging family ([#94](https://github.com/TOAOsanjay/Manage-Next/issues/94)) under an approved retention policy. Inspecting collected satisfaction responses is owned by the participation workflow role ([#138](https://github.com/TOAOsanjay/Manage-Next/issues/138)); the feedback block's own inbox is delivered and tested.
- **Domain-only approval steps.** Response, assignment, isolation and bulk policies (#219); approved messaging adapters and the mailbox capability (#221, #94); an approved privacy policy for contact reveal, attachment storage and feedback expiry purge (#222); an approved service-specific retention policy for case purging (#93's delivered fixture carries a synthetic approval only); and review policy for feedback decisions. A delivered synthetic capability is never that approval.
- **Adjacent operations owned elsewhere.** Requester erasure and scheduled feedback erasure belong to data rights (#52). Satisfaction responses belong to participation (#138). Mailbox operations themselves are #94.
- **Retired operations.** No operation recorded in this family is retired. The two operations retired by the [decision in #61](https://github.com/TOAOsanjay/Manage-Next/issues/61) belong to access control; this family's proofs contain no impersonation or delegated context.
- **Accountability.** No dated acceptance record in which a named service owner accepts accountability exists for any operation. That evidence remains open in [#41](https://github.com/TOAOsanjay/Manage-Next/issues/41) and [#42](https://github.com/TOAOsanjay/Manage-Next/issues/42); this record does not substitute for it.

## Acceptance path proven locally

`tests/test_support_family.py` runs the family acceptance path end to end with synthetic identities in two independent solution configurations (distinct directories, scopes and grant lists), reusing the delivered blocks without a second case store:

- **Intake to resolution.** A signed intake creates the case; the requester posts a question through the capability token; a support agent retrieves the published response template from the same solution's knowledge block and its exact body becomes the outbound reply; the reply becomes requester-visible only after the local receiver acknowledges delivery; the case resolves through in-progress. English in one solution, Dutch in the other.
- **Knowledge retrieval.** After resolution, a customer-audience identity retrieves the published article that answers the case, in the case's language, through both the HTML page and the API. Internal articles and drafts are refused for that audience, and missing articles are refused on both routes in both languages.
- **Requester-visible boundaries.** The conversation is exactly an allowlisted projection (subject, description, localized state, read-only flag and delivered messages): internal notes, the assignee, undelivered drafts, tokens, signatures and request nonces appear nowhere in it, and the journal contains no intake secret or password.
- **Resolved-case access.** The requester keeps read access with the localized resolved state; a new requester reply is refused as a closed conversation; reply and send administration disappears from the case while readers keep viewing it.
- **Cross-solution denial.** The other solution's register refuses a foreign case and foreign identities; a capability token and an intake signature are refused by the other solution; knowledge grants are exact-name per solution; journals and catalogs stay byte-unchanged under every denial.
- **Bounded public contact.** The public entry admits up to its budget, then reports the localized rate-limit state with a retry hint; budgets are independent per solution and the window slides.

Run from the project root with Python 3; no package installation or network access is needed:

```sh
python3 -m unittest discover -s tests -p test_support_family.py -v
python3 -m unittest discover -s tests -p test_support_cases.py -v
python3 -m unittest discover -s tests -p test_knowledge.py -v
python3 -m unittest discover -s tests -p test_feedback.py -v
python3 -m unittest discover -s tests -p test_documentation.py -v
```

The block contracts themselves are documented in [support-cases.md](support-cases.md), [support-knowledge.md](support-knowledge.md), [feedback.md](feedback.md) and [documentation.md](documentation.md).

## Remaining delivery

The independently deliverable operations stay split into linked issues; this record does not bundle them:

- [#219](https://github.com/TOAOsanjay/Manage-Next/issues/219): case priority, classification, scope reassignment and bulk linking under approved policies.
- [#220](https://github.com/TOAOsanjay/Manage-Next/issues/220): the signed-in requester surface for listing and submitting cases.
- [#221](https://github.com/TOAOsanjay/Manage-Next/issues/221): mailbox, external-channel and feedback-notification processing behind approved adapters.
- [#222](https://github.com/TOAOsanjay/Manage-Next/issues/222): contact reveal, attachment inspection and expired-feedback purge under an approved privacy policy.
- [#223](https://github.com/TOAOsanjay/Manage-Next/issues/223): reversible spam marking and restoration of feedback.

## Limits

This is a static reconciliation of recorded operations, not a trace of every operation that exists; the inventory is incomplete and unrecorded operations may remain. Delivered capabilities are synthetic and locally tested over loopback WSGI and a local Unix-socket receiver, not deployed behavior. No production access, real case, requester identity or spending was used, and no named ownership or policy approval is established by this record. The aggregate counts in [operation-inventory.md](operation-inventory.md) are unchanged.
