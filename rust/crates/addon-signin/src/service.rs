//! The ceremony state machine: a pure typed core over the config and the
//! time-limited state store, with an injectable clock (every method takes
//! `now` in epoch seconds). One shared rate limit guards every
//! credential-bearing step; every failure answers the same uniform
//! `Denied`; successful ceremonies create time-limited session records and
//! sign role hints with the per-boot ephemeral key.

use base64::Engine;

use crate::config::{Config, Method, SecondFactor};
use crate::crypto;
use crate::delivery;
use crate::store::{self, Kind, Record, StoreError};

/// Epoch used for records that must outlive any window (consumed recovery
/// codes): 9999-12-31T23:59:59Z.
const FAR_FUTURE: i64 = 253_402_300_799;

/// A successfully created session plus its navigation material.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct SessionGrant {
    /// The session id (the `mn_session` cookie value).
    pub session: String,
    pub account: String,
    pub scope: Option<String>,
    pub workspace: String,
    /// A signed, time-limited role hint for navigation.
    pub role_hint: String,
}

#[derive(Debug, PartialEq, Eq)]
pub enum RequestCode {
    /// Uniform answer: a code was issued, or the identity is unknown, or
    /// the method is not permitted — deliberately indistinguishable.
    Sent,
    RateLimited(i64),
    DeliveryUnavailable,
}

#[derive(Debug, PartialEq, Eq)]
pub enum SignIn {
    Session(SessionGrant),
    /// The primary step succeeded; this challenge completes the ceremony.
    SecondFactor(String),
    Denied,
    RateLimited(i64),
}

#[derive(Debug, PartialEq, Eq)]
pub enum Handoff {
    Issued(String),
    Denied,
    /// The signed-in account is not a member of the requested scope (an
    /// unknown scope answers identically).
    NotAMember,
}

#[derive(Debug, PartialEq, Eq)]
pub enum Workspace {
    Open {
        account: String,
        scope: Option<String>,
        workspace: String,
    },
    Denied,
}

#[derive(Debug, PartialEq, Eq)]
pub enum RoleHint {
    Nav {
        identity: String,
        role: String,
        navigation: Vec<String>,
    },
    Denied,
    RateLimited(i64),
}

pub struct Service {
    pub config: Config,
    /// Per-boot ephemeral token signing key; never stored, so outstanding
    /// handoff tokens and role hints honestly die on restart.
    key: Vec<u8>,
}

impl Service {
    pub fn new(config: Config) -> Self {
        Self {
            config,
            key: crypto::random_bytes(32),
        }
    }

