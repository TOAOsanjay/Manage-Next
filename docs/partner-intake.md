# Protect partner content intake

[Nederlands](partner-intake.nl.md)

The partner intake workspace governs how synthetic partner organizations hand content to one solution: which devices are paired, which sources an organization may submit to, which protected submission links are open, what content was taken in, and which reversible rental or final settlement state each item carries. Destination-specific policy — what happens to processed content downstream — remains a solution decision and is deliberately **not** part of this block. Everything here is a synthetic exercise: no live upload, partner contact, external storage or credential is involved. Use only synthetic organizations and local content files.

## Try two independent solutions

Run this from the checkout in an interactive terminal. Build the addon once (`cd rust && cargo build`), then use a new throwaway passphrase for the Workshop operator; do not reuse an account password. The Library account in this example can read but cannot record management changes.

```sh
demo=$(mktemp -d)
cp -R examples/workshop examples/library "$demo/"
python3 - "$demo" "$(id -un)" <<'PY'
import getpass, hashlib, json, secrets, sys
from pathlib import Path

root, user = Path(sys.argv[1]), sys.argv[2]
for name in ("workshop", "library"):
    path = root / name / "partner-intake.json"
    config = json.loads(path.read_text(encoding="utf-8"))
    config["readers"] = [user]
    if name == "workshop":
        phrase = getpass.getpass("New Workshop operator passphrase: ")
        if not phrase or len(phrase) > 1024:
            raise SystemExit("Use a nonempty passphrase of at most 1024 characters.")
        salt = secrets.token_bytes(16)
        digest = hashlib.scrypt(phrase.encode(), salt=salt, n=2**15, r=8, p=1, maxmem=64 * 1024**2)
        config["operators"][user] = {"salt": salt.hex(), "verifier": digest.hex()}
    path.chmod(0o600)
    path.write_text(json.dumps(config), encoding="utf-8")
PY
intake=rust/target/debug/mn-partner-intake
"$intake" "$demo/workshop/partner-intake.json"
PARTNER_INTAKE_LANG=nl "$intake" "$demo/library/partner-intake.json"
"$intake" "$demo/workshop/partner-intake.json" \
  --pair-device cam-ada foto-vrienden --reason 'Synthetic device onboarding'
"$intake" "$demo/workshop/partner-intake.json" \
  --issue-link link-archief foto-vrienden archief \
  --expires 2027-06-01T00:00:00Z --uses 2 --reason 'Synthetic intake window'
```

Workshop and Library keep independent devices, links, items and storage; neither solution shows the other's organizations, and an account missing from `readers` is denied outright. Every management change previews its effect, then requires typing `RECORD` (`VASTLEGGEN` in Dutch) and re-entering the solution-specific operator passphrase. A change is refused when the journal grew since it was inspected; inspect the workspace again and retry.

## Pair devices and assign sources

- `--pair-device DEVICE ORGANIZATION` pairs a device with a configured partner organization. A revoked device can be paired again; the new pairing starts a fresh lifecycle.
- `--revoke-device DEVICE` ends a pairing immediately: submissions through the device stop, and the revocation is journaled with actor, time and reason.
- Sources are assigned per submission link and must appear on the organization's configured allowlist; a link for a source outside the allowlist is refused.

## Protect submission links

- `--issue-link LINK ORGANIZATION SOURCE --expires TIMESTAMP [--uses N]` opens a bounded intake window. The expiry is a canonical UTC timestamp (`YYYY-MM-DDTHH:MM:SSZ`) strictly in the future; the budget `N` is 1–100 and defaults to 1 (single-use).
- Issuing generates a random capability token that is **shown exactly once** on the terminal; only its sha256 digest is journaled. A lost token cannot be recovered — issue a new link.
- `--revoke-link LINK` ends the window early; the capability stops working at once. Link IDs are final: a revoked, expired or exhausted ID is never issued again.
- Expiry, budget and revocation are enforced when the workspace is read, when a submission is planned and when the journal is replayed.

