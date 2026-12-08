# Govern solution onboarding

English | [Nederlands](solution-onboarding.nl.md)

This tool governs one solution's configured onboarding workflow over synthetic steps: `list` and `show` report honest progress with revision numbers, `next` shows which steps are eligible now, `advance` records an explicit completion or an honest failure for one step, and `skip` records a skip under the approved skip rules. Prerequisite checks are enforced on every write, retries preserve all earlier progress, and completion is always explicit - nothing completes a step implicitly. Progress indicators never decide verification or publication: those decisions live in their own registers and the onboarding journal has no field in which a verdict could be stored. This block is delivered directly as an isolated Rust addon (`rust/crates/addon-onboarding`, binary `mn-onboarding`); no Python module exists, so the acceptance suite `tests/test_solution_onboarding.py` is the contract and judges the binary on every backend through the harness command map.

## Set up the exercise

Copy `solution-onboarding.json` and `onboarding-journal.json` from `examples/workshop` and `examples/library` to separate private directories. Each pair uses the [version 1 solution contract](audit-log.md#audit-block-contract-version-1) extended with the `journal`, `mode`, `scope` and `operators` fields, a different `scope` and a journal seeded with synthetic progress. The journal must exist beside the manifest and match its scope; do not share it between solutions.

In each copied manifest, put the local OS account names in `readers`. In `operators`, give each advancing account the `advance` grant and its own `credential` object. Follow the [local publication exercise](publications.md#exercise-with-synthetic-content) to generate a verifier with a throwaway passphrase. Readers without the grant can only list and inspect. Set `SOLUTION_ONBOARDING_LANG=nl` for Dutch.

The workflow itself is approved policy data in the manifest - the block carries no built-in workflow:

```json
"onboarding": {
  "scope": "workshop",
  "approval": "synthetic-test-only",
  "steps": [
    {"id": "0b1c2d3e4f5a60718293a4b5c6d7e8f1", "name": "Inventory the services of this solution",
     "requires": [], "sensitive": false, "skippable": false},
    {"id": "1c2d3e4f5a60718293a4b5c6d7e8f1a2", "name": "Prepare the synthetic accounts",
     "requires": ["0b1c2d3e4f5a60718293a4b5c6d7e8f1"], "sensitive": false, "skippable": false}
  ]
}
```

The plan `scope` must match the solution and `approval` must be `synthetic-test-only`. Steps (1-64) have a unique 32-character lowercase-hexadecimal id, a display name, `requires` naming other steps of the same plan (acyclic, no self-reference), and the two governance flags: `sensitive` steps complete only behind a typed confirmation and fresh passphrase authentication, and only `skippable` steps may be skipped. A configured but invalid plan invalidates the whole solution configuration; without a plan the register stays closed - nothing is tracked or advanced. Confirming product ownership and the applicable policy before enabling sensitive steps is a service decision; in this exercise the explicitly approved plan is its synthetic embodiment, and every sensitive write re-confirms it interactively.

The journal records progress per step under the plan's step ids: attempts (`outcome` `completed` or `failed`, with a reason) and approved skips (with a reason). Failed attempts may repeat - that is the retry trail - and nothing may follow a completed attempt or a skip. The register is append-only under an exclusive directory lock with atomic, mode-preserving writes.

Only trusted exercise accounts should have filesystem access. For multiple Unix accounts, use a private, setgid directory with a solution-specific group, group write and search access, and a journal readable by that group (for example, directory `2770`, file `0660`). Local OS identity and terminal reauthentication are exercise boundaries, not production authentication or protection against accounts with direct write access. Do not commit populated manifests or journals.

## Track progress

Set `solution` to the path of a copied manifest. Every write target is pinned as `ID:REVISION`, using the revision that `list`, `show` or `next` just reported (`0` for a step without events), and requires a `--reason` that the journal records for audit.

```sh
mn-onboarding "$solution" list
mn-onboarding "$solution" show "$id"
mn-onboarding "$solution" next
# Record an honest failure (retryable, no ceremony):
mn-onboarding "$solution" advance "$id:1" --outcome failed --reason "Batch expired; retry."
# Complete a step explicitly; sensitive steps ask CONFIRM (BEVESTIG in Dutch) plus the passphrase:
mn-onboarding "$solution" advance "$id:2" --outcome completed --reason "Finished on synthetic evidence."
# Skip only under an approved skip rule, always behind the confirmation and fresh authentication:
mn-onboarding "$solution" skip "$id:0" --reason "The group knows the product."
```

A prerequisite is satisfied when its step is completed or skipped under an approved rule; writes to a step with incomplete prerequisites are refused. Completing a step reports that verification and publication remain separate decisions - a completed onboarding step is progress, never an approval. Outcomes are distinct: `progress recorded`, `failure recorded` (earlier progress preserved; retry when ready), `approved skip recorded`, `unchanged` (already in the intended state - a safe no-op), `changed since inspection` (stale revision, or the configuration or plan changed while you were confirming - inspect again), and refusals (`prerequisites are incomplete`, `skipping this step is not approved`, `the step is already finished`, `no such step in this solution`). Exit `0` means the intended state was recorded or already reached; `1` means denied, refused or unavailable; `2` means invalid arguments or solution configuration.

If the journal is missing, corrupt, carries a foreign scope or a step outside the approved plan, every command reports the register as unavailable and writes nothing. A failing write leaves the journal untouched: repair the situation and repeat the same command at the same revision. `show` reports state, flags, prerequisites with their states and the recorded trail with reasons, but never credentials, passphrases or actor identities beyond what the private journal retains for audit.

## Operations and boundaries

| Operation | Delivery | Evidence |
| --- | --- | --- |
| Inspect progress (`list`, `show`) | `mn-onboarding` CLI, `rust/crates/addon-onboarding` | `tests/test_solution_onboarding.py::test_inspection_is_scoped_and_bilingual` |
| Readiness view (`next`), non-destructive | `plan::selection` | `test_next_requires_grant_and_never_writes` |
| Scoped access, cross-solution isolation | readers + scope-checked journal | `test_inspection_is_scoped_and_bilingual`, `test_advance_requires_grant_confirmation_and_fresh_auth` |
| Prerequisite checks, incomplete prerequisites refused | `plan::prerequisites_met` | `test_prerequisites_explicit_completion_and_approved_skips` |
| Explicit completion, never implicit | `plan::decide_advance` | `test_prerequisites_explicit_completion_and_approved_skips` |
| Sensitive steps behind confirmation + fresh authentication | `confirm::confirm_and_authenticate` | `test_advance_requires_grant_confirmation_and_fresh_auth` |
| Approved skip rules, skip denial | `plan::decide_skip`, plan `skippable` | `test_prerequisites_explicit_completion_and_approved_skips`, `test_retry_preserves_progress_and_terminal_states` |
| Retries, progress preserved across failures | append-only failed-attempt trail | `test_retry_preserves_progress_and_terminal_states` |
| Stale state, concurrent confirmation | revision pinning + reload under the lock | `test_stale_state_and_concurrent_confirmation` |
| Unavailable register, dependency failure | strict validation + atomic write | `test_inspection_is_scoped_and_bilingual`, `test_retry_preserves_progress_and_terminal_states` |
| Verification/publication kept separate | exact event schema; `--outcome completed|failed` only | `test_inspection_is_scoped_and_bilingual`, `test_advance_requires_grant_confirmation_and_fresh_auth` |

Dispositions for adjacent operations: actually executing provisioning steps belongs to the turnkey bootstrap and provider lifecycle ([#2](https://github.com/TOAOsanjay/Manage-Next/issues/2), [#29](https://github.com/TOAOsanjay/Manage-Next/issues/29)-[#33](https://github.com/TOAOsanjay/Manage-Next/issues/33)) and the per-service choice flow of the design report, not to this progress register; verification decisions and exceptions stay delivered by the verification block ([#123](https://github.com/TOAOsanjay/Manage-Next/issues/123)); publication decisions stay delivered by `publications.py` and `release_notes.py`; credential values are never captured here - secure credential intake and vault storage are the design report's secret-management track; confirming product ownership and policy applicability is a service decision recorded in the approved plan (domain-only). No operations were retired by this delivery.

Verify locally with `( cd rust && cargo build && cargo test -p addon-onboarding )` and `python3 -m unittest discover -s tests -p test_solution_onboarding.py -v` (the same suite also runs through the adapter: `MN_BACKEND=rust python3 tests/harness.py discover -s tests -p test_solution_onboarding.py -v`).
