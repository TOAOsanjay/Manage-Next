//! Ceremony-core acceptance with a fixed clock: every operation of #130
//! against the pure typed core over a real (temporary) state store.

use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicU64, Ordering};

use addon_signin::config::{self, Config};
use addon_signin::crypto;
use addon_signin::service::{Handoff, RequestCode, RoleHint, SignIn, Workspace};
use addon_signin::service::Service;

static COUNTER: AtomicU64 = AtomicU64::new(0);

/// T=1700000010 → a stable 30-second counter for the TOTP checks.
const NOW: i64 = 1_700_000_010;
const TOTP_SECRET: &str = "JBSWY3DPEHPK3PXP";
const RECOVERY_CODE: &str = "synthetic-recovery-one";
const PASSKEY_SEED: [u8; 32] = [3u8; 32];

fn temp_dir() -> PathBuf {
    let dir = std::env::temp_dir().join(format!(
        "mn-signin-ceremony-test-{}-{}",
        std::process::id(),
        COUNTER.fetch_add(1, Ordering::SeqCst)
    ));
    std::fs::create_dir_all(dir.join("delivery")).unwrap();
    dir
}

fn recovery_digest() -> String {
    crypto::sha256_hex(RECOVERY_CODE.as_bytes())
}

fn config_json(tweaks: &[(&str, &str)]) -> String {
    let mut json = format!(
        r#"{{"version": 1, "name": "Sample", "identity_owner": "Sanjay", "policy_reference": "signin-policy-v1", "activation_decision": "synthetic-decision-1", "methods": ["code", "authenticator", "recovery", "passkey"], "rate_limit": {{"window_seconds": 60, "max_attempts": 50}}, "code_ttl_seconds": 300, "session_ttl_seconds": 900, "handoff_ttl_seconds": 120, "role_hint_ttl_seconds": 300, "delivery": {{"outbox": "delivery/outbox.json"}}, "state": "signin-state.json", "operators": {{"sanjay": {{"salt": "{salt}", "verifier": "{verifier}"}}}}, "readers": ["reader"], "identities": {{"ada": {{"workspace": "Ada workspace", "role": "owner", "authenticator": "{TOTP_SECRET}", "recovery_codes": ["{recovery}"], "second_factor": "authenticator"}}, "grace": {{"workspace": "Grace workspace", "role": "member", "passkey": "{passkey}"}}}}, "scopes": {{"studio": {{"members": ["ada"], "workspace": "Studio workspace", "authenticator": {{"holder": "ada", "secret": "{TOTP_SECRET}"}}, "recovery_codes": ["{recovery}"]}}}}, "retired_links": ["legacy-signin"]}}"#,
        salt = "11".repeat(16),
        verifier = "22".repeat(64),
        recovery = recovery_digest(),
        passkey = crypto::to_hex(&crypto::passkey_verifying_key(&PASSKEY_SEED)),
    );
    for (from, to) in tweaks {
        json = json.replace(from, to);
    }
    json
}

fn setup(tweaks: &[(&str, &str)]) -> (PathBuf, Config) {
    let dir = temp_dir();
    std::fs::write(dir.join("signin.json"), config_json(tweaks)).unwrap();
    let config = config::load(&dir.join("signin.json")).unwrap();
    (dir, config)
}

fn outbox_codes(dir: &Path) -> Vec<(String, String)> {
    let raw = std::fs::read_to_string(dir.join("delivery/outbox.json")).unwrap_or_else(|_| "[]".into());
    let value: serde_json::Value = serde_json::from_str(&raw).unwrap();
    value
        .as_array()
        .unwrap()
        .iter()
        .map(|entry| {
            (
                entry["identity"].as_str().unwrap().to_string(),
                entry["code"].as_str().unwrap().to_string(),
            )
        })
        .collect()
}

fn grant_of(outcome: SignIn) -> addon_signin::service::SessionGrant {
    match outcome {
        SignIn::Session(grant) => grant,
        other => panic!("expected a session, got {other:?}"),
    }
}

