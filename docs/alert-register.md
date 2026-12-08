# Inspect alerts and their monitoring source

English | [Nederlands](alert-register.nl.md)

Open the alert register to see what the monitoring source last reported and follow links to related incidents. This is a read-only view. It neither polls monitoring services nor changes alerts or incidents.

## Run either solution

From the project root, run either command in its own terminal:

```sh
python3 alerts.py examples/workshop/monitoring.json --user workshop-reader
python3 alerts.py examples/library/monitoring.json --user catalog-reader --port 8081
```

Choose a temporary password at the prompt and sign in at the displayed loopback address. Use Ctrl+C to stop the server. Use `--port 0` to choose a free port, or set `ALERTS_LANG=nl` for Dutch help, prompts and the start page. The page also has a language link. The launcher is for a trusted workstation only; do not expose it through a proxy or tunnel. Workshop and Library read separate synthetic monitoring feeds. Their incident links are fictional and their timestamps are fixed, so the register normally shows the observations as stale.

## Solution contract (version 1)

Each solution uses the [audit block's](audit-log.md#audit-block-contract-version-1) version, name, reader grants and directory boundary. The monitoring-specific fields are:

| Field | Value |
| --- | --- |
| `adapter` | `json-monitoring`: read an approved monitoring observation from disk. `json-snapshot`: read an existing alert export from disk. |
| `alerts` | Relative path to the separate UTF-8 data file inside the solution directory. |
| `max_age_hours` | Positive whole-hour freshness limit, inclusive. |
| `incidents` | Map of incident IDs to HTTPS detail links without embedded credentials. Use `{}` if there are no links. |
| `monitoring` | For `json-monitoring` only: `source_id` identifies the approved feed and `checks` maps approved check IDs to display names safe for readers. |

Both formats use the source's `observed_at` (UTC in `YYYY-MM-DDTHH:MM:SSZ` format). The `json-monitoring` feed supplies `source_id`, `status` (`available` or `unavailable`) and `checks` (an array). Each check has an `id`, a `status` (`alerting`, `muted` or `ok`) and an optional `incident_id`. An available observation must include every approved check exactly once. A source mismatch, source failure, or missing, duplicate, or unreadable approved check makes the register unavailable. `alerting` becomes `firing`, `muted` becomes `silenced`, and `ok` adds no alert. Unapproved checks and raw metadata such as source names, diagnostics and URLs are not displayed or returned by the API.

The existing `json-snapshot` format supplies an `alerts` array. Each alert has a `name`, `state` (`firing` or `silenced`) and optionally an `incident_id`.

In both formats, an incident reference on a displayed alert becomes a link only if its ID is in the current solution's manifest. The register neither fetches nor verifies the destination. Supply links intended for these readers; the incident system enforces access at the destination.

| Source state | Meaning |
| --- | --- |
| Firing | The fresh snapshot contains at least one firing alert. |
| Silenced | The fresh snapshot contains alerts, all silenced. |
| Empty | The fresh snapshot reports no alerts; this does not establish health. |
| Stale | The snapshot exceeded its freshness limit. Rows and links show last reported evidence, not current state. |
| Unavailable | The snapshot could not be read or validated; no health conclusion is possible. |

For deployment use a trusted gateway that handles TLS and authentication and sets WSGI `REMOTE_USER` for `alerts.create_app(config_path)`. Both `GET /` and `GET /api/alerts` require an exact `readers` grant before accessing the snapshot (`403` on denial, `405` for other methods from granted readers). A request header cannot grant access. Keep manifests and directories writable only by trusted operators and give the app read-only filesystem access. Use separate solution directories and publish snapshot updates by atomic replacement. The directory check is not a sandbox against local users who can modify the filesystem.

The API uses the state keys `firing`, `silenced`, `empty`, `stale` and `unavailable`. Stale responses include `last_result`; readable responses include `observed_at` and `alerts`. Missing, unreadable or invalid snapshots return `503` and an empty alert array with state `unavailable`. HTTP `200` means the export was readable, not that monitored systems are healthy.

## Verify locally

```sh
python3 -m unittest discover -s tests -p test_alerts.py -v
```

The tests cover two independent feeds, cross-solution denial and feed rejection, redaction, incident-link isolation, failure and recovery, all five states, and English and Dutch rendering. This verifies the local adapter and link handling, not live monitoring or production incident correlation. No monitoring service or virtual machine is required.

For the family-wide acceptance path and the disposition of every recorded operation, see [the monitoring family record](monitoring-family.md).
