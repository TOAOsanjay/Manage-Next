# Operation inventory: partial snapshot

[Nederlands](operation-inventory.nl.md)

**Status: incomplete.** This snapshot supports [the inventory issue](https://github.com/TOAOsanjay/Manage-Next/issues/11); it does not close it or establish roadmap completion. The [roadmap](https://github.com/TOAOsanjay/Manage-Next/issues/36) tracks delivery.

## Coverage on 8 December 2026

| Measure | Count |
| --- | ---: |
| Operations recorded in the private working inventory | 908 |
| Recorded operations with a delivery role and linked issue or disposition | 908 |
| Recorded operations with proposed destinations | 906 |
| Recorded operations retired by decision | 2 |
| Recorded operations with confirmed named accountability | 0 |
| Discovered management routes provisionally matched to recorded operations | 73 |
| Matched routes containing only previously recorded operations | 2 |
| Matched routes with outstanding evidence gaps | 73 |
| Capability families fully traced and reconciled | 0 |

These are counts of recorded operations, not a percentage of all operations. The total is unknown; some records group related variants and may be split as tracing continues. The two retired operations must not be implemented or enabled; the [decision](https://github.com/TOAOsanjay/Manage-Next/issues/61) does not mean access was delivered. Two additional operations are retired in the inspected source; their destinations are only retirement proposals.

## Method and gaps

The private inventory traces actions beyond navigation into detail and privileged flows, APIs, background jobs, data, integrations and permission boundaries. It records a safe key, checkable static evidence, a proposed destination, an implementation role, a linked issue and known gaps for each recorded operation. The evidence and operation-level inventory stay private; only aggregate counts and gaps are published here.

Static inspection does not prove deployed behavior, permissions or recovery. The 73 discovered management routes are a discovery aid, not an operation denominator. Each has at least one provisional match; two contain only operations recorded elsewhere, and one includes the two decision-retired operations. All retain evidence gaps. Inspection also found operations outside those routes; additional client flows, APIs, integrations, jobs and data remain untraced. Proposed destinations and implementation roles are not approved operational ownership. Service and control ownership, policies, and runtime evidence remain open in [service operations](https://github.com/TOAOsanjay/Manage-Next/issues/41) and [security governance](https://github.com/TOAOsanjay/Manage-Next/issues/42). No live systems, customer data or credentials were accessed for this snapshot.

A reconciliation pass on 8 December 2026 re-verified every recorded operation against its destination, linked delivery issue and ownership evidence. All 908 records carry a classified destination (906 proposed, two retired by decision), a delivery role, an explicit gap and at least one linked delivery issue; all 110 distinct linked issues exist, 68 open and 42 closed. A closed delivery issue remains a link to a delivered synthetic capability, never acceptance or approved live behavior. No record confirming named accountability for any operation was found anywhere in the inspected material: the exact missing evidence is a dated acceptance record in which a named service owner accepts accountability for an operation family's destination and policy scope. Until that evidence exists, the outstanding questions remain [service operations](https://github.com/TOAOsanjay/Manage-Next/issues/41) and [security governance](https://github.com/TOAOsanjay/Manage-Next/issues/42). This pass changed no count above; the [inventory issue](https://github.com/TOAOsanjay/Manage-Next/issues/11) stays open.

Family reconciliation: the recorded operations of the security policy, risk and audit family are reconciled against implementation and local evidence in [the family record](security-family.md), those of the finance, costs and suppliers family in [its family record](finance-family.md), those of the identity, invitations and sessions family in [its family record](identity-family.md), those of the support and knowledge family in [its family record](support-family.md), those of the communication and moderation family in [its family record](communication-family.md), those of the monitoring and incidents family in [its family record](monitoring-family.md), those of the reporting and analytics family in [its family record](reporting-family.md), and those of the service catalog and resources family in [its family record](catalog-resources-family.md). Each record links its operations to a delivered block or a linked delivery issue and records dispositions; none changes the counts above or establishes tracing completeness.
