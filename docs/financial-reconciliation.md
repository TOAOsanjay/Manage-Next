# Reconcile financial records and supporting documents

English | [Nederlands](financial-reconciliation.nl.md)

Compare a local package of **synthetic test records** with a solution’s [finance ledger](financial-reports.md). Preview matches, record an import with its evidence, or void an import without losing the original decision. A match means that the entry ID, UTC timestamp, category and minor-unit amount agree. It does not verify a payment, amend the ledger or send data anywhere. Do not use real invoices, production data or live providers.

## Try two independent solutions

Use private copies and replace the example account with your local OS account:

```sh
demo=$(mktemp -d)
cp -R examples/workshop examples/library "$demo/"
python3 - "$demo" "$(id -un)" <<'PY'
import json, sys
from pathlib import Path

for name in ("workshop", "library"):
    root = Path(sys.argv[1]) / name
    for file in ("finance.json", "reconciliation.json"):
        path = root / file
        config = json.loads(path.read_text(encoding="utf-8"))
        for grant in ("readers", "exporters", "reviewers", "importers", "correctors", "document_readers"):
            if grant in config:
                config[grant] = [sys.argv[2]]
        for supplier in config.get("suppliers", {}):
            config["suppliers"][supplier] = [sys.argv[2]]
        path.write_text(json.dumps(config), encoding="utf-8")
PY
workshop="$demo/workshop/reconciliation.json"
library="$demo/library/reconciliation.json"
python3 reconciliation.py "$workshop" --preview local-export
python3 reconciliation.py "$workshop" --import local-export --reason 'Matches the sample ledger'
python3 reconciliation.py "$workshop" --inspect local-export example-parts
python3 reconciliation.py "$workshop" --document local-export example-parts
python3 reconciliation.py "$workshop" --void local-export example-parts --reason 'Incorrect sample evidence'
FINANCE_LANG=nl python3 reconciliation.py "$library" --preview local-export
```

Without an action, the command lists visible imports and their current status. `--inspect` shows the recorded decisions and reasons without document text. `--document` writes only the selected evidence to standard output, including after a void. Redirect it only to an authorized destination. English is the default; `FINANCE_LANG=nl` selects Dutch help and messages. Prepare reasons without document contents.

## Configure a solution

| Field | Contract |
| --- | --- |
| `version`, `name`, `readers` | Contract version `1`, the finance solution’s name, and its allowed local OS accounts for reconciliation. The operator must also be a reader in the finance configuration. |
| `finance` | Relative path to the solution’s version 1 finance configuration. Its ledger, synthetic policy, jurisdiction, currency and category definitions apply. |
| `sources` | Map of source keys to separate solution-local package files. Keys use lowercase ASCII letters, digits or hyphens and start with a letter. Commands accept source keys, not filenames. |
| `suppliers` | Map of supplier keys to subsets of `readers`. Invoice metadata, decisions and documents are visible only for granted suppliers. A generic financial record has no supplier restriction. |
| `importers`, `correctors`, `document_readers` | Separate subsets of `readers`. Each authorizes only its named action and does not widen supplier visibility. An import requires visibility for every record in the file. |
| `journal` | Separate solution-local file in an existing private directory. The first successful decision creates it. |

A package is UTF-8 JSON (up to 2 MiB), with `mode: synthetic-test-only`, `source`, `solution`, `jurisdiction`, `currency` and a nonempty `records` array. The source and scope must match the configuration. Each record has an `id` and `entry` (letters, digits, hyphens or underscores), canonical UTC `time` (`YYYY-MM-DDTHH:MM:SSZ`), a configured `category`, nonnegative integer `amount_minor`, and nonblank plain-text `document` (up to 16,384 characters). Set `supplier` to `null` for a generic record or to a configured supplier key for an expense invoice. The invoice `id` is the supplier’s invoice identifier; use the same identifier across sources. Publish complete files by atomic replacement. A package cannot choose a path, external URL or provider.

## Recover from conflicts and interruptions

- When a package contains malformed, unauthorized, conflicting or unmatched new records, no new record from it is imported. An exact retry is acknowledged without a second decision. If a valid package contains identical existing records and new matches, only the new matches are recorded.
- A ledger entry can have one active import. An existing source and record ID cannot be reused with changed values or evidence. The same supplier invoice ID also cannot be imported through a second source, including after a void. A correction voids the original explicitly; if appropriate, import a separately identified replacement.
- If a write reports failure, inspect or retry the same decision. Retrying a void with the same reason does not add another decision; changing the reason on a voided import is reported as a conflict. Keep the journal: removing it destroys the historical decisions and duplicate checks.
- Keep configuration, source files and the journal in trusted private directories with OS permissions that protect direct file access. The journal includes private document text. Use it as the [audit viewer’s event source](audit-log.md) only within the same private solution; the viewer projects time, actor, action and outcome, not document text. The journal is not a tamper-proof store.

Exit `0` means success, including an exact retry or an empty visible list; `1` means unavailable, denied, not found, unmatched or conflicting; `2` means invalid arguments or configuration.

## Verify locally

```sh
python3 -m unittest discover -s tests -p test_reconciliation.py -v
```

The tests use only synthetic files, independent solutions and local processes. They exercise both languages, scoped decisions, malformed records, duplicate imports, concurrent retries and failures before and after the journal replacement.

For the family-wide acceptance path and the disposition of every recorded operation, see [the finance family record](finance-family.md).
