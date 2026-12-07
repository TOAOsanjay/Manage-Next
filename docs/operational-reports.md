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

## Schedule and deliver

Run `python3 /path/to/reports.py /path/to/report.json --scheduled` daily from an existing host scheduler, under a configured reader account. For example, on a UTC host, `15 0 * * *` runs at 00:15 UTC. Schedule it after the export is published. Only the day a period closes produces a report; other days print a skip message. Without `--scheduled` you can preview the latest closed period any day. Use `--as-of` with a historical closing date to rerun a missed period; the command does not catch up automatically.

Delivery requires both a socket path in the manifest and `--deliver` on the invocation, including a scheduled invocation. The command sends one newline-terminated UTF-8 JSON report, with `version`, `solution`, `period_start`, `period_end`, `source`, `state`, `total_operations` and `failed_operations`. States are `available`, `incomplete`, `missing` and `failed`; counts are `null` unless available. The receiver replies with `OK` plus a newline to acknowledge acceptance. No provider is contacted by this command. A missing acknowledgment does not prove the receiver did not get the report. The command does not retry; receivers that need deduplication can use the solution (within their scope) and the two period boundaries.

Exit code `0` means the report is available and any requested delivery was acknowledged, or that a scheduled run was skipped. `1` means access was denied, there were no counts, or requested delivery was disabled or unconfirmed. `2` means invalid arguments or configuration, or no completed period for an explicit run.

## Verify locally

```sh
python3 -m unittest discover -s tests -p test_reports.py -v
```

The tests run the operator command in English and Dutch, exercise two independent schedules and exports, and send only to a temporary local test receiver.