## Take in content

`--submit LINK --device DEVICE --capability TOKEN --content PATH` authenticates with the capability token — no terminal ceremony — and records the intake if every bound holds:

- the link is issued, unrevoked, unexpired and has budget left;
- the token matches the link's stored capability digest;
- the device is currently paired and belongs to the link's organization (intake never crosses organizations);
- the content is a regular file of at most 1 MiB; its sha256 digest is new for this solution (duplicate intake is refused forever, even after disposal);
- the organization is below its configured storage capacity.

The local storage adapter keeps the bytes content-addressed under the digest in the solution's `storage` directory, written atomically (temporary file, fsync, rename). The item ID is derived from the digest (`item-` plus its first 12 hex characters). If the journal record does not land (conflict or unavailable journal), the just-written content is removed again: the journal stays the single truth.

## Prepare, process, rent, reject and dispose

Items walk a strict order, each step a journaled management change: `--prepare` (fresh intake only), `--process` (prepared only), `--rent` and `--return` (a reversible access state between processed and rented), `--reject` (an active, unrented item; the reason is the rejection notice and the state is final) and `--dispose` (any state except rented; stored content is removed and the organization's capacity frees up). A rented item must be returned before it can be rejected or disposed; a disposed item is final.

## Configure a solution

Use the [version 1 solution access contract](audit-log.md#audit-block-contract-version-1), a separate private directory per solution, and a distinct `scope` ID for each solution. Configuration is trusted local deployment input, not a way to grant yourself access. Protect configuration, verifier, journal and storage files with filesystem permissions. The command checks the current OS account against `readers`; `operators` maps a subset of those accounts to distinct salted passphrase verifiers, as generated above. Do not copy credentials across solutions. An empty `operators` object makes management changes impossible; the workspace stays readable and capability-authenticated submissions still work for readers.

- Set `mode` to `synthetic-test-only`. `events` is the journal and `storage` the content directory: separate solution-local relative paths, distinct from each other and from the configuration. The journal is also the state store: do not edit or delete it to change a device, link or item. It is an operational audit trail, not a tamper-proof store. The first successful change creates the journal; the first submission creates the storage directory.
- `organizations` maps organization IDs to `{"sources": [...], "capacity": N}`: a nonempty allowlist of source IDs and the maximum number of items the organization may keep stored at once (disposal frees capacity; rejection does not).
- Device, link, organization, source and item IDs start with a lowercase ASCII letter, use lowercase ASCII letters, digits or hyphens, and contain at most 64 characters.
- Every change carries a reason of 1-200 printable characters and records the solution scope, UTC time, actor, action and outcome. Events from another solution's scope, or an impossible history (a submission through an unpaired device, beyond a budget or capacity), make the journal unreadable: the workspace fails closed rather than mixing scopes.

Exit code `0` means the workspace was shown or a change was recorded. `1` means access was denied, the journal or storage could not be used, the change conflicted, a capability did not match, or nothing was recorded. `2` means invalid arguments or configuration.

## Delivery and acceptance

This block is Rust-native on the merged core: the isolated out-of-process addon `rust/crates/addon-partner-intake` (binary `mn-partner-intake`, addon id `partner-intake`) carries its journal (flock/atomic rename/fsync), scrypt confirmation and terminal-ceremony primitives in-crate, and the shared core is untouched beyond the additive workspace member and the additive harness launch seam. Hosted mode (`mn-partner-intake serve`) exposes the read-only workspace status behind the gateway identity contract; changes stay on the terminal CLI. The acceptance tests run the same binary on every backend selection:

```sh
python3 tests/harness.py discover -s tests -p test_partner_intake.py                     # default backend
MN_BACKEND=rust python3 tests/harness.py discover -s tests -p test_partner_intake.py     # explicit rust backend
```
