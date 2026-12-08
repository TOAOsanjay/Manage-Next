# Manage memberships and relationships

English | [Nederlands](memberships.nl.md)

The local membership register records who is a member of a solution, which role they hold, and which relationships connect members to partner organizations. A recorded membership is **not** a real account, grants no legal authority and changes no other system. Removal is reversible: the ID can be reused and starts a fresh membership; permanent erasure is a separate governed flow. Use only synthetic data. The command does not contact members, organizations or external services.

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
    path = root / name / "memberships.json"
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
python3 memberships.py "$demo/workshop/memberships.json"
MEMBERSHIPS_LANG=nl python3 memberships.py "$demo/library/memberships.json"
python3 memberships.py "$demo/workshop/memberships.json" \
  --set-role ada-w viewer --reason 'Synthetic rotation'
python3 memberships.py "$demo/workshop/memberships.json" \
  --remove-member bob-w --reason 'Synthetic offboarding'
MEMBERSHIPS_LANG=nl python3 memberships.py "$demo/workshop/memberships.json" \
  --add bob-w 'Bob Reused' viewer --reason 'Fictief hergebruik'
```

Workshop and Library keep independent members and relationships; neither solution shows the other's names, and an account missing from `readers` is denied outright. Each change previews its effect, then requires typing `RECORD` (`VASTLEGGEN` in Dutch) and re-entering the solution-specific review passphrase. Removing a member atomically ends their active relationships. Reusing a removed member ID starts a fresh membership with a new join time and the requested role; the old role and the ended relationships never return.

## Configure a solution

Use the [version 1 solution access contract](audit-log.md#audit-block-contract-version-1), a separate private directory per solution, and a distinct `scope` ID for each solution. Configuration is trusted local deployment input, not a way to grant yourself access. Protect configuration, verifier and journal files with filesystem permissions. The command checks the current OS account against `readers`; `reviewers` maps a subset of those accounts to distinct salted review passphrase verifiers, as generated above. Do not copy credentials across solutions. An empty `reviewers` object makes the register read-only.

- Set `mode` to `synthetic-test-only`. `events` is a separate solution-local relative path. The journal is also the state store: do not edit or delete it to change a membership. It is an operational audit trail, not a tamper-proof store. The first successful change creates the file in an existing directory.
- Member and relationship IDs start with a lowercase ASCII letter, use lowercase ASCII letters, digits or hyphens, and contain at most 64 characters. Relationship IDs are never reused, not even after the relationship ends. Member IDs may be reused only after removal, and the reuse begins a fresh membership.
- Roles are `administrator`, `editor` and `viewer`; relationship kinds are `partner`, `client` and `community`. Member names and organization names are printable text of 1-200 characters.
- Every change carries a reason of 1-200 printable characters and records the solution scope, UTC time, actor, action, outcome and subject fields, on top of the [audit log fields](audit-log.md#audit-block-contract-version-1). A change is refused when the journal grew since it was inspected; inspect it again and retry.

Exit code `0` means the register was shown or a change was recorded. `1` means access was denied, the journal could not be used, the change conflicted, or nothing was recorded. `2` means invalid arguments or configuration. Run the synthetic CLI and terminal acceptance tests with `python3 -m unittest discover -s tests -p test_memberships.py -v`.
