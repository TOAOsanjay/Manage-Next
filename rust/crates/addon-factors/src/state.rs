//! Pure factor core: the account state model, its validation and every
//! transition of issue #107 (passkeys, authenticator, second factor,
//! recovery codes, fresh-authentication challenges, personal security
//! events, the legacy scoped authenticator). No IO, no clock, no randomness
//! source: `now` and the byte generator are parameters, so cargo tests run
//! deterministic. Secrets never appear in events.

use std::collections::BTreeMap;

use serde::{Deserialize, Serialize};

use crate::totp;

/// Lifetime of a passkey attestation nonce and a fresh-authentication
/// challenge, in seconds. Expiry is enforced at decision time; there is no
/// background purge (the family-wide boundary).
pub const CHALLENGE_SECONDS: i64 = 120;
/// Number of replacement recovery codes generated in one ceremony.
pub const RECOVERY_CODES: usize = 8;

pub const ACTION_PREFIX: &str = "auth_factors.";

fn is_hex(value: &str, len: usize) -> bool {
    value.len() == len && value.bytes().all(|byte| byte.is_ascii_hexdigit())
}

pub fn is_key(value: &str) -> bool {
    !value.is_empty()
        && value.len() <= 64
        && value.starts_with(|c: char| c.is_ascii_lowercase() || c.is_ascii_digit())
        && value
            .chars()
            .all(|c| c.is_ascii_lowercase() || c.is_ascii_digit() || c == '-')
}

/// Canonical UTC stamp `YYYY-MM-DDTHH:MM:SSZ` for a unix time.
pub fn stamp(now: i64) -> String {
    chrono::DateTime::from_timestamp(now, 0)
        .expect("in-range timestamp")
        .format("%Y-%m-%dT%H:%M:%SZ")
        .to_string()
}

