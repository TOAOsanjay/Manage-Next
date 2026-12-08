# Protect scoped content ingestion

[Nederlands](content-ingestion.nl.md)

The local ingestion register governs scoped content ingestion for one solution: short-lived client pairing and revocation, resumable bounded uploads with intake validation and quarantine, watched folders with autostart consent, approved external imports and the integration activation gate. Everything is a synthetic exercise: no watcher process, live device, real upload or network target is contacted, and a local finalization receipt proves **local finalization only — never that remote content was retained**. Optional integration credentials stay disabled until their policy is approved; enabling an integration records the policy reference, never a credential.

## Try two independent solutions

Run this from the checkout in an interactive terminal. Use a new throwaway passphrase for the Workshop custodian; do not reuse an account password.

```sh
demo=$(mktemp -d)
cp -R examples/workshop examples/library "$demo/"
python3 - "$demo" "$(id -un)" <<'PY'
import getpass, hashlib, json, secrets, sys
from pathlib import Path

root, user = Path(sys.argv[1]), sys.argv[2]
for name in ("workshop", "library"):
    path = root / name / "ingestion.json"
    config = json.loads(path.read_text(encoding="utf-8"))
    config["readers"] = [user]
    config["operators"] = {user: "custodian"}
    if name == "workshop":
        phrase = getpass.getpass("New Workshop custodian passphrase: ")
        if not phrase or len(phrase) > 1024:
            raise SystemExit("Use a nonempty passphrase of at most 1024 characters.")
        salt = secrets.token_bytes(16)
        digest = hashlib.scrypt(phrase.encode(), salt=salt, n=2**15, r=8, p=1, maxmem=64 * 1024**2)
        config["custodians"][user] = {"salt": salt.hex(), "verifier": digest.hex()}
    path.chmod(0o600)
    path.write_text(json.dumps(config), encoding="utf-8")
PY
python3 ingestion.py "$demo/workshop/ingestion.json"
INGESTION_LANG=nl python3 ingestion.py "$demo/library/ingestion.json"
python3 ingestion.py "$demo/workshop/ingestion.json" \
  --pair client-demo --expires 2027-06-01T00:00:00Z --reason 'Synthetic pairing'
```

Workshop and Library keep independent pairings, uploads, watches and imports; neither solution shows the other's state, an account missing from `readers` is denied outright, and events from a foreign scope make the journal unreadable rather than mixing scopes.

## Roles and ceremonies

`operators` maps each account to exactly one role. **Custodian** operations move trust boundaries — `--pair`, `--revoke-pairing`, `--release`, `--dispose`, `--import` and `--enable-integration` — and each previews its effect, then requires typing `INGEST` (`INNAME` in Dutch) and re-entering the solution-specific custodian passphrase. **Ingester** operations move content — uploads (`--begin`, `--send`, `--complete`, `--abort`, `--disconnect`) and watched folders (`--watch-add`, `--watch-assign`, `--watch-start`, `--watch-pause`, `--watch-remove`, `--watch-autostart`) — and require no ceremony, but upload operations require the paired client's local credential file. A change is refused when the journal grew since it was inspected; inspect the state again and retry.

## Pairing, revocation and local disconnection

`--pair CLIENT --expires TIMESTAMP` issues a short-lived pairing: the token is generated once and written to the solution-local credential file `storage/clients/<client>.json` (mode 0600); the journal records only its sha256 digest, never the token. Expiry is enforced when the state is read and when a change is planned: an expired pairing authorizes nothing and cannot be revoked. `--revoke-pairing CLIENT` is the server-side revocation. `--disconnect CLIENT` clears only the local credential file — **a local disconnection is not a server-side revocation**: the pairing stays active (shown as `local credential cleared`) until a custodian revokes it.

## Bounded resumable uploads, intake validation and quarantine

`--begin UPLOAD --client CLIENT --destination DEST --chunks N` starts an upload to an approved destination, bounded by the configured `max_chunks`. `--send UPLOAD --client CLIENT --chunk N --file PATH [--digest HEX]` receives one synthetic chunk per run: the file must sit inside the solution directory, be non-empty and respect `max_chunk_bytes`. Sends are duplicate-safe: the same chunk with the same content is a no-op, the same chunk with different content is refused, and every CLI run is a fresh process, so any later run resumes from the journal — that is the restart recovery. A declared `--digest` that does not match the chunk content fails intake validation and **quarantines the upload**; a quarantined upload accepts nothing until a custodian releases it (chunks stay resumable) or disposes of it (terminal). `--complete` requires every declared chunk, writes the finalization receipt (`storage/<destination>/<upload>.json`) through a temporary file with fsync and atomic rename, and records the combined digest (sha256 over the ordered chunk digests); a blocked receipt is an honest failure and changes no state. `--abort` cancels an in-flight upload; an aborted or disposed ID can begin again, a completed ID is final.

## Watched folders, imports and the integration gate

Watched folders are recorded state for the local ingestion client — no watcher runs. `--watch-add`/`--watch-assign` bind a folder to an approved destination (a cross-scope or unapproved destination is refused), `--watch-start`/`--watch-pause`/`--watch-remove` manage its lifecycle, and starting a running watch is a duplicate-safe no-op. `--watch-autostart` requires explicit `--consent` text, recorded once. `--import ITEM --target TARGET --destination DEST` records an external import only for targets on the solution's approved `targets` list — an unapproved network target is refused and nothing contacts the network. `--enable-integration NAME` is refused while the solution carries no `integration_policy` reference; with one, the custodian ceremony records the reference — no credential input exists anywhere in this block.

## Configure a solution

Use the [version 1 solution access contract](audit-log.md#audit-block-contract-version-1), a separate private directory per solution, and a distinct `scope` ID for each solution. Configuration is trusted local deployment input, not a way to grant yourself access. Beyond the shared fields: `operators` (account → `ingester`/`custodian`, a subset of `readers`), `custodians` (a subset of `readers` mapped to distinct salted scrypt verifiers as generated above), `destinations` (1–4-component lowercase virtual paths, never the reserved `clients` component), `targets` (approved `https://` import targets), `limits` (`max_chunks` 1–10000, `max_chunk_bytes` 1–67108864), `storage` (a separate solution-local relative directory holding client credentials and receipts) and the optional `integration_policy` reference. The journal is the state store and the audit trail: do not edit or delete it to change a pairing, upload or watch. Every change carries a reason of 1–200 printable characters and records scope, UTC time, actor, action and outcome.

Exit code `0` means the state was shown, a change was recorded, or a duplicate request was a no-op. `1` means access was denied, the journal or an artifact could not be used, intake validation quarantined an upload, or the change conflicted. `2` means invalid arguments or configuration.

## Rust addon

The same contract is delivered by the isolated Rust addon `rust/crates/addon-ingestion` (binary `mn-ingestion`, addon id `ingestion`): the second write block on the Rust core, carrying its journal (flock/atomic rename/fsync), scrypt confirmation and terminal-ceremony primitives in-crate, exactly like `addon-verification`; their promotion to `mn-core` stays a gate-G2 review so parallel ports do not conflict on the shared core. Hosted mode (`mn-ingestion serve`) exposes the read-only state behind the gateway identity contract; changes stay on the terminal CLI where the confirmation ceremony lives. The acceptance tests judge both implementations unchanged:

```sh
python3 -m unittest discover -s tests -p test_content_ingestion.py                      # Python block
MN_BACKEND=rust python3 tests/harness.py discover -s tests -p test_content_ingestion.py # Rust addon
```
