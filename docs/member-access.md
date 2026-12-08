# Member invitations, access and sessions

[Nederlands](member-access.nl.md)

One solution-scoped block for the collaborator access lifecycle: invite a synthetic identity, let that identity redeem the invitation, restrict the resulting access, and inspect or revoke sessions. Every decision is audited in a solution-owned journal. The block stores no credentials: authentication stays with the local gateway, and the page trusts only the gateway's `REMOTE_USER` and its reauthentication hook.

This is synthetic capability for local rehearsal. It is not a production identity boundary, and no service owner has accepted a destination or policy for it. The [family reconciliation record](identity-reconciliation.md) lists what this block covers and which linked issue owns the rest.

## Try Workshop and Library locally

From the repository root, copy one example into a private temporary directory. The examples contain fictional identities and no addresses. Repeat with `library` and `catalog-owner` for the independent Dutch example, which uses different roles, expiry windows and operator grants.

```sh
solution=workshop
operator=workshop-owner
scratch=$(mktemp -d)
cp "examples/$solution/"{member-access,access-members,access-invitations,access-sessions,access-journal}.json "$scratch/"
python3 member_access.py "$scratch/member-access.json" --user "$operator"
```

Choose a temporary local password when prompted. Open the printed loopback address and sign in. For Dutch, choose **Nederlands** or start with `MEMBER_ACCESS_LANG=nl`. The solution's `readers` grant access to the page; only identities listed in `operators` hold the `invite`, `restrict` or `revoke` grant. Every change requires a confirmation, and granting or revoking access also requires the current password. A stale form cannot overwrite a later decision.

The launcher signs in one identity. To walk the whole path in a browser, start a second process for the invited identity against the same copied directory on another port, for example `python3 member_access.py "$scratch/member-access.json" --user workshop-newcomer --port 8081`. Both processes share the solution's snapshots and lock the same directory; each trusts only its own authenticated identity.

## The acceptance path

1. As the operator, start a session. The session identifier appears in the address and is bound to your authenticated identity; it is a selector, not a credential.
2. Invite a member: choose an identity the solution already knows and a scoped role. The invitation token is shown once. Copy it and hand it to the invited identity over a channel you trust. Only a digest is stored, so the token cannot be shown again.
3. As the invited identity, open **Redeem an invitation** and enter the token. Redemption works once, only for the invited identity, and only before the invitation expires. It creates the membership with the invited role.
4. As the new member, start a session and review your role and your sessions.
5. As the operator, restrict access: change the member's role to grant or revoke scoped access, or block the member. Blocking ends that member's sessions and refuses new ones. Unblocking restores access without restoring ended sessions. You cannot restrict your own access, and the last active owner cannot be demoted or blocked.
6. As the operator, revoke a session: end one session, or end all sessions of an identity. Your current session is excluded; use **Sign out** for that. As a member you can end your own other sessions without an operator grant.
7. Reuse the revoked session: the next request is refused and the page offers a new session. A session from another solution, another identity, or an expired session is refused the same way.

Inspect `access-journal.json` in the copy for actor, UTC time, action, outcome and target. Failed redemption attempts are recorded without the token. Stop the local process when finished.

## What each solution owns

- `members`, `invitations`, `sessions` and `journal` are separate relative paths inside the solution directory. They must differ from each other and from the configuration.
- `roles` lists two to eight scoped roles; `owner_role` names the role that must keep at least one active member.
- `operators` maps reader identities to grants. An operator with only `revoke` can end sessions but cannot invite or restrict.
- `invitation_hours` and `session_hours` set the expiry windows, from 1 to 720 hours. Each solution chooses its own.
- Member and invited identities must appear in `readers`. An identity from another solution is unknown here and is refused.

## Boundaries and limits

- Expiry is enforced when a page is read and when a decision is made. There is no background purge job; expired invitations and sessions stay in the snapshots until an approved retention job removes them.
- Invitations are handed over out of band. There is no resend, no messaging adapter and no delivery claim.
- Ending a selection of several sessions at once, administrative account creation and lookup, device inspection and revocation, administrative role grants, and session activity tracking are not part of this block. The [reconciliation record](identity-reconciliation.md) links each to its delivery issue.
- All state lives in one solution directory, so a change is atomic. Partial failure across separate upstream session stores is not modeled here.
- Session identifiers are random and bound to the authenticated identity. They are not bearer credentials: the gateway must authenticate every request, and a revoked, expired, unknown or foreign session is refused even with valid gateway credentials.
- Host `member_access.create_app(config_path)` at the origin root behind a trusted TLS and authentication gateway that sets WSGI `REMOTE_USER` and `manage_next.reauthenticate`. Keep the snapshots off public file routes; only the application needs write access.

## Verify locally

```sh
python3 -m unittest discover -s tests -p test_member_access.py
```

The tests exercise both independent solutions in English and Dutch: the full acceptance path, invitation expiry, malformed, unknown, replayed and foreign tokens, single use, revocation, cross-solution and cross-identity session denial, revoked-session reuse, acting-session protection, sign-out, least-privilege grants, self-restriction and last-owner protection, CSRF, confirmation, fresh authentication through the real local gateway, stale forms, unavailable and invalid snapshots, and invalid configuration. No live identities, real data, VM or cloud are needed.