#[test]
fn code_ceremony_issues_delivers_and_consumes_a_single_use_code() {
    let (dir, config) = setup(&[]);
    let service = Service::new(config);
    assert_eq!(service.request_code("ada", NOW).unwrap(), RequestCode::Sent);
    let codes = outbox_codes(&dir);
    assert_eq!(codes.len(), 1);
    assert_eq!(codes[0].0, "ada");
    assert_eq!(codes[0].1.len(), 8);

    // Uniform answer for an unknown identity — no enumeration.
    assert_eq!(service.request_code("nobody", NOW).unwrap(), RequestCode::Sent);
    assert_eq!(outbox_codes(&dir).len(), 1);

    // A second issuance retires the first code.
    assert_eq!(service.request_code("ada", NOW).unwrap(), RequestCode::Sent);
    let codes = outbox_codes(&dir);
    assert_eq!(codes.len(), 2);
    let old = &codes[0].1;
    let fresh = &codes[1].1;
    assert_eq!(
        service.redeem_code("ada", old, NOW).unwrap(),
        SignIn::Denied // ada has a second factor → the retired code is simply dead
    );

    // ada has a second factor: the primary step yields a challenge, no session.
    let challenge = match service.redeem_code("ada", fresh, NOW).unwrap() {
        SignIn::SecondFactor(challenge) => challenge,
        other => panic!("expected a second-factor challenge, got {other:?}"),
    };
    // Replay of the consumed code is denied.
    assert_eq!(service.redeem_code("ada", fresh, NOW).unwrap(), SignIn::Denied);

    // The second factor completes the ceremony.
    let totp = crypto::totp_at(
        &addon_signin::config::base32_decode(TOTP_SECRET).unwrap(),
        NOW.div_euclid(30),
    );
    assert_eq!(
        service.second_factor("ada", &challenge, "000000", NOW).unwrap(),
        SignIn::Denied
    );
    let grant = grant_of(service.second_factor("ada", &challenge, &totp, NOW).unwrap());
    assert_eq!(grant.account, "ada");
    assert_eq!(grant.workspace, "Ada workspace");

    // Expiry: a fresh code dies after the TTL.
    assert_eq!(service.request_code("ada", NOW).unwrap(), RequestCode::Sent);
    let expired = outbox_codes(&dir).last().unwrap().1.clone();
    assert_eq!(
        service.redeem_code("ada", &expired, NOW + 301).unwrap(),
        SignIn::Denied
    );
}

#[test]
fn delivery_outage_is_honest_and_uniform() {
    let (dir, config) = setup(&[]);
    let service = Service::new(config);
    std::fs::remove_dir_all(dir.join("delivery")).unwrap();
    assert_eq!(
        service.request_code("ada", NOW).unwrap(),
        RequestCode::DeliveryUnavailable
    );
    // Unknown identities get the same outage answer, never a fake "sent".
    assert_eq!(
        service.request_code("nobody", NOW).unwrap(),
        RequestCode::DeliveryUnavailable
    );
    std::fs::create_dir_all(dir.join("delivery")).unwrap();
    assert_eq!(service.request_code("ada", NOW).unwrap(), RequestCode::Sent);
}

#[test]
fn unpermitted_methods_behave_like_unknown_identities() {
    let (dir, config) = setup(&[("\"methods\": [\"code\", \"authenticator\", \"recovery\", \"passkey\"]", "\"methods\": [\"authenticator\"]")]);
    let service = Service::new(config);
    assert_eq!(service.request_code("ada", NOW).unwrap(), RequestCode::Sent);
    assert!(outbox_codes(&dir).is_empty());
    // A code was never stored, so redemption is a uniform denial.
    assert_eq!(service.redeem_code("ada", "12345678", NOW).unwrap(), SignIn::Denied);
    // Recovery is not permitted either.
    assert_eq!(service.recovery_signin("ada", RECOVERY_CODE, NOW).unwrap(), SignIn::Denied);
}

