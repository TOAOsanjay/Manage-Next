# Inspect an audit log

[Nederlands](audit-log.nl.md)

Choose **Show failed attempts** or **Show successful attempts** to filter by outcome. **Show all events** clears the outcome filter. Follow an action name in the table to see just that action's events within the current filter. **Back to event list** keeps the outcome filter and removes the action selection.

The **Filtered summary** covers all matching records, not just the current page. It shows an exact count of records in the snapshot, with a breakdown by outcome. If the snapshot is sampled, it separately labels the estimated source count. A sample with no matches does not prove that no matching events occurred.

Use **Previous page** and **Next page** to browse up to 20 events per page, newest first. Events with the same timestamp stay in snapshot order. If the snapshot changes while you browse, reopen the event list: page and action links from the old snapshot do not silently show different records. Choose **Nederlands** to change the interface language without losing the selection. Names and actions are records, not interface labels; their text does not change.

## Run either solution

From the project root, start either command. Use separate terminals to run both at once:

```sh
python3 auditlog.py examples/workshop/solution.json --user workshop-reader
python3 auditlog.py examples/library/solution.json --user catalog-reader --port 8081
```

Choose a different temporary password at each prompt. Open the loopback address printed by the server and sign in with that process's username and password. Stop it with Ctrl+C. The launcher stores no credentials and is for a trusted workstation only. Do not expose it through a proxy or tunnel. Both solutions contain only fictional events.

English is the default for the launcher and the page. For Dutch help run `AUDITLOG_LANG=nl python3 auditlog.py --help`. Prefix either launch command with `AUDITLOG_LANG=nl` for Dutch prompts, errors and a Dutch start page. If the launcher cannot open a port, use `--port 0` to choose an available one. If it cannot read the password privately, restart in an interactive terminal.

## What was separated

| Part | Existing management action | Reusable contract |
| --- | --- | --- |
| Interface | Select failed attempts in an event list; clear the selection to return. | Filter by outcome, open an action group, page through matching records and see a summary of the entire selection. |
| API | The list request carries the filter; the server selects matching records. | `GET /api/events` still returns a flat JSON array of recorded events. Add `?outcome=failed` to select only failures. Paging, action groups and summaries are available on the page. |
| Data | The log supplies time, actor and action. The source recognizes failures by application-specific action names. | Each solution supplies a snapshot. Records specify UTC `time` (`YYYY-MM-DDTHH:MM:SSZ`), `actor`, `action` and explicit `outcome` (`failed` or `success`). These are the only event fields returned. |
| Authorization | The server requires an authenticated administrator before reading the platform log. | Both routes check the authenticated identity against the solution's `readers` before opening the file. This grants read access only. A signed-in user without the grant receives `403`. |

## Audit block contract (version 1)

Put each solution's UTF-8 `solution.json` and event snapshot in its own directory. Workshop and Library use the same block without changing its code. To add a solution, copy one of their configurations into a new directory and set all four fields:

| Field | Required value |
| --- | --- |
| `version` | The JSON integer `1`. No other version is supported. If an earlier manifest has no version, add `"version": 1` after checking the other fields against this contract. |
| `name` | Non-blank display name. It does not grant access or identify storage. |
| `events` | Relative path to the snapshot inside the directory containing the configuration file. Absolute paths, `..` and symlinks resolving outside that directory are rejected. |
| `readers` | Array of non-blank, exact authenticated usernames. An empty array grants nobody access. There are no wildcard or default grants. |

Unknown and duplicate configuration keys are rejected. `auditlog.create_app(config_path)` validates the configuration before returning a WSGI app. The local launcher rejects an invalid or incompatible configuration with exit code `2` before asking for credentials or listening. The app does not rewrite files or reload configuration while running. To change readers or storage, validate a new app before replacing the running instance.

The solution owner supplies and updates the snapshot. Give the app read-only filesystem access, keep the configuration and directory writable only by trusted operators, and do not share files or directories between solutions. The directory check is not a sandbox against local users who can modify the filesystem. The block opens the snapshot only after authorization, reads one small JSON document per request, and never collects, writes or exports records. A missing or malformed snapshot returns `503` to an authorized reader, not an empty result.

Supply a JSON array for a complete snapshot. If the source instead samples events with the same inclusion probability of `1/N` for every event, supply an object with exactly `events` (the array of recorded events) and `sample_every` (the integer `N`, from 2 to 1,000,000). The viewer estimates the number of source matches as the number of recorded matches multiplied by `N`. Do not use this format for a truncated log or a sample whose inclusion probability depends on outcome or action. The legacy API returns only the recorded rows in either case.

The hosting gateway must handle TLS and authentication and set WSGI `REMOTE_USER` itself. Never trust a browser-supplied identity header. Both routes require an exact `readers` match, returning `403` otherwise; a listed reader can only use `GET`.

## Verify locally

```sh
python3 -m unittest discover -s tests -p test_auditlog.py -v
```

The tests follow filter, language, pagination and action links against two independent solutions with fictional events. They verify stable ordering, counts across pages, estimate disclosure, cross-solution refusal, stale links, malformed snapshots and the existing API. They also check that invalid or incompatible configuration leaves a running instance unchanged and that launcher errors are available in both languages. No network account or Python package installation is needed.

For the family-wide acceptance path and the disposition of every recorded operation, see [the security family record](security-family.md).
