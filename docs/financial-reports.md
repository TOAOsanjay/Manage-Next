# Read financial reports and review tax-preparation records

English | [Nederlands](financial-reports.nl.md)

This local command reports income, expenses and net for the last closed UTC period. It also shows an internal tax-preparation record using a subset of categories configured for the solution. The figures come from **synthetic test data only**. They are not tax due, a filing or legal advice. Internal review is not policy approval. Production use requires separate approval from the domain-policy owner for the relevant jurisdiction and is not supported by this command.

To compare synthetic source records with the ledger and review their supporting documents, use [financial reconciliation](financial-reconciliation.md).
To record postings and close periods instead of supplying an external finance export, use the [synthetic ledger](financial-ledger.md).

## Try two independent solutions

Copy the examples to a private directory and grant your current local account access to the copies:

```sh
demo=$(mktemp -d)
cp -R examples/workshop examples/library "$demo/"
python3 - "$demo" "$(id -un)" <<'PY'
import json, sys
from pathlib import Path

for name in ("workshop", "library"):
    path = Path(sys.argv[1]) / name / "finance.json"
    config = json.loads(path.read_text(encoding="utf-8"))
    for grant in ("readers", "exporters", "reviewers"):
        config[grant] = [sys.argv[2]]
    path.write_text(json.dumps(config), encoding="utf-8")
PY
python3 finance.py "$demo/workshop/finance.json" --as-of 2026-07-07
FINANCE_LANG=nl python3 finance.py "$demo/library/finance.json" --as-of 2026-07-13
python3 finance.py "$demo/workshop/finance.json" --as-of 2026-07-07 --mark-reviewed
python3 finance.py "$demo/workshop/finance.json" --as-of 2026-07-07 --export
```

Workshop reports a net of 6,500 EUR minor units for one day. Its test preparation basis is 7,500 because the test policy excludes rent. Library reports measured zero for one week under a different test jurisdiction and currency. `FINANCE_LANG=nl` selects Dutch help and messages; English is the default. JSON field names and values are language-independent.

## Configure a solution

This command uses the [version 1 solution access contract](audit-log.md#audit-block-contract-version-1) and the [operational report period rules](operational-reports.md). A date on a boundary selects the period that just closed. Otherwise the command uses the latest closed period. The start is included and the end excluded; both are UTC midnight. Without `--as-of`, the command uses today's UTC date.

| Field | Value |
| --- | --- |
| `version`, `name`, `readers` | `1`, the solution name, and the allowed local OS accounts. |
| `exporters`, `reviewers` | Separate subsets of `readers`, for `--export` and `--mark-reviewed`. An empty list disables that action. |
| `ledger` | Path to a separate solution-local JSON export, relative to the configuration file. |
| `anchor`, `period_days` | First period start (`YYYY-MM-DD`) and positive whole number of UTC days per period. |
| `categories` | Map of lowercase category keys to `income` or `expense`. |
| `policy` | `mode: synthetic-test-only`, `id` starting with `test-`, `jurisdiction` starting with `TEST-`, a three-letter uppercase `currency` and a nonempty `basis_categories` subset. No real tax policy is bundled. |
| `review_events` | Path to a separate solution-local JSON audit journal in an existing directory. The first review creates it. |

Supply `mode`, `solution`, `jurisdiction` and `currency` in the ledger; they must match the configuration. Declare the included `coverage_start` and excluded `coverage_end` as UTC timestamps (`YYYY-MM-DDTHH:MM:SSZ`). The `entries` array has one object per entry: unique `id` (ASCII letters, digits, hyphens or underscores), UTC `time` within coverage, configured `category`, and nonnegative whole `amount_minor`. Publish complete exports by atomic replacement. Expenses are subtracted from income to calculate net; the preparation basis is the same subtraction restricted to the configured test categories. No rounding, currency conversion or tax-rate calculation occurs.

## Export and review

A report with complete coverage can contain measured zero. Missing, incomplete or invalid data produces no amounts, export or review. An authorized `--export` prints only period and policy scope, usage limits, aggregates and the internal review status to standard output. It does not disclose source rows, entry IDs, local paths or audit history. Redirect it only to an authorized destination; the command never sends output to a receiver or external service.

Each period starts as a draft. `--mark-reviewed` records review of the exact selected entries and configuration used for the calculation. Changed in-period entries or calculation policy require review of the new version. Reviewing the same version again does not add a duplicate event. The local journal is the source of review status and uses the audit viewer's `time`, `actor`, `action` and `outcome` fields, with extra scope and record information for traceability. Keep it with the solution; deleting it discards the review history. A review does not file a return, authorize a payment or approve the policy.

Use trusted, private configuration, ledger and journal directories. Separate solutions and service accounts where isolation is needed; local OS permissions must protect direct file access. The journal is an operational audit trail, not a tamper-proof store. The synthetic marker is not a way to anonymize or reclassify customer data.

Exit code `0` means the requested action succeeded. `1` means access was denied, usable source data was unavailable or review status could not be read or written. `2` means invalid arguments or configuration, or no completed period.

## Verify locally

```sh
python3 -m unittest discover -s tests -p test_finance.py -v
```

The tests invoke the actual CLI in both languages on private copies of the synthetic fixtures. No account, payment, submission or live service is used.