#[test]
fn shared_rate_limit_guards_every_credential_path() {
    let (_dir, config) = setup(&[("\"max_attempts\": 50", "\"max_attempts\": 3")]);
    let service = Service::new(config);
    // max_attempts = 3 per window; the fourth attempt is limited.
    for _ in 0..3 {
        assert_eq!(service.redeem_code("ada", "00000000", NOW).unwrap(), SignIn::Denied);
    }
    match service.redeem_code("ada", "00000000", NOW).unwrap() {
        SignIn::RateLimited(retry) => assert!((1..=60).contains(&retry)),
        other => panic!("expected a rate limit, got {other:?}"),
    }
    // The limiter is shared: the authenticator path is limited too, and a
    // different identity trips over the same global bucket.
    assert!(matches!(
        service.authenticator_signin("ada", "000000", NOW).unwrap(),
        SignIn::RateLimited(_)
    ));
    assert!(matches!(
        service.redeem_code("grace", "00000000", NOW).unwrap(),
        SignIn::RateLimited(_)
    ));
    // The window expires and attempts are allowed again.
    assert_eq!(
        service.redeem_code("ada", "00000000", NOW + 61).unwrap(),
        SignIn::Denied
    );
}

#[test]
fn authenticator_recovery_and_passkey_sign_in() {
    let (_dir, config) = setup(&[]);
    let service = Service::new(config);

    // Authenticator (grace has no second factor → a direct session).
    let secret = addon_signin::config::base32_decode(TOTP_SECRET).unwrap();
    let totp = crypto::totp_at(&secret, NOW.div_euclid(30));
    // grace has no authenticator enrolled → uniform denial.
    assert_eq!(service.authenticator_signin("grace", &totp, NOW).unwrap(), SignIn::Denied);
    // ada's authenticator works but ada has a second factor.
    assert!(matches!(
        service.authenticator_signin("ada", &totp, NOW).unwrap(),
        SignIn::SecondFactor(_)
    ));
    // A wrong TOTP is denied.
    assert_eq!(
        service.authenticator_signin("ada", "000000", NOW + 61).unwrap(),
        SignIn::Denied
    );

    // Recovery code: break-glass, skips the second factor, single use.
    let grant = grant_of(service.recovery_signin("ada", RECOVERY_CODE, NOW).unwrap());
    assert_eq!(grant.account, "ada");
    assert_eq!(grant.workspace, "Ada workspace");
    assert_eq!(
        service.recovery_signin("ada", RECOVERY_CODE, NOW).unwrap(),
        SignIn::Denied
    );

    // Passkey: challenge, assertion over the challenge bytes, single use.
    let challenge = service.passkey_challenge("grace", NOW).unwrap().unwrap();
    let assertion = crypto::passkey_sign(&PASSKEY_SEED, challenge.as_bytes());
    let grant = grant_of(service.passkey_assert("grace", &challenge, &assertion, NOW).unwrap());
    assert_eq!(grant.account, "grace");
    // The challenge is consumed: replaying it is denied.
    assert_eq!(
        service.passkey_assert("grace", &challenge, &assertion, NOW).unwrap(),
        SignIn::Denied
    );
    // A tampered assertion is denied.
    let challenge = service.passkey_challenge("grace", NOW).unwrap().unwrap();
    let mut tampered = crypto::passkey_sign(&PASSKEY_SEED, challenge.as_bytes());
    tampered.replace_range(0..2, "ff");
    assert_eq!(
        service.passkey_assert("grace", &challenge, &tampered, NOW).unwrap(),
        SignIn::Denied
    );
    // Unknown identities receive a challenge too (uniform), and asserting
    // with grace's key against it fails on the missing passkey.
    let challenge = service.passkey_challenge("nobody", NOW + 120).unwrap().unwrap();
    let assertion = crypto::passkey_sign(&PASSKEY_SEED, challenge.as_bytes());
    assert_eq!(
        service.passkey_assert("nobody", &challenge, &assertion, NOW + 120).unwrap(),
        SignIn::Denied
    );
}