    /// The solution-level sign-in hints (never per-identity: the hint list
    /// must not reveal which identities exist).
    pub fn hints(&self) -> Vec<&'static str> {
        self.config.methods.iter().map(|method| method.as_str()).collect()
    }

    fn permitted(&self, method: Method) -> bool {
        self.config.methods.contains(&method)
    }

    /// Operation: apply a shared authentication rate limit. Checks the
    /// per-identity bucket and the global bucket; when neither is exhausted
    /// both record one attempt. Returns `Some(retry_after)` when limited.
    fn rate_gate(records: &mut Vec<Record>, buckets: &[String], config: &Config, now: i64) -> Option<i64> {
        let limit = &config.rate_limit;
        let mut retry: Option<i64> = None;
        for bucket in buckets {
            let id = format!("rate:{bucket}");
            if let Some(record) = records
                .iter()
                .find(|record| record.kind == Kind::Rate && record.id == id && !record.expired(now))
            {
                if record.attempts.unwrap_or(0) >= limit.max_attempts {
                    let remaining = (record.expires - now).max(1);
                    retry = Some(retry.map_or(remaining, |current| current.max(remaining)));
                }
            }
        }
        if retry.is_some() {
            return retry;
        }
        // Record one attempt per bucket: refresh or create the window.
        for bucket in buckets {
            let id = format!("rate:{bucket}");
            match records.iter_mut().find(|record| record.kind == Kind::Rate && record.id == id && !record.expired(now)) {
                Some(record) => record.attempts = record.attempts.map(|attempts| attempts + 1),
                None => {
                    records.retain(|record| !(record.kind == Kind::Rate && record.id == id));
                    records.push(Record {
                        kind: Kind::Rate,
                        id,
                        identity: None,
                        scope: None,
                        digest: None,
                        expires: now + limit.window_seconds,
                        window_start: Some(now),
                        attempts: Some(1),
                    });
                }
            }
        }
        None
    }

    fn global_bucket() -> String {
        "*".to_string()
    }

    /// Operation: request a sign-in code. Uniform `Sent` for unknown
    /// identities and unpermitted methods; delivery availability is
    /// checked before any identity resolution.
    pub fn request_code(&self, identity: &str, now: i64) -> Result<RequestCode, StoreError> {
        if !delivery::available(&self.config.outbox) {
            return Ok(RequestCode::DeliveryUnavailable);
        }
        let config = &self.config;
        let outbox = self.config.outbox.clone();
        let identity = identity.to_string();
        store::update(&self.config.state, |mut records| {
            if let Some(retry) = Self::rate_gate(
                &mut records,
                &[identity.clone(), Self::global_bucket()],
                config,
                now,
            ) {
                return (records, RequestCode::RateLimited(retry));
            }
            let known = config.identities.get(&identity);
            if known.is_none() || !config.methods.contains(&Method::Code) {
                return (records, RequestCode::Sent);
            }
            let random = u64::from_le_bytes(
                crypto::random_bytes(8).try_into().expect("eight bytes"),
            );
            let code = format!("{:08}", random % 100_000_000);
            // Deliver first: an unavailable adapter must not retire the
            // previous code or leave a half-issued one behind.
            if delivery::deliver(&outbox, &identity, &code, now).is_err() {
                return (records, RequestCode::DeliveryUnavailable);
            }
            // One live code per identity: a new issuance retires the old.
            records.retain(|record| {
                !(record.kind == Kind::Code
                    && record.identity.as_deref() == Some(identity.as_str())
                    && !record.expired(now))
            });
            records.push(Record {
                kind: Kind::Code,
                id: crypto::random_hex(16),
                identity: Some(identity),
                scope: None,
                digest: Some(crypto::sha256_hex(code.as_bytes())),
                expires: now + config.code_ttl,
                window_start: None,
                attempts: None,
            });
            (records, RequestCode::Sent)
        })
    }

    /// The success path of a primary ceremony: when the identity has an
    /// enrolled second factor, the ceremony pauses on a fresh single-use
    /// challenge instead of creating a session. Recovery sign-in and the
    /// second-factor completion itself bypass this gate (documented
    /// break-glass and completion semantics).
    fn primary_outcome(&self, records: &mut Vec<Record>, identity: &str, now: i64) -> SignIn {
        let enrolled = self
            .config
            .identities
            .get(identity)
            .and_then(|entry| entry.second_factor)
            .is_some();
        if enrolled {
            let challenge = crypto::random_hex(16);
            records.push(Record {
                kind: Kind::SecondFactor,
                id: challenge.clone(),
                identity: Some(identity.to_string()),
                scope: None,
                digest: None,
                expires: now + self.config.code_ttl,
                window_start: None,
                attempts: None,
            });
            return SignIn::SecondFactor(challenge);
        }
        self.complete(records, identity, None, now)
    }

    /// Operation: redeem a sign-in code (single use, expiring).
    pub fn redeem_code(&self, identity: &str, code: &str, now: i64) -> Result<SignIn, StoreError> {
        self.credential_ceremony(identity, now, |service, records, now| {
            let digest = crypto::sha256_hex(code.as_bytes());
            let matched = records.iter().any(|record| {
                record.kind == Kind::Code
                    && record.identity.as_deref() == Some(identity)
                    && !record.expired(now)
                    && record.digest.as_deref().is_some_and(|stored| crypto::ct_eq_str(stored, &digest))
            });
            if !matched {
                return None;
            }
            records.retain(|record| {
                !(record.kind == Kind::Code && record.identity.as_deref() == Some(identity))
            });
            Some(service.primary_outcome(records, identity, now))
        })
    }

    /// Operation: sign in with an authenticator (TOTP).
    pub fn authenticator_signin(&self, identity: &str, code: &str, now: i64) -> Result<SignIn, StoreError> {
        self.credential_ceremony(identity, now, |service, records, now| {
            let enrolled = service
                .config
                .identities
                .get(identity)
                .and_then(|entry| entry.authenticator.as_ref());
            let (Some(secret), true) = (enrolled, service.permitted(Method::Authenticator)) else {
                return None;
            };
            if !crypto::totp_valid(secret, now, code) {
                return None;
            }
            Some(service.primary_outcome(records, identity, now))
        })
    }

    /// Operation: sign in with a recovery code (single use; break-glass —
    /// a consumed code is recorded permanently and skips the second factor).
    pub fn recovery_signin(&self, identity: &str, code: &str, now: i64) -> Result<SignIn, StoreError> {
        self.credential_ceremony(identity, now, |service, records, now| {
            service.consume_recovery(records, identity, None, code, now, Some(Method::Recovery))
        })
    }

    /// Recovery-code match + consumption shared by the primary, scoped and
    /// second-factor paths. `method` gates the primary paths; the
    /// second-factor recovery path passes `None` (the enrolled factor is
    /// the permission there). Returns the session grant on success.
    fn consume_recovery(
        &self,
        records: &mut Vec<Record>,
        identity: &str,
        scope: Option<&str>,
        code: &str,
        now: i64,
        method: Option<Method>,
    ) -> Option<SignIn> {
        if method.is_some_and(|method| !self.permitted(method)) {
            return None;
        }
        let digest = crypto::sha256_hex(code.as_bytes());
        let digests: &[String] = match scope {
            None => {
                let entry = self.config.identities.get(identity)?;
                &entry.recovery_codes
            },
            Some(scope) => {
                let entry = self.config.scopes.get(scope)?;
                &entry.recovery_codes
            },
        };
        if !digests.iter().any(|stored| crypto::ct_eq_str(stored, &digest)) {
            return None;
        }
        let consumed = records.iter().any(|record| {
            record.kind == Kind::ConsumedRecovery
                && record.identity.as_deref() == Some(identity)
                && record.scope.as_deref() == scope
                && record.digest.as_deref() == Some(digest.as_str())
        });
        if consumed {
            return None;
        }
        records.push(Record {
            kind: Kind::ConsumedRecovery,
            id: crypto::random_hex(16),
            identity: Some(identity.to_string()),
            scope: scope.map(str::to_string),
            digest: Some(digest),
            expires: FAR_FUTURE,
            window_start: None,
            attempts: None,
        });
        Some(self.complete(records, identity, scope, now))
    }

    /// Operation: issue a single-use passkey challenge. Uniform: unknown
    /// identities receive a challenge too; the assertion then simply fails.
    pub fn passkey_challenge(&self, identity: &str, now: i64) -> Result<Result<String, i64>, StoreError> {
        let config = &self.config;
        store::update(&self.config.state, |mut records| {
            if let Some(retry) =
                Self::rate_gate(&mut records, &[identity.to_string(), Self::global_bucket()], config, now)
            {
                return (records, Err(retry));
            }
            let challenge = crypto::random_hex(16);
            records.push(Record {
                kind: Kind::Challenge,
                id: challenge.clone(),
                identity: Some(identity.to_string()),
                scope: None,
                digest: None,
                expires: now + config.code_ttl,
                window_start: None,
                attempts: None,
            });
            (records, Ok(challenge))
        })
    }

    /// Operation: sign in with a passkey (ed25519 assertion over the
    /// challenge; the challenge is consumed either way).
    pub fn passkey_assert(&self, identity: &str, challenge: &str, assertion: &str, now: i64) -> Result<SignIn, StoreError> {
        self.credential_ceremony(identity, now, |service, records, now| {
            let position = records.iter().position(|record| {
                record.kind == Kind::Challenge
                    && record.id == challenge
                    && record.identity.as_deref() == Some(identity)
                    && !record.expired(now)
            })?;
            let record = records.remove(position);
            let key = service
                .config
                .identities
                .get(identity)
                .and_then(|entry| entry.passkey);
            let (Some(key), true) = (key, service.permitted(Method::Passkey)) else {
                return None;
            };
            if !crypto::passkey_valid(&key, record.id.as_bytes(), assertion) {
                return None;
            }
            Some(service.primary_outcome(records, identity, now))
        })
    }

    /// Operation: complete a second-factor sign-in challenge.
    pub fn second_factor(&self, identity: &str, challenge: &str, code: &str, now: i64) -> Result<SignIn, StoreError> {
        self.credential_ceremony(identity, now, |service, records, now| {
            let known = records.iter().any(|record| {
                record.kind == Kind::SecondFactor
                    && record.id == challenge
                    && record.identity.as_deref() == Some(identity)
                    && !record.expired(now)
            });
            if !known {
                return None;
            }
            let factor = service.config.identities.get(identity).and_then(|entry| entry.second_factor);
            let grant = match factor {
                Some(SecondFactor::Authenticator) => {
                    let secret = service
                        .config
                        .identities
                        .get(identity)
                        .and_then(|entry| entry.authenticator.as_ref())?;
                    service.permitted(Method::Authenticator).then_some(())?;
                    crypto::totp_valid(secret, now, code).then(|| {
                        records.retain(|record| {
                            !(record.kind == Kind::SecondFactor
                                && record.id == challenge
                                && record.identity.as_deref() == Some(identity))
                        });
                        service.complete(records, identity, None, now)
                    })
                }
                Some(SecondFactor::Recovery) => {
                    // A recovery second factor consumes the code and then
                    // completes; the challenge is consumed on success.
                    let outcome = service.consume_recovery(records, identity, None, code, now, None)?;
                    match outcome {
                        SignIn::Session(grant) => {
                            records.retain(|record| {
                                !(record.kind == Kind::SecondFactor
                                    && record.id == challenge
                                    && record.identity.as_deref() == Some(identity))
                            });
                            Some(SignIn::Session(grant))
                        }
                        _ => None,
                    }
                }
                None => None,
            };
            grant
        })
    }

    /// Operation: sign in with a scoped authenticator.
    pub fn scoped_authenticator(&self, scope: &str, identity: &str, code: &str, now: i64) -> Result<SignIn, StoreError> {
        self.credential_ceremony(identity, now, |service, records, now| {
            let entry = service.config.scopes.get(scope)?;
            if !entry.members.iter().any(|member| member == identity) {
                return None;
            }
            let (holder, secret) = entry.authenticator.as_ref()?;
            if holder != identity || !service.permitted(Method::Authenticator) {
                return None;
            }
            if !crypto::totp_valid(secret, now, code) {
                return None;
            }
            Some(service.complete(records, identity, Some(scope), now))
        })
    }

    /// Operation: sign in with a scoped recovery code (single use).
    pub fn scoped_recovery(&self, scope: &str, identity: &str, code: &str, now: i64) -> Result<SignIn, StoreError> {
        self.credential_ceremony(identity, now, |service, records, now| {
            let entry = service.config.scopes.get(scope)?;
            if !entry.members.iter().any(|member| member == identity) {
                return None;
            }
            service.consume_recovery(records, identity, Some(scope), code, now, Some(Method::Recovery))
        })
    }

    /// Shared shape of every credential-bearing ceremony: one rate gate,
    /// then the factor logic inside the same store transaction.
    fn credential_ceremony(
        &self,
        identity: &str,
        now: i64,
        logic: impl FnOnce(&Self, &mut Vec<Record>, i64) -> Option<SignIn>,
    ) -> Result<SignIn, StoreError> {
        let config = &self.config;
        store::update(&self.config.state, |mut records| {
            if let Some(retry) =
                Self::rate_gate(&mut records, &[identity.to_string(), Self::global_bucket()], config, now)
            {
                return (records, SignIn::RateLimited(retry));
            }
            let outcome = logic(self, &mut records, now).unwrap_or(SignIn::Denied);
            (records, outcome)
        })
    }

    /// Create the session record, the cookie value and the signed role
    /// hint. Runs inside the store transaction of the winning ceremony.
    fn complete(&self, records: &mut Vec<Record>, identity: &str, scope: Option<&str>, now: i64) -> SignIn {
        let workspace = match scope {
            Some(scope) => self.config.scopes.get(scope).map(|entry| entry.workspace.clone()),
            None => self.config.identities.get(identity).map(|entry| entry.workspace.clone()),
        };
        let Some(workspace) = workspace else {
            return SignIn::Denied;
        };
        let session = crypto::random_hex(16);
        records.push(Record {
            kind: Kind::Session,
            id: session.clone(),
            identity: Some(identity.to_string()),
            scope: scope.map(str::to_string),
            digest: None,
            expires: now + self.config.session_ttl,
            window_start: None,
            attempts: None,
        });
        SignIn::Session(SessionGrant {
            session,
            account: identity.to_string(),
            scope: scope.map(str::to_string),
            workspace,
            role_hint: self.sign_role_hint(identity, now),
        })
    }

    /// Operation: issue a legitimate account-to-scope sign-in handoff.
    pub fn issue_handoff(&self, session_id: &str, scope: &str, now: i64) -> Result<Handoff, StoreError> {
        let config = &self.config;
        store::update(&self.config.state, |mut records| {
            let session = records.iter().find(|record| {
                record.kind == Kind::Session
                    && record.id == session_id
                    && record.scope.is_none()
                    && !record.expired(now)
            });
            let Some(session) = session else {
                return (records, Handoff::Denied);
            };
            let identity = session.identity.clone().expect("session carries an identity");
            // An unknown scope and a non-membership answer identically.
            let member = config
                .scopes
                .get(scope)
                .is_some_and(|entry| entry.members.contains(&identity));
            if !member {
                return (records, Handoff::NotAMember);
            }
            let id = crypto::random_hex(16);
            records.push(Record {
                kind: Kind::Handoff,
                id: id.clone(),
                identity: Some(identity.clone()),
                scope: Some(scope.to_string()),
                digest: None,
                expires: now + config.handoff_ttl,
                window_start: None,
                attempts: None,
            });
            let payload = serde_json::json!({
                "id": id,
                "identity": identity,
                "scope": scope,
                "exp": now + config.handoff_ttl,
            });
            (records, Handoff::Issued(Service::token_payload(payload)))
        })
        .map(|outcome| match outcome {
            Handoff::Issued(unsigned) => Handoff::Issued(self.sign_token(&unsigned)),
            other => other,
        })
    }

    /// Operation: redeem an account-to-scope sign-in handoff (single use).
    pub fn redeem_handoff(&self, token: &str, now: i64) -> Result<SignIn, StoreError> {
        let payload = self.verify_token(token);
        let bucket = payload
            .as_ref()
            .and_then(|value| value.get("identity"))
            .and_then(|value| value.as_str())
            .unwrap_or("*")
            .to_string();
        self.credential_ceremony(&bucket, now, move |service, records, now| {
            let payload = payload?;
            let id = payload.get("id")?.as_str()?;
            let identity = payload.get("identity")?.as_str()?;
            let scope = payload.get("scope")?.as_str()?;
            let exp = payload.get("exp")?.as_i64()?;
            if exp <= now {
                return None;
            }
            let position = records.iter().position(|record| {
                record.kind == Kind::Handoff
                    && record.id == id
                    && record.identity.as_deref() == Some(identity)
                    && record.scope.as_deref() == Some(scope)
                    && !record.expired(now)
            })?;
            records.remove(position);
            Some(service.complete(records, identity, Some(scope), now))
        })
    }

    /// Operation: open the workspace belonging to the signed-in account.
    pub fn open_workspace(&self, session_id: &str, now: i64) -> Result<Workspace, StoreError> {
        let records = store::read(&self.config.state)?;
        let session = records.iter().find(|record| {
            record.kind == Kind::Session && record.id == session_id && !record.expired(now)
        });
        let Some(session) = session else {
            return Ok(Workspace::Denied);
        };
        let identity = session.identity.clone().expect("session carries an identity");
        let workspace = match &session.scope {
            Some(scope) => self.config.scopes.get(scope).map(|entry| entry.workspace.clone()),
            None => self.config.identities.get(&identity).map(|entry| entry.workspace.clone()),
        };
        let Some(workspace) = workspace else {
            return Ok(Workspace::Denied);
        };
        Ok(Workspace::Open {
            account: identity,
            scope: session.scope.clone(),
            workspace,
        })
    }

    /// Operation: redeem a signed role hint for navigation.
    pub fn redeem_role_hint(&self, hint: &str, now: i64) -> Result<RoleHint, StoreError> {
        let payload = self.verify_token(hint);
        let identity = payload
            .as_ref()
            .and_then(|value| value.get("identity"))
            .and_then(|value| value.as_str())
            .unwrap_or("*");
        let config = &self.config;
        let limited = store::update(&self.config.state, |mut records| {
            let limited =
                Self::rate_gate(&mut records, &[identity.to_string(), Self::global_bucket()], config, now);
            (records, limited)
        })?;
        if let Some(retry) = limited {
            return Ok(RoleHint::RateLimited(retry));
        }
        let Some(payload) = payload else {
            return Ok(RoleHint::Denied);
        };
        let identity = payload.get("identity").and_then(|value| value.as_str());
        let role = payload.get("role").and_then(|value| value.as_str());
        let exp = payload.get("exp").and_then(|value| value.as_i64());
        let (Some(identity), Some(role), Some(exp)) = (identity, role, exp) else {
            return Ok(RoleHint::Denied);
        };
        if exp <= now {
            return Ok(RoleHint::Denied);
        }
        let Some(known) = self.config.identities.get(identity) else {
            return Ok(RoleHint::Denied);
        };
        if !crypto::ct_eq_str(role, &known.role) {
            return Ok(RoleHint::Denied);
        }
        let mut navigation = vec![known.workspace.clone()];
        for (scope, entry) in &self.config.scopes {
            if entry.members.iter().any(|member| member == identity) {
                navigation.push(format!("{}: {}", scope, entry.workspace));
            }
        }
        Ok(RoleHint::Nav {
            identity: identity.to_string(),
            role: role.to_string(),
            navigation,
        })
    }

    fn sign_role_hint(&self, identity: &str, now: i64) -> String {
        let role = self
            .config
            .identities
            .get(identity)
            .map(|entry| entry.role.clone())
            .unwrap_or_default();
        let payload = serde_json::json!({
            "identity": identity,
            "role": role,
            "exp": now + self.config.role_hint_ttl,
        });
        self.sign_token(&Service::token_payload(payload))
    }

    /// `<payload base64url>.<hmac hex>`; the signature covers the encoded
    /// payload bytes, so verification never re-encodes JSON.
    fn token_payload(payload: serde_json::Value) -> String {
        base64::engine::general_purpose::URL_SAFE_NO_PAD
            .encode(serde_json::to_string(&payload).expect("serialization"))
    }

    fn sign_token(&self, payload_b64: &str) -> String {
        format!(
            "{payload_b64}.{}",
            crypto::hmac_sha256_hex(&self.key, payload_b64.as_bytes())
        )
    }

    fn verify_token(&self, token: &str) -> Option<serde_json::Value> {
        let (payload_b64, signature) = token.split_once('.')?;
        let expected = crypto::hmac_sha256_hex(&self.key, payload_b64.as_bytes());
        if !crypto::ct_eq_str(signature, &expected) {
            return None;
        }
        let raw = base64::engine::general_purpose::URL_SAFE_NO_PAD.decode(payload_b64).ok()?;
        serde_json::from_slice(&raw).ok()
    }

    /// Operation: purge expired authentication codes and rate-limit
    /// records. Returns the number of purged codes and rate records.
    pub fn purge(&self, now: i64) -> Result<(usize, usize), StoreError> {
        store::update(&self.config.state, |records| {
            let codes = records
                .iter()
                .filter(|record| record.kind == Kind::Code && record.expired(now))
                .count();
            let rates = records
                .iter()
                .filter(|record| record.kind == Kind::Rate && record.expired(now))
                .count();
            let kept: Vec<Record> = records
                .into_iter()
                .filter(|record| {
                    !((record.kind == Kind::Code || record.kind == Kind::Rate)
                        && record.expired(now))
                })
                .collect();
            (kept, (codes, rates))
        })
    }

    /// Operation: read the time-limited authentication state (metadata
    /// only; never digests or codes).
    pub fn state(&self) -> Result<Vec<serde_json::Value>, StoreError> {
        Ok(store::metadata(&store::read(&self.config.state)?)
            .into_iter()
            .map(serde_json::Value::Object)
            .collect())
    }

    /// Operation: consume one time-limited state record by id.
    pub fn consume(&self, id: &str, now: i64) -> Result<bool, StoreError> {
        store::update(&self.config.state, |mut records| {
            let position = records
                .iter()
                .position(|record| record.id == id && !record.expired(now));
            if let Some(position) = position {
                records.remove(position);
            }
            (records, position.is_some())
        })
    }
}
