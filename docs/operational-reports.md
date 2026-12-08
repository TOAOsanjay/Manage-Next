# Read and schedule operational reports

English | [Nederlands](operational-reports.nl.md)

A report uses the latest fully closed period in the solution’s UTC calendar. It shows the date range, the export used for the calculation and, when the export covers the full range, the total number of operations and how many failed. A zero is a count, not a missing value.

## Try two independent solutions

From the project root, copy the synthetic fixtures to a private temporary directory and grant your local account access to the copies:

```sh
demo=$(mktemp -d)
cp -R examples/workshop examples/library "$demo/"
python3 - "$demo" "$(id -un)" <<'PY'
import json, sys
from pathlib import Path

for name in ("workshop", "library"):
    path = Path(sys.argv[1]) / name / "report.json"
    solution = json.loads(path.read_text(encoding="utf-8"))
    solution["readers"] = [sys.argv[2]]
    path.write_text(json.dumps(solution), encoding="utf-8")
PY
python3 reports.py "$demo/workshop/report.json" --as-of 2026-07-07
REPORTS_LANG=nl python3 reports.py "$demo/library/report.json" --as-of 2026-07-13
```

Workshop reports two operations, one failed, for one day. Library reports zero operations for one week. Neither sends a report. Use `REPORTS_LANG=nl` for Dutch help and output; English is the default.

## Configure a solution

This version uses the [same solution contract](audit-log.md#audit-block-contract-version-1) for `version` (1), `name`, `readers` and a solution-local source. A reader grant matches the real local operating-system account, not an environment variable or a caller-supplied name.

| Field | Value |
| --- | --- |
| `operations` | Path to a separate UTF-8 JSON export inside the solution directory, relative to the manifest. |
| `anchor` | First period's start date in `YYYY-MM-DD`. |
| `period_days` | Positive whole number of UTC days per period. |
| `delivery` | `null` to disable delivery, or a Unix stream socket path relative to and contained in the solution directory. |

An export contains `coverage_start` and `coverage_end` in UTC (`YYYY-MM-DDTHH:MM:SSZ`), and an `operations` array. Use a complete export, not sampled audit data. Supply one record per operation with its UTC `time` and `outcome` (`success` or `failed`). Both coverage and reporting periods include the start and exclude the end. Total operations counts every record in the reporting period; failed operations counts only records with `outcome: failed`. A missing export or incomplete coverage gives no counts. An unreadable or invalid export is a source failure, also with no counts.

Use a separate directory and service account per solution where isolation is needed. The command enforces its reader grant but cannot restrict direct file access. Enforce that with OS permissions; keep the manifest, export directory and receiver socket under trusted local control. Publish exports by atomic replacement.

## Explore operation trends

Run `python3 analytics.py examples/workshop/analytics.test.json --user workshop-analyst` and choose a temporary password at the prompt. Open the printed loopback address, sign in with those credentials, and enter `2026-07-08` under **As of (UTC)**. The six operations include three failures; expand **Show daily trend** to see on which day they occurred. Choose `2026-07-10` instead: one day is withheld, the other has a known zero, and no period totals are shown. Switch languages without losing the date. `ANALYTICS_LANG=nl` starts the launcher in Dutch.

For an independent weekly calendar, run `python3 analytics.py examples/library/analytics.test.json --user catalog-analyst --port 0` and choose `2026-07-13`. Its own export covers seven days with zero operations. A missing, invalid or partially covering export never yields counts. The page names the export and explains how records are counted.

The analytics manifest uses `operations`, `anchor` and `period_days` as above, but has its own `readers` grant and requires `minimum_group_size` instead of `delivery`. The example thresholds apply **only to these synthetic tests**. There is no production default. Configure a threshold approved for this solution and unit (operation records, not distinct people). A positive daily success or failure count below the threshold hides both counts and the daily total. If any day is hidden, the period totals are also hidden. Readers cannot change thresholds, choose overlapping windows, or request individual records.

Deploy one instance per solution behind a trusted gateway that supplies `REMOTE_USER`; never trust identity headers from clients. Keep exports, configuration and unsuppressed reports inaccessible to analytics-only readers. The loopback launcher is for trusted local operators, not a production identity provider.

### Review synthetic audience and visits

The same selected UTC period also shows distinct audience members and external visits, separately from the operation-record trend. Local test exports supply one complete total per metric and period. The visit export also supplies the number of distinct contributors, so repeat visits cannot lift a small group above the threshold. Only a complete zero is shown as `0`; incomplete, expired, failed and withheld results have text instead. One unavailable metric does not hide another.

Opt in with `synthetic_aggregates`: set `mode` to `synthetic-test-only`, `audience` and `visits` to separate solution-local files, and explicitly set `minimum_group_size` (at least 2) and `retention_days` (at least 1). Bind each file to the solution's unique `name` via `scope` and to its own `metric` (`audience` or `visits`). Its `periods` map is keyed by UTC start date and contains the exclusive `end` date, nonnegative `count`, and, for visits only, `contributors`. A whole period must fit within retention, measured from the current UTC date rather than the chosen date. This is a read limit, not file deletion; keep fixture files private.

Workshop and Library have independent fixtures, calendars and limits. The dated fixtures eventually expire: the local analytics tests use a fixed clock to exercise positive, zero, withheld and expired results. No collection, live adapter or production privacy policy is included.

## Schedule and deliver

Run `python3 /path/to/reports.py /path/to/report.json --scheduled` daily from an existing host scheduler, under a configured reader account. For example, on a UTC host, `15 0 * * *` runs at 00:15 UTC. Schedule it after the export is published. Only the day a period closes produces a report; other days print a skip message. Without `--scheduled` you can preview the latest closed period any day. Use `--as-of` with a historical closing date to rerun a missed period; the command does not catch up automatically.

Delivery requires both a socket path in the manifest and `--deliver` on the invocation, including a scheduled invocation. The command sends one newline-terminated UTF-8 JSON report, with `version`, `solution`, `period_start`, `period_end`, `source`, `state`, `total_operations` and `failed_operations`. States are `available`, `incomplete`, `missing` and `failed`; counts are `null` unless available. The receiver replies with `OK` plus a newline to acknowledge acceptance. No provider is contacted by this command. A missing acknowledgment does not prove the receiver did not get the report. The command does not retry; receivers that need deduplication can use the solution (within their scope) and the two period boundaries.

Exit code `0` means the report is available and any requested delivery was acknowledged, or that a scheduled run was skipped. `1` means access was denied, there were no counts, or requested delivery was disabled or unconfirmed. `2` means invalid arguments or configuration, or no completed period for an explicit run.

## Verify locally

```sh
python3 -m unittest discover -s tests -p test_reports.py -v
```

The tests run the operator command in English and Dutch, exercise two independent schedules and exports, and send only to a temporary local test receiver.

For the family-wide acceptance path, the Rust addons that now also serve this block and the analytics page, and the disposition of every recorded operation, see [the reporting family record](reporting-family.md).
