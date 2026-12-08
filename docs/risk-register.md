# Inspect and maintain a risk register

English | [Nederlands](risk-register.nl.md)

List a solution's risks, open a risk and follow its configured evidence links. Record changes to details or reassess the risk separately. A risk with **no owner decision recorded** has not been accepted. An expired or superseded acceptance remains visible in detail and history; an unavailable evidence source is a separate condition.

This register is for synthetic exercises only. Designate formal risk and control owners outside the register. Registration is not approval by the control owner. Acceptance records a reference supplied by the operator to a synthetic risk-owner decision; it does not verify the decision itself, appoint an owner or certify a control.

## Try two independent solutions

Use a temporary copy in an interactive terminal. Choose a throwaway Workshop passphrase, not an account password. The Library configuration grants read access only.

```sh
demo=$(mktemp -d)
cp -R examples/workshop examples/library "$demo/"
python3 - "$demo" <<'PY'
import getpass, hashlib, json, os, pwd, secrets, sys
from pathlib import Path

root = Path(sys.argv[1])
user = pwd.getpwuid(os.getuid()).pw_name
for name in ("workshop", "library"):
    path = root / name / "risks.json"
    config = json.loads(path.read_text(encoding="utf-8"))
    config["readers"] = [user]
    if name == "workshop":
        phrase = getpass.getpass("New Workshop exercise passphrase: ")
        if not phrase or len(phrase) > 1024:
            raise SystemExit("Use a nonempty passphrase of at most 1024 characters.")
        salt = secrets.token_bytes(16)
        digest = hashlib.scrypt(phrase.encode(), salt=salt, n=2**15, r=8, p=1, maxmem=64 * 1024**2)
        config["editors"] = [user]
        config["acceptors"][user] = {"salt": salt.hex(), "verifier": digest.hex()}
    path.chmod(0o600)
    path.write_text(json.dumps(config), encoding="utf-8")
PY
python3 risks.py "$demo/workshop/risks.json" list
RISKS_LANG=nl python3 risks.py "$demo/library/risks.json" show delivery

today=$(date -u +%F)
python3 risks.py "$demo/workshop/risks.json" update delivery --link observations:delivery-trial \
  --description 'A fictional shipment could delay the training exercise.'
python3 risks.py "$demo/workshop/risks.json" reassess delivery --level high \
  --review-on "$today" --reason 'Synthetic delivery trend reviewed'
python3 risks.py "$demo/workshop/risks.json" accept delivery --until "$today" \
  --decision exercise-decision-1 --reason 'Fictional risk-owner decision for the exercise'
python3 risks.py "$demo/workshop/risks.json" show delivery
```

Both solutions use `delivery` but resolve it to different risks and links. Before accepting, review the proposal, type `ACCEPT` (`ACCEPTEREN` with `RISKS_LANG=nl`), and re-enter the solution's acceptance passphrase. Each acceptance requires both steps. If the journal changes while the proposal is open, reopen the risk and start again.

Use `python3 risks.py --help` (or `RISKS_LANG=nl python3 risks.py --help`) for all commands, including `add`. Acceptances end after the inclusive UTC date. The next review date is independent: acceptance does not move it. Updates and reassessments make the previous acceptance no longer applicable; they do not erase it. `--as-of YYYY-MM-DD`, before `list` or `show`, checks current records against a different date; it does not reconstruct historical state and cannot be used for writes.

## Configure a solution

- Use the [version 1 access contract](audit-log.md#audit-block-contract-version-1), a separate private directory and a distinct `scope` for each solution. Set `mode` to `synthetic-test-only`. `readers` lists exact OS account names. `editors` grants registration, detail updates and reassessment; `acceptors` grants acceptance and maps accounts to salted passphrase verifiers, as generated above. Both grants require a reader entry and neither grants the other. Do not copy credentials across solutions. The deployment operator controls configuration and filesystem access; these checks do not isolate users who can directly alter those files.
- `max_acceptance_days` is a positive integer and includes the day of recording. `events` is a solution-local journal path. Initialize a new journal as `[]`, then use commands rather than editing the file. The journal stores risk state and successful actions together; each record includes scope, risk, `time`, `actor`, `action` and `outcome`. Protect and back up the journal; it is not tamper-proof. A missing, invalid or foreign journal is unavailable, not an empty register.
- `sources` maps source IDs to solution-local relative JSON paths. Each source contains `mode`, the matching `scope` and a `records` object keyed by evidence ID. A record specifies `label` and an HTTPS `url` without credentials. Risk, source and evidence IDs use lowercase ASCII letters, digits and hyphens, start with a letter, and are at most 64 characters. Use `--link SOURCE:ID` for each link when adding or replacing links, or `--clear-links` to remove them. Missing references are distinguished from unavailable sources. Links are displayed, never opened or verified by the register.

Exit code `0` means success, `1` means denied, unavailable or not recorded, and `2` means invalid arguments or configuration. Run the synthetic CLI and terminal checks with `python3 -m unittest discover -s tests -p test_risks.py -v`.

For the family-wide acceptance path and the disposition of every recorded operation, see [the security family record](security-family.md).
