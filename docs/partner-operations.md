# Govern scoped partner operations

[Nederlands](partner-operations.nl.md)

The local partner workspace governs a scoped partner exercise: managed rooms, assigned resources, displays, operational groups, staff and incidents, authorized display status, remote display control, device pairing and reviewed local shift handoff. Everything is a **synthetic exercise**: synthetic organizations, synthetic partner accounts and a local device adapter. A recorded command is an audit record only — **no physical control is ever activated**, no device is contacted over a network, and no grant confers real authority. Use only synthetic data.

## Try two independent solutions

Run this from the checkout in an interactive terminal. Use a new throwaway passphrase for the Workshop reviewer; do not reuse an account password. The Library account in this example can read but cannot record changes.

```sh
demo=$(mktemp -d)
cp -R examples/workshop examples/library "$demo/"
python3 - "$demo" "$(id -un)" <<'PY'
import getpass, hashlib, json, secrets, sys
from pathlib import Path

root, user = Path(sys.argv[1]), sys.argv[2]
for name in ("workshop", "library"):
    path = root / name / "partner-operations.json"
    config = json.loads(path.read_text(encoding="utf-8"))
    config["readers"] = [user]
    if name == "workshop":
        phrase = getpass.getpass("New Workshop review passphrase: ")
        if not phrase or len(phrase) > 1024:
            raise SystemExit("Use a nonempty passphrase of at most 1024 characters.")
        salt = secrets.token_bytes(16)
        digest = hashlib.scrypt(phrase.encode(), salt=salt, n=2**15, r=8, p=1, maxmem=64 * 1024**2)
        config["reviewers"][user] = {"salt": salt.hex(), "verifier": digest.hex()}
    path.chmod(0o600)
    path.write_text(json.dumps(config), encoding="utf-8")
PY
rust/target/debug/mn-partners "$demo/workshop/partner-operations.json"
PARTNERS_LANG=nl rust/target/debug/mn-partners "$demo/library/partner-operations.json"
rust/target/debug/mn-partners "$demo/workshop/partner-operations.json" \
  --display-command on room-hall --as ada --org north-org --reason 'Synthetic morning check'
rust/target/debug/mn-partners "$demo/workshop/partner-operations.json" \
  --review-handoff shift-current approve --reason 'Synthetic review'
```

Workshop and Library keep independent grants, assignments, pairings, handoffs and incidents; neither solution shows the other's data, and an account missing from `readers` is denied outright. Every change previews its effect, then requires typing `RECORD` (`VASTLEGGEN` in Dutch) and re-entering the solution-specific review passphrase. A change is refused when the journal grew since it was inspected; inspect the workspace again and retry.

## Grants, scopes and authority classes

Partner grants are journaled governance records, not credentials: they say which synthetic partner account may act, in which organization, with which authority class and in which room.

- `--issue-grant ACCOUNT ROLE --org ORG [--room ROOM] [--expires TIMESTAMP]` issues a grant. `ROLE` is exactly one authority class: `operator` (workspace actions: display commands, handoffs, incidents), `pairing` (device pairing only) or `physical` (physical control commands only). Without `--room` the grant is organization-wide; with it, the grant covers only that room. `--expires` is a canonical UTC timestamp strictly in the future; an expired or revoked grant allows nothing. One active grant per account and organization: revoke before re-issuing.
- `--revoke-grant ACCOUNT --org ORG` ends the active grant immediately. This destructive change previews what stops working.
- A scoped action (`--as ACCOUNT --org ORG`) is refused when the account has no active grant, when the grant's class does not cover the action, or when a room-scoped grant does not cover the target room. Operator actions never pair devices; pairing never commands displays; and **physical controls require the separately approved `physical` authority** — without it nothing is activated, ever.

## Scoped actions

