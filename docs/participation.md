# Protect participation workflows

English | [Nederlands](participation.nl.md)

Run a solution's synthetic invitations and participation in one register, with the capability and the content kept strictly separate: an **access link** is a scoped token that is shown exactly once and journaled only as its SHA-256 digest, participant **messages and submissions** stay in permission-protected solution-local files, and the journal records references — never tokens, never content. Consent gates participation: without an explicit consented response, submission and calendar access stay closed. Content is private by default: a register export is minimized, and including private content requires the organizer's typed confirmation and a fresh passphrase, as does erasing participant data.

This block is for synthetic exercises only ([#138](https://github.com/TOAOsanjay/Manage-Next/issues/138)). Participants, invitations and messages are fictional; reminders are handed to a solution-local test receiver, never to a live channel. Capability possession is treated as sensitive: whoever holds a token holds access, so tokens are single-scope, expiring, revocable and never echoed into the journal, exports or transcripts.

## Try the participation workflow

Use a temporary directory in an interactive terminal. Choose a throwaway passphrase, not an account password.

```sh
demo=$(mktemp -d)
python3 - "$demo" <<'PY'
import getpass, hashlib, json, os, pwd, secrets, sys
from pathlib import Path

root = Path(sys.argv[1])
user = pwd.getpwuid(os.getuid()).pw_name
phrase = getpass.getpass("New demo exercise passphrase: ")
if not phrase or len(phrase) > 1024:
    raise SystemExit("Use a nonempty passphrase of at most 1024 characters.")
salt = secrets.token_bytes(16)
digest = hashlib.scrypt(phrase.encode(), salt=salt, n=2**15, r=8, p=1, maxmem=64 * 1024**2)
(root / "participation-events.json").write_text("[]\n", encoding="utf-8")
submissions = root / "submissions"
submissions.mkdir(exist_ok=True)
os.chmod(submissions, 0o700)
config = {"version": 1, "name": "Demo", "mode": "synthetic-test-only",
          "scope": "synthetic-demo", "events": "participation-events.json",
          "readers": [user], "organizers": [user],
          "credentials": {user: {"salt": salt.hex(), "verifier": digest.hex()}},
          "endpoint": "receive.sock", "submissions": "submissions", "valid_days": 30}
path = root / "participation.json"
path.write_text(json.dumps(config, indent=2) + "\n", encoding="utf-8")
path.chmod(0o600)
PY
python3 participation.py "$demo/participation.json" design \
  --greeting 'Synthetic welcome: a fictional workshop series, no real data.' \
  --reminder-days 3 --feedback on --calendar on
python3 participation.py "$demo/participation.json" invite workshop-one --days 7
python3 participation.py "$demo/participation.json" show
# Answer with the token shown once by the invite command:
# python3 participation.py "$demo/participation.json" respond --token TOKEN --consent \
#   --message 'Synthetic participant message.' --feedback 'Synthetic feedback.'
# python3 participation.py "$demo/participation.json" submit --token TOKEN --text 'Synthetic entry.'
# python3 participation.py "$demo/participation.json" calendar --token TOKEN
# python3 participation.py "$demo/participation.json" rights --token TOKEN
```

`remind PARTICIPANT` hands one JSON line — `version`, `kind` (`participation-reminder`), `scope`, `participant`, `idempotency_key`, `time` — to the solution-local Unix socket at `endpoint` and requires its `OK` acknowledgment; a receiver acknowledges one message per idempotency key, so a retry after a lost acknowledgment cannot deliver twice. A missing, refused or unacknowledged receiver is an honest failure: no reminder event is recorded. `import --source FILE` issues invitations in bulk from a solution-local JSON array of `{"participant": …, "days": …}` entries, all-or-nothing; every token is shown once, in order. `export` prints the minimized register as JSON; `export --content` adds the private participant text behind the `EXPORT` (`EXPORTEREN` with `PARTICIPATION_LANG=nl`) ceremony. `revoke PARTICIPANT` kills the capability; `erase PARTICIPANT` removes all stored participant content behind the `ERASE` (`VERWIJDEREN`) ceremony, keeping only the content-free audit trail. `rights --token TOKEN` is the participant's own data-right: it prints exactly that participant's stored record and content, and nothing of anyone else.

## Configure a solution

- Use the [version 1 access contract](audit-log.md#audit-block-contract-version-1), a separate private directory and a distinct `scope` for each solution. Set `mode` to `synthetic-test-only`. The configuration has exactly the fields `version`, `name`, `mode`, `scope`, `events`, `readers`, `organizers`, `credentials`, `endpoint`, `submissions` and `valid_days`; unknown or duplicate keys are refused.
- Grants are exact OS account names and none implies another: `readers` inspect (`show`), `organizers` configure the design, issue and import invitations, export, remind, revoke and erase. Every organizer needs a `credentials` entry: a salted scrypt verifier (32 hex salt, 128 hex verifier), never a passphrase. Do not copy credentials across solutions.
- Participant commands (`respond`, `submit`, `calendar`, `rights`) are gated by the capability token alone — the token *is* the scoped authorization; possession is sensitive. Tokens are 64 hex characters, shown once at issuance, and stored only as their SHA-256 digest. A revoked, erased, expired or foreign-solution token is refused with the same message as an unknown one, so a refusal never confirms that a link once existed.
- `events` is the solution-local journal; initialize it as `[]` and use commands rather than editing it. The journal records successful actions with scope, time, actor, action, outcome and data. It never contains tokens, passphrases, message text or submissions — a response records consent and content flags, a submission records its digest and character count. Protect and back up the journal; it is not tamper-proof. A missing, invalid or foreign journal is unavailable, not an empty register.
- `submissions` is the solution-local directory for private participant content: one `0700` directory per participant holding `message.json`, `feedback.json` and numbered submission files, each `0600`, each with `version`, `scope`, `participant`, `time`, `kind` and `text`. `endpoint` is the solution-local Unix socket of the reminder receiver; it must stay inside the solution directory. `valid_days` (1–365) bounds how far an invitation may expire; `--as-of` shifts only expiry and reminder-window classification for inspection — recorded events always stamp the real time, and the organizer mutations (`design`, `invite`, `import`, `revoke`, `erase`) never accept it.
- The invitation design (`design --greeting … --reminder-days N [--feedback on|off] [--calendar on|off] [--retention-days N]`) gates issuing: no design, no invitations. Feedback and calendar access are opt-in per solution; a response carrying feedback is refused while the design does not request it, and calendar access is refused while the design does not offer it. Reminders are rate-limited to one per participant per `reminder_days` window.

The deployment operator controls configuration and filesystem access; these checks do not isolate users who can directly alter those files.

Exit code `0` means success, `1` means denied, expired, duplicated, rate-limited, unavailable, unconfirmed or not recorded, and `2` means invalid arguments or configuration. Run the synthetic CLI, terminal and register checks with:

```sh
python3 -m unittest discover -s tests -p test_participation.py -v
MN_BACKEND=rust python3 tests/harness.py discover -s tests -p test_participation.py -v
(cd rust && cargo test -p addon-participation)
```

The same acceptance file judges the Python block and the Rust addon (`rust/crates/addon-participation`, binary `mn-participation`); the Rust build needs `cargo build --workspace` in `rust/` first.
