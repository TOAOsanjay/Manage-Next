# Backup execution and restore drills

English | [Nederlands](backup-execution.nl.md)

Run a synthetic backup of a solution-owned dataset and rehearse its restore in a fresh isolated target. A backup snapshots the dataset's records **and access grants** into an authenticated, encrypted artifact inside the solution's own store. A restore drill rebuilds the dataset in an empty target directory and verifies that both the records and the access grants match the protected snapshot before anything is accepted. Run outcomes publish into the existing [backup and recovery status](recovery-status.md) contract, so the status page shows the coverage and drill evidence this block produces. This block adds no second recovery store.

Everything here is a local synthetic rehearsal. It does not touch live systems, real data or external storage, and synthetic drill evidence is not operational acceptance. Backup and restore are separate authorities: an operator granted `backup` cannot restore, and an operator granted `restore` cannot create backups.

## Run either solution

Copy `examples/workshop` or `examples/library` to a private directory. In the copy, set `solution` to the path to `backup.json`. Add the exact local OS account name to `readers`. For a writing account, add an `operators` entry with `grants` (`backup`, `restore`, or both) and a `credential` generated using the [local exercise passphrase instructions](publications.md#exercise-with-synthetic-content). Give only trusted operators access to the exercise files. Do not commit the edited manifest.

```sh
python3 backup.py "$solution" prepare-store
python3 backup.py "$solution" run --reason exercise
python3 backup.py "$solution" restore run-0001 --target restore-drill
python3 backup.py "$solution" list
python3 backup.py "$solution" show run-0001
```

Confirm a write by typing `CONFIRM` at the preview and re-entering the exercise passphrase without echo. Set `BACKUP_LANG=nl` for Dutch prompts (`BEVESTIG`). The restore target must be a fresh lowercase name without dots or slashes; it is created inside the solution directory and must not already exist.

## Solution contract (version 1)

Each solution uses its own manifest, dataset, journal and store, with the same version, name, reader grants and directory boundary as the [audit block](audit-log.md#audit-block-contract-version-1).

| Field | Value |
| --- | --- |
| `dataset` | Relative path to the dataset JSON inside the manifest directory. |
| `journal` | Relative path to the append-only execution journal. |
| `store` | Relative path to the backup store directory, created by `prepare-store`. |
| `scope` | Unique scope identifier for this solution; bound into every artifact and journal event. |
| `scenario` | Recovery scenario ID that a successful restore drill publishes to. |
| `publish` | `status` and `drills`: relative paths to the recovery status snapshot and drill observation files read by `recovery.py`. Use the same paths as the recovery manifest. |
| `operators` | Per-account `grants` and `credential`; each account must also be a reader. |

A path is not a sandbox against local users who can modify the filesystem. Keep the manifest, dataset, journal and store writable only by trusted operators.

## Dataset contract

The dataset is a JSON object with exactly `scope`, `records` and `access`:

- `scope` must equal the manifest scope.
- `records` is a non-empty object keyed by lowercase identifiers; each value is arbitrary JSON. This is the representative business data.
- `access` is a non-empty object mapping a subject to a non-empty list of distinct permission strings. These are the dataset's access grants, preserved verbatim by a restore.

The backup authenticates a SHA-256 digest of the records and of the access map. A restore recomputes both digests from the staged output and refuses to accept anything that differs.

## Protected storage

`prepare-store` creates the store directory (mode `0700`) and a random 32-byte protection key file (mode `0600`). The store is never overwritten; run `prepare-store` once per solution. Each run writes one immutable artifact named by run ID (mode `0600`).

The artifact payload is encrypted with a SHAKE256 keystream and authenticated with HMAC-SHA256 (encrypt-then-MAC), using only the Python standard library. **This is a local synthetic protection adapter, not a production cipher.** A production encryption and key-custody policy remains an approved service decision; nothing here establishes it. Losing the key file makes existing backups unreadable, reported as a key failure rather than silent corruption.

## Restore drills and publication

A restore reads the artifact, checks its scope, authenticates it, and stages the dataset into a temporary directory. It verifies the staged records and access digests against the authenticated snapshot, then atomically renames the staging directory to the target. A refusal or failure removes the staging directory and leaves no accepted target.

On success the block records the run in the journal, publishes a drill observation (with bilingual report and zero recovery time and data loss for the local synthetic drill) to the configured scenario, and sets the `recovery_test` observation to `passed`. A successful backup run sets `backup_coverage` to the protected and expected record counts. The read-only recovery block then shows the drill against the service owner's approved objectives.

## Failure behavior

- Pre-execution refusals (denied grant, unknown run, existing target, foreign scope, missing store) change nothing and are not journaled.
- An interrupted, partial or failed restore is journaled with its outcome and reason, removes the staging directory, and sets `recovery_test` to `failed`. The last successful drill evidence is not erased by a later failed attempt.
- A failed backup run is journaled and shown in `list`; it publishes no coverage, so the last successful coverage remains visible.
- Tampered artifacts, wrong keys and foreign-scope backups are refused with distinct reasons.

## Verify locally

```sh
python3 -m unittest discover -s tests -p test_backup.py -v
```

The tests use disposable copies of both independent solutions and cover the bilingual lifecycle, record and access-grant integrity, interrupted, partial and failed restores, tampered artifacts, wrong keys, cross-solution denial, separate backup and restore authority, run-failure reporting, and that the existing recovery block consumes the published drill. No live backup, restore or deployment is involved.