#[test]
fn scoped_signin_with_authenticator_and_recovery_code() {
    let (_dir, config) = setup(&[]);
    let service = Service::new(config);
    let secret = addon_signin::config::base32_decode(TOTP_SECRET).unwrap();
    let totp = crypto::totp_at(&secret, NOW.div_euclid(30));

    // Scoped authenticator: ada holds the studio authenticator.
    let grant = grant_of(service.scoped_authenticator("studio", "ada", &totp, NOW).unwrap());
    assert_eq!(grant.scope.as_deref(), Some("studio"));
    assert_eq!(grant.workspace, "Studio workspace");
    // A scoped session opens the scope's workspace.
    match service.open_workspace(&grant.session, NOW).unwrap() {
        Workspace::Open { account, scope, workspace } => {
            assert_eq!(account, "ada");
            assert_eq!(scope.as_deref(), Some("studio"));
            assert_eq!(workspace, "Studio workspace");
        }
        Workspace::Denied => panic!("expected an open workspace"),
    }
    // A non-member identity and an unknown scope are denied uniformly.
    assert_eq!(
        service.scoped_authenticator("studio", "grace", &totp, NOW).unwrap(),
        SignIn::Denied
    );
    assert_eq!(
        service.scoped_authenticator("elsewhere", "ada", &totp, NOW).unwrap(),
        SignIn::Denied
    );

    // Scoped recovery code, single use within the scope; the account-level
    // recovery code stays independent of the scoped one.
    let grant = grant_of(service.scoped_recovery("studio", "ada", RECOVERY_CODE, NOW).unwrap());
    assert_eq!(grant.scope.as_deref(), Some("studio"));
    assert_eq!(
        service.scoped_recovery("studio", "ada", RECOVERY_CODE, NOW).unwrap(),
        SignIn::Denied
    );
    assert!(matches!(
        service.recovery_signin("ada", RECOVERY_CODE, NOW).unwrap(),
        SignIn::Session(_)
    ));
}

#[test]
fn handoff_and_workspace_and_role_hint_lifecycle() {
    let (dir, config) = setup(&[]);
    let service = Service::new(config);

    // Account session for ada via code + second factor.
    assert_eq!(service.request_code("ada", NOW).unwrap(), RequestCode::Sent);
    let code = outbox_codes(&dir).last().unwrap().1.clone();
    let challenge = match service.redeem_code("ada", &code, NOW).unwrap() {
        SignIn::SecondFactor(challenge) => challenge,
        other => panic!("expected a challenge, got {other:?}"),
    };
    let secret = addon_signin::config::base32_decode(TOTP_SECRET).unwrap();
    let totp = crypto::totp_at(&secret, NOW.div_euclid(30));
    let grant = grant_of(service.second_factor("ada", &challenge, &totp, NOW).unwrap());

    // Workspace of the signed-in account.
    match service.open_workspace(&grant.session, NOW).unwrap() {
        Workspace::Open { account, scope, workspace } => {
            assert_eq!(account, "ada");
            assert_eq!(scope, None);
            assert_eq!(workspace, "Ada workspace");
        }
        Workspace::Denied => panic!("expected an open workspace"),
    }
    // A foreign or malformed session id is denied.
    assert_eq!(
        service.open_workspace(&"0".repeat(32), NOW).unwrap(),
        Workspace::Denied
    );

    // Handoff: member issues, redeems once; replay and tampering die.
    let token = match service.issue_handoff(&grant.session, "studio", NOW).unwrap() {
        Handoff::Issued(token) => token,
        other => panic!("expected an issued handoff, got {other:?}"),
    };
    // A non-member (grace has no session; forge nothing) → denial.
    assert_eq!(
        service.issue_handoff(&"0".repeat(32), "studio", NOW).unwrap(),
        Handoff::Denied
    );
    let scoped = grant_of(service.redeem_handoff(&token, NOW).unwrap());
    assert_eq!(scoped.scope.as_deref(), Some("studio"));
    assert_eq!(scoped.workspace, "Studio workspace");
    // Replay of the same token is denied (single use).
    assert_eq!(service.redeem_handoff(&token, NOW).unwrap(), SignIn::Denied);
    // A tampered token is denied.
    let mut tampered = token.clone();
    let last = tampered.pop().unwrap();
    tampered.push(if last == 'a' { 'b' } else { 'a' });
    assert_eq!(service.redeem_handoff(&tampered, NOW).unwrap(), SignIn::Denied);
    // Expiry: a fresh handoff dies after handoff_ttl_seconds.
    let token = match service.issue_handoff(&grant.session, "studio", NOW).unwrap() {
        Handoff::Issued(token) => token,
        other => panic!("expected an issued handoff, got {other:?}"),
    };
    assert_eq!(service.redeem_handoff(&token, NOW + 121).unwrap(), SignIn::Denied);
    // A scoped session cannot issue a new handoff (account sessions only):
    // the scoped session id is unknown to the account-session lookup.
    let scoped_id = scoped.session.clone();
    assert_eq!(
        service.issue_handoff(&scoped_id, "studio", NOW).unwrap(),
        Handoff::Denied
    );
    // Unknown scope for a member answers not_a_member, uniformly.
    assert_eq!(
        service.issue_handoff(&grant.session, "nowhere", NOW).unwrap(),
        Handoff::NotAMember
    );

    // Role hint: signed at session creation, redeemable while fresh.
    match service.redeem_role_hint(&grant.role_hint, NOW).unwrap() {
        RoleHint::Nav { identity, role, navigation } => {
            assert_eq!(identity, "ada");
            assert_eq!(role, "owner");
            assert_eq!(navigation[0], "Ada workspace");
            assert!(navigation.iter().any(|entry| entry == "studio: Studio workspace"));
        }
        other => panic!("expected navigation, got {other:?}"),
    }
    // Tampered and expired hints are denied.
    let mut tampered = grant.role_hint.clone();
    tampered.push('x');
    assert_eq!(service.redeem_role_hint(&tampered, NOW).unwrap(), RoleHint::Denied);
    assert_eq!(
        service.redeem_role_hint(&grant.role_hint, NOW + 301).unwrap(),
        RoleHint::Denied
    );

    // The session itself expires.
    assert_eq!(
        service.open_workspace(&grant.session, NOW + 901).unwrap(),
        Workspace::Denied
    );
}

