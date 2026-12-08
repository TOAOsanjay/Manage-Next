# Read financial reports and record manual filing or payment status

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
    for grant in ("readers", "exporters", "reviewers", "assertion_reporters"):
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
| `assertion_reporters` | Separate subset of `readers` for `--record-assertion`. An absent or empty grant disables the action. |
| `ledger` | Path to a separate solution-local JSON export, relative to the configuration file. |
| `anchor`, `period_days` | First period start (`YYYY-MM-DD`) and positive whole number of UTC days per period. |
| `categories` | Map of lowercase category keys to `income` or `expense`. |
| `policy` | `mode: synthetic-test-only`, `id` starting with `test-`, `jurisdiction` starting with `TEST-`, a three-letter uppercase `currency` and a nonempty `basis_categories` subset. No real tax policy is bundled. |
| `policy_approval` | Path to a separate, operator-controlled JSON file in the solution directory. It must match the configured `solution` (the configuration's `name`), `anchor`, `period_days`, `categories` and entire `policy`. The command does not create approvals. |
| `review_events` | Path to the solution-local JSON audit journal in an existing directory. The first review or manual assertion creates it. |

Supply `mode`, `solution`, `jurisdiction` and `currency` in the ledger; they must match the configuration. Declare the included `coverage_start` and excluded `coverage_end` as UTC timestamps (`YYYY-MM-DDTHH:MM:SSZ`). The `entries` array has one object per entry: unique `id` (ASCII letters, digits, hyphens or underscores), UTC `time` within coverage, configured `category`, and nonnegative whole `amount_minor`. Publish complete exports by atomic replacement. Expenses are subtracted from income to calculate net; the preparation basis is the same subtraction restricted to the configured test categories. No rounding, currency conversion or tax-rate calculation occurs.

The two examples include approved settings for **fictional jurisdictions only**. A syntactically valid test policy is not enough: missing, unreadable or mismatched approval blocks preparation, export, review and manual reporting. Keep approval files under operator control, not writable by users who can only report a status.

## Export and review

A report with complete coverage can contain measured zero. Missing, incomplete or invalid data produces no amounts, export, review or assertion. An authorized `--export` prints period and policy scope, usage limits, aggregates, internal review status and the latest manual assertion status for filing and payment. It does not disclose source rows, entry IDs, evidence references, local paths or audit history. Redirect it only to an authorized destination; the command never sends output to a receiver or external service.

Each period starts as a draft. `--mark-reviewed` records review of the exact selected entries and configuration used for the calculation. Changed in-period entries or calculation policy require review of the new version. Reviewing the same version again does not add a duplicate event. The local journal is the source of review status and uses the audit viewer's `time`, `actor`, `action` and `outcome` fields, with extra scope and record information for traceability. Keep it with the solution; deleting it discards the review history. A review does not file a return, authorize a payment or approve the policy.

## Record a manual assertion

1. Read the report for the desired closed period. Use the update token on the `Filing` or `Payment` line, or read `manual_assertions.filing.update_token` or `manual_assertions.payment.update_token` from an authorized export.
2. Record `filed` or `not-filed` for filing, or `paid` or `not-paid` for payment. For example, with the Workshop filing token from step 1:

   ```sh
   python3 finance.py "$demo/workshop/finance.json" --as-of 2026-07-07 \
     --record-assertion filed --expect-assertion "$filing_token" --evidence test-filing-receipt
   ```

The evidence reference must start with `test-` and contain 1–80 ASCII letters, digits, hyphens or underscores after that prefix. It is an identifier supplied by the reporter, not an attachment, URL, or proof that anything happened. No external source is queried or independently verified. A missing assertion (`reported_status: null`) is not a report of non-filing or non-payment. `independently_verified` is always `false`; neither a report nor its internal review changes it.

An assertion belongs to the exact report version and is independent of internal review and the other assertion kind. If the report or selected assertion changed since you read it, no update is recorded. Read the current report before deciding whether to retry. Corrections append to the audit journal; they do not erase the earlier assertion. The journal includes the reporting account, policy, period, report version and evidence reference, using the audit viewer's existing action and outcome fields.

Use trusted, private configuration, ledger and journal directories. Separate solutions and service accounts where isolation is needed; local OS permissions must protect direct file access. The journal is an operational audit trail, not a tamper-proof store. The synthetic marker is not a way to anonymize or reclassify customer data.

Exit code `0` means the requested action succeeded. `1` means access was denied, usable source data or journal status was unavailable, or an update conflicted. `2` means invalid arguments or configuration, missing or mismatched approval, missing evidence reference or update token, or no completed period.

## Verify locally

```sh
python3 -m unittest discover -s tests -p test_finance.py -v
```

The tests invoke the actual CLI in both languages on private copies of the synthetic fixtures. No account, payment, submission or live service is used.

For the family-wide acceptance path and the disposition of every recorded operation, see [the finance family record](finance-family.md).
