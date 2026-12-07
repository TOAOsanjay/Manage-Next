# Review and record synthetic changes

English | [Nederlands](change-decisions.nl.md)

Review a proposal and approve or reject it. After approval, reserve a UTC window and record a successful or failed exercise outcome. Then approve or decline rollback as a separate decision. The register does not execute, trigger or roll back anything. A failed outcome stays visible even after a rollback decision.

## Try Workshop and Library locally

Copy both examples to a private, temporary directory. In that copy, grant your local account access and create a **different throwaway passphrase for each solution**, not your login password. The checked-in examples contain no operator credentials.

```sh
umask 077
demo=$(mktemp -d)
cp -R examples/workshop examples/library "$demo/"
python3 - "$demo" <<'PY'
import getpass, hashlib, json, os, pwd, secrets, sys
from pathlib import Path

user = pwd.getpwuid(os.getuid()).pw_name
for site in ('workshop', 'library'):
    path = Path(sys.argv[1]) / site / 'changes.json'
    data = json.loads(path.read_text(encoding='utf-8'))
    phrase = getpass.getpass(f'New {site} exercise passphrase: ')
    if not phrase or len(phrase) > 1024:
        raise SystemExit('Use a nonempty passphrase of at most 1024 characters.')
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(phrase.encode(), salt=salt, n=2**15, r=8, p=1, maxmem=64 * 1024**2)
    data['readers'] = [user]
    data['operators'] = {user: {'grants': ['review', 'schedule', 'outcome', 'rollback'],
                               'credential': {'salt': salt.hex(), 'verifier': digest.hex()}}}
    path.chmod(0o600)
    path.write_text(json.dumps(data), encoding='utf-8')
PY
workshop="$demo/workshop/changes.json"
python3 changes.py "$workshop" list
CHANGES_LANG=nl python3 changes.py "$demo/library/changes.json" show maintenance
python3 changes.py "$workshop" show maintenance
python3 changes.py "$workshop" approve maintenance --reason ready
python3 changes.py "$workshop" schedule maintenance --reason maintenance-window \
  --start 2099-01-01T10:00:00Z --end 2099-01-01T11:00:00Z
python3 changes.py "$workshop" fail maintenance --reason checks-failed
python3 changes.py "$workshop" approve-rollback maintenance --reason restore-baseline
python3 changes.py "$workshop" show maintenance
```

Both solutions use `maintenance` but resolve it to different proposals. For each write, check the preview, type `CONFIRM` (`BEVESTIG` when `CHANGES_LANG=nl`), and re-enter that solution's passphrase. Use `--help` to see the decisions and their reason codes. Free-form reasons are not accepted: raw notes, credentials and internal references do not belong in the journal.

Windows must start in the future, include the start and exclude the end. Overlapping windows for one target are rejected within its solution, even if an outcome has already been recorded. Adjacent windows and overlaps between different targets are allowed. A synthetic outcome can be recorded immediately after scheduling for the exercise; the register does not wait for the window or verify that any execution occurred. Each step is recorded at most once. Rejection closes a proposal without scheduling. Rollback approval does not change the execution outcome or remove the reservation.

## Configure a solution

- Use the [version 1 access contract](audit-log.md#audit-block-contract-version-1), a separate private directory and a distinct `scope` per solution. Set `mode` to `synthetic-test-only`. `readers` contains exact local account names. `operators` maps reader accounts to a salted passphrase `credential` and `grants`. `review` allows approval or rejection, `schedule` reserves a window, `outcome` records success or failure, and `rollback` records the separately confirmed choice. A read grant alone permits only `list` and `show`.
- `proposals` and `events` are separate solution-local JSON files. The proposal file has matching `mode` and `scope` plus a `proposals` map. Each key and `target` is a lowercase ASCII identifier (letter first, then letters, digits or hyphens; at most 64 characters). Provide safe `label.en` and `label.nl` text. Other proposal fields are ignored. Keep decided proposals and their labels and target unchanged; to revise one, use a new proposal ID and retain the original.
- Initialize `events` as `[]`. The register stores ordered decisions with actor, UTC time, action, outcome and the permitted reason code. Only recorded decisions are written, including failed exercise outcomes; denied or abandoned attempts are not decisions. A missing, invalid or foreign journal is unavailable. Use `show` for reasons and windows. A separate [audit viewer configuration](audit-log.md) can point `events` to `change-events.json` for the four standard audit fields without reasons or proposal text.
- Protect the configuration, proposals and journal with filesystem permissions and backups. Direct filesystem editors can bypass application grants; the journal is not tamper-proof.

Exit `0` means success, `1` means unavailable, denied or not recorded, and `2` means invalid arguments or configuration. Run the synthetic CLI and terminal checks with `python3 -m unittest discover -s tests -p test_changes.py -v`.
