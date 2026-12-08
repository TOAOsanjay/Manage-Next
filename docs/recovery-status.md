# Inspect backup and recovery status

English | [Nederlands](recovery-status.nl.md)

Open the status page to inspect backup coverage and the last recovery test separately. The page does not run or verify a backup or restore. If **Open restore evidence** is available, follow it to the separate report and check what was restored and verified. An older report stays available when its observation becomes stale; it does not establish current status. [Backup execution and restore drills](backup-execution.md) publish synthetic coverage and drill evidence into this contract.

Under **Recovery scenarios**, compare each drill's recorded recovery time and data loss with the service owner's approved objectives. Follow **Open drill evidence** to read the report for that scenario and recorded run. Missing objectives and untested scenarios are unknown, not passes. Expired evidence remains readable but is not current. A scenario can miss either objective; an unavailable source is not an untested scenario.

## Run either solution

From the project root, run one or both commands in separate terminals:

```sh
python3 recovery.py examples/workshop/recovery.json --user workshop-reader
python3 recovery.py examples/library/recovery.json --user catalog-reader --port 8081
```

Choose a different temporary password at each prompt. Open the loopback address shown and sign in. Use Ctrl+C to stop the server. Use `--port 0` to choose a free port, or set `RECOVERY_LANG=nl` for Dutch help, prompts and the start page. The page also has a language link. The launcher is for a trusted workstation only; do not expose it through a proxy or tunnel. The sample observations are fictional and dated; they age normally and have no real restore reports.

## Solution contract (version 1)

Each solution uses its own recovery manifest and UTF-8 snapshot. The manifest uses the same version, name, reader grants and directory boundary as the [audit block](audit-log.md#audit-block-contract-version-1), with these block-specific fields:

| Field | Value |
| --- | --- |
| `status` | Relative path to a separate JSON file inside the manifest directory. |
| `max_age_hours` | Positive whole hours for each of `backup_coverage` and `recovery_test`. An observation is current through the configured limit, inclusive. |
| `scenarios` | Optional scoped drill configuration described below. |

Use a trusted gateway that handles TLS and authentication and sets WSGI `REMOTE_USER` for `recovery.create_app(config_path)`. The page (`GET /`) and API (`GET /api/status`) require an exact `readers` grant before opening the snapshot. An unauthorized identity gets `403`; a granted reader cannot write (`405` for other methods). A request header cannot grant access. Keep the manifests and snapshot directories writable only by trusted operators, with read-only filesystem access for the app. A file path is not a sandbox against local users who can modify the filesystem.

The snapshot supplies up to two observations:

- `backup_coverage`: `observed_at` and counts `protected` and `expected`, with `0 <= protected <= expected` and `expected > 0`. Count the full inventory in scope; do not use zero to represent an unknown inventory. Partial coverage is **Failed**.
- `recovery_test`: `observed_at`, `result` (`passed` or `failed`) and optionally `restore_evidence_url`, an HTTPS URL without embedded credentials. Supply only links the intended readers may see; the evidence host enforces its own access. The block never fetches or verifies a linked report.

Use UTC timestamps in `YYYY-MM-DDTHH:MM:SSZ` format. A stale observation shows the last reported result, not a current pass. Omit an observation or use `null` when it does not exist (**No observation recorded**). An invalid observation, including a timestamp in the future, is **Unavailable** without masking the other observation. A missing, unreadable or malformed snapshot returns `503` and shows both checks as unavailable. Otherwise inspect each check's `state` in the `200` response (`covered`, `passed`, `failed`, `stale`, `absent` or `unavailable`); HTTP `200` does not mean success for either check. Recorded rows also return `observed_at` and `last_result`.

### Scenario objectives and drill evidence

In `scenarios`, set a unique `scope` for this solution, a relative `source` path to a separate drill observation JSON file inside the solution directory, and a `definitions` object keyed by scenario ID. Scope, scenario IDs and drill IDs are 1–64 lowercase letters, digits or hyphens, beginning with a letter or digit.

Each definition has a `label` with `en` and `nl` text. Leave `objectives` out or set it to `null` until the service owner approves both `rto_minutes` (maximum recovery time) and `rpo_minutes` (maximum data loss expressed as time). Approved objectives use nonnegative whole minutes and an `approval_ref` referencing the owner's decision. The app records the reference; it does not approve objectives or establish operational acceptance.

The observation file contains `scope`, which must exactly match the manifest, and `drills`, an object keyed by scenario ID. Each entry is the latest recorded drill, with a unique run `id`, `observed_at` in UTC, nonnegative whole minutes for `restore_minutes` and `data_loss_minutes`, and a plain-text `report` with `en` and `nl` content. Omit a scenario or use `null` if it was not tested. Only configured scenarios are read. Use a new run ID when replacing a drill; an old link does not open the replacement.

The page and `/api/status` show each scenario against the objectives currently configured. Both measurements must be at or below their objectives. Evidence expires after the inclusive `recovery_test` freshness limit. In `scenarios` on the API, read `state` and `reason`: `unknown` (`untested` or `missing_objectives`), `expired`, `missed`, `met`, or `unavailable` (source unavailable or observation invalid). When objectives are missing alongside another issue, `objectives` remains `null`. Drill source failures do not hide the separate coverage or recovery-test checks.

The reported `evidence_url` opens a read-only page under `/evidence/<scope>/<scenario>/<drill>`. It requires the same solution reader grant as the status page, including when someone follows a copied link. The app does not fetch any external evidence for scenarios. The included sources and approval references are synthetic.

## Verify locally

```sh
python3 -m unittest discover -s tests -p test_recovery.py -v
```

The tests cover two independent configurations, all scenario outcomes and source failures, English and Dutch pages, and direct evidence access for readers and outsiders. No backup or restore is performed.
