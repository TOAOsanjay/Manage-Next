# Identity family: reconciliation record

[Nederlands](identity-reconciliation.nl.md)

This is evidence of one reconciliation of the identity, invitations and sessions family against the [operation inventory](operation-inventory.md), not a second tracker and not an acceptance record. The [family issue](https://github.com/TOAOsanjay/Manage-Next/issues/14) owns the reconciliation; the [roadmap](https://github.com/TOAOsanjay/Manage-Next/issues/36) tracks delivery. States were read from GitHub on 8 December 2026.

## Scope and method

Scope comes from the inventory's delivery links, not from a menu. An operation is in scope when at least one of its linked delivery issues is the family issue or one of its thirteen sub-issues. That selects **128 distinct recorded operations**. Operation-level keys and source evidence stay private, as in the inventory; this record publishes classified destinations, dispositions, delivery links and local evidence only.

Every one of the 128 operations carries a classified destination, a delivery role and at least one linked delivery issue. All linked issues exist. Every operation that is not delivered here has an open issue that owns its remaining work, so no operation is left without a delivery path and no duplicate issue was filed.

## Dispositions

| Disposition | Operations | Meaning |
| --- | ---: | --- |
| Delivered | 19 | A synthetic capability exists in this repository and is exercised by local tests in two independent solutions. |
| Partial | 5 | Part of the operation is delivered and tested; the named remainder stays with its linked issue. |
| Planned | 76 | Not delivered here; the linked open issue owns delivery. |
| Domain-only | 24 | The identity family owns the policy boundary, but another family's block executes the operation; that family's open issue owns delivery. |
| Retired by decision | 2 | The [project-owner decision](https://github.com/TOAOsanjay/Manage-Next/issues/61) retired delegated support access. Neither mode may be implemented or enabled. |
| Retirement proposed | 2 | The inspected source retires a legacy sign-in link and a legacy scoped authenticator enrollment. The retirement is a proposal; approval is not confirmed, and neither may be reactivated without an explicit decision. |

Delivered and partial operations are covered by [member access](member-access.md) (21 operations) and by the existing [personal profile and activity view](personal-profile.md) (3 operations).

## Per-issue reconciliation

An operation may link more than one delivery issue, so these counts overlap; the family total is 128 distinct operations.

| Issue | State | Operations | Delivered | Partial | Planned | Domain-only | Retired | Retirement proposed |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| [#48](https://github.com/TOAOsanjay/Manage-Next/issues/48) Inspect and revoke sessions | open | 14 | 9 | 1 | 3 | 1 | 0 | 0 |
| [#51](https://github.com/TOAOsanjay/Manage-Next/issues/51) Request and retrieve personal data | open | 5 | 0 | 0 | 4 | 1 | 0 | 0 |
| [#52](https://github.com/TOAOsanjay/Manage-Next/issues/52) Safely schedule account erasure | open | 21 | 0 | 0 | 6 | 15 | 0 | 0 |
| [#61](https://github.com/TOAOsanjay/Manage-Next/issues/61) Assess delegated support access | closed | 2 | 0 | 0 | 0 | 0 | 2 | 0 |
| [#82](https://github.com/TOAOsanjay/Manage-Next/issues/82) Administer accounts and roles | open | 12 | 4 | 2 | 6 | 0 | 0 | 0 |
| [#83](https://github.com/TOAOsanjay/Manage-Next/issues/83) Control account recovery | open | 9 | 0 | 0 | 9 | 0 | 0 | 0 |
| [#88](https://github.com/TOAOsanjay/Manage-Next/issues/88) Manage collaborator invitations | open | 7 | 3 | 1 | 3 | 0 | 0 | 0 |
| [#107](https://github.com/TOAOsanjay/Manage-Next/issues/107) Manage personal authentication factors | open | 12 | 0 | 0 | 12 | 0 | 0 | 0 |
| [#122](https://github.com/TOAOsanjay/Manage-Next/issues/122) Provide personal profile and activity | closed | 5 | 3 | 0 | 1 | 1 | 0 | 0 |
| [#130](https://github.com/TOAOsanjay/Manage-Next/issues/130) Secure sign-in and recovery ceremonies | open | 28 | 0 | 0 | 20 | 6 | 0 | 2 |
| [#133](https://github.com/TOAOsanjay/Manage-Next/issues/133) Secure federated sign-in | open | 3 | 0 | 0 | 3 | 0 | 0 | 0 |
| [#140](https://github.com/TOAOsanjay/Manage-Next/issues/140) Control scoped membership changes | open | 7 | 0 | 1 | 6 | 0 | 0 | 0 |
| [#181](https://github.com/TOAOsanjay/Manage-Next/issues/181) Protect privileged sign-in gateways | open | 7 | 0 | 0 | 7 | 0 | 0 | 0 |

Domain-only operations are owned by [participation workflows](https://github.com/TOAOsanjay/Manage-Next/issues/138), [backup and recovery execution](https://github.com/TOAOsanjay/Manage-Next/issues/146), [templated message delivery](https://github.com/TOAOsanjay/Manage-Next/issues/165) and the [scoped entity lifecycle](https://github.com/TOAOsanjay/Manage-Next/issues/72), or they execute erasure inside the support, feedback and communications blocks under the data-rights policy of #52. All four owning issues are open.

## What landed, and the evidence

The acceptance path of the family issue is now true end to end with synthetic identities: invite a member, restrict that member's access, revoke a session. [Member access](member-access.md) delivers it as one independently configurable block per solution, building on the existing solution grant, the local gateway's authentication and fresh-authentication hook, the shared form and CSRF contract, and the shared snapshot writer. It adds no second authentication store: no credentials, cookies or password material are stored by the block.

Two independent example solutions exercise it: Workshop in English and Library in Dutch, with different roles, expiry windows and operator grants. The local evidence is:

```sh
python3 -m unittest discover -s tests -p test_member_access.py
python3 -m unittest discover -s tests -p test_personal_profile.py
```

The first command covers the acceptance path in both solutions and both languages, invitation expiry, malformed, unknown, replayed and foreign tokens, single use, invitation revocation, cross-solution and cross-identity session denial, revoked-session reuse, acting-session protection, sign-out, least-privilege grants, self-restriction and last-owner protection, CSRF, confirmation, fresh authentication through the real local gateway, stale forms, unavailable and invalid snapshots, and invalid configuration. The second covers the already delivered profile and activity operations.

## Tracing gap found

The inventory records no operation for redeeming a collaborator invitation, although the acceptance path requires it and the source reaches membership creation through that step. This pass implements the redemption as a single-use, identity-bound, expiring token exchange and records the missing row as a tracing gap against the [inventory issue](https://github.com/TOAOsanjay/Manage-Next/issues/11) and [collaborator invitations](https://github.com/TOAOsanjay/Manage-Next/issues/88). The family is therefore reconciled, not fully traced.

## Limits

- No named service owner has accepted a destination or policy scope for any operation in this family. [Service operations](https://github.com/TOAOsanjay/Manage-Next/issues/41) and [security governance](https://github.com/TOAOsanjay/Manage-Next/issues/42) remain open, and the inventory's confirmed named accountability count stays at zero.
- The published counts in the [operation inventory](operation-inventory.md) are unchanged by this pass. A delivered synthetic capability is a delivery link, never an acceptance, and the family is not fully traced.
- Delivered capability is synthetic and local. It is not a production identity boundary, it does not prove deployed behavior, permissions or recovery, and it uses no real identities, production access or spending.
- Expiry is enforced at read and decision time. Background retention purges, invitation resend through a messaging boundary, device revocation, administrative account creation and lookup, administrative role grants, ending a selection of several sessions at once, and partial-failure reporting across separate upstream stores remain with their linked issues.
