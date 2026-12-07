# Inspect backup and recovery status

English | [Nederlands](recovery-status.nl.md)

Open the status page to inspect backup coverage and the last recovery test separately. The page does not run or verify a backup or restore. If **Open restore evidence** is available, follow it to the separate report and check what was restored and verified. An older report stays available when its observation becomes stale; it does not establish current status.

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

Use a trusted gateway that handles TLS and authentication and sets WSGI `REMOTE_USER` for `recovery.create_app(config_path)`. The page (`GET /`) and API (`GET /api/status`) require an exact `readers` grant before opening the snapshot. An unauthorized identity gets `403`; a granted reader cannot write (`405` for other methods). A request header cannot grant access. Keep the manifests and snapshot directories writable only by trusted operators, with read-only filesystem access for the app. A file path is not a sandbox against local users who can modify the filesystem.

The snapshot supplies up to two observations:

- `backup_coverage`: `observed_at` and counts `protected` and `expected`, with `0 <= protected <= expected` and `expected > 0`. Count the full inventory in scope; do not use zero to represent an unknown inventory. Partial coverage is **Failed**.
- `recovery_test`: `observed_at`, `result` (`passed` or `failed`) and optionally `restore_evidence_url`, an HTTPS URL without embedded credentials. Supply only links the intended readers may see; the evidence host enforces its own access. The block never fetches or verifies a linked report.

Use UTC timestamps in `YYYY-MM-DDTHH:MM:SSZ` format. A stale observation shows the last reported result, not a current pass. Omit an observation or use `null` when it does not exist (**No observation recorded**). An invalid observation, including a timestamp in the future, is **Unavailable** without masking the other observation. A missing, unreadable or malformed snapshot returns `503` and shows both checks as unavailable. Otherwise inspect each check's `state` in the `200` response (`covered`, `passed`, `failed`, `stale`, `absent` or `unavailable`); HTTP `200` does not mean success for either check. Recorded rows also return `observed_at` and `last_result`.

## Verify locally

```sh
python3 -m unittest discover -s tests -p test_recovery.py -v
```

The tests use two independent configurations, authenticated requests to both routes, synthetic coverage and restore observations, and local files for source failures. No backup or restore is performed.
