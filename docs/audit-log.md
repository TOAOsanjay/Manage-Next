# Find failed attempts in an audit log

[Nederlands](audit-log.nl.md)

Select **Show failed attempts** to see who attempted which action and when. **Show all events** clears the filter. Choose **Nederlands** to change the interface language without losing the selection. Names and actions are records, not interface labels; their text does not change.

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
| Interface | Select failed attempts in an event list; clear the selection to return. | One accessible table, newest first. An empty selection says that no failures were found. |
| API | The list request carries the filter; the server selects matching records. | `GET /api/events` returns a JSON array. Add `?outcome=failed` to select only failures. The page and the API share the same query. |
| Data | The log supplies time, actor and action. The source recognizes failures by application-specific action names. | Each solution supplies an event file. Records specify UTC `time` (`YYYY-MM-DDTHH:MM:SSZ`), `actor`, `action` and explicit `outcome` (`failed` or `success`). Only these fields are returned. |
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

The solution owner supplies and updates the snapshot. Give the app read-only filesystem access, keep the configuration and directory writable only by trusted operators, and do not share files or directories between solutions. The directory check is not a sandbox against local users who can modify the filesystem. The block opens the snapshot only after authorization, reads one small JSON array per request, and never collects, writes or exports records. A missing or malformed snapshot returns `503` to an authorized reader, not an empty result.

The hosting gateway must handle TLS and authentication and set WSGI `REMOTE_USER` itself. Never trust a browser-supplied identity header. Both routes require an exact `readers` match, returning `403` otherwise; a listed reader can only use `GET`.

## Verify locally

```sh
python3 -m unittest discover -s tests -p test_auditlog.py -v
```

The tests run both solutions at once, follow the filter, language and reset links, and verify distinct API data and denied cross-solution requests. They also check that invalid or incompatible configuration leaves a running instance and its data unchanged, and that launcher errors are available in both languages. No source installation, network account or Python package installation is needed.