#[test]
fn purge_and_consume_only_touch_expired_or_named_records() {
    let (dir, config) = setup(&[]);
    let cloned = config.clone();
    let service = Service::new(config);

    assert_eq!(service.request_code("ada", NOW).unwrap(), RequestCode::Sent);
    let code = outbox_codes(&dir).last().unwrap().1.clone();
    let challenge = match service.redeem_code("ada", &code, NOW).unwrap() {
        SignIn::SecondFactor(challenge) => challenge,
        other => panic!("expected a challenge, got {other:?}"),
    };
    let _ = challenge;
    // A live session for grace (no second factor) via passkey.
    let passkey_challenge = service.passkey_challenge("grace", NOW).unwrap().unwrap();
    let assertion = crypto::passkey_sign(&PASSKEY_SEED, passkey_challenge.as_bytes());
    let grant = grant_of(service.passkey_assert("grace", &passkey_challenge, &assertion, NOW).unwrap());

    // Nothing is expired yet.
    assert_eq!(service.purge(NOW).unwrap(), (0, 0));
    // After the code TTL the retired second-factor challenge is still not
    // purgeable (only codes and rate records are), but a re-issued expired
    // code is.
    assert_eq!(service.request_code("ada", NOW + 301).unwrap(), RequestCode::Sent);
    let (codes, rates) = service.purge(NOW + 602).unwrap();
    assert_eq!(codes, 1);
    assert!(rates >= 1);
    // The live session survives the purge.
    match service.open_workspace(&grant.session, NOW + 602).unwrap() {
        Workspace::Open { account, .. } => assert_eq!(account, "grace"),
        Workspace::Denied => panic!("session must survive the purge"),
    }
    // The metadata read never exposes digests.
    let state = service.state().unwrap();
    assert!(state.iter().all(|record| !record.to_string().contains("digest")));
    assert!(state.iter().any(|record| record["kind"] == "session"));

    // Consume by id: the session record dies, a second consume reports false.
    assert!(service.consume(&grant.session, NOW + 602).unwrap());
    assert!(!service.consume(&grant.session, NOW + 602).unwrap());
    assert_eq!(
        service.open_workspace(&grant.session, NOW + 602).unwrap(),
        Workspace::Denied
    );
    let _ = cloned;
}

#[test]
fn state_read_is_metadata_only() {
    let (dir, config) = setup(&[]);
    let service = Service::new(config);
    assert!(service.state().unwrap().is_empty());
    assert_eq!(service.request_code("ada", NOW).unwrap(), RequestCode::Sent);
    let records = service.state().unwrap();
    let code_record = records
        .iter()
        .find(|record| record["kind"] == "code")
        .expect("a stored code record");
    assert_eq!(code_record["identity"], "ada");
    assert!(!code_record.to_string().contains(&outbox_codes(&dir)[0].1));
}