- `--pair-device DEVICE ROOM EXPIRES --as ACCOUNT --org ORG` requests device pairing with a bounded window; `--complete-pairing DEVICE --as ACCOUNT --org ORG` completes it inside the window. An expired window is refused and a paired device never re-pairs.
- `--display-command on|off ROOM --as ACCOUNT --org ORG` commands every paired display of the room. Each device result is recorded honestly: an offline device is journaled as `unavailable`, never as a simulated success, and the summary reports how many targets were reached (partial failure).
- `--physical-command lock|unlock DEVICE --as ACCOUNT --org ORG` records a physical control command for a paired door. The command is recorded only; the block activates nothing. An offline device is recorded as `unavailable`.
- `--submit-handoff SHIFT ROOM SUMMARY --as ACCOUNT --org ORG` submits a local shift handoff for review; `--review-handoff SHIFT approve|reject` records the reviewer's decision. Only a pending handoff can be reviewed, an approved handoff is final, and a rejected handoff can be resubmitted as a fresh cycle.
- `--open-incident INCIDENT ROOM SUMMARY --as ACCOUNT --org ORG` and `--close-incident INCIDENT --as ACCOUNT --org ORG` manage incidents inside the grant's scope. A closed incident can be reopened as a fresh cycle.

## Workspace structure

- `--register-room ID NAME` and `--register-group ID NAME` register managed rooms and operational groups. Assignments and scoped actions only reach registered units.
- `--assign ITEM KIND TARGET NAME` assigns a resource, display or staff member (`KIND` is `resource`, `display` or `staff`) to a registered room or group; `--unassign ITEM` releases it. An item can hold only one active assignment: a conflicting assignment is refused until the item is released.

## Configure a solution

