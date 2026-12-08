# Apply approved data retention

English | [Nederlands](data-retention.nl.md)

This tool applies the approved retention policy of one solution to its synthetic analytics, communications and financial records through scoped, auditable lifecycle operations: `preview` shows a bounded, non-destructive selection of records that are due for disposal, and `dispose` irreversibly removes the selected payloads after a typed confirmation and fresh passphrase authentication. The block carries no retention periods of its own; every schedule comes from the explicitly approved policy in the solution manifest, and policy owners and legal applicability remain decisions for the service. It never touches neighboring solutions or external storage. This block is delivered directly as an isolated Rust addon (`rust/crates/addon-retention`, binary `mn-retention`); its acceptance judge is the Python suite `tests/test_data_retention.py`.

## Set up the exercise

Copy `data-retention.json`, `retention-journal.json` and `retention-store.json` from `examples/workshop` and `examples/library` to separate private directories. Each triple uses the [version 1 solution contract](audit-log.md#audit-block-contract-version-1) extended with the `journal`, `store`, `mode`, `scope` and `operators` fields, a different `scope` and a journal plus payload store seeded with synthetic records. Journal and store must exist beside the manifest and match its scope; do not share them between solutions.

In each copied manifest, put the local OS account names in `readers`. In `operators`, give each disposing account the `dispose` grant and its own `credential` object. Follow the [local publication exercise](publications.md#exercise-with-synthetic-content) to generate a verifier with a throwaway passphrase. Readers without the grant can only list and inspect. Set `DATA_RETENTION_LANG=nl` for Dutch.

Disposal and preview require an approved retention policy in the manifest:

```json
"retention": {
  "scope": "workshop",
  "approval": "synthetic-test-only",
  "schedule": {"analytics": 30, "communications": 60, "financial": 90},
  "holds": ["3d4e5f60718293a4b5c6d7e8f0a1b2c3"]
}
```

The policy `scope` must match the solution, `approval` must be `synthetic-test-only`, every `schedule` entry must be a positive integer number of days for exactly the three categories, and `holds` lists record IDs under a legal hold. A record is due once its `closed_at` instant plus its category's days has elapsed; records flagged `required` (financial records the service must preserve) are never eligible; held records are refused. Without a valid policy every preview and disposal is refused while inspection stays available. A configured but invalid policy invalidates the whole solution configuration. The workshop example carries an approved policy with one held record; the library example deliberately has none.

Only trusted exercise accounts should have filesystem access. For multiple Unix accounts, use a private, setgid directory with a solution-specific group, group write and search access, and journal and store readable by that group (for example, directory `2770`, files `0660`). Updates replace both files atomically and retain their file modes. Local OS identity and terminal reauthentication are exercise boundaries, not production authentication or protection against accounts with direct write access. Do not commit populated manifests, journals or stores.

## Preview and dispose records

Set `solution` to the path of a copied manifest. Every `dispose` target is pinned as `ID:REVISION`, using the revision that `list`, `show` or `preview` just reported, and requires a `--reason` that the journal records for audit. Confirm each disposal by typing `CONFIRM` (`BEVESTIG` in Dutch), then enter the exercise passphrase at the hidden prompt.

```sh
mn-retention "$solution" list
mn-retention "$solution" show "$id"
# Bounded, non-destructive preview: oldest due records first, at most --limit (1..100, default 25).
mn-retention "$solution" preview --limit 10
# Disposal: irreversible, only under the approved policy, bounded to 100 targets per command.
mn-retention "$solution" dispose "$id:1" --reason "Retention elapsed; free the capacity."
```

Disposal is two-phase and crash-consistent: the journal first records a durable intent (`pending`), then the payloads are removed from the store in one atomic write, then the journal records the completion (`disposed`). If the payload store is unavailable, the command reports the targets as unfinished and exits `1`; the intent stays durable and repeating the same command at the reported revision finishes the disposal exactly once. Repeating a finished disposal is a safe no-op (`unchanged`).

A bulk command confirms once and then judges every target independently, so partial results are reported accurately: each target ends as `disposed`, `unfinished` (the payload store failed; repeat to finish), `unchanged` (already disposed), `changed` (the revision no longer matches - inspect again), or refused (`no such record`, `legal hold`, `required record preserved`, `retention period not elapsed`). Exit `0` means every target reached its intended state or was already there; exit `1` means at least one target was refused, unfinished or needs re-inspection; `2` means invalid arguments or solution configuration. If the state, revision or configuration changes while you are confirming - including a legal hold added to the policy - the action is refused after reauthentication.

`show` reports state, category, closed instant, required flag, declared size and recorded actions with reasons, but never payload contents, operator identities other than the recorded audit trail, or credentials. The private journal retains actor identities and reasons, but never passphrases or payloads.

## Operations and boundaries

| Operation | Delivery | Evidence |
| --- | --- | --- |
| Inspect records (`list`, `show`) | `mn-retention` CLI, `rust/crates/addon-retention` | `tests/test_data_retention.py::test_inspection_is_scoped_and_bilingual` |
| Bounded non-destructive preview | `preview --limit` | `test_preview_requires_grant_and_policy_and_is_bounded` |
| Disposal under the approved policy with confirmation + fresh authentication | `dispose ID:REVISION --reason` | `test_dispose_requires_grant_confirmation_and_fresh_auth`, `test_disposal_honors_schedule_holds_and_required_records` |
| Expiry boundaries per category schedule | `plan::due` | `rust` unit tests + `test_disposal_honors_schedule_holds_and_required_records` |
| Legal holds honored (policy data, re-checked under the lock) | `plan::plan`, `cli::dispose` | `test_disposal_honors_schedule_holds_and_required_records`, `test_concurrent_confirmation_refuses_stale_state` |
| Required financial records preserved | intake `required` flag | `test_disposal_honors_schedule_holds_and_required_records` |
| Dependency failure + idempotent finish | two-phase intent/completion | `test_dependency_failure_keeps_a_durable_intent_and_retry_finishes` |
| Cross-scope isolation | scope-checked journal and store | `test_inspection_is_scoped_and_bilingual` |

Dispositions for adjacent operations: background archival job boundaries belong to [#161](https://github.com/TOAOsanjay/Manage-Next/issues/161); audit-log retention and holds belong to [#50](https://github.com/TOAOsanjay/Manage-Next/issues/50); account erasure scheduling belongs to [#52](https://github.com/TOAOsanjay/Manage-Next/issues/52); support-case retention stays delivered in `support_retention.py` ([#93](https://github.com/TOAOsanjay/Manage-Next/issues/93)); choosing retention periods, holds and legal applicability is a service decision recorded in the approved policy, not code (domain-only). No operations were retired by this delivery.

Verify locally with `( cd rust && cargo build && cargo test -p addon-retention )` and `python3 -m unittest discover -s tests -p test_data_retention.py -v` (the same suite also runs through the adapter: `MN_BACKEND=rust python3 tests/harness.py discover -s tests -p test_data_retention.py -v`).
