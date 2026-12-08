# Plan and review a local publication

English | [Nederlands](publications.nl.md)

Draft bilingual copy, have a different operator review it, and schedule it for a local test channel. A publisher explicitly dispatches it once due. No background job runs, and even a successful dispatch sends nothing outside the solution.

## Exercise with synthetic content

Copy `examples/workshop` or `examples/library` to a private exercise directory. Each comes with a blank journal, different channels and example copy. Use two distinct local OS accounts for authorship and review. Use the reviewer or another account for scheduling and dispatch. The workflow takes the identity from the OS, not a command-line flag or environment variable. Give only these trusted exercise accounts filesystem access to the directory; the application grants do not protect against a user who edits those files directly.

Add the account names to `readers` in the copied `publications.json`. Add each writing account to `operators` with `grants` and a `credential` object. Use `author` for the writer, `review` for the reviewer, and `schedule` and `publish` as needed for the dispatcher. To generate each `credential`, run the following in a private terminal and use a unique throwaway exercise passphrase, not your OS password:

```sh
python3 - <<'PY'
import getpass, hashlib, json, secrets
phrase = getpass.getpass('New exercise passphrase: ')
if not phrase or len(phrase) > 1024:
    raise SystemExit('Use a nonempty passphrase of at most 1024 characters.')
salt = secrets.token_bytes(16)
verifier = hashlib.scrypt(phrase.encode(), salt=salt, n=2**15, r=8, p=1, maxmem=64 * 1024**2)
print(json.dumps({'salt': salt.hex(), 'verifier': verifier.hex()}))
PY
```

Keep the verifier in the private manifest only; do not commit the edited manifest. Set `solution` and `copy` to the paths of the copied `publications.json` and `publication-copy.json` in each operator's shell. Use `PUBLICATIONS_LANG=nl` for Dutch prompts. Confirm each write with `CONFIRM` (`BEVESTIG` in Dutch), then enter the exercise passphrase without echo.

```sh
# Author (Workshop)
python3 publications.py "$solution" draft practice --channel notice-board --copy "$copy"
python3 publications.py "$solution" submit practice --revision 1
# Reviewer, a different account
python3 publications.py "$solution" show practice
python3 publications.py "$solution" approve practice --revision 2
# Scheduler: set due to a future UTC time, e.g. 2030-01-01T11:00:00Z
python3 publications.py "$solution" schedule practice --revision 3 --at "$due"
# Publisher: run at or after due; an early dispatch is refused
python3 publications.py "$solution" dispatch practice --revision 4
python3 publications.py "$solution" show practice
```

Library uses `catalog-board`. Only the author can edit or submit a draft. Use `edit ID --revision N --copy FILE` before submission. Both translations are shown for review. A rejection ends the workflow for that ID. A stale revision or a conflicting change during confirmation requires `show` and a new confirmation. The scheduled time uses `YYYY-MM-DDTHH:MM:SSZ`; it must still be in the future when scheduling is recorded.

## Provider boundary and stored results

Each manifest uses the [version 1 access contract](audit-log.md#audit-block-contract-version-1), `mode: synthetic-test-only`, a unique `scope`, a solution-local `journal`, and named `channels`. Only `provider: local-test` is accepted. `behavior: accept` records a local receipt; Workshop's `closed-board` (`refuse`) and `offline-board` (`fail`) exercise refusal and failure. Both outcomes are terminal for that ID and produce no receipt. `list` and `show` are available to scoped readers. No adapter credential, endpoint or external delivery is supported.

The local provider has no side effects outside the journal. Under one lock, the workflow confirms the revision and schedule, checks for a previous dispatch or the same bilingual copy already published on that channel, and records the outcome. The local receipt identifies the reviewed copy in that same journal. The journal must exist, match the solution scope, and remain private. A missing or invalid journal blocks changes instead of starting over. Use synthetic copy only; the journal keeps both translations and the action history, not operator credentials.

Exit `0` means success, `1` means refused, failed, unavailable, or not recorded, and `2` means invalid arguments, copy or configuration. Run the synthetic operator checks with `python3 -m unittest discover -s tests -p test_publications.py -v`.

For the family-wide acceptance path and the disposition of every recorded communication and moderation operation, see [the communication family record](communication-family.md).
