# Secure sign-in and recovery ceremonies

[Nederlands](signin-ceremonies.nl.md)

The sign-in ceremonies block delivers the approved sign-in and recovery ceremonies of [issue #130](https://github.com/TOAOsanjay/Manage-Next/issues/130) behind the synthetic identity boundary: sign-in code issuance and redemption, strong authentication with an authenticator (TOTP), a single-use recovery code or a passkey, optional second-factor challenges, scoped sign-in, legitimate account-to-scope handoffs, signed role hints for navigation, one shared authentication rate limit, the time-limited authentication state store, and a safe response for retired sign-in links. It is delivered as an isolated Rust addon (`rust/crates/addon-signin`, binary `mn-signin`, addon id `signin`, mount `/a/signin`) on the Manage-Next core. No other block changes; the gateway's Basic-auth contract and `member_access.py` stay untouched. Everything is synthetic and local: no live identity provider, no real credential, no external delivery.

## Activation gate

The block activates only when the configuration names an identity owner and carries an approved sign-in policy reference and an activation decision reference. Without them the launcher refuses the configuration with exit code `2` before any prompt or listener. These are operator-supplied references to decisions taken elsewhere: recording a reference is never the approval itself, and identity ownership and policy must be confirmed before any activation. Named accountability and policy approval remain open in the [service operations](https://github.com/TOAOsanjay/Manage-Next/issues/41) and [security governance](https://github.com/TOAOsanjay/Manage-Next/issues/42) issues.

## Run either solution

From the project root, build the addon once, then start either command. Use separate terminals to run both at once:

```sh
( cd rust && cargo build -p addon-signin )
rust/target/debug/mn-signin examples/workshop/signin.json
rust/target/debug/mn-signin examples/library/signin.json --port 8081
```

The launcher validates the configuration, binds 127.0.0.1 only and prints the loopback address; stop it with Ctrl+C. There is no launcher password: this block is itself the authentication provider, and its ceremonies are the only way in. Do not expose it through a proxy or tunnel. The example solutions carry published synthetic material only — the operator passphrase is `synthetic-o…rase`, the recovery codes are `synthetic-recovery-workshop-1`, `synthetic-recovery-workshop-2`, `synthetic-scoped-workshop-1` and `synthetic-recovery-library-1`, the authenticator secret is the RFC test secret, and the passkey seed lies in `examples/workshop/passkeys-client.json`. None of it authorizes anything beyond this directory.

English is the default. For Dutch help run `SIGNIN_LANG=nl rust/target/debug/mn-signin --help`; prefix any command with `SIGNIN_LANG=nl` for Dutch prompts, errors and messages. Use `--port 0` to choose an available port.

## Ceremony solution contract (version 1)

Put each solution's UTF-8 `signin.json` in its own directory, with a `delivery/` subdirectory for the outbox. Workshop and Library use the same addon without changing its code. Set every top-level field:

| Field | Required value |
| --- | --- |
| `version` | The JSON integer `1`. No other version is supported. |
| `name` | Non-blank display name. It does not grant access or identify storage. |
| `identity_owner` | Non-blank name of the owner accountable for this identity boundary. |
| `policy_reference` | Non-blank reference (max 200 printable characters) to the approved sign-in policy. |
| `activation_decision` | Non-blank reference to the activation decision. |
| `methods` | Non-empty array of the permitted sign-in methods: `code`, `authenticator`, `recovery`, `passkey`. A method that is not listed behaves exactly like an unknown identity. |
| `rate_limit` | `{window_seconds, max_attempts}`, both integers ≥ 1: the shared authentication rate limit. |
| `code_ttl_seconds`, `session_ttl_seconds`, `handoff_ttl_seconds`, `role_hint_ttl_seconds` | Integer TTLs ≥ 1 for codes and second-factor challenges, sessions, handoffs and role hints. |
| `delivery` | `{outbox}`: relative path of the local delivery adapter's outbox file inside the solution directory. |
| `state` | Relative path of the time-limited authentication state store inside the solution directory. |
| `operators` | Non-empty map of operator name → `{salt, verifier}` (32-hex salt, 128-hex scrypt verifier, n=2¹⁵ r=8 p=1) for the maintenance fresh-authentication ceremony. |
| `readers` | Array of non-blank, exact usernames allowed to read the state metadata in hosted mode (operators may always). An empty array grants nobody. |
| `identities` | Map of identity id → `{workspace, role}` plus optional `authenticator` (base32 TOTP secret), `passkey` (64-hex ed25519 verifying key), `recovery_codes` (array of 64-hex SHA-256 digests) and `second_factor` (`"authenticator"` or `"recovery"`, requires the matching credential). |
| `scopes` | Map of scope id → `{members, workspace}` plus optional `authenticator` `{holder, secret}` (the holder must be a member) and `recovery_codes`. |
| `retired_links` | Array of retired sign-in link ids (decision trail; the safe response does not depend on it). |

Ids match `[a-z0-9][a-z0-9-]{0,63}`. Unknown and duplicate keys are rejected at any depth; storage paths are confined to the solution directory (absolute paths, `..` and escaping symlinks are refused). The server stores factor material only as verifiers or digests — never a recovery code in clear; the passkey private half never reaches the server at all.

## The ceremonies

All ceremony routes answer JSON with the unchanged block header contract (no-store, nosniff, CSP). `?lang=en|nl` selects the language of text messages. Every failed credential answers one uniform `401 {"outcome":"denied"}` — unknown identities, wrong codes, expired records and replays are indistinguishable, so the block cannot be used to enumerate identities. Issuance answers `200 {"outcome":"sent"}` for known and unknown identities alike.

- **Code sign-in**: `POST /code/request` generates an 8-digit single-use code, stores only its digest in the state store and delivers it to the local outbox; a new issuance retires the previous live code. `POST /code/redeem` consumes the code. Delivery availability is checked before identity resolution: an unreachable or corrupt outbox answers an honest `503` for everyone and issues nothing.
- **Authenticator sign-in**: `POST /authenticator/signin` verifies a TOTP code (RFC 6238, HMAC-SHA1, 30-second step, six digits, ±1 window) against the enrolled secret.
- **Recovery sign-in**: `POST /recovery/signin` matches the SHA-256 digest of a single-use recovery code and records the consumption permanently — a replayed code stays denied until code replacement, which the [personal authentication factors addon](auth-factors.md) delivers under [#107](https://github.com/TOAOsanjay/Manage-Next/issues/107). As the break-glass path, it skips the second factor.
- **Passkey sign-in**: `POST /passkey/challenge` issues a single-use challenge (uniformly, also for unknown identities); `POST /passkey/assert` verifies an ed25519 signature over the challenge against the stored verifying key. The synthetic client half is the `assert` and `keygen` subcommands, which hold the seed in the solution's client keystore — the local analogue of a platform authenticator.
- **Second factor**: an identity with an enrolled `second_factor` never receives a session from a primary step; it receives `{"outcome":"second_factor_required","challenge":…}` and completes via `POST /second-factor` with a TOTP code or a recovery code, as enrolled. Failed second-factor attempts answer the uniform denial and count against the rate limit.
- **Scoped sign-in**: `POST /scoped/authenticator` and `POST /scoped/recovery` sign a member into a scope with the scope's own credential material; the session is bound to that scope and opens only the scope's workspace.
- **Handoff**: `POST /handoff/issue` (with a live account session cookie) signs a single-use, time-limited token for a scope the account is a member of; `POST /handoff/redeem` exchanges it once for a scoped session. Non-members and unknown scopes answer `403 not_a_member`; replays, tampering, expiry and tokens from another solution answer the uniform denial — handoff and role-hint signatures use a per-boot ephemeral key that is never stored, and each solution has its own state store.
- **Workspace**: `GET /workspace` opens the workspace belonging to the signed-in session (account or scope). Sessions are `mn_session` cookies: `HttpOnly; SameSite=Strict; Path=/`, expiring with `session_ttl_seconds`.
- **Role hints**: every `signed_in` response carries a signed, time-limited role hint; `POST /role-hint/redeem` exchanges it for the role and the permitted navigation. A tampered or expired hint is refused.
- **Hints**: `GET /` reports the solution's permitted sign-in methods — solution-level by design, never per identity.
- **Retired links**: `GET /link/<anything>` answers a uniform `410` with the safe bilingual message and never sets a session cookie — for retired-listed ids and unknown ids alike. There is no configuration field that reactivates a retired link; reactivation requires an explicit decision outside this block.

**Cross-site requests**: every `POST` whose `Origin` header does not match the request's `Host` is refused with `403` before any ceremony logic runs; the session cookie is `SameSite=Strict` in addition.

**Shared rate limit**: one limiter guards every credential-bearing route and code issuance, with a per-identity bucket and a global bucket per `rate_limit` window. An exhausted limit answers `429` with `retry_after` and a `Retry-After` header; the window expires on its own and purge removes expired windows.

## State store and maintenance

Every code, challenge, pending second factor, session, handoff, consumed recovery code and rate window is a typed record with a canonical-UTC expiry in the single state store file, written in flock-guarded read-modify-write cycles with temp-file + fsync + rename crash consistency. A corrupt store fails closed: ceremony requests answer an honest `503`, never a silent reset. The store is the block's only persistence; a symlinked store file is refused.

Maintenance is CLI-only, behind the terminal ceremony (a typed confirmation word from `/dev/tty` — `PURGE` / `VERWIJDEREN` — plus an operator passphrase verified against the configured scrypt verifiers in constant time):

```sh
rust/target/debug/mn-signin examples/workshop/signin.json state     # metadata only, never digests or codes
rust/target/debug/mn-signin examples/workshop/signin.json purge     # removes expired codes and rate records
rust/target/debug/mn-signin examples/workshop/signin.json consume --record <id>
```

Failures leave the store unchanged. `state` needs no prompt and shows kinds, ids, identities, scopes and expiries only.

## Hosted mode

`mn-signin serve --config … --port …` is the out-of-process hosted mode behind the core gateway (per-spawn `MN_HOST_TOKEN`, gateway-injected `X-Remote-User`, `/healthz` + `/readyz`, loopback-only bind). `GET /state` there requires the host token plus an injected identity listed in `readers` or `operators`; forged identity headers are refused. The ceremony routes never trust injected identity — they authenticate through their own ceremonies — and browser-supplied identity headers play no part anywhere.

## Verify locally

```sh
( cd rust && cargo build -p addon-signin && cargo test -p addon-signin )
python3 -m unittest discover -s tests -p test_signin.py -v
```

The tests exercise the activation gate, the code ceremony with the local delivery adapter, enumeration uniformity, replay and expiry, all strong factors, second-factor failure and success, the shared rate limit, scoped sign-in and handoffs, cross-solution and cross-site refusals, retired links, role hints, session creation and workspace opening, delivery outage, the corrupt-store refusal, the maintenance ceremonies in English and Dutch, and the hosted contract. No network account or package installation is needed.

## Limits (recorded, not hidden)

- Synthetic and local-only: this is not a production identity boundary and proves nothing about deployed behavior. Loopback process isolation is the boundary; uid separation and network partition belong to gate G4.
- The uniform-denial contract hides identities in content, not fully in timing: a known identity performs a state write on issuance. This residual is recorded, not solved here.
- Passkeys use raw ed25519 challenge/response, not WebAuthn attestation; authenticators use shared-secret TOTP. Enrollment, renaming and removal of personal factors are delivered by the [personal authentication factors addon](auth-factors.md) under [#107](https://github.com/TOAOsanjay/Manage-Next/issues/107), not here; account recovery policy stays in [#83](https://github.com/TOAOsanjay/Manage-Next/issues/83); the scoped-operator ceremonies stay domain-only in [#138](https://github.com/TOAOsanjay/Manage-Next/issues/138); the cookie/CSRF/step-up session gateway stays gate G7.
- Consumed recovery codes are recorded permanently; replacing them is delivered by the #107 factors addon, so this block can only deny replays, never reissue.

For the family-wide reconciliation and the disposition of every recorded operation, see [the identity family record](identity-family.md).