Use the [version 1 solution access contract](audit-log.md#audit-block-contract-version-1), a separate private directory per solution, and a distinct `scope` ID for each solution. Configuration is trusted local deployment input, not a way to grant yourself access. Protect configuration, verifier, journal and adapter files with filesystem permissions. The command checks the current OS account against `readers`; `reviewers` maps a subset of those accounts to distinct salted review passphrase verifiers, as generated above. Do not copy credentials across solutions. An empty `reviewers` object makes the workspace read-only.

- Set `mode` to `synthetic-test-only`. `events` is the journal and `devices` the local device adapter, both separate solution-local relative paths. The journal is also the state store: do not edit or delete it to change a grant or assignment. It is an operational audit trail, not a tamper-proof store. The first successful change creates the file in an existing directory.
- The device adapter lists the synthetic devices: a flat array of objects with exactly `id` (lowercase identifier), `kind` (`display` or `door`) and `online` (boolean). Editing the adapter simulates a device going offline; a missing or malformed adapter fails the device-touching surfaces closed instead of inventing status.
- IDs start with a lowercase ASCII letter, use lowercase ASCII letters, digits or hyphens, and contain at most 64 characters. Names, summaries and reasons are recorded verbatim in the journal (1-200 printable characters).
- Every change carries a reason and records the solution scope, UTC time, actor, action, outcome and its subject fields; scoped actions also record the partner account (`account`) they act for. Events from another solution's scope make the journal unreadable: the workspace fails closed rather than mixing scopes.

Exit code `0` means the workspace was shown or a change was fully recorded. `1` means access was denied, the journal or adapter could not be used, the change conflicted or was refused by a rule, or a device command was recorded without reaching every target (the honest outcomes are in the journal). `2` means invalid arguments or configuration.

## Reconciliation against the issue #135 inventory

Each operation named by [the delivery issue](https://github.com/TOAOsanjay/Manage-Next/issues/135) links to its implementation and local evidence (`tests/test_partner_operations.py` and `cargo test -p addon-partners`, both run on the commit recorded in the delivery pull request):

- Managed rooms and operational groups → `--register-room` / `--register-group`, workspace view (`test_conflicting_assignments_and_destructive_release`, `test_invalid_arguments_and_broken_storage_fail_closed`).
- Assigned resources, displays and staff → `--assign` / `--unassign` with conflicting-assignment refusal (`test_conflicting_assignments_and_destructive_release`).
- Partner grants with per-organization and per-room roles → `--issue-grant` / `--revoke-grant`, grant scope, expiry and revocation rules (`test_governance_changes_need_confirmation_and_fresh_authentication`, `test_grant_lifecycle_bounds_and_revocation`, `test_scoped_actions_enforce_grants_authority_classes_and_room_scope`).
- Authorized display status → the workspace device view, pairing state plus local adapter status (`test_workspace_read_is_scoped_per_solution`).
- Device pairing, separate from operator actions → `--pair-device` / `--complete-pairing` under the `pairing` authority, with pairing expiry (`test_pairing_expiry_completion_and_reuse`).
- Remote display control → `--display-command` under the `operator` authority, with offline devices and partial failures recorded honestly (`test_display_command_reports_partial_failure_honestly`).
- Physical control only under approved authority → `--physical-command` under the `physical` authority; recorded, never activated (`test_scoped_actions_enforce_grants_authority_classes_and_room_scope`, `test_offline_physical_device_is_recorded_as_unavailable`).
- Reviewed local shift handoff → `--submit-handoff` / `--review-handoff` (`test_handoff_review_and_incident_lifecycle`).
- Incidents inside the scope → `--open-incident` / `--close-incident` (`test_handoff_review_and_incident_lifecycle`).
- Fresh authorization for sensitive changes, destructive confirmation → the typed `RECORD`/`VASTLEGGEN` confirmation plus the fresh scrypt review passphrase on every change (`test_governance_changes_need_confirmation_and_fresh_authentication`, `test_conflicting_update_is_refused`).
- Audit and safe defaults → the journaled state store with scope/time/actor/action/outcome/reason per record; expired and revoked grants allow nothing; cross-scope, cross-organization and wrong-class actions are refused (`test_workspace_read_is_scoped_per_solution`, `test_scoped_actions_enforce_grants_authority_classes_and_room_scope`).

Dispositions for operations that are **not** delivered here:

- Authenticating partner accounts themselves (sign-in, sessions) is domain-only: the identity family owns it under [#14](https://github.com/TOAOsanjay/Manage-Next/issues/14) and [#130](https://github.com/TOAOsanjay/Manage-Next/issues/130). Grants in this block are synthetic journal records, never credentials.
- Real device integration, discovery and physical actuation are domain-only and stay disabled: activating a physical control requires an approved authority policy and its own delivery issue; this block only records commands against a local adapter.
- A background purge of expired grants, pairings and handoffs is not delivered; expiry is enforced when the workspace is read and when a change is planned, the family-wide boundary also recorded in the [identity family record](identity-family.md).
- Organization relationship management beyond this workspace (member relationships per solution) stays with the [membership register](memberships.md) under [#15](https://github.com/TOAOsanjay/Manage-Next/issues/15); no operation of this block changes memberships.
- No operation of the retired-by-decision set ([#61](https://github.com/TOAOsanjay/Manage-Next/issues/61)) is implemented or enabled here.

## Rust addon

This block is Rust-native: it was born on the Rust side of the strangler fig as the isolated addon `rust/crates/addon-partners` (binary `mn-partners`, addon id `partner-operations`); no Python module exists. The pure typed core (`workspace`) has no I/O and no clock; the journal (flock/atomic rename/fsync), scrypt confirmation and terminal-ceremony primitives live in-crate, sibling of `addon-verification`. Hosted mode (`mn-partners serve`) exposes the read-only workspace view behind the gateway identity contract; changes stay on the terminal CLI where the confirmation ceremony lives. The acceptance tests judge the addon under every backend selection through the additive harness routing:

```sh
python3 tests/harness.py discover -s tests -p test_partner_operations.py                    # default backend
MN_BACKEND=rust python3 tests/harness.py discover -s tests -p test_partner_operations.py    # Rust backend
cargo test -p addon-partners                                                               # pure core + hosted contract
```
