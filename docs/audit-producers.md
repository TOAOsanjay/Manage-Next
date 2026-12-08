# Connect approved audit producers

[Nederlands](audit-producers.nl.md)

The audit producers block connects two or more approved synthetic producers into one read-only inspection view, without exposing unrelated solution data. It is delivered as an isolated Rust addon (`rust/crates/addon-audit-producers`) on the Manage-Next core; the [audit log block](audit-log.md) itself is unchanged. The view follows the same grammar as the audit log: filter by outcome, open an action group, page through matches, read a summary of the whole selection, and switch language without losing the selection.

Choose **Show failed attempts** or **Show successful attempts** to filter by outcome. Choose a source name to inspect one producer only; **All sources** clears that filter. Follow an action name to see just that action's events within the current filter. The **Source** column and the API's `source` field show which approved producer recorded each event; the server assigns that value, so producer data cannot claim a different origin.

The **Filtered summary** covers all matching records, not just the current page. It shows the exact connected count with a breakdown by outcome. For every sampled producer it separately labels the estimated source count, per source, with its sample interval; estimates are never merged into one number. For every producer with a retention boundary it discloses how many recorded events before that boundary are not connected.

## Activation gate

The block activates only when the configuration names an audit owner and every producer carries an approved producer contract reference and an activation decision reference. Without them the launcher refuses the configuration with exit code `2` before any credential prompt or listener. These are operator-supplied references to decisions taken elsewhere: recording a reference is never the approval itself. Named accountability and policy approval remain open in the [service operations](https://github.com/TOAOsanjay/Manage-Next/issues/41) and [security governance](https://github.com/TOAOsanjay/Manage-Next/issues/42) issues.

## Run either solution

From the project root, build the addon once, then start either command. Use separate terminals to run both at once:

```sh
( cd rust && cargo build -p addon-audit-producers )
rust/target/debug/mn-audit-producers examples/workshop/audit-producers.json --user workshop-reader
rust/target/debug/mn-audit-producers examples/library/audit-producers.json --user catalog-reader --port 8081
```

Choose a different temporary password at each prompt. Open the loopback address printed by the launcher and sign in with that process's username and password. Stop it with Ctrl+C. The launcher stores no credentials and is for a trusted workstation only; do not expose it through a proxy or tunnel. Both solutions connect only fictional producers.

English is the default. For Dutch help run `AUDIT_PRODUCERS_LANG=nl rust/target/debug/mn-audit-producers --help`; prefix either launch command with `AUDIT_PRODUCERS_LANG=nl` for Dutch prompts, errors and a Dutch start page. Use `--port 0` to choose an available port.

## Producer solution contract (version 1)

Put each solution's UTF-8 `producers.json` and its producer source files in their own directory. Workshop and Library use the same addon without changing its code. Set all five top-level fields:

| Field | Required value |
| --- | --- |
| `version` | The JSON integer `1`. No other version is supported. |
| `name` | Non-blank display name. It does not grant access or identify storage. |
| `audit_owner` | Non-blank name of the audit owner accountable for this connection. |
| `producers` | Non-empty array of approved producer declarations (below). |
| `readers` | Array of non-blank, exact authenticated usernames. An empty array grants nobody access. There are no wildcard or default grants. |

Each producer declaration carries exactly these fields:

| Field | Required value |
| --- | --- |
| `id` | Unique identifier matching `[a-z][a-z0-9-]{0,63}`. It is the `source` value shown for the producer's events. |
| `source` | Relative path to the producer's snapshot inside the directory containing the configuration file. Absolute paths, `..` and symlinks resolving outside that directory are rejected. |
| `contract` | Non-blank reference (max 200 printable characters) to the approved producer contract. |
| `decision` | Non-blank reference to the activation decision. |
| `retained_from` | Optional canonical UTC timestamp (`YYYY-MM-DDTHH:MM:SSZ`). Recorded events strictly before it are not connected; the exclusion count is disclosed. |

Unknown and duplicate keys are rejected at any depth. Each source file follows the audit snapshot contract: a JSON array of events with UTC `time`, `actor`, `action` and `outcome` (`failed` or `success`), or — for a source that samples events with the same inclusion probability — an object with exactly `events` and `sample_every` (integer `N`, 2 to 1,000,000). Every other field in producer data is projected away: events leave the block as exactly `time`, `actor`, `action`, `outcome` and the server-assigned `source`.

## Integrity and availability

The block reads every approved source on each request and never rewrites or reloads configuration while running. The revision covers all connected sources in declared order; page, group and language links pin it, so a changed source answers `409` instead of silently showing different records, and a group key from another solution never resolves here. Connection is all-or-nothing: a missing or malformed source returns `503` to an authorized reader, never a silently partial list. The retention boundary is a connect-time limit from the approved contract, not a retention policy; configurable retention with holds and archival stays in [its own issue](https://github.com/TOAOsanjay/Manage-Next/issues/50).

Both routes check the authenticated identity against `readers` before any source is opened: `403` for a signed-in identity without the grant, `401` without sign-in, `405` with `Allow: GET` for any other method. `GET /api/events` returns a flat JSON array of the recorded matches (add `?outcome=failed` or `?source=<id>`); paging, groups and summaries are available on the page. The hosting gateway sets the identity itself; browser-supplied identity headers are never trusted. In hosted mode (`mn-audit-producers serve --config … --port …`) the addon accepts only the gateway-injected identity behind the per-spawn host token, and the core mounts it at `/a/audit-producers` as an isolated, independently updatable process.

## Verify locally

```sh
( cd rust && cargo build -p addon-audit-producers && cargo test -p addon-audit-producers )
python3 -m unittest discover -s tests -p test_audit_producers.py -v
```

The tests connect independent synthetic producers in two solutions and verify the activation gate, scoped read access and its denial twins, redaction of unrelated producer data, source and estimate provenance, pagination, grouped details, stale-revision conflicts, unavailable sources, retention boundaries and language parity. No network account or package installation is needed.

For the family-wide reconciliation and the disposition of every recorded operation, see [the security family record](security-family.md).
