# Inspect platform resources

English | [Nederlands](platform-resources.nl.md)

Open the list and choose a resource to see its type, lifecycle and recorded health. Depending on what the solution has approved, details can also show relationships, diagnostics, metrics and a summary of observed network policy. The two example solutions are fictional. This view does not connect to a platform, run checks or change resources or policy.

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
| `adapter` | `synthetic-json`, the inventory adapter. |
| `inventory` | Relative path to a separate UTF-8 JSON file in the solution directory (up to 256 KiB). |
| `resource_ids` | List of public IDs in scope, with no duplicates. Use 1–63 lowercase ASCII letters, digits or hyphens; start with a letter or digit. |
| `observations` | Optional object keyed by observation category. Each approved category needs an `adapter`, a relative `source` in the same solution directory, and a non-empty `fields` list. Omitted categories are not read or shown. |

The inventory is keyed by resource ID. Only IDs in the manifest are visible. The list returns ID and `kind` (`service` or `storage`); details add `lifecycle` (`active` or `inactive`) and `health` (`healthy`, `degraded` or `unhealthy`). Move any older inline `diagnostics` to an approved diagnostic source; the inventory no longer grants access to that field.

| Category | Adapter | Fields available for approval |
| --- | --- | --- |
| `relationships` | `synthetic-relationships` | `depends_on`: list of public resource IDs; only IDs in the same solution's scope can be shown. |
| `diagnostics` | `synthetic-diagnostics` | `codes`: list of `probe_failed`, `capacity_low`, `dependency_unavailable`, `restart_observed`, or `ready`. |
| `metrics` | `synthetic-metrics` | `cpu_percent`, `memory_percent`: whole percentages from 0 to 100. |
| `network_policy` | `synthetic-network-policy` | `ingress`, `egress`: `restricted` or `not_restricted` as recorded in the sample, not a connectivity check. |

Each adapter reads a local UTF-8 JSON object keyed by resource ID (up to 256 KiB). For example, a metrics source can contain `{"workshop-queue":{"age_seconds":25,"cpu_percent":42}}`. `age_seconds` is the non-negative whole age at inspection in the fictional scenario, not the age of the local file or a live measurement. The detail API returns each approved category as an object with `state` and, when usable, its approved values. Foreign relationship IDs, unknown diagnostic codes, and unapproved fields are omitted before display or truncation. No raw logs, free text, policy rules, credentials or configuration are returned. Do not use secrets or sensitive names as public IDs.

For integration, put `resources.create_app(config_path)` behind a trusted gateway that handles TLS and authentication and sets WSGI `REMOTE_USER`. Keep the manifest and snapshot directory writable only by trusted operators, with read-only filesystem access for the app. A request requires a solution reader grant; observation sources are read only for an existing, in-scope resource detail. Headers cannot grant access. HTML (`GET /`) and JSON (`GET /api/resources`) accept `?resource=<id>` for details and `?lang=nl` for Dutch interface messages. Other methods are rejected.

- **Absent:** no in-scope resources observed, or no approved values recorded for the category. Requests for an unknown or out-of-scope resource receive the same `404`.
- **Stale:** an approved observation older than 300 seconds in the scenario. Values are hidden, even if the list would also be truncated.
- **Truncated:** inventory lists show up to 20 in-scope resources. Relationship and diagnostic lists show up to three distinct approved values in recorded order. A resource beyond the inventory limit can still be opened by its public ID.
- **Unavailable:** a missing, unreadable, invalid or oversized inventory returns `503`. If an observation source fails or an approved value is invalid, only that category is unavailable. Neither response discloses adapter errors.

## Rust addon

This block is also delivered as an isolated Rust addon, `mn-resources` (crate `addon-catalog-resources`), on the merged Phase-1 core — the same contract, projection and states, judged by the same tests. Build it with `(cd rust && cargo build)`; run the acceptance suite against it with `MN_BACKEND=rust python3 tests/harness.py discover -s tests -p test_resources.py` (assertions unchanged). The standalone launcher parity is `mn-resources CONFIG --user NAME [--port PORT]`; the hosted addon (`mn-resources serve --config CONFIG --port PORT`) is spawned by the core gateway. See [rust-spike.md](rust-spike.md) and the [family record](catalog-resources-family.md).

## Verify locally

```sh
python3 -m unittest discover -s tests -p test_resources.py -v
```

The tests exercise both solutions and languages, cross-solution denial, projection of allowed fields, truncation and adapter failure without external services. The cross-block family path (configured service, capacity, storage and transfer) is witnessed by `tests/test_catalog_resources_family.py`.
