# Maintain synthetic change dossiers

English | [Nederlands](change-decisions.nl.md)

Open a dossier, add notes and links, and approve or reject the proposed change. After approval, reserve a UTC window and record a synthetic exercise outcome. Add a post-implementation review before closing the dossier. The register does not execute, trigger or roll back anything. A scheduled window does not authorize execution.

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
    data['operators'] = {user: {'grants': ['dossier', 'review', 'schedule', 'outcome', 'rollback', 'post-review', 'close'],
                               'credential': {'salt': salt.hex(), 'verifier': digest.hex()}}}
    path.chmod(0o600)
    path.write_text(json.dumps(data), encoding='utf-8')
PY
workshop="$demo/workshop/changes.json"
python3 changes.py "$workshop" list
CHANGES_LANG=nl python3 changes.py "$demo/library/changes.json" show maintenance
python3 changes.py "$workshop" create board-refresh --target booking-board \
  --label-en 'Refresh the booking board' --label-nl 'Ververs het reserveringsbord'
python3 changes.py "$workshop" note board-refresh --text 'Exercise: compare fixture entries before and after'
python3 changes.py "$workshop" link board-refresh --url https://example.invalid/workshop/exercise-plan
python3 changes.py "$workshop" check-window board-refresh \
  --start 2099-01-01T10:00:00Z --end 2099-01-01T11:00:00Z
python3 changes.py "$workshop" approve board-refresh --reason ready
python3 changes.py "$workshop" schedule board-refresh --reason maintenance-window \
  --start 2099-01-01T10:00:00Z --end 2099-01-01T11:00:00Z
python3 changes.py "$workshop" fail board-refresh --reason checks-failed
python3 changes.py "$workshop" approve-rollback board-refresh --reason restore-baseline
python3 changes.py "$workshop" post-review board-refresh --summary 'The exercise missed a booking fixture; update the test set'
python3 changes.py "$workshop" close board-refresh
python3 changes.py "$workshop" show board-refresh
```

Both solutions use `maintenance` but resolve it to different seeded proposals. An ID is unique within one solution, including seeded and closed dossiers. For each write, check the preview, type `CONFIRM` (`BEVESTIG` when `CHANGES_LANG=nl`), and re-enter that solution's passphrase. Use `--help` for commands and decision reason codes. Labels, notes and review summaries are single lines of at most 240 printable characters. Links must be absolute HTTPS URLs without credentials, at most 240 characters. The register stores links as text and never opens or checks them. Use only synthetic content; do not enter credentials, private references or sensitive text in fields or command arguments.

Windows must start in the future, include the start and exclude the end. `check-window` reports overlaps for that target in the same solution without making a reservation. `schedule` checks again on save. Adjacent windows and overlaps between different targets are allowed. A recorded reservation remains on the schedule even after review or closure.

For the exercise, you can record success or failure immediately after scheduling. The register does not wait for the window or verify that anything ran. If you need a human rollback decision, record it after the outcome and before the post-implementation review. The decision does not perform rollback or alter the recorded outcome. Record what you found in `post-review`; the register saves your account, time and summary but cannot independently verify that a review took place. `close` requires that entry. A rejected proposal is terminal without a window or review; rejected and closed dossiers are read-only.

## Configure a solution

- Use the [version 1 access contract](audit-log.md#audit-block-contract-version-1), a separate private directory and a distinct `scope` per solution. Set `mode` to `synthetic-test-only`. `readers` contains exact local account names. `operators` maps reader accounts to a salted passphrase `credential` and `grants`. `dossier` permits creation, notes and links; `review` permits approval or rejection; `schedule` reserves a window; `outcome` records success or failure; `rollback` records the separately confirmed choice; `post-review` records review findings; `close` closes a reviewed dossier. A reader without grants can use `list`, `show` and `check-window`.
- `proposals` and `events` are separate solution-local JSON files. The seed proposal file has matching `mode` and `scope` plus a `proposals` map. IDs and targets start with a lowercase ASCII letter, then use lowercase ASCII letters, digits or hyphens (at most 64 characters). Provide both `label.en` and `label.nl`. Other seed fields are ignored. Once a dossier has journal entries, keep its seed ID, labels and target unchanged; to revise a seed, add a new ID and retain the original. `create` writes to the journal, not the seed file.
- Initialize `events` as `[]`. The register stores each committed entry with actor, UTC time, action and outcome; a denied, abandoned or failed write adds no entry. A missing, invalid or foreign journal is unavailable. Use `show` for dossier content and history. A separate [audit viewer configuration](audit-log.md) can point `events` to `change-events.json` for the four standard audit fields without labels, notes, links, reason codes or review summaries.
- Protect the configuration, proposals and journal with filesystem permissions and backups. Direct filesystem editors can bypass application grants; the journal is not tamper-proof.

Exit `0` means success, `1` means unavailable, denied or not recorded, and `2` means invalid arguments or configuration. Run the synthetic CLI and terminal checks with `python3 -m unittest discover -s tests -p test_changes.py -v`.
