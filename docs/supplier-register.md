# Inspect suppliers and record review decisions

English | [Nederlands](supplier-register.nl.md)

The local supplier register shows contract expiry, separate contract and data-processing agreement review statuses, and linked risk and cost evidence. A review does **not** extend a contract, authorize processing or constitute legal approval. Use only synthetic data. The command does not contact suppliers or external services.

## Try two independent solutions

Run this from the checkout in an interactive terminal. Use a new throwaway passphrase for the Workshop reviewer; do not reuse an account password. The Library account in this example can read but cannot record reviews.

```sh
demo=$(mktemp -d)
cp -R examples/workshop examples/library "$demo/"
python3 - "$demo" "$(id -un)" <<'PY'
import getpass, hashlib, json, secrets, sys
from pathlib import Path

root, user = Path(sys.argv[1]), sys.argv[2]
for name in ("workshop", "library"):
    path = root / name / "suppliers.json"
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
python3 suppliers.py "$demo/workshop/suppliers.json" --as-of 2026-07-07
SUPPLIERS_LANG=nl python3 suppliers.py "$demo/library/suppliers.json" --as-of 2026-07-07
python3 suppliers.py "$demo/workshop/suppliers.json" \
  --review practice-supplier contract reviewed --reason 'Synthetic contract checked'
SUPPLIERS_LANG=nl python3 suppliers.py "$demo/workshop/suppliers.json" \
  --review practice-supplier processing follow-up --reason 'Fictieve opvolging nodig'
```

Workshop shows an expired contract, a measured EUR zero and a different cost that was not measured. Library has independent records and a measured USD amount, even where the lookup keys match. To record a review, check the proposed status and reason, type `RECORD` (`VASTLEGGEN` in Dutch), and re-enter the solution-specific review passphrase. Each change requires both steps. Rerun the read command to see the decision. `--as-of` changes only the date used for the expiry check, not the review history. A contract remains valid through its configured expiry date for that check; the default check date is today in UTC.

## Configure a solution

Use the [version 1 solution access contract](audit-log.md#audit-block-contract-version-1), a separate private directory per solution, and a distinct `scope` ID for each solution. Configuration is trusted local deployment input, not a way to grant yourself access. Protect configuration, verifier, source and journal files with filesystem permissions. The command checks the current OS account against `readers`; `reviewers` maps a subset of those accounts to distinct salted review passphrase verifiers, as generated above. Do not copy credentials across solutions. An empty `reviewers` object makes the register read-only.

- Set `mode` to `synthetic-test-only`. `suppliers`, `risks`, `costs` and `review_events` are separate solution-local relative paths. Each source file contains `mode`, the matching `scope` and a `records` object keyed by ID. IDs start with a lowercase ASCII letter, use lowercase ASCII letters, digits or hyphens, and contain at most 64 characters.
- Each supplier has `name`, `contract` and `processing` document reference IDs, `expires` (`YYYY-MM-DD`), and the `risk` and `cost` evidence IDs. When changing a document, configure a new reference ID. Contract decisions also reset to pending when the expiry date changes; older decisions stay in the journal. Deploy source updates by atomic replacement.
- Each risk contains a `title` and `owner`. Each cost contains measured `amount_minor` (a nonnegative integer), a three-letter uppercase `currency`, and UTC dates `period_start` (inclusive) and `period_end` (exclusive). Do not put estimates or forecasts in the measurement file. A missing cost ID in a valid source is **not measured**; a missing, invalid or foreign source is **unavailable**. Neither is zero.
- The first successful review creates `review_events` in an existing directory. Statuses are `pending`, `reviewed` and `follow-up`; provide a reason of 1–200 printable characters. Each recorded decision carries the solution, supplier, document revision, status, reason and the [audit log fields](audit-log.md#audit-block-contract-version-1). The journal is also the status store: do not edit or delete it to change a status. It is an operational audit trail, not a tamper-proof store. Missing or invalid risk and cost evidence is reported independently of review status.

Exit code `0` means the register was shown or a decision was recorded. `1` means access was denied, the register or journal could not be used, or no decision was recorded. `2` means invalid arguments or configuration. Run the synthetic CLI and terminal acceptance tests with `python3 -m unittest discover -s tests -p test_suppliers.py -v`.

For the family-wide acceptance path and the disposition of every recorded operation, see [the finance family record](finance-family.md).
