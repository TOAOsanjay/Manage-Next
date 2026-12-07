# Operation inventory: partial snapshot

[Nederlands](operation-inventory.nl.md)

**Status: incomplete.** This snapshot supports [the inventory issue](https://github.com/TOAOsanjay/Manage-Next/issues/11); it does not close it or establish roadmap completion. The [roadmap](https://github.com/TOAOsanjay/Manage-Next/issues/36) tracks delivery.

## Coverage on 7 December 2026

| Measure | Count |
| --- | ---: |
| Operations recorded in the private working inventory | 248 |
| Recorded operations with a delivery role and linked issue or disposition | 248 |
| Recorded operations with proposed destinations | 246 |
| Recorded operations retired by decision | 2 |
| Capability families fully traced and reconciled | 0 |

These are counts of recorded operations, not a percentage of all operations. The total is unknown. The two retired operations must not be implemented or enabled; the [decision](https://github.com/TOAOsanjay/Manage-Next/issues/61) does not mean access was delivered.

## Method and gaps

The private inventory traces actions beyond navigation into detail and privileged flows, APIs, background jobs, data, integrations and permission boundaries. It records a safe key, checkable static evidence, a proposed destination, an implementation role, a linked issue and known gaps for each recorded operation. The evidence and operation-level inventory stay private; only aggregate counts and gaps are published here.

Static inspection does not prove deployed behavior, permissions or recovery. The 73 discovered navigation routes are a discovery aid, not an operation denominator; all still need operation-level reconciliation. Additional flows, integrations, jobs and data may be missing. Proposed destinations and implementation roles are not approved operational ownership. Service and control ownership, policies, and runtime evidence remain open in [service operations](https://github.com/TOAOsanjay/Manage-Next/issues/41) and [security governance](https://github.com/TOAOsanjay/Manage-Next/issues/42). No live systems, customer data or credentials were accessed for this snapshot.
