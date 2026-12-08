# Orders, credits and domain workflows: family reconciliation record

[Nederlands](orders-credits-domains.nl.md)

This is evidence of one reconciliation of the [family issue](https://github.com/TOAOsanjay/Manage-Next/issues/16) against the reconciled private operation inventory of the [inventory issue](https://github.com/TOAOsanjay/Manage-Next/issues/11) and the current repository. It is not a second tracker: the [roadmap](https://github.com/TOAOsanjay/Manage-Next/issues/36) tracks delivery, and operation-level detail stays private under the inventory issue.

## Scope on 8 December 2026

- The private inventory records 33 operations in this family. Every one carries a classified destination; none is retired.
- Every operation is linked to at least one of the family's six capability issues: [#49](https://github.com/TOAOsanjay/Manage-Next/issues/49), [#85](https://github.com/TOAOsanjay/Manage-Next/issues/85) and [#120](https://github.com/TOAOsanjay/Manage-Next/issues/120) (closed), [#59](https://github.com/TOAOsanjay/Manage-Next/issues/59), [#87](https://github.com/TOAOsanjay/Manage-Next/issues/87) and [#90](https://github.com/TOAOsanjay/Manage-Next/issues/90) (open). No family operation is linked only to the family issue itself.
- Six operations carry a second link: four to other families ([#55](https://github.com/TOAOsanjay/Manage-Next/issues/55) twice, [#143](https://github.com/TOAOsanjay/Manage-Next/issues/143), [#165](https://github.com/TOAOsanjay/Manage-Next/issues/165)) and two within this family.
- Nine operations are delivered as synthetic capabilities under the closed issues. The other 24 remain open: 23 under the linked issues below and one (enrollment offer validation) under [#143](https://github.com/TOAOsanjay/Manage-Next/issues/143), as the dispositions section records.

## Delivered capabilities

| Capability | Issue | Implementation | Documentation | Local checks |
| --- | --- | --- | --- | --- |
| Invitation register; pause and resume scheduled reminders | [#49](https://github.com/TOAOsanjay/Manage-Next/issues/49) | `invitation_register.py`, `reminder_receiver.py` | [invitation-register.md](invitation-register.md) | `tests/test_invitation_register.py` |
| Promotional credits: inspect, create, deactivate; redemption against synthetic finance transactions | [#85](https://github.com/TOAOsanjay/Manage-Next/issues/85) | `promotional_credits.py` | [promotional-credits.md](promotional-credits.md) | `tests/test_promotional_credits.py` |
| Plans and limits: inspect catalog, preview impact, approve a change | [#120](https://github.com/TOAOsanjay/Manage-Next/issues/120) | `plans.py` | [plans-and-limits.md](plans-and-limits.md) | `tests/test_plans.py` |

A closed issue remains a link to a delivered synthetic capability, never acceptance or approved live behavior.

## Open work, split rather than bundled

Each open group is independently deliverable and tracked in its own linked issue; nothing was bundled into this record.

| Issue | Operations | Scope |
| --- | ---: | --- |
| [#59](https://github.com/TOAOsanjay/Manage-Next/issues/59) Safely refund a transaction | 2 (one shared with #87) | Refund and refund recovery through an explicit payment-provider boundary |
| [#87](https://github.com/TOAOsanjay/Manage-Next/issues/87) Manage order and checkout lifecycle | 9 (including 2 shared with #85 and #59) | Order inspection, checkout start and status, settlement recheck and notification, effects recovery, promotional-credit release |
| [#90](https://github.com/TOAOsanjay/Manage-Next/issues/90) Manage domain lifecycle | 13 (including 2 shared with #55 and 1 shared with #165) | Domain request, verification, approval, notification, reconciliation and removal, plus certificate assessment, issuance, challenge cleanup, account bootstrap and install behind local test adapters |

## Dispositions

- **Shared across families.** Closing one issue never closes a shared operation's other half. Two certificate key-custody operations stay under secrets management ([#55](https://github.com/TOAOsanjay/Manage-Next/issues/55)) even when #90 delivers the domain lifecycle; enrollment offer validation stays under [#143](https://github.com/TOAOsanjay/Manage-Next/issues/143) although the credits register (#85) is closed; releasing a promotional-credit hold at checkout stays under #87 although the credits register is closed; refund recovery is jointly #59 and #87; retrying a domain instruction notification is jointly #90 and [#165](https://github.com/TOAOsanjay/Manage-Next/issues/165).
- **Domain-only.** The domain lifecycle and certificate operations are domain-only until #90 delivers them behind solution-configured local test adapters. No live DNS or certificate action is authorized and none was performed.
- **Retired.** No operation in this family is retired. The two operations retired by project-owner decision belong to access control under [#61](https://github.com/TOAOsanjay/Manage-Next/issues/61) and must never be implemented or enabled.

## Representative transaction (acceptance path)

Domain rules stay outside the platform core: each solution configuration owns its currency, eligible categories, credit limits, grants, plan catalog and usage. On 8 December 2026 one transaction was completed end to end with the delivered blocks, in the two independent example solutions and in both operator languages, with synthetic data only:

- **Library (English).** A plan approver reviewed the overage preview (8 seats in use, limit 5, over by 3) and approved the change to Small. A credit manager created a 300-minor-unit credit and redeemed it against the synthetic 1,200-unit membership transaction. The receipt shows transaction, amount, currency, actor and UTC time, and the same journal feeds the audit viewer.
- **Workshop (Dutch).** A manager created a 400-minor-unit credit with two allowances and redeemed it against two synthetic sales transactions — partial consumption, then exhausted — and the register refused a third redemption.
- **Refusals exercised live:** duplicate submission (409, one receipt persisted), insufficient credit (a 401-unit credit against a 400-unit transaction, 400), out-of-category and unknown transactions (400), a Workshop identity on the Library register (403), a Workshop credit code in Library (404), and an exhausted credit (409).
- **Refusals exercised in the unit suite:** concurrent duplicate redemptions commit once; failed writes change neither journal nor finance source; a foreign journal fails closed; a production-mode configuration refuses to start.

Reproduce it: copy `examples/library` and `examples/workshop` into a scratch directory with the shared `examples/plan-catalog.json` one level above, follow the local trial sections of the three capability documents, and run `PYTHONPATH=tests:. python3 -m unittest -v test_promotional_credits test_plans test_invitation_register test_finance test_ledger test_auditlog` (48 tests passed at the recorded head).

## Limits

Local synthetic evidence only: no real orders, no money movement, no production access, no spending and no live DNS or certificate actions. Financial policy approval remains required before refunds or checkout are used against real money (#59, #87). The recorded tracing gaps for this family's operations remain open in the private inventory, so the fully-traced-family count in the [inventory snapshot](operation-inventory.md) is unchanged. Named accountability remains open under [#41](https://github.com/TOAOsanjay/Manage-Next/issues/41) and [#42](https://github.com/TOAOsanjay/Manage-Next/issues/42). This record closes neither the inventory issue nor #16; the family issue stays open until #59, #87 and #90 are delivered.
