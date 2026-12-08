# Personal authentication factors

[Nederlands](auth-factors.nl.md)

One solution-scoped block for the personal authentication-factor lifecycle of issue [#107](https://github.com/TOAOsanjay/Manage-Next/issues/107): inspect your factors, enroll and verify a passkey, enroll and disable an authenticator, turn the second factor on and off, replace recovery codes, run a fresh-authentication challenge, inspect personal security events, and disable the legacy scoped authenticator. The block is Rust-native: it ships as the isolated out-of-process addon `rust/crates/addon-factors` (binary `mn-factors`) on the fixed addon contract, with no Python module. Everything here is a synthetic exercise with fictional identities on the loopback interface; no live credential, real identity provider, external service or production data is involved, and the passkey ceremony is a documented synthetic stand-in for WebAuthn, not a WebAuthn implementation.

The [family record](identity-family.md) links each of the twelve operations to this block and records which linked issues own everything else.

## Try Workshop and Library locally

From the repository root, build the addon once and copy one example into a private temporary directory. The examples contain fictional identities only.

```sh
(cd rust && cargo build --workspace)
solution=workshop
operator=workshop-owner
scratch=$(mktemp -d)
cp "examples/$solution/"auth-factors*.json "$scratch/"
rust/target/debug/mn-factors "$scratch/auth-factors.json" --user "$operator"
```

Choose a temporary local password when prompted. Open the printed loopback address and sign in. For Dutch, choose **Nederlands** or start with `AUTH_FACTORS_LANG=nl`. Repeat with `library`, `auth-factors.json` and `catalog-owner` for the independent Dutch example, whose policy mandates the second factor. Every reader identity manages only its own factors; there is no cross-account surface.

To walk two accounts side by side, start a second process for another reader against the same copied directory on another port, for example `rust/target/debug/mn-factors "$scratch/auth-factors.json" --user workshop-member --port 8081`. Both processes lock the same solution directory; each trusts only its own authenticated identity.

## The acceptance path

1. **Inspect** the factor status page: your passkeys, authenticator state, second factor, recovery-code status, open challenges and the legacy scoped authenticator. `GET /api/factors` returns the same state as JSON — identifiers, states and timestamps only, never secrets.
2. **Enroll a passkey**: the credential identifier, its secret and an attestation nonce are shown exactly once. The credential stays *pending* — it counts for nothing until verified.
3. **Verify the enrollment**: compute `hex(HMAC-SHA256(secret, nonce-as-text))` and submit it before the nonce expires. A wrong response is refused and audited; an expired nonce revokes the pending credential and a new enrollment is needed. Only an *active* passkey is a strong factor.
4. **Enroll an authenticator**: a base32 TOTP secret (RFC 6238, SHA-1, 30-second step, six digits) is shown exactly once. Activation requires a current code; the accepted window is the previous, current and next step, so an expired code is refused and audited while the enrollment stays pending.
5. **Enable the second factor**: this requires at least one active strong factor. Under a policy with `second_factor_required`, disabling it again is refused.
6. **Remove or disable**: removing a passkey or disabling the authenticator is refused while it is the last factor the policy requires (`required_strong`). Removal revokes the credential and forgets its verification material.
7. **Replace recovery codes**: eight grouped codes are shown exactly once — in that response only. The block stores just their SHA-256 digests; no later page, API response, state file or journal entry ever contains a code. Replacing drops every previous code.
8. **Run a fresh-authentication challenge**: start a time-limited challenge and complete it with the current gateway password before it expires. Expired, replayed and unknown challenges are refused; completion is audited as a personal security event.
9. **Inspect personal security events**: `GET /events` and `GET /api/events` show your own events only — time, actor, action, outcome and target — never another account's history and never any secret material.
10. **Disable the legacy scoped authenticator** when the seeded state carries one. It disables once; a second attempt is refused. (Sign-in *with* scoped authenticators belongs to [#130](https://github.com/TOAOsanjay/Manage-Next/issues/130).)

Every sensitive change — removing a passkey, disabling the authenticator or the second factor, replacing recovery codes, completing a challenge, disabling the legacy credential — requires both an explicit confirmation and fresh authentication: the current gateway password, re-entered in the form and compared constant-time through the launcher's reauthentication hook, exactly like `member_access.py`. Forms are bound to the account and to the state revision with an HMAC token; a stale form is refused with a conflict and cannot overwrite a later decision. A form naming another account is refused and audited as a cross-account attempt.

## What each solution owns

- `factors` and `events` are separate relative paths inside the solution directory; they must differ from each other and from the configuration, may not contain `..`, and may not escape the directory through symlinks.
- `readers` lists the account identities (lowercase keys, `[a-z0-9][a-z0-9-]{0,63}`) that may sign in and self-manage.
- `policy` is the approved identity policy: `required_strong` (1–4) is the minimum number of active strong factors an account must keep, and `second_factor_required` forbids disabling the second factor.
- Writes are crash-consistent: an exclusive flock on the solution directory covers the whole read-modify-write transaction, and each file is replaced through a temporary file with `fsync(file)` before and `fsync(dir)` after the atomic rename.
- A missing, unreadable or invalid state or journal file is a 503 to an authorized reader — never an empty page, never a silent reset.

## Hosted mode and the core gateway

`mn-factors serve --config … --port …` runs the block behind the mn-gateway core (host token plus injected identity, manifest `rust/crates/addon-factors/addon.json`). The parity-phase core gateway has no reauthentication hook, so the hosted adapter **fails closed**: sensitive transitions answer 503 (`fresh authentication unavailable`) instead of weakening the fresh-authentication requirement. Portal-phase step-up (design report D4/G7) lifts this; the read surface, JSON API and non-sensitive ceremonies already work hosted.

## Boundaries and limits

- Synthetic passkeys: the credential is a shared-secret HMAC stand-in for a WebAuthn assertion. No platform authenticator, no attestation chain, no live credential — by design of the exercise.
- Expiry is enforced when a page is read and when a decision is made (nonces, challenges, event views). There is no background purge; expired pending passkeys are revoked at their verification attempt, used and expired challenges are collected at the next write.
- Recovery-code *redemption*, sign-in ceremonies, rate limiting and scoped authenticator sign-in are not part of this block; they stay with [#130](https://github.com/TOAOsanjay/Manage-Next/issues/130). Administrative factor reset and inspecting other accounts' factor status stay with [#83](https://github.com/TOAOsanjay/Manage-Next/issues/83).
- Debug builds honor `MN_TIME_OFFSET` (seconds) as a test-only clock seam so expiry paths are testable deterministically; release builds ignore it.
- The journal records actors, actions, outcomes, targets and reason codes — never secrets, codes, nonces or passwords.
- Host `mn-factors` at the origin root behind a trusted gateway that authenticates every request and injects the identity; keep the storage files off public routes.

## Verify locally

```sh
python3 -m unittest discover -s tests -p test_auth_factors.py
MN_BACKEND=rust python3 tests/harness.py discover -s tests -p test_auth_factors.py
(cd rust && cargo test -p addon-factors)
```

The tests exercise the full lifecycle in English and Dutch with synthetic identities: verified enrollment, wrong and expired attestation responses, expired TOTP codes, the last-required-factor guard both ways, the mandated-second-factor policy, once-only recovery material (asserted absent from every later page, the state file and the journal), fresh-authentication challenges including expiry and replay, cross-account refusal, CSRF and stale-revision refusal, forged identity headers, non-reader denial, 401/403/404/405/409/503 paths, the JSON projections, the CLI surface and the hosted contract with its fail-closed sensitive transitions. No VM, network or cloud is needed.
