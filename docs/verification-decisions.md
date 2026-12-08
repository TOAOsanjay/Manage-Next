# Govern verification decisions and exceptions

[Nederlands](verification-decisions.nl.md)

The local verification register records which synthetic subjects await a decision, which human decision was recorded (approved or denied), and which time-bounded exceptions temporarily allow a pending subject. A recorded status is **not** legal certification, grants no legal authority and changes no other system. Legal applicability and control ownership must be confirmed before any activation; until then the block stays a synthetic exercise. Use only synthetic data. The command does not contact subjects, verifiers or external services.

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
    path = root / name / "verification.json"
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
python3 verification.py "$demo/workshop/verification.json"
VERIFICATION_LANG=nl python3 verification.py "$demo/library/verification.json"
python3 verification.py "$demo/workshop/verification.json" \
  --approve ada-v --reason 'Synthetic evidence review'
python3 verification.py "$demo/workshop/verification.json" \
  --grant-exception carol-v --expires 2027-06-01T00:00:00Z --reason 'Synthetic interim allowance'
python3 verification.py "$demo/workshop/verification.json" \
  --revoke-exception carol-v --reason 'Synthetic allowance withdrawn'
```

Workshop and Library keep independent subjects, decisions and exceptions; neither solution shows the other's names, and an account missing from `readers` is denied outright. Every change previews its effect, then requires typing `RECORD` (`VASTLEGGEN` in Dutch) and re-entering the solution-specific review passphrase. A change is refused when the journal grew since it was inspected; inspect the register again and retry.

## Decide and bound exceptions

- `--register SUBJECT NAME` starts a pending verification request. A denied subject can be registered again; the new request starts fresh and the old exception never returns. A verified subject is final in this register.
- `--approve SUBJECT` and `--deny SUBJECT` record the authorized human decision for a pending subject, with the deciding actor, UTC time and reason in the journal. Only pending subjects can be decided.
- `--grant-exception SUBJECT --expires TIMESTAMP` gives a pending subject a time-bounded allowance. The expiry is a canonical UTC timestamp (`YYYY-MM-DDTHH:MM:SSZ`) strictly in the future. One active exception per subject: a new grant is refused while an unexpired, unrevoked exception runs.
- `--revoke-exception SUBJECT` ends the active exception early. An expired exception cannot be revoked; it already allows nothing.
- Expiry is enforced when the register is read and when a change is recorded: an expired exception is shown as expired and is never an active allowance. There is no background purge; the journal keeps the history.

## Configure a solution

Use the [version 1 solution access contract](audit-log.md#audit-block-contract-version-1), a separate private directory per solution, and a distinct `scope` ID for each solution. Configuration is trusted local deployment input, not a way to grant yourself access. Protect configuration, verifier and journal files with filesystem permissions. The command checks the current OS account against `readers`; `reviewers` maps a subset of those accounts to distinct salted review passphrase verifiers, as generated above. Do not copy credentials across solutions. An empty `reviewers` object makes the register read-only.

- Set `mode` to `synthetic-test-only`. `events` is a separate solution-local relative path. The journal is also the state store: do not edit or delete it to change a decision or exception. It is an operational audit trail, not a tamper-proof store. The first successful change creates the file in an existing directory.
- Subject IDs start with a lowercase ASCII letter, use lowercase ASCII letters, digits or hyphens, and contain at most 64 characters. Subject names, reasons and exception expiries are recorded verbatim in the journal.
- Every change carries a reason of 1-200 printable characters and records the solution scope, UTC time, actor, action, outcome and subject fields. Events from another solution's scope make the journal unreadable: the register fails closed rather than mixing scopes.

Exit code `0` means the register was shown or a change was recorded. `1` means access was denied, the journal could not be used, the change conflicted, an expiry was in the past, or nothing was recorded. `2` means invalid arguments or configuration.

## Rust addon

The same contract is delivered by the isolated Rust addon `rust/crates/addon-verification` (binary `mn-verification`, addon id `verification`): the first write block on the Rust core, carrying its journal (flock/atomic rename/fsync), scrypt confirmation and terminal-ceremony primitives in-crate. Hosted mode (`mn-verification serve`) exposes the read-only register view behind the gateway identity contract; decisions stay on the terminal CLI where the confirmation ceremony lives. The acceptance tests judge both implementations unchanged:

```sh
python3 -m unittest discover -s tests -p test_verification.py                          # Python block
MN_BACKEND=rust python3 tests/harness.py discover -s tests -p test_verification.py     # Rust addon
```
