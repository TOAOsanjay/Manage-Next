# Inspect platform resources

English | [Nederlands](platform-resources.nl.md)

Open the list and choose a resource to see its type, lifecycle, recorded health and diagnostics. The two example solutions are fictional. This view does not connect to a platform, run checks or change resources.

## Run either solution

From the project root, run one or both commands in separate terminals:

```sh
python3 resources.py examples/workshop/resources.json --user workshop-reader
python3 resources.py examples/library/resources.json --user catalog-reader --port 8081
```

Choose a temporary local password at each prompt and sign in at the address printed. Do not reuse a real password or expose the loopback server through a proxy or tunnel. Use `--port 0` for an available port and Ctrl+C to stop. Set `RESOURCES_LANG=nl` for Dutch help, prompts and the start page. The language link keeps the selected resource open.

## Solution contract (version 1)

Each solution uses the existing version, name, reader grants and directory boundary of the [audit block](audit-log.md#audit-block-contract-version-1), with these fields:

| Field | Value |
| --- | --- |
| `adapter` | `synthetic-json`, the only supported adapter. |
| `inventory` | Relative path to a separate UTF-8 JSON file in the solution directory (up to 256 KiB). |
| `resource_ids` | List of public IDs in scope, with no duplicates. Use 1–63 lowercase ASCII letters, digits or hyphens; start with a letter or digit. |

The snapshot is an object keyed by resource ID. Only IDs in the manifest are visible. Each visible record has a `kind` (`service` or `storage`) and may have `lifecycle` (`active` or `inactive`), `health` (`healthy`, `degraded` or `unhealthy`), and a `diagnostics` array with known codes: `probe_failed`, `capacity_low`, `dependency_unavailable`, `restart_observed`, `ready`. The list returns only ID and type. Details add only those observations; raw logs, free-text diagnostics, credentials and configuration never appear in the page or API. Do not use secrets or sensitive names as public IDs.

For integration, put `resources.create_app(config_path)` behind a trusted gateway that handles TLS and authentication and sets WSGI `REMOTE_USER`. Keep the manifest and snapshot directory writable only by trusted operators, with read-only filesystem access for the app. Each request must have a reader grant for that solution before the adapter reads anything. Headers cannot grant access. HTML (`GET /`) and JSON (`GET /api/resources`) accept `?resource=<id>` for details and `?lang=nl` for Dutch interface messages. Other methods are rejected.

- **Absent:** no in-scope resources observed, or no observation recorded for a field. Requests for an unknown or out-of-scope resource receive the same `404`.
- **Truncated:** lists show up to 20 in-scope entries in snapshot order; diagnostics show up to three distinct codes in recorded order. A resource beyond the list limit can still be opened by its public ID.
- **Unavailable:** a missing, unreadable, invalid or oversized inventory returns `503` without disclosing adapter errors. Invalid lifecycle, health or diagnostic observations are individually unavailable without hiding the other sections.

## Verify locally

```sh
python3 -m unittest discover -s tests -p test_resources.py -v
```

The tests exercise both solutions and languages, cross-solution denial, projection of allowed fields, truncation and adapter failure without external services.
