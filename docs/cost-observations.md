# View cost observations and manage budgets

English | [Nederlands](cost-observations.nl.md)

Use the local command to compare measured costs and a whole-period forecast against a budget. A measured zero is a number; an unavailable amount is not. Do not add the forecast to the measured amount. The command displays warnings; it does not send notifications, stop spending or connect to a provider.

Only synthetic data and policy are supported. The export identifies the same solution, accounting policy, jurisdiction and currency as the [financial report](financial-reports.md), but does not change it or create ledger entries. Operational use requires service-owner approval of the cost policy and an approved accounting policy for the destination. This command neither records nor substitutes for those approvals.

## Try two independent solutions

Use private copies and grant access to your local account:

```sh
demo=$(mktemp -d)
cp -R examples/workshop examples/library "$demo/"
python3 - "$demo" "$(id -un)" <<'PY'
import json, sys
from pathlib import Path

for name in ("workshop", "library"):
    path = Path(sys.argv[1]) / name / "finance.json"
    config = json.loads(path.read_text(encoding="utf-8"))
    config.update(readers=[sys.argv[2]], exporters=[sys.argv[2]], reviewers=[])
    config["costs"]["budget_editors"] = [sys.argv[2]]
    path.write_text(json.dumps(config), encoding="utf-8")
PY
python3 costs.py "$demo/workshop/finance.json" --period-start 2026-07-06 --set-budget 4000 80
python3 costs.py "$demo/workshop/finance.json" --period-start 2026-07-06 --as-of 2026-07-07
python3 costs.py "$demo/workshop/finance.json" --period-start 2026-07-06 --as-of 2026-07-07 --export
COSTS_LANG=nl python3 costs.py "$demo/library/finance.json" --period-start 2026-07-06 --as-of 2026-07-13
```

Workshop reports 3,500 EUR minor units measured against a threshold of 3,200; its forecast reaches the 4,000 limit. Library reports measured zero in USD for its own week, and its forecast is stale. Set `COSTS_LANG=nl` for Dutch help and messages. JSON is language-independent.

## Configure a solution

Add `costs` to the [finance configuration](financial-reports.md#configure-a-solution). Use the same `readers`, `exporters`, `anchor`, `period_days` and synthetic `policy`. `--period-start` must be on or after the anchor and aligned to the configured interval. The start is included and the end excluded, at UTC midnight. The selected period can be open or future. The as-of date is for source freshness, not for replaying historical budgets.

| `costs` field | Value |
| --- | --- |
| `source` | Path to a separate solution-local JSON snapshot. |
| `budget_events` | Path to a separate solution-local JSON audit journal in an existing directory. The first budget change creates it. |
| `budget_editors` | Subset of `readers` permitted to set budgets. Empty disables edits. |
| `max_age_days` | Nonnegative whole number of UTC calendar days. An observation this many days old is still usable. |

A snapshot must declare `mode: synthetic-test-only` plus matching `solution`, `policy_id`, `jurisdiction` and `currency`. Use `periods` with at most one row per period. Each row has `period_start` and `period_end` as UTC timestamps (`YYYY-MM-DDTHH:MM:SSZ`), and separate `measured` and `forecast` fields. Each field is either `null` or an object with `observed_at` and a nonnegative whole `amount_minor`. A measurement represents the cost observed for that period as of its source time; it cannot precede the period. A forecast estimates the whole period and may be published before it starts. Publish snapshots by atomic replacement. There is no currency conversion.

An absent snapshot, period or observation is missing. A source from a later UTC date than `--as-of` is unavailable; an older source is stale once it exceeds `max_age_days`. An invalid or mismatched snapshot cannot supply either amount. The export preserves the state and uses `null` for unavailable amounts; the other observation can still be usable if the snapshot is valid. `--as-of` defaults to today's UTC date.

## Change or export a budget

`--set-budget LIMIT_MINOR WARNING_PERCENT` sets a positive whole limit in minor units and a whole percentage from 1 to 100. Each available observation is compared separately: reaching the limit takes precedence over reaching the warning threshold. No warning is evaluated for an unavailable amount or unconfigured budget. Setting the same limit and threshold again does not add a change event. The journal stores each effective change with the local account, UTC time, action, outcome, scope and both new values; the latest event for the period is the current budget. The journal is compatible with the [audit log](audit-log.md), not a tamper-proof store. Use trusted configuration and OS permissions to restrict direct file access.

`--export` requires the solution's export grant. It prints only scope, period, report date, usage limits, current budget and the two observations with warning states. It does not disclose paths, account names, the source snapshot or budget history, and never sends anything externally. Use only a permitted synthetic destination.

Exit code `0` means the requested action succeeded, including a report explicitly showing unavailable data. `1` means access was denied or the budget journal could not be read or written. `2` means invalid arguments, configuration or period.

```sh
python3 -m unittest discover -s tests -p test_costs.py -v
```

For the family-wide acceptance path and the disposition of every recorded operation, see [the finance family record](finance-family.md).
