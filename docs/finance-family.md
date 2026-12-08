# Finance, costs and suppliers family

[Nederlands](finance-family.nl.md)

This record reconciles the finance, costs and suppliers family ([issue #17](https://github.com/TOAOsanjay/Manage-Next/issues/17)) against the [operation inventory](operation-inventory.md), not against a menu. It links every recorded in-scope operation to a delivered implementation with local evidence or to a linked delivery issue, and records dispositions for shared, domain-only, adjacent and retired operations. Everything here is a synthetic exercise: no live system, real money, real supplier, real invoice, production access or spending is involved, and no named service-owner accountability is conferred.

## Recorded scope

The private working inventory records 30 operations under this family's five delivery roles: financial ledger (8), financial reconciliation (11), financial reporting (4), financial observation (4) and supplier governance (3). The row-level reconciliation with the inventory's operation identifiers stays private; the prose below links each operation publicly. Destinations are provisional classifications from the inventory, not approved operational ownership. "Delivered" means a synthetic capability with local tests, never approved live behavior.

### Financial ledger

Inspecting account and journal information, setting an opening balance, synchronizing entries from a selected local package, reversing a journal entry, recording a manual journal entry, and requesting then executing a period close are delivered in `ledger.py` ([#74](https://github.com/TOAOsanjay/Manage-Next/issues/74)), witnessed by `tests/test_ledger.py`. Reversals and closes require a reason and a typed confirmation; a close is one confirmed transition, and a named approval authority for closing stays domain-only. Deriving ledger entries in the background is not delivered; it stays split into [#212](https://github.com/TOAOsanjay/Manage-Next/issues/212).

### Financial reconciliation

Inspecting reconciliation rows, importing records with their supporting documents, inspecting recorded decisions, writing a selected document to standard output, and voiding an import without erasing its history are delivered in `reconciliation.py` ([#75](https://github.com/TOAOsanjay/Manage-Next/issues/75)), witnessed by `tests/test_reconciliation.py` and `tests/test_finance_family.py`. Supplier invoices are records under a per-supplier grant: an actor outside the grant cannot see, import, inspect or void them. Uploading a supporting document is delivered as the document carried by an imported record; confirming it is the recorded import decision with its actor, reason and time. Classifying or ignoring a row is delivered as the explicit import or void decision on that row; a row without a decision stays unimported. Duplicate imports are detected and never recorded twice. Matching records and importing from a configured provider in the background are not delivered; they stay split into [#212](https://github.com/TOAOsanjay/Manage-Next/issues/212). Archiving supporting documents in the background requires an approved retention policy and stays with [data retention](https://github.com/TOAOsanjay/Manage-Next/issues/114); the delivered block never deletes a document.

### Financial reporting

Inspecting financial and tax-preparation reports, exporting the scoped synthetic report, and recording a manual filing or payment status are delivered in `finance.py` ([#76](https://github.com/TOAOsanjay/Manage-Next/issues/76), [#153](https://github.com/TOAOsanjay/Manage-Next/issues/153)), witnessed by `tests/test_finance.py` and `tests/test_finance_family.py`. A manual status is a user assertion carrying an update token and a synthetic evidence reference, never independently verified and never a filing. Updating tax-preparation settings is delivered as an enforced match against a separate approved synthetic policy file: the block refuses to report when the settings do not match the approval. The jurisdiction-policy decision itself stays domain-only.

### Financial observation

Inspecting scoped cost observations — measured, forecast and unavailable states kept distinct — comparing them with a period budget, changing budgets through an audited journal, and exporting scoped synthetic results are delivered in `costs.py` (part of [#119](https://github.com/TOAOsanjay/Manage-Next/issues/119)), witnessed by `tests/test_costs.py` and `tests/test_finance_family.py`. Inspecting and exporting revenue, reconciliation and quarterly summaries are not delivered; they stay in [#119](https://github.com/TOAOsanjay/Manage-Next/issues/119) together with provider-side tracing of cost observations and the service-owner approval of the cost policy.

### Supplier governance

Inspecting suppliers with contract expiry, separate contract and data-processing review statuses, and linked risk and cost evidence, and recording an operational review decision are delivered in `suppliers.py` ([#89](https://github.com/TOAOsanjay/Manage-Next/issues/89)), witnessed by `tests/test_suppliers.py` and `tests/test_finance_family.py`. A review requires a typed confirmation and a fresh solution-specific passphrase in a real terminal, in English and Dutch. Updating supplier contract metadata is delivered as an atomically replaced register source: changing a document reference or the expiry date resets the affected decision to pending while older decisions stay in the journal. A recorded review is not legal approval; the legal-policy authority for processing reviews stays domain-only.

## Dispositions

- **No second ledger.** The family shares the existing synthetic ledger and finance contracts; supplier cost links, invoices and cost observations join them through solution configuration. Domain rules — policies, categories, budgets, grants, review credentials — live in per-solution configuration files, not in a platform core, and nothing in this record adds a parallel store.
- **Domain-only approval steps.** Accounting and jurisdiction policy for tax preparation (#76, #153), cost-policy approval before operational acceptance (#119), legal authority for processing reviews (#89), named period-close approval authority (#74), and the automation authority with an approved financial policy for background flows (#212) are decisions outside the synthetic blocks. A delivered synthetic capability is never that approval.
- **Adjacent operations owned elsewhere.** Background archival of supporting documents belongs to data retention ([#114](https://github.com/TOAOsanjay/Manage-Next/issues/114)), with background job boundaries in [#161](https://github.com/TOAOsanjay/Manage-Next/issues/161). Promotional credits and checkout credit release belong to the transaction workflow family ([#85](https://github.com/TOAOsanjay/Manage-Next/issues/85), [#87](https://github.com/TOAOsanjay/Manage-Next/issues/87)); expiring financial records under an approved retention policy belongs to #114. These rows are recorded in the inventory under other delivery roles and are not reconciled here.
- **Retired operations.** No operation of this family is retired by decision. The two retired operations in the inventory belong to operator-context access; the [decision in #61](https://github.com/TOAOsanjay/Manage-Next/issues/61) means they must never be implemented or enabled, and this family's trace contains no context switching.
- **Accountability.** No dated acceptance record in which a named service owner accepts accountability exists for any operation. That evidence remains open in [#41](https://github.com/TOAOsanjay/Manage-Next/issues/41) and [#42](https://github.com/TOAOsanjay/Manage-Next/issues/42); this record does not substitute for it.

## Acceptance path proven locally

`tests/test_finance_family.py` runs the family acceptance path end to end with synthetic money in two independent solution configurations (distinct directories, scopes, currencies and grant lists), reusing the delivered blocks without a second ledger:

- **A cost traces to its configured supplier.** One synthetic supplier is seen through three lenses: the register's measured cost link (a quarterly 0 EUR measurement, distinct from "not measured" and from "unavailable"), the reconciliation package's supplier invoice imported, listed, inspected and printed under the supplier grant (2500 EUR matching its ledger entry), and the period cost observation against an audited budget (measured 3500 at the warning threshold, forecast 4000 at the limit; the budget change is one audited journal event). The reported period totals include the invoice amount. Supplier review ceremonies require the typed confirmation word and the passphrase in a real terminal, in English (`RECORD`) and Dutch (`VASTLEGGEN`); a wrong word or passphrase records nothing.
- **Scoped visibility.** Emptying one supplier's grant hides its invoice from preview, list, inspection and document surfaces and refuses its import, while non-supplier records and the register, cost and budget surfaces stay usable; restoring the grant restores visibility.
- **Cross-solution denial.** A reader of one solution is nobody in the other: register, report, cost and reconciliation reads are refused in English and Dutch. The library solution reports its own USD amounts under matching supplier and cost IDs and never the workshop's EUR figures, and a workshop cost source placed into the library is refused as unavailable instead of being read.
- **Missing and invalid supplier links.** An unknown cost ID is "not measured", never zero. A foreign-scoped, corrupt or duplicate-keyed cost source is "unavailable", never a fallback. An invalid supplier row makes the register unavailable. An invoice with an unknown supplier or a non-expense category invalidates the whole package; nothing is imported partially.
- **Duplicate cost entries.** A duplicated period observation invalidates the readings without touching the budget; a duplicated package record is refused; a repeated import answers "already imported" with a single journal event; a changed re-import is a conflict; an unchanged budget re-set adds no event.

Run from the project root with Python 3; no package installation or network access is needed:

```sh
python3 -m unittest discover -s tests -p test_finance_family.py -v
python3 -m unittest discover -s tests -p test_ledger.py -v
python3 -m unittest discover -s tests -p test_reconciliation.py -v
python3 -m unittest discover -s tests -p test_finance.py -v
python3 -m unittest discover -s tests -p test_costs.py -v
python3 -m unittest discover -s tests -p test_suppliers.py -v
```

The block contracts themselves are documented in [financial-ledger.md](financial-ledger.md), [financial-reconciliation.md](financial-reconciliation.md), [financial-reports.md](financial-reports.md), [cost-observations.md](cost-observations.md) and [supplier-register.md](supplier-register.md).

## Remaining delivery

The independently deliverable operations stay split into linked issues; this record does not bundle them:

- [#119](https://github.com/TOAOsanjay/Manage-Next/issues/119): revenue, reconciliation and quarterly summary inspection and export, provider-side cost tracing, and cost-policy approval (open).
- [#212](https://github.com/TOAOsanjay/Manage-Next/issues/212): background financial automation — automatic posting, matching and provider import — split by this reconciliation after finding it outside #74's and #75's delivered scope.
- [#114](https://github.com/TOAOsanjay/Manage-Next/issues/114): approved data retention, including background archival of supporting documents.
- [#161](https://github.com/TOAOsanjay/Manage-Next/issues/161): background job enqueue and claim boundaries that #212 builds on.

## Limits

This is a static reconciliation of recorded operations, not a trace of every operation that exists; the inventory is incomplete and unrecorded operations may remain. Delivered capabilities are synthetic and locally tested, not deployed behavior. No journal in this family is tamper-proof. Amounts are whole minor units without currency conversion, and no report is a filing or legal advice. No production access, real money, supplier or spending was used, and no named ownership or policy approval is established by this record. The aggregate counts in [operation-inventory.md](operation-inventory.md) are unchanged.
