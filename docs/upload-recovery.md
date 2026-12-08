# Recover stalled uploads safely

English | [Nederlands](upload-recovery.nl.md)

This tool inspects the stalled synthetic uploads of one solution and offers exactly two authorized actions: `recover` re-queues a stalled upload for a local synthetic resume, and `dispose` irreversibly removes one under an approved data retention policy. Recovery is never disposal and disposal is never implied by recovery; the two use separate grants, separate confirmations and separate journal events. The tool does not retry general background jobs, does not touch neighboring solutions and cannot reach external storage.

## Set up the exercise

Copy `upload-recovery.json` and `upload-journal.json` from `examples/workshop` and `examples/library` to separate private directories. Each pair uses the [version 1 solution contract](audit-log.md#audit-block-contract-version-1), a different `scope` and a journal seeded with synthetic stalled uploads. The journal must exist beside the manifest and match its scope; do not share one journal between solutions.

In each copied manifest, put the local OS account names in `readers`. In `operators`, give each writing account a `grants` list (`recover` and/or `dispose`) and its own `credential` object. Follow the [local publication exercise](publications.md#exercise-with-synthetic-content) to generate a verifier with a throwaway passphrase. Readers without grants can only list and inspect. Use different reader memberships to exercise solution isolation. Set `UPLOAD_RECOVERY_LANG=nl` for Dutch.

Disposal additionally requires an approved retention policy in the manifest:

```json
"retention": {"scope": "workshop", "approval": "synthetic-test-only", "days": 30}
```

The policy `scope` must match the solution, `approval` must be `synthetic-test-only` and `days` must be a positive integer. Only uploads stalled for at least `days` can be disposed; without a valid policy every disposal is refused while recovery stays available. A configured but invalid policy invalidates the whole solution configuration. The workshop example carries an approved policy; the library example deliberately has none.

Only trusted exercise accounts should have filesystem access. For multiple Unix accounts, use a private, setgid directory with a solution-specific group, group write and search access, and a journal readable by that group (for example, directory `2770`, files `0660`). Journal updates replace the file atomically and retain its file mode. Local OS identity and terminal reauthentication are exercise boundaries, not production authentication or protection against accounts with direct write access. Do not commit populated manifests or journals.

## Inspect, recover, dispose

Set `solution` to the path of a copied manifest. Every `recover` and `dispose` target is pinned as `ID:REVISION`, using the revision that `list` or `show` just reported, and requires a `--reason` that the journal records for audit. Confirm each write by typing `CONFIRM` (`BEVESTIG` in Dutch), then enter the exercise passphrase at the hidden prompt.

```sh
python3 upload_recovery.py "$solution" list
python3 upload_recovery.py "$solution" show "$id"
# Recovery: re-queue one or more stalled uploads at the revisions just inspected.
python3 upload_recovery.py "$solution" recover "$id:1" --reason "Backup window closed; re-queue now."
# Disposal: irreversible, only with an approved retention policy and only for uploads stalled long enough.
python3 upload_recovery.py "$solution" dispose "$id:2" --reason "Retention elapsed; free the capacity."
```

A bulk command confirms once and then judges every target independently, so partial results are reported accurately: each target ends as `recovered` or `disposed`, `failed` (the synthetic resume failed and the upload remains stalled, audited with a failed outcome), `unchanged` (already in its final state - repeating a completed request is a safe no-op), `changed` (the revision no longer matches - inspect again), or refused (`no such upload`, `not stalled`, `irreversible`, `retention period not elapsed`). Exit `0` means every target reached its intended state or was already there; exit `1` means at least one target failed, was refused or needs re-inspection; `2` means invalid arguments or solution configuration.

`show` reports state, stalled-since, fixture kind, recorded actions and reasons, but not operator identities or adapter diagnostics. The private journal retains operator identities and reasons, but never passphrases or adapter diagnostics. A failed resume leaves the upload stalled and it may be recovered again; a recorded disposal is final and further recovery is refused as irreversible. If the state, revision or project configuration changes while you are confirming, the action is refused after reauthentication; inspect again and retry.

Verify locally with `python3 -m unittest discover -s tests -p test_upload_recovery.py -v`.
