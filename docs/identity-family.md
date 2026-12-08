# Identity, invitations and sessions family

[Nederlands](identity-family.nl.md)

This record reconciles the identity, invitations and sessions family ([issue #14](https://github.com/TOAOsanjay/Manage-Next/issues/14)) against the [operation inventory](operation-inventory.md), not against a menu. It links every recorded in-scope operation to a delivered implementation with local evidence or to a linked delivery issue, and records dispositions for domain-only and retired operations. Everything here is a synthetic exercise: no live system, real credential, customer data or spending is involved, and no named service-owner accountability is conferred.

## Recorded scope

Scope comes from the inventory's delivery links: an operation is in scope when at least one of its linked delivery issues is #14 or one of its thirteen sub-issues. That selects **128 distinct recorded operations**. The row-level reconciliation with the inventory's operation identifiers stays private; the prose below links each operation publicly. Destinations are provisional classifications from the inventory, not approved operational ownership. "Delivered" means a synthetic capability with local tests, never approved live behavior.

| Disposition | Operations |
| --- | ---: |
| Delivered | 52 |
| Partial: part is delivered and tested, the named remainder stays with its linked issue | 8 |
| Planned: not delivered here, the linked open issue owns delivery | 41 |
| Domain-only: another family's block executes it, that family's open issue owns delivery | 24 |
| Retired by project-owner decision | 2 |
| Retirement proposed in the inspected source, approval not confirmed | 1 |

An operation may link more than one delivery issue, so the per-issue counts below overlap. Every operation that is not delivered keeps an open linked issue; no duplicate issue was filed. The acceptance path of #14 is proven end to end in [member access](member-access.md): invite a member, restrict that member's access, revoke a session.

## Sessions

Inspecting active sessions and their details, ending a selected session, ending all eligible sessions of an account, inspecting personal sessions, ending one or all other personal sessions, and signing out locally or everywhere are delivered in `member_access.py` ([#48](https://github.com/TOAOsanjay/Manage-Next/issues/48)), witnessed by `tests/test_member_access.py`. Creating, reading and deleting session records in the solution's own session store are delivered by the same block: a session is bound to the authenticated identity, the acting session cannot be ended administratively, and explicit sign-out stays available.

Expiring session and ephemeral identity state is partial: expiry is enforced when a page is read and when a decision is made, while the background purge that removes expired records is not delivered and stays in #48. Ending a selection of several sessions at once and updating session activity are not delivered and stay in #48, together with accurate partial-failure reporting across separate upstream stores, which a single solution directory cannot model. Inspecting the current scoped operator session is not delivered and stays in #48. Signing out of a scoped operator session is domain-only: the participation block executes it under [#138](https://github.com/TOAOsanjay/Manage-Next/issues/138).

## Collaborator invitations

Inspecting pending collaborator invitations, inviting a collaborator and revoking a pending invitation are delivered in `member_access.py` ([#88](https://github.com/TOAOsanjay/Manage-Next/issues/88)), witnessed by `tests/test_member_access.py`. An invitation token is random, shown once, stored only as a digest, bound to the invited identity, single use and expiring; the tests exercise expiry, malformed, unknown, replayed and foreign tokens, and revocation.

Expiring unused collaborator invitations is partial: expiry is enforced at read and decision time, while the retention purge stays in #88. Resending an invitation through an explicit messaging boundary, inspecting scoped collaborator connections and preparing a collaborator access request locally are not delivered and stay in #88.

## Accounts and roles

Blocking an account, unblocking an account, granting a scoped role and revoking a scoped role are delivered in `member_access.py` ([#82](https://github.com/TOAOsanjay/Manage-Next/issues/82)), witnessed by `tests/test_member_access.py`. Restriction is one audited role-and-status transition; blocking ends that member's sessions and refuses new ones, self-restriction is refused, and the last active owner cannot be demoted or blocked.

Creating or resolving an account is partial: redemption creates a membership for an identity the solution already knows, while administrative creation and resolution stay in #82. Inspecting linked collaborators and devices is partial: the member list with role and status is delivered, device detail is not. Inspecting and filtering accounts, inspecting account roles, addresses and sessions, granting an administrative role, revoking administrative access, revoking a linked device and resolving a protected account lookup for sign-in are not delivered and stay in #82.

## Personal profile and activity

Inspecting the signed-in account profile, updating the personal display name or language, and inspecting recent personal activity are delivered in `personal_profile.py` and `account_preferences.py` ([#122](https://github.com/TOAOsanjay/Manage-Next/issues/122), closed), witnessed by `tests/test_personal_profile.py` and `tests/test_account_preferences.py`. Reading summaries for associated managed scopes is domain-only and stays with the open [scoped entity lifecycle](https://github.com/TOAOsanjay/Manage-Next/issues/72). Purging expired account address-change requests is not delivered; it links #122 and [#52](https://github.com/TOAOsanjay/Manage-Next/issues/52) and stays with the open #52. A closed delivery issue is a link to a delivered synthetic capability, not a claim that every linked operation is delivered.

## Account recovery

Requesting, confirming and removing an account address change, requesting, confirming and removing an additional personal address, resetting another account's authentication factor, inspecting another account's factor status, and inspecting accounts lacking required strong factors are not delivered. All nine stay in [#83](https://github.com/TOAOsanjay/Manage-Next/issues/83), which requires an approved recovery policy before any production recovery path is enabled.

## Personal authentication factors

Inspecting, enrolling, renaming and removing personal passkeys, enrolling and disabling an authenticator, enabling and disabling a second factor, replacing personal recovery codes, completing a fresh authentication challenge, inspecting personal security events, and disabling a legacy scoped authenticator are delivered in the Rust-native addon `rust/crates/addon-factors` (binary `mn-factors`, [#107](https://github.com/TOAOsanjay/Manage-Next/issues/107)), witnessed by `tests/test_auth_factors.py` and `cargo test -p addon-factors`, and documented in [personal authentication factors](auth-factors.md). Enrollment is verified: a passkey activates only after a synthetic attestation round trip and an authenticator only after a current TOTP code, so an unverified credential counts for nothing. Sensitive changes require a confirmation and fresh authentication through the gateway's reauthentication hook; the last strong factor required by the approved policy cannot be removed or disabled; cross-account changes are refused and audited; recovery material and enrollment secrets are shown exactly once; and the personal journal records events without secrets, with expired codes, revocation and failure paths tested locally. The legacy scoped authenticator disable is shared with [#130](https://github.com/TOAOsanjay/Manage-Next/issues/130), which keeps the scoped sign-in ceremonies. The fresh-authentication hook that `member_access.py` consumes from the local gateway is not a factor-management ceremony and does not itself deliver the step-up operation. This block is Rust-native (phase 2 of the Rust re-foundation): the implementation lives in the isolated addon crate and no Python module exists.

## Sign-in and recovery ceremonies

Requesting and redeeming a sign-in code, signing in with an authenticator, a recovery code or a passkey, completing a second-factor sign-in challenge, signing in with a scoped authenticator or a scoped recovery code, inspecting permitted sign-in hints, redeeming a legitimate account-to-scope sign-in handoff, opening a workspace belonging to the signed-in account, purging expired authentication codes and rate-limit records, redeeming a signed role hint for navigation, applying a shared authentication rate limit, and storing, reading and consuming time-limited authentication state are delivered in the isolated Rust addon `rust/crates/addon-signin` (binary `mn-signin`, [#130](https://github.com/TOAOsanjay/Manage-Next/issues/130)), witnessed by `tests/test_signin.py` and the addon's cargo tests, and documented in [sign-in ceremonies](signin-ceremonies.md); opening a workspace is also linked to [#140](https://github.com/TOAOsanjay/Manage-Next/issues/140). All twenty are synthetic and local: uniform denials and solution-level hints prevent identity enumeration, codes, challenges and handoffs are single-use and expire, one shared rate limit guards every credential path, sessions are `SameSite=Strict` cookies behind an Origin check, and each solution keeps its own state store and per-boot signing key, so nothing crosses the solution boundary. Destructive maintenance (purge, consume) requires a typed confirmation word plus an operator scrypt passphrase. The activation gate records an identity owner plus approved policy and decision references; the references are never the approval, which stays open in #41/#42.

Handling a retired sign-in link without creating a session is delivered by the same addon as one uniform safe 410 response for every link id, with no configuration field that reactivates anything; the retirement itself remains a proposal whose approval is not confirmed, and reactivation still requires an explicit decision. Handling retired scoped authenticator enrollment is not implemented and its retirement approval remains unconfirmed.

Six operations are domain-only under [#138](https://github.com/TOAOsanjay/Manage-Next/issues/138): requesting and redeeming a scoped operator sign-in, signing out of a scoped operator session, rejecting an identity-match suggestion, recovering a participant identity, issuing a participant recovery code and issuing a cross-device identity handoff.

## Personal data export and erasure

Requesting and retrieving an own account data export, producing the export in background and purging expired export results are not delivered and stay in [#51](https://github.com/TOAOsanjay/Manage-Next/issues/51). Notifying a requester of an export outcome is domain-only under [templated message delivery](https://github.com/TOAOsanjay/Manage-Next/issues/165).

Requesting an account erasure confirmation code, confirming and scheduling erasure, cancelling a scheduled erasure, executing due erasure in background and sending a scheduled erasure reminder are not delivered and stay in [#52](https://github.com/TOAOsanjay/Manage-Next/issues/52). Fifteen operations are domain-only: erasing support requester data, a feedback submission and subscription data execute inside the support, feedback and communications blocks under the data-rights policy of #52; planning and restoring versioned content belong to [backup and recovery execution](https://github.com/TOAOsanjay/Manage-Next/issues/146); exporting, erasing and requesting participant data, purging and deleting invitation data, exporting and erasing device data, deleting an owned participant message and removing personal author labels belong to [#138](https://github.com/TOAOsanjay/Manage-Next/issues/138); notifying a requester of erasure or refusal belongs to [#165](https://github.com/TOAOsanjay/Manage-Next/issues/165).

## Federated sign-in

Discovering federation configuration and verification keys, authorizing a federated sign-in request and exchanging a one-time federated authorization code are not delivered. All three stay in [#133](https://github.com/TOAOsanjay/Manage-Next/issues/133), and the integration stays disabled until ownership, keys and policy are approved.

## Scoped membership

Inspecting, adding and removing scoped entity members are partial: the solution-owned membership register `memberships.py`, witnessed by `tests/test_memberships.py`, inspects members, adds and removes them, changes roles with confirmation and fresh authentication, ends relationships on removal and refuses cross-solution access. [#140](https://github.com/TOAOsanjay/Manage-Next/issues/140) retains the approved access policy, verified membership, protection against losing the last required owner, and the member-authorized preparation reference and calendar reminder, which are not delivered. Inspecting the signed-in account's scoped capabilities is partial: `member_access.py` shows the caller's own role and status, while the broader capability surface stays in #140.

## Privileged sign-in gateways

Completing primary privileged sign-in through a scoped identity connector, completing an emergency gateway factor challenge, redeeming a one-time emergency recovery code, inspecting protected gateway security status, relaying approved machine identity traffic, generating or rotating emergency gateway material, and probing gateway authentication isolation are not delivered. All seven stay in [#181](https://github.com/TOAOsanjay/Manage-Next/issues/181); key custody, emergency-access and machine-identity policy are unapproved, and nothing here activates a gateway path.

## Delegated support access

Opening a scoped operator context and entering a delegated user context are retired by the [project-owner decision](https://github.com/TOAOsanjay/Manage-Next/issues/61). Neither access mode may be implemented or enabled, and neither is implemented here.

## Tracing gap found

The inventory records no operation for redeeming a collaborator invitation, although the acceptance path requires it and the source reaches membership creation through that step. `member_access.py` implements the redemption as a single-use, identity-bound, expiring token exchange, and the missing row is recorded as a tracing gap against the [inventory issue](https://github.com/TOAOsanjay/Manage-Next/issues/11) and #88. The family is therefore reconciled, not fully traced.

## Limits

- No named service owner has accepted a destination or policy scope for any operation in this family. [Service operations](https://github.com/TOAOsanjay/Manage-Next/issues/41) and [security governance](https://github.com/TOAOsanjay/Manage-Next/issues/42) remain open, and the inventory's confirmed named accountability count stays at zero.
- The published counts in the [operation inventory](operation-inventory.md) are unchanged by this record. A delivered synthetic capability is a delivery link, never an acceptance.
- Delivered capability is synthetic and local. It is not a production identity boundary and proves nothing about deployed behavior, permissions or recovery.
- `member_access.py` adds no second authentication store. Authentication stays with the local gateway's `REMOTE_USER` and reauthentication hook; the block stores membership, invitation digests and session records only.
- The local evidence is `python3 -m unittest discover -s tests -p test_member_access.py`, together with `test_personal_profile.py`, `test_account_preferences.py` and `test_memberships.py` for the operations delivered elsewhere, and `test_auth_factors.py` plus `cargo test -p addon-factors` for the Rust-native factor block (build first with `cargo build --workspace` in `rust/`). The acceptance path was also walked in a real browser in English and Dutch against the loopback command.