/// Unix time of a canonical stamp; `None` when non-canonical.
pub fn unix(value: &str) -> Option<i64> {
    if !mn_core::time::is_canonical_utc(value) {
        return None;
    }
    chrono::NaiveDateTime::parse_from_str(value, "%Y-%m-%dT%H:%M:%SZ")
        .ok()
        .map(|parsed| parsed.and_utc().timestamp())
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum PasskeyState {
    Pending,
    Active,
    Revoked,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum AuthState {
    None,
    Pending,
    Active,
    Disabled,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum EventOutcome {
    Failed,
    Success,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Nonce {
    pub nonce: String,
    pub expires: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Passkey {
    pub id: String,
    pub label: String,
    pub state: PasskeyState,
    /// Synthetic verification material (hex); `null` once revoked. Shown to
    /// the enrolling account exactly once, at enrollment.
    pub secret: Option<String>,
    pub created: String,
    /// Attestation challenge; present exactly while pending.
    pub challenge: Option<Nonce>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Authenticator {
    pub state: AuthState,
    /// TOTP secret (hex); present exactly while pending or active.
    pub secret: Option<String>,
    /// Activation time; present exactly once activated (kept when disabled).
    pub created: Option<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Recovery {
    /// sha256 digests of the codes; the codes themselves are shown once and
    /// never stored.
    pub digests: Vec<String>,
    pub created: Option<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct LegacyScoped {
    pub enabled: bool,
    pub scope: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct FreshChallenge {
    pub id: String,
    pub created: String,
    pub expires: String,
    pub used: bool,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Account {
    pub passkeys: Vec<Passkey>,
    pub authenticator: Authenticator,
    pub second_factor: bool,
    pub recovery: Recovery,
    pub legacy_scoped: Option<LegacyScoped>,
    pub challenges: Vec<FreshChallenge>,
}

impl Default for Account {
    fn default() -> Self {
        Self {
            passkeys: Vec::new(),
            authenticator: Authenticator {
                state: AuthState::None,
                secret: None,
                created: None,
            },
            second_factor: false,
            recovery: Recovery {
                digests: Vec::new(),
                created: None,
            },
            legacy_scoped: None,
            challenges: Vec::new(),
        }
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Store {
    pub version: i64,
    pub accounts: BTreeMap<String, Account>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Event {
    pub time: String,
    pub actor: String,
    pub action: String,
    pub outcome: EventOutcome,
    pub target: String,
    pub data: BTreeMap<String, String>,
}

/// Active strong factors: activated passkeys plus an active authenticator.
pub fn active_strong(account: &Account) -> usize {
    account
        .passkeys
        .iter()
        .filter(|passkey| passkey.state == PasskeyState::Active)
        .count()
        + usize::from(account.authenticator.state == AuthState::Active)
}

fn valid_label(label: &str) -> bool {
    let trimmed = mn_core::solution::py_strip(label);
    !trimmed.is_empty() && trimmed.chars().count() <= 64 && !trimmed.chars().any(char::is_control)
}

fn valid_account(account: &Account) -> bool {
    let mut ids = std::collections::HashSet::new();
    for passkey in &account.passkeys {
        if !is_hex(&passkey.id, 16) || !valid_label(&passkey.label) {
            return false;
        }
        if !ids.insert(passkey.id.clone()) || !mn_core::time::is_canonical_utc(&passkey.created) {
            return false;
        }
        let shape = match passkey.state {
            PasskeyState::Pending => {
                passkey.secret.as_ref().is_some_and(|s| is_hex(s, 40))
                    && passkey.challenge.as_ref().is_some_and(|challenge| {
                        is_hex(&challenge.nonce, 32)
                            && unix(&challenge.expires).is_some_and(|expires| {
                                expires > unix(&passkey.created).unwrap_or(0)
                            })
                    })
            }
            PasskeyState::Active => {
                passkey.secret.as_ref().is_some_and(|s| is_hex(s, 40))
                    && passkey.challenge.is_none()
            }
            PasskeyState::Revoked => passkey.secret.is_none() && passkey.challenge.is_none(),
        };
        if !shape {
            return false;
        }
    }
    let authenticator_shape = match account.authenticator.state {
        AuthState::None => {
            account.authenticator.secret.is_none() && account.authenticator.created.is_none()
        }
        AuthState::Pending => {
            account
                .authenticator
                .secret
                .as_ref()
                .is_some_and(|s| is_hex(s, 40))
                && account.authenticator.created.is_none()
        }
        AuthState::Active => {
            account
                .authenticator
                .secret
                .as_ref()
                .is_some_and(|s| is_hex(s, 40))
                && account
                    .authenticator
                    .created
                    .as_ref()
                    .is_some_and(|created| mn_core::time::is_canonical_utc(created))
        }
        AuthState::Disabled => {
            account.authenticator.secret.is_none()
                && account
                    .authenticator
                    .created
                    .as_ref()
                    .is_some_and(|created| mn_core::time::is_canonical_utc(created))
        }
    };
    if !authenticator_shape {
        return false;
    }
    let recovery_shape = account.recovery.digests.iter().all(|d| is_hex(d, 64))
        && account.recovery.digests.len() <= 64
        && match (
            &account.recovery.created,
            account.recovery.digests.is_empty(),
        ) {
            (Some(created), false) => mn_core::time::is_canonical_utc(created),
            (None, true) => true,
            _ => false,
        };
    if !recovery_shape {
        return false;
    }
    if let Some(legacy) = &account.legacy_scoped {
        if !is_key(&legacy.scope) {
            return false;
        }
    }
    let mut challenge_ids = std::collections::HashSet::new();
    account.challenges.iter().all(|challenge| {
        is_hex(&challenge.id, 16)
            && challenge_ids.insert(challenge.id.clone())
            && unix(&challenge.created).is_some()
            && unix(&challenge.expires)
                .is_some_and(|expires| expires > unix(&challenge.created).unwrap_or(0))
    })
}

/// Parse and validate the factor state file; any deviation is one refusal
/// class (the adapter reports 503 to an authorized reader, never empty).
pub fn parse_store(raw: &str) -> Result<Store, String> {
    mn_core::json::check_unique_keys(raw).map_err(|_| "duplicate key".to_string())?;
    let store: Store = serde_json::from_str(raw).map_err(|error| error.to_string())?;
    if store.version != 1 {
        return Err("unsupported state version".into());
    }
    if !store.accounts.keys().all(|key| is_key(key)) {
        return Err("invalid account key".into());
    }
    if !store.accounts.values().all(valid_account) {
        return Err("invalid account state".into());
    }
    Ok(store)
}

/// Parse and validate the personal security-event journal.
pub fn parse_journal(raw: &str) -> Result<Vec<Event>, String> {
    mn_core::json::check_unique_keys(raw).map_err(|_| "duplicate key".to_string())?;
    let events: Vec<Event> = serde_json::from_str(raw).map_err(|error| error.to_string())?;
    let valid = events.iter().all(|event| {
        mn_core::time::is_canonical_utc(&event.time)
            && !event.actor.trim().is_empty()
            && !event.target.trim().is_empty()
            && event.action.starts_with(ACTION_PREFIX)
            && event
                .action
                .chars()
                .skip(ACTION_PREFIX.len())
                .all(|c| c.is_ascii_lowercase() || c == '_')
            && event.action.len() > ACTION_PREFIX.len()
            && event.data.keys().all(|key| is_key(key))
            && event.data.values().all(|value| value.len() <= 256)
    });
    if valid {
        Ok(events)
    } else {
        Err("invalid event".into())
    }
}

/// One journal entry produced by a transition; the adapter stamps `time`
/// and `actor` (the authenticated identity) when it appends.
#[derive(Debug)]
pub struct Draft {
    pub action: &'static str,
    pub outcome: EventOutcome,
    pub target: String,
    pub data: Vec<(&'static str, String)>,
}

impl Draft {
    fn success(action: &'static str, target: String) -> Self {
        Self {
            action,
            outcome: EventOutcome::Success,
            target,
            data: Vec::new(),
        }
    }

    fn failed(action: &'static str, target: String, reason: &str) -> Self {
        Self {
            action,
            outcome: EventOutcome::Failed,
            target,
            data: vec![("reason", reason.to_string())],
        }
    }
}

/// Material disclosed exactly once, in the response of the ceremony that
/// created it. It is never written to the journal and never rendered again.
#[derive(Debug, PartialEq, Eq)]
pub enum Revealed {
    Nothing,
    PasskeyCredential {
        id: String,
        secret: String,
        nonce: String,
        expires: String,
    },
    AuthenticatorSecret {
        secret_b32: String,
    },
    RecoveryCodes {
        codes: Vec<String>,
    },
    ChallengeId {
        id: String,
        expires: String,
    },
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Failure {
    /// The named passkey or challenge is unknown in this account.
    UnknownTarget,
    /// The factor is already in the requested end state.
    AlreadyDone,
    /// Removing or disabling would drop below `required_strong`.
    LastRequiredFactor,
    /// The approved policy forbids disabling the second factor.
    PolicyRequired,
    /// Enabling the second factor needs at least one active strong factor.
    NoActiveFactor,
    /// The attestation nonce or challenge has expired.
    Expired,
    /// The attestation response does not match the credential.
    InvalidResponse,
    /// The authenticator code is wrong or outside the accepted window.
    WrongCode,
    /// The label is blank, too long or contains control characters.
    InvalidLabel,
    /// The fresh-authentication answer did not match (parity gateway).
    AuthRequired,
    /// No fresh-authentication hook exists behind the core gateway (hosted).
    FreshAuthUnavailable,
}

impl Failure {
    pub fn reason(&self) -> &'static str {
        match self {
            Self::UnknownTarget => "unknown_target",
            Self::AlreadyDone => "already_done",
            Self::LastRequiredFactor => "last_required_factor",
            Self::PolicyRequired => "policy_required",
            Self::NoActiveFactor => "no_active_factor",
            Self::Expired => "expired",
            Self::InvalidResponse => "invalid_response",
            Self::WrongCode => "wrong_code",
            Self::InvalidLabel => "invalid_label",
            Self::AuthRequired => "auth_required",
            Self::FreshAuthUnavailable => "fresh_auth_unavailable",
        }
    }
}

/// Fresh-authentication result for the sensitive transitions, decided by
/// the adapter through the gateway's reauthentication hook.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum FreshAuth {
    Ok,
    Failed,
    /// Hosted mode: the parity reauthentication hook does not exist behind
    /// the core gateway; sensitive transitions fail closed.
    Unavailable,
}

#[derive(Debug)]
pub enum Verb {
    PasskeyEnroll { label: String },
    PasskeyVerify { id: String, response: String },
    PasskeyRename { id: String, label: String },
    PasskeyRemove { id: String },
    AuthenticatorEnroll,
    AuthenticatorVerify { code: String },
    AuthenticatorDisable,
    SecondFactorEnable,
    SecondFactorDisable,
    RecoveryReplace,
    ChallengeStart,
    ChallengeComplete { id: String },
    LegacyDisable,
}

impl Verb {
    pub fn action(&self) -> &'static str {
        match self {
            Self::PasskeyEnroll { .. } => "passkey_enroll",
            Self::PasskeyVerify { .. } => "passkey_verify",
            Self::PasskeyRename { .. } => "passkey_rename",
            Self::PasskeyRemove { .. } => "passkey_remove",
            Self::AuthenticatorEnroll => "authenticator_enroll",
            Self::AuthenticatorVerify { .. } => "authenticator_verify",
            Self::AuthenticatorDisable => "authenticator_disable",
            Self::SecondFactorEnable => "second_factor_enable",
            Self::SecondFactorDisable => "second_factor_disable",
            Self::RecoveryReplace => "recovery_replace",
            Self::ChallengeStart => "challenge_start",
            Self::ChallengeComplete { .. } => "challenge_complete",
            Self::LegacyDisable => "legacy_disable",
        }
    }

    /// Sensitive transitions require confirmation and fresh authentication
    /// (issue #107 acceptance).
    pub fn sensitive(&self) -> bool {
        matches!(
            self,
            Self::PasskeyRemove { .. }
                | Self::AuthenticatorDisable
                | Self::SecondFactorDisable
                | Self::RecoveryReplace
                | Self::ChallengeComplete { .. }
                | Self::LegacyDisable
        )
    }

    /// The event target before the transition is known (form selection).
    pub fn form_target(&self) -> String {
        match self {
            Self::PasskeyVerify { id, .. }
            | Self::PasskeyRename { id, .. }
            | Self::PasskeyRemove { id }
            | Self::ChallengeComplete { id } => id.clone(),
            _ => String::new(),
        }
    }
}

/// Everything one transition produced: the journal drafts (successes and
/// failures alike) and the once-only disclosure, plus the outcome.
#[derive(Debug)]
pub struct Outcome {
    pub result: Result<Revealed, Failure>,
    pub events: Vec<Draft>,
}

fn random_hex(random: &mut dyn FnMut(&mut [u8]), bytes: usize) -> String {
    let mut buffer = vec![0u8; bytes];
    random(&mut buffer);
    totp::to_hex(&buffer)
}

/// Drop used and expired fresh-authentication challenges. The adapter runs
/// this after every transition, before writing: expiry is enforced at read
/// and decision time; no background purge exists.
pub fn collect_challenges(account: &mut Account, now: i64) {
    account
        .challenges
        .retain(|challenge| !challenge.used && unix(&challenge.expires).unwrap_or(0) > now);
}

fn failure(verb: &Verb, target: String, failure: Failure, events: &mut Vec<Draft>) {
    // Form-shape refusals are transport-level and stay unjournaled; every
    // security-relevant refusal is audited (without secrets).
    if failure != Failure::InvalidLabel {
        events.push(Draft::failed(verb.action(), target, failure.reason()));
    }
}

/// Apply one transition to one account. `fresh` is the adapter's verdict on
/// the reauthentication hook for sensitive verbs.
pub fn apply(
    verb: &Verb,
    account: &mut Account,
    policy: &crate::config::Policy,
    now: i64,
    fresh: FreshAuth,
    random: &mut dyn FnMut(&mut [u8]),
) -> Outcome {
    let mut events = Vec::new();
    let action = verb.action();
    let result = match verb {
        Verb::PasskeyEnroll { label } => {
            if !valid_label(label) {
                failure(verb, String::new(), Failure::InvalidLabel, &mut events);
                Err(Failure::InvalidLabel)
            } else {
                let id = random_hex(random, 8);
                let secret = random_hex(random, 20);
                let nonce = random_hex(random, 16);
                let expires = stamp(now + CHALLENGE_SECONDS);
                account.passkeys.push(Passkey {
                    id: id.clone(),
                    label: mn_core::solution::py_strip(label).to_string(),
                    state: PasskeyState::Pending,
                    secret: Some(secret.clone()),
                    created: stamp(now),
                    challenge: Some(Nonce {
                        nonce: nonce.clone(),
                        expires: expires.clone(),
                    }),
                });
                events.push(Draft::success(action, id.clone()));
                Ok(Revealed::PasskeyCredential {
                    id,
                    secret,
                    nonce,
                    expires,
                })
            }
        }
        Verb::PasskeyVerify { id, response } => {
            verify_passkey(account, id, response, now, action, &mut events)
        }
        Verb::PasskeyRename { id, label } => {
            let Some(passkey) = account
                .passkeys
                .iter_mut()
                .find(|passkey| passkey.id == *id)
            else {
                failure(verb, id.clone(), Failure::UnknownTarget, &mut events);
                return Outcome {
                    result: Err(Failure::UnknownTarget),
                    events,
                };
            };
            if passkey.state == PasskeyState::Revoked {
                failure(verb, id.clone(), Failure::AlreadyDone, &mut events);
                return Outcome {
                    result: Err(Failure::AlreadyDone),
                    events,
                };
            }
            if !valid_label(label) {
                failure(verb, id.clone(), Failure::InvalidLabel, &mut events);
                return Outcome {
                    result: Err(Failure::InvalidLabel),
                    events,
                };
            }
            passkey.label = mn_core::solution::py_strip(label).to_string();
            events.push(Draft::success(action, id.clone()));
            Ok(Revealed::Nothing)
        }
        Verb::PasskeyRemove { id } => {
            let Some(passkey) = account.passkeys.iter().find(|passkey| passkey.id == *id) else {
                failure(verb, id.clone(), Failure::UnknownTarget, &mut events);
                return Outcome {
                    result: Err(Failure::UnknownTarget),
                    events,
                };
            };
            if passkey.state == PasskeyState::Revoked {
                failure(verb, id.clone(), Failure::AlreadyDone, &mut events);
                return Outcome {
                    result: Err(Failure::AlreadyDone),
                    events,
                };
            }
            if let Some(bad) = refuse(fresh, action, id.clone(), &mut events) {
                return Outcome {
                    result: Err(bad),
                    events,
                };
            }
            let was_active = passkey.state == PasskeyState::Active;
            if was_active && active_strong(account) <= policy.required_strong as usize {
                failure(verb, id.clone(), Failure::LastRequiredFactor, &mut events);
                return Outcome {
                    result: Err(Failure::LastRequiredFactor),
                    events,
                };
            }
            let passkey = account
                .passkeys
                .iter_mut()
                .find(|passkey| passkey.id == *id)
                .expect("present");
            passkey.state = PasskeyState::Revoked;
            passkey.secret = None;
            passkey.challenge = None;
            events.push(Draft::success(action, id.clone()));
            Ok(Revealed::Nothing)
        }
        Verb::AuthenticatorEnroll => {
            if account.authenticator.state == AuthState::Active {
                failure(
                    verb,
                    "authenticator".to_string(),
                    Failure::AlreadyDone,
                    &mut events,
                );
                return Outcome {
                    result: Err(Failure::AlreadyDone),
                    events,
                };
            }
            let mut secret_bytes = [0u8; 20];
            random(&mut secret_bytes);
            let secret = totp::to_hex(&secret_bytes);
            let secret_b32 = totp::base32(&secret_bytes);
            account.authenticator = Authenticator {
                state: AuthState::Pending,
                secret: Some(secret),
                created: None,
            };
            events.push(Draft::success(action, "authenticator".to_string()));
            Ok(Revealed::AuthenticatorSecret { secret_b32 })
        }
        Verb::AuthenticatorVerify { code } => {
            if account.authenticator.state != AuthState::Pending {
                failure(
                    verb,
                    "authenticator".to_string(),
                    Failure::AlreadyDone,
                    &mut events,
                );
                return Outcome {
                    result: Err(Failure::AlreadyDone),
                    events,
                };
            }
            let secret = account
                .authenticator
                .secret
                .clone()
                .expect("pending has a secret");
            if !totp::totp_valid(&secret, now, code) {
                // Wrong or expired codes are refused and audited; enrollment
                // stays pending so a later code from the same secret works.
                failure(
                    verb,
                    "authenticator".to_string(),
                    Failure::WrongCode,
                    &mut events,
                );
                return Outcome {
                    result: Err(Failure::WrongCode),
                    events,
                };
            }
            account.authenticator.state = AuthState::Active;
            account.authenticator.created = Some(stamp(now));
            events.push(Draft::success(action, "authenticator".to_string()));
            Ok(Revealed::Nothing)
        }
        Verb::AuthenticatorDisable => {
            let state = account.authenticator.state;
            if state != AuthState::Active && state != AuthState::Pending {
                failure(
                    verb,
                    "authenticator".to_string(),
                    Failure::AlreadyDone,
                    &mut events,
                );
                return Outcome {
                    result: Err(Failure::AlreadyDone),
                    events,
                };
            }
            if let Some(bad) = refuse(fresh, action, "authenticator".to_string(), &mut events) {
                return Outcome {
                    result: Err(bad),
                    events,
                };
            }
            if state == AuthState::Active
                && active_strong(account) <= policy.required_strong as usize
            {
                failure(
                    verb,
                    "authenticator".to_string(),
                    Failure::LastRequiredFactor,
                    &mut events,
                );
                return Outcome {
                    result: Err(Failure::LastRequiredFactor),
                    events,
                };
            }
            account.authenticator = if state == AuthState::Active {
                // A disabled authenticator keeps its activation history.
                Authenticator {
                    state: AuthState::Disabled,
                    secret: None,
                    created: account.authenticator.created.clone(),
                }
            } else {
                // A pending enrollment that is disabled simply goes away.
                Authenticator {
                    state: AuthState::None,
                    secret: None,
                    created: None,
                }
            };
            events.push(Draft::success(action, "authenticator".to_string()));
            Ok(Revealed::Nothing)
        }
        Verb::SecondFactorEnable => {
            if account.second_factor {
                failure(
                    verb,
                    "second_factor".to_string(),
                    Failure::AlreadyDone,
                    &mut events,
                );
                return Outcome {
                    result: Err(Failure::AlreadyDone),
                    events,
                };
            }
            if active_strong(account) < 1 {
                failure(
                    verb,
                    "second_factor".to_string(),
                    Failure::NoActiveFactor,
                    &mut events,
                );
                return Outcome {
                    result: Err(Failure::NoActiveFactor),
                    events,
                };
            }
            account.second_factor = true;
            events.push(Draft::success(action, "second_factor".to_string()));
            Ok(Revealed::Nothing)
        }
        Verb::SecondFactorDisable => {
            if !account.second_factor {
                failure(
                    verb,
                    "second_factor".to_string(),
                    Failure::AlreadyDone,
                    &mut events,
                );
                return Outcome {
                    result: Err(Failure::AlreadyDone),
                    events,
                };
            }
            if let Some(bad) = refuse(fresh, action, "second_factor".to_string(), &mut events) {
                return Outcome {
                    result: Err(bad),
                    events,
                };
            }
            if policy.second_factor_required {
                failure(
                    verb,
                    "second_factor".to_string(),
                    Failure::PolicyRequired,
                    &mut events,
                );
                return Outcome {
                    result: Err(Failure::PolicyRequired),
                    events,
                };
            }
            account.second_factor = false;
            events.push(Draft::success(action, "second_factor".to_string()));
            Ok(Revealed::Nothing)
        }
        Verb::RecoveryReplace => {
            if let Some(bad) = refuse(fresh, action, "recovery_codes".to_string(), &mut events) {
                return Outcome {
                    result: Err(bad),
                    events,
                };
            }
            let mut codes = Vec::with_capacity(RECOVERY_CODES);
            let mut digests = Vec::with_capacity(RECOVERY_CODES);
            for _ in 0..RECOVERY_CODES {
                let raw = random_hex(random, 8);
                let code = format!(
                    "{}-{}-{}-{}",
                    &raw[0..4],
                    &raw[4..8],
                    &raw[8..12],
                    &raw[12..16]
                );
                digests.push(sha256_hex(code.as_bytes()));
                codes.push(code);
            }
            account.recovery = Recovery {
                digests,
                created: Some(stamp(now)),
            };
            // The codes appear in this response only; the journal records the
            // replacement without any recovery material.
            events.push(Draft::success(action, "recovery_codes".to_string()));
            Ok(Revealed::RecoveryCodes { codes })
        }
        Verb::ChallengeStart => {
            let id = random_hex(random, 8);
            let expires = stamp(now + CHALLENGE_SECONDS);
            account.challenges.push(FreshChallenge {
                id: id.clone(),
                created: stamp(now),
                expires: expires.clone(),
                used: false,
            });
            events.push(Draft::success(action, id.clone()));
            Ok(Revealed::ChallengeId { id, expires })
        }
        Verb::ChallengeComplete { id } => {
            let Some(challenge) = account
                .challenges
                .iter()
                .find(|challenge| challenge.id == *id)
            else {
                failure(verb, id.clone(), Failure::UnknownTarget, &mut events);
                return Outcome {
                    result: Err(Failure::UnknownTarget),
                    events,
                };
            };
            let expired = unix(&challenge.expires).unwrap_or(0) <= now;
            let used = challenge.used;
            if expired || used {
                let reason = if used {
                    Failure::AlreadyDone
                } else {
                    Failure::Expired
                };
                failure(verb, id.clone(), reason, &mut events);
                return Outcome {
                    result: Err(reason),
                    events,
                };
            }
            if let Some(bad) = refuse(fresh, action, id.clone(), &mut events) {
                return Outcome {
                    result: Err(bad),
                    events,
                };
            }
            let challenge = account
                .challenges
                .iter_mut()
                .find(|challenge| challenge.id == *id)
                .expect("present");
            challenge.used = true;
            events.push(Draft::success(action, id.clone()));
            Ok(Revealed::Nothing)
        }
        Verb::LegacyDisable => {
            let target = account
                .legacy_scoped
                .as_ref()
                .map(|legacy| legacy.scope.clone())
                .unwrap_or_else(|| "legacy_scoped".to_string());
            let enabled = account
                .legacy_scoped
                .as_ref()
                .is_some_and(|legacy| legacy.enabled);
            if !enabled {
                failure(verb, target, Failure::AlreadyDone, &mut events);
                return Outcome {
                    result: Err(Failure::AlreadyDone),
                    events,
                };
            }
            if let Some(bad) = refuse(fresh, action, target.clone(), &mut events) {
                return Outcome {
                    result: Err(bad),
                    events,
                };
            }
            account.legacy_scoped.as_mut().expect("present").enabled = false;
            events.push(Draft::success(action, target));
            Ok(Revealed::Nothing)
        }
    };
    Outcome { result, events }
}

/// Fresh-authentication gate for sensitive transitions; failures are audited.
fn refuse(
    fresh: FreshAuth,
    action: &'static str,
    target: String,
    events: &mut Vec<Draft>,
) -> Option<Failure> {
    match fresh {
        FreshAuth::Ok => None,
        FreshAuth::Failed => {
            events.push(Draft::failed(
                action,
                target,
                Failure::AuthRequired.reason(),
            ));
            Some(Failure::AuthRequired)
        }
        FreshAuth::Unavailable => {
            events.push(Draft::failed(
                action,
                target,
                Failure::FreshAuthUnavailable.reason(),
            ));
            Some(Failure::FreshAuthUnavailable)
        }
    }
}

fn verify_passkey(
    account: &mut Account,
    id: &str,
    response: &str,
    now: i64,
    action: &'static str,
    events: &mut Vec<Draft>,
) -> Result<Revealed, Failure> {
    let Some(index) = account.passkeys.iter().position(|passkey| passkey.id == id) else {
        failure_action(action, id, Failure::UnknownTarget, events);
        return Err(Failure::UnknownTarget);
    };
    if account.passkeys[index].state != PasskeyState::Pending {
        failure_action(action, id, Failure::AlreadyDone, events);
        return Err(Failure::AlreadyDone);
    }
    let passkey = &account.passkeys[index];
    let secret = passkey.secret.clone().expect("pending has a secret");
    let challenge = passkey.challenge.clone().expect("pending has a challenge");
    let expired = unix(&challenge.expires).unwrap_or(0) <= now;
    if expired {
        // An expired attestation revokes the pending credential; the account
        // enrolls a fresh one.
        let passkey = &mut account.passkeys[index];
        passkey.state = PasskeyState::Revoked;
        passkey.secret = None;
        passkey.challenge = None;
        failure_action(action, id, Failure::Expired, events);
        return Err(Failure::Expired);
    }
    let expected = passkey_response(&secret, &challenge.nonce);
    let matched: bool =
        subtle::ConstantTimeEq::ct_eq(expected.as_bytes(), response.as_bytes()).into();
    if !matched {
        failure_action(action, id, Failure::InvalidResponse, events);
        return Err(Failure::InvalidResponse);
    }
    let passkey = &mut account.passkeys[index];
    passkey.state = PasskeyState::Active;
    passkey.challenge = None;
    events.push(Draft::success(action, id.to_string()));
    Ok(Revealed::Nothing)
}

fn failure_action(action: &'static str, target: &str, reason: Failure, events: &mut Vec<Draft>) {
    events.push(Draft::failed(action, target.to_string(), reason.reason()));
}

/// Synthetic passkey attestation: `hex(HMAC-SHA256(secret_bytes, nonce_hex))`.
/// A stand-in for a WebAuthn assertion; no live credential is involved.
pub fn passkey_response(secret_hex: &str, nonce_hex: &str) -> String {
    use hmac::{Hmac, Mac};
    let mut mac =
        Hmac::<sha2::Sha256>::new_from_slice(&totp::hex_bytes(secret_hex)).expect("any key length");
    mac.update(nonce_hex.as_bytes());
    totp::to_hex(&mac.finalize().into_bytes())
}

pub fn sha256_hex(bytes: &[u8]) -> String {
    use sha2::Digest;
    totp::to_hex(&sha2::Sha256::digest(bytes))
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::config::Policy;

    const NOW: i64 = 1_800_000_000;

    fn policy() -> Policy {
        Policy {
            required_strong: 1,
            second_factor_required: false,
        }
    }

    /// Deterministic generator: 01 02 03 … so ids and secrets are stable.
    fn rng() -> impl FnMut(&mut [u8]) {
        let mut counter = 0u8;
        move |buffer: &mut [u8]| {
            for byte in buffer.iter_mut() {
                counter = counter.wrapping_add(1);
                *byte = counter;
            }
        }
    }

    fn seeded_active_passkey() -> Account {
        let mut account = Account::default();
        account.passkeys.push(Passkey {
            id: "aaaaaaaaaaaaaaaa".into(),
            label: "Seed key".into(),
            state: PasskeyState::Active,
            secret: Some("bb".repeat(20)),
            created: stamp(NOW - 3600),
            challenge: None,
        });
        account
    }

    fn run(verb: &Verb, account: &mut Account, fresh: FreshAuth) -> Outcome {
        apply(verb, account, &policy(), NOW, fresh, &mut rng())
    }

    #[test]
    fn passkey_enroll_verify_round_trip() {
        let mut account = Account::default();
        let outcome = run(
            &Verb::PasskeyEnroll {
                label: "  My key ".into(),
            },
            &mut account,
            FreshAuth::Ok,
        );
        let Revealed::PasskeyCredential {
            id,
            secret,
            nonce,
            expires,
        } = outcome.result.unwrap()
        else {
            panic!("expected a credential");
        };
        assert_eq!(account.passkeys[0].label, "My key");
        assert_eq!(account.passkeys[0].state, PasskeyState::Pending);
        assert_eq!(expires, stamp(NOW + CHALLENGE_SECONDS));
        assert!(outcome.events[0].action == "passkey_enroll");
        assert!(matches!(outcome.events[0].outcome, EventOutcome::Success));

        let response = passkey_response(&secret, &nonce);
        let outcome = run(
            &Verb::PasskeyVerify { id, response },
            &mut account,
            FreshAuth::Ok,
        );
        assert!(outcome.result.is_ok());
        assert_eq!(account.passkeys[0].state, PasskeyState::Active);
        assert!(account.passkeys[0].challenge.is_none());
        assert_eq!(active_strong(&account), 1);
    }

    #[test]
    fn passkey_verify_refuses_wrong_and_expired_responses() {
        let mut account = Account::default();
        let Revealed::PasskeyCredential { id, nonce, .. } = run(
            &Verb::PasskeyEnroll {
                label: "Key".into(),
            },
            &mut account,
            FreshAuth::Ok,
        )
        .result
        .unwrap() else {
            panic!("expected a credential");
        };
        let outcome = run(
            &Verb::PasskeyVerify {
                id: id.clone(),
                response: "00".repeat(32),
            },
            &mut account,
            FreshAuth::Ok,
        );
        assert_eq!(outcome.result, Err(Failure::InvalidResponse));
        assert!(matches!(outcome.events[0].outcome, EventOutcome::Failed));
        assert_eq!(account.passkeys[0].state, PasskeyState::Pending);

        // After the nonce window the pending credential is revoked.
        let late = NOW + CHALLENGE_SECONDS + 1;
        let mut events = Vec::new();
        collect_challenges(&mut account, late);
        let response = passkey_response(account.passkeys[0].secret.as_ref().unwrap(), &nonce);
        let result = verify_passkey(
            &mut account,
            &id,
            &response,
            late,
            "passkey_verify",
            &mut events,
        );
        assert_eq!(result, Err(Failure::Expired));
        assert_eq!(account.passkeys[0].state, PasskeyState::Revoked);
        assert!(account.passkeys[0].secret.is_none());
    }

    #[test]
    fn labels_are_validated() {
        let mut account = Account::default();
        for label in ["", "   ", &"x".repeat(65), "bad\u{7}label"] {
            let outcome = run(
                &Verb::PasskeyEnroll {
                    label: label.into(),
                },
                &mut account,
                FreshAuth::Ok,
            );
            assert_eq!(outcome.result, Err(Failure::InvalidLabel));
            assert!(outcome.events.is_empty(), "label refusals stay unjournaled");
        }
    }

    #[test]
    fn last_required_factor_cannot_be_removed_or_disabled() {
        let mut account = seeded_active_passkey();
        let outcome = run(
            &Verb::PasskeyRemove {
                id: "aaaaaaaaaaaaaaaa".into(),
            },
            &mut account,
            FreshAuth::Ok,
        );
        assert_eq!(outcome.result, Err(Failure::LastRequiredFactor));
        assert_eq!(account.passkeys[0].state, PasskeyState::Active);

        // A second active factor lifts the guard.
        account.authenticator = Authenticator {
            state: AuthState::Active,
            secret: Some("cc".repeat(20)),
            created: Some(stamp(NOW)),
        };
        let outcome = run(
            &Verb::PasskeyRemove {
                id: "aaaaaaaaaaaaaaaa".into(),
            },
            &mut account,
            FreshAuth::Ok,
        );
        assert!(outcome.result.is_ok());
        assert_eq!(account.passkeys[0].state, PasskeyState::Revoked);
        assert!(account.passkeys[0].secret.is_none());

        // Now the authenticator is the last one.
        let outcome = run(&Verb::AuthenticatorDisable, &mut account, FreshAuth::Ok);
        assert_eq!(outcome.result, Err(Failure::LastRequiredFactor));

        // Pending passkeys are not strong factors: removal needs no guard.
        let mut pending = Account::default();
        let Revealed::PasskeyCredential { id, .. } = run(
            &Verb::PasskeyEnroll {
                label: "Spare".into(),
            },
            &mut pending,
            FreshAuth::Ok,
        )
        .result
        .unwrap() else {
            panic!("credential");
        };
        assert!(
            run(&Verb::PasskeyRemove { id }, &mut pending, FreshAuth::Ok)
                .result
                .is_ok()
        );
    }

    #[test]
    fn sensitive_transitions_fail_closed_without_fresh_authentication() {
        let mut account = seeded_active_passkey();
        account.authenticator = Authenticator {
            state: AuthState::Active,
            secret: Some("cc".repeat(20)),
            created: Some(stamp(NOW)),
        };
        // Preconditions hold, so only the fresh-authentication gate can refuse.
        account.second_factor = true;
        account.legacy_scoped = Some(LegacyScoped {
            enabled: true,
            scope: "workshop".into(),
        });
        for verb in [
            Verb::PasskeyRemove {
                id: "aaaaaaaaaaaaaaaa".into(),
            },
            Verb::AuthenticatorDisable,
            Verb::SecondFactorDisable,
            Verb::RecoveryReplace,
            Verb::LegacyDisable,
        ] {
            for fresh in [FreshAuth::Failed, FreshAuth::Unavailable] {
                let mut probe = account.clone();
                let outcome = run(&verb, &mut probe, fresh);
                assert!(verb.sensitive());
                assert_eq!(
                    outcome.result,
                    Err(if fresh == FreshAuth::Failed {
                        Failure::AuthRequired
                    } else {
                        Failure::FreshAuthUnavailable
                    })
                );
                assert!(matches!(outcome.events[0].outcome, EventOutcome::Failed));
            }
        }
        assert_eq!(account.passkeys[0].state, PasskeyState::Active);
    }

    #[test]
    fn second_factor_policy_and_preconditions() {
        let mut account = Account::default();
        let outcome = run(&Verb::SecondFactorEnable, &mut account, FreshAuth::Ok);
        assert_eq!(outcome.result, Err(Failure::NoActiveFactor));

        account = seeded_active_passkey();
        assert!(run(&Verb::SecondFactorEnable, &mut account, FreshAuth::Ok)
            .result
            .is_ok());
        assert!(account.second_factor);
        assert_eq!(
            run(&Verb::SecondFactorEnable, &mut account, FreshAuth::Ok).result,
            Err(Failure::AlreadyDone)
        );
        assert!(run(&Verb::SecondFactorDisable, &mut account, FreshAuth::Ok)
            .result
            .is_ok());
        assert!(!account.second_factor);

        account.second_factor = true;
        let strict = Policy {
            required_strong: 1,
            second_factor_required: true,
        };
        let outcome = apply(
            &Verb::SecondFactorDisable,
            &mut account,
            &strict,
            NOW,
            FreshAuth::Ok,
            &mut rng(),
        );
        assert_eq!(outcome.result, Err(Failure::PolicyRequired));
        assert!(account.second_factor);
    }

    #[test]
    fn authenticator_enroll_verifies_with_a_window_code_only() {
        let mut account = Account::default();
        let Revealed::AuthenticatorSecret { secret_b32 } =
            run(&Verb::AuthenticatorEnroll, &mut account, FreshAuth::Ok)
                .result
                .unwrap()
        else {
            panic!("expected a secret");
        };
        assert_eq!(account.authenticator.state, AuthState::Pending);
        let secret = totp::to_hex(&totp::base32_decode(&secret_b32).unwrap());
        assert_eq!(
            account.authenticator.secret.as_deref(),
            Some(secret.as_str())
        );

        // An "expired" code (two steps in the past) is refused and audited.
        let stale = totp::totp_at(&secret, NOW - 120);
        let current = totp::totp_at(&secret, NOW);
        if stale != current {
            let outcome = run(
                &Verb::AuthenticatorVerify { code: stale },
                &mut account,
                FreshAuth::Ok,
            );
            assert_eq!(outcome.result, Err(Failure::WrongCode));
            assert_eq!(account.authenticator.state, AuthState::Pending);
        }
        let outcome = run(
            &Verb::AuthenticatorVerify { code: current },
            &mut account,
            FreshAuth::Ok,
        );
        assert!(outcome.result.is_ok());
        assert_eq!(account.authenticator.state, AuthState::Active);
        assert_eq!(
            account.authenticator.created.as_deref(),
            Some(stamp(NOW).as_str())
        );
        // Re-enrollment while active is refused.
        assert_eq!(
            run(&Verb::AuthenticatorEnroll, &mut account, FreshAuth::Ok).result,
            Err(Failure::AlreadyDone)
        );
    }

    #[test]
    fn recovery_codes_are_replaced_and_only_digested() {
        let mut account = Account::default();
        // One continuous generator: two ceremonies must never collide.
        let mut random = rng();
        let first_outcome = apply(
            &Verb::RecoveryReplace,
            &mut account,
            &policy(),
            NOW,
            FreshAuth::Ok,
            &mut random,
        );
        let Revealed::RecoveryCodes { codes } = first_outcome.result.unwrap() else {
            panic!("expected codes");
        };
        assert_eq!(codes.len(), RECOVERY_CODES);
        assert_eq!(account.recovery.digests.len(), RECOVERY_CODES);
        for (code, digest) in codes.iter().zip(&account.recovery.digests) {
            assert_eq!(code.len(), 19);
            assert_eq!(sha256_hex(code.as_bytes()), *digest, "digest mismatch");
        }
        let serialized = serde_json::to_string(&account).unwrap();
        for code in &codes {
            assert!(!serialized.contains(code), "codes must never be stored");
        }
        // A replacement drops every previous digest.
        let first = account.recovery.digests.clone();
        let second_outcome = apply(
            &Verb::RecoveryReplace,
            &mut account,
            &policy(),
            NOW,
            FreshAuth::Ok,
            &mut random,
        );
        let Revealed::RecoveryCodes { codes: replaced } = second_outcome.result.unwrap() else {
            panic!("expected codes");
        };
        assert!(account.recovery.digests.iter().all(|d| !first.contains(d)));
        assert_eq!(replaced.len(), RECOVERY_CODES);
    }

    #[test]
    fn challenges_expire_and_are_single_use() {
        let mut account = Account::default();
        let Revealed::ChallengeId { id, expires } =
            run(&Verb::ChallengeStart, &mut account, FreshAuth::Ok)
                .result
                .unwrap()
        else {
            panic!("expected a challenge");
        };
        assert_eq!(expires, stamp(NOW + CHALLENGE_SECONDS));
        assert!(run(
            &Verb::ChallengeComplete { id: id.clone() },
            &mut account,
            FreshAuth::Ok
        )
        .result
        .is_ok());
        assert_eq!(
            run(
                &Verb::ChallengeComplete { id: id.clone() },
                &mut account,
                FreshAuth::Ok
            )
            .result,
            Err(Failure::AlreadyDone)
        );
        // The adapter collects used challenges after every transition.
        collect_challenges(&mut account, NOW);
        assert!(account.challenges.iter().all(|challenge| !challenge.used));

        let Revealed::ChallengeId { id: second, .. } =
            run(&Verb::ChallengeStart, &mut account, FreshAuth::Ok)
                .result
                .unwrap()
        else {
            panic!("expected a challenge");
        };
        let late = NOW + CHALLENGE_SECONDS + 1;
        let outcome = apply(
            &Verb::ChallengeComplete { id: second },
            &mut account,
            &policy(),
            late,
            FreshAuth::Ok,
            &mut rng(),
        );
        assert_eq!(outcome.result, Err(Failure::Expired));
        assert!(matches!(
            outcome.events.last().unwrap().outcome,
            EventOutcome::Failed
        ));

        let outcome = apply(
            &Verb::ChallengeComplete {
                id: "ffffffffffffffff".into(),
            },
            &mut account,
            &policy(),
            NOW,
            FreshAuth::Ok,
            &mut rng(),
        );
        assert_eq!(outcome.result, Err(Failure::UnknownTarget));
    }

    #[test]
    fn legacy_scoped_authenticator_disables_once() {
        let mut account = Account::default();
        // Without a legacy credential the transition is refused.
        assert_eq!(
            run(&Verb::LegacyDisable, &mut account, FreshAuth::Ok).result,
            Err(Failure::AlreadyDone)
        );
        account.legacy_scoped = Some(LegacyScoped {
            enabled: true,
            scope: "workshop".into(),
        });
        let outcome = run(&Verb::LegacyDisable, &mut account, FreshAuth::Ok);
        assert!(outcome.result.is_ok());
        assert_eq!(outcome.events[0].target, "workshop");
        assert!(!account.legacy_scoped.as_ref().unwrap().enabled);
        assert_eq!(
            run(&Verb::LegacyDisable, &mut account, FreshAuth::Ok).result,
            Err(Failure::AlreadyDone)
        );
    }

    #[test]
    fn every_journal_draft_carries_a_nonempty_target() {
        // The journal contract refuses blank targets; a refusal event with
        // an empty target would poison the solution's own audit trail.
        let verbs = vec![
            Verb::PasskeyEnroll {
                label: "Key".into(),
            },
            Verb::PasskeyEnroll {
                label: String::new(),
            },
            Verb::PasskeyVerify {
                id: "aaaaaaaaaaaaaaaa".into(),
                response: "00".repeat(32),
            },
            Verb::PasskeyRename {
                id: "aaaaaaaaaaaaaaaa".into(),
                label: "X".into(),
            },
            Verb::PasskeyRemove {
                id: "aaaaaaaaaaaaaaaa".into(),
            },
            Verb::AuthenticatorEnroll,
            Verb::AuthenticatorVerify {
                code: "000000".into(),
            },
            Verb::AuthenticatorDisable,
            Verb::SecondFactorEnable,
            Verb::SecondFactorDisable,
            Verb::RecoveryReplace,
            Verb::ChallengeStart,
            Verb::ChallengeComplete {
                id: "aaaaaaaaaaaaaaaa".into(),
            },
            Verb::LegacyDisable,
        ];
        for fresh in [FreshAuth::Ok, FreshAuth::Failed, FreshAuth::Unavailable] {
            for verb in &verbs {
                let mut account = Account::default();
                let outcome = apply(verb, &mut account, &policy(), NOW, fresh, &mut rng());
                for draft in &outcome.events {
                    assert!(
                        !draft.target.trim().is_empty(),
                        "empty target for {} ({:?})",
                        draft.action,
                        outcome.result
                    );
                }
            }
        }
    }

    #[test]
    fn store_round_trips_and_refuses_deviations() {
        let mut account = seeded_active_passkey();
        account.legacy_scoped = Some(LegacyScoped {
            enabled: true,
            scope: "workshop".into(),
        });
        let store = Store {
            version: 1,
            accounts: BTreeMap::from([("workshop-owner".to_string(), account.clone())]),
        };
        let raw = serde_json::to_string_pretty(&store).unwrap() + "\n";
        let parsed = parse_store(&raw).unwrap();
        assert_eq!(parsed.accounts["workshop-owner"].passkeys.len(), 1);

        for bad in [
            raw.replace("\"version\": 1", "\"version\": 2"),
            raw.replace("\"state\": \"active\"", "\"state\": \"unknown\""),
            raw.replace(
                "\"secret\": \"bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb\"",
                "\"secret\": \"short\"",
            ),
            raw.replace("\"workshop-owner\"", "Bad Key"),
            raw.replace("\"created\": \"", "\"created\": \"not-a-"),
            format!("{raw}{{"),
        ] {
            assert!(parse_store(&bad).is_err(), "accepted {bad}");
        }
        assert!(parse_store(&raw.replace(
            "\"secret\": \"bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb\"",
            "\"secret\": null"
        ))
        .is_err());
    }

    #[test]
    fn journal_validation_refuses_deviant_events() {
        let event = Event {
            time: stamp(NOW),
            actor: "workshop-owner".into(),
            action: "auth_factors.passkey_remove".into(),
            outcome: EventOutcome::Success,
            target: "aaaaaaaaaaaaaaaa".into(),
            data: BTreeMap::new(),
        };
        let raw = serde_json::to_string_pretty(std::slice::from_ref(&event)).unwrap() + "\n";
        assert!(parse_journal(&raw).is_ok());
        for bad in [
            raw.replace("auth_factors.", "member_access."),
            raw.replace("\"success\"", "\"maybe\""),
            raw.replace("\"time\": \"2", "\"time\": \"1970-0"),
            raw.replace("\"actor\": \"workshop-owner\"", "\"actor\": \" \""),
        ] {
            assert!(parse_journal(&bad).is_err(), "accepted {bad}");
        }
    }
}
