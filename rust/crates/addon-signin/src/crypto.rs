//! In-crate crypto primitives: randomness, digests, HMAC-signed tokens,
//! TOTP (RFC 6238, HMAC-SHA1, 30 s step, 6 digits, ±1 window), ed25519
//! passkey verification and the scrypt operator fresh-authentication check
//! (`local_auth.py` parity). Everything compares in constant time.

use chrono::{DateTime, Utc};
use hmac::{Hmac, Mac};
use sha2::Digest;
use subtle::ConstantTimeEq;

/// Canonical UTC now: `%Y-%m-%dT%H:%M:%SZ`.
pub fn now() -> String {
    Utc::now().format("%Y-%m-%dT%H:%M:%SZ").to_string()
}

/// Current unix time in seconds.
pub fn now_epoch() -> i64 {
    Utc::now().timestamp()
}

/// Canonical UTC string for an epoch instant.
pub fn canonical_utc(epoch: i64) -> String {
    DateTime::from_timestamp(epoch, 0)
        .expect("in-range epoch")
        .format("%Y-%m-%dT%H:%M:%SZ")
        .to_string()
}

/// Epoch seconds of a canonical UTC string; `None` when non-canonical.
pub fn epoch_of(value: &str) -> Option<i64> {
    if !mn_core::time::is_canonical_utc(value) {
        return None;
    }
    chrono::NaiveDateTime::parse_from_str(value, "%Y-%m-%dT%H:%M:%SZ")
        .ok()
        .map(|parsed| parsed.and_utc().timestamp())
}

/// Cryptographically secure random bytes.
pub fn random_bytes(len: usize) -> Vec<u8> {
    let mut bytes = vec![0u8; len];
    rustix::rand::getrandom(&mut bytes, rustix::rand::GetRandomFlags::empty())
        .expect("getrandom on the running kernel");
    bytes
}

pub fn to_hex(bytes: &[u8]) -> String {
    bytes.iter().map(|byte| format!("{byte:02x}")).collect()
}

pub fn random_hex(bytes: usize) -> String {
    to_hex(&random_bytes(bytes))
}

pub fn sha256_hex(data: &[u8]) -> String {
    to_hex(&sha2::Sha256::digest(data))
}

/// HMAC-SHA256 over `message` with `key`, lowercase hex.
pub fn hmac_sha256_hex(key: &[u8], message: &[u8]) -> String {
    let mut mac =
        Hmac::<sha2::Sha256>::new_from_slice(key).expect("HMAC accepts any key length");
    mac.update(message);
    to_hex(&mac.finalize().into_bytes())
}

/// Constant-time string equality (length leaks only).
pub fn ct_eq_str(left: &str, right: &str) -> bool {
    left.as_bytes().ct_eq(right.as_bytes()).into()
}

/// The 6-digit TOTP code for one counter value (RFC 6238 dynamic truncation).
pub fn totp_at(secret: &[u8], counter: i64) -> String {
    let mut mac = Hmac::<sha1::Sha1>::new_from_slice(secret).expect("HMAC accepts any key");
    mac.update(&counter.to_be_bytes());
    let digest = mac.finalize().into_bytes();
    let offset = (digest[digest.len() - 1] & 0x0f) as usize;
    let binary = ((digest[offset] as u32 & 0x7f) << 24)
        | ((digest[offset + 1] as u32) << 16)
        | ((digest[offset + 2] as u32) << 8)
        | digest[offset + 3] as u32;
    format!("{:06}", binary % 1_000_000)
}

/// Verify a 6-digit TOTP code against the current time, accepting the
/// previous and next 30-second window. Constant-time compare per window.
pub fn totp_valid(secret: &[u8], unix_now: i64, code: &str) -> bool {
    let counter = unix_now.div_euclid(30);
    let mut matched = subtle::Choice::from(0u8);
    for step in [counter - 1, counter, counter + 1] {
        let expected = totp_at(secret, step);
        matched |= expected.as_bytes().ct_eq(code.as_bytes());
    }
    matched.into()
}

/// Verify an ed25519 passkey assertion (hex signature over `message`).
pub fn passkey_valid(verifying_key: &[u8; 32], message: &[u8], signature_hex: &str) -> bool {
    if !crate::config::valid_hex(signature_hex, 128) {
        return false;
    }
    let Ok(signature) =
        ed25519_dalek::Signature::from_slice(&crate::config::hex_bytes(signature_hex))
    else {
        return false;
    };
    let Ok(key) = ed25519_dalek::VerifyingKey::from_bytes(verifying_key) else {
        return false;
    };
    key.verify_strict(message, &signature).is_ok()
}

/// The ed25519 verifying key (raw 32 bytes) for a 32-byte seed.
pub fn passkey_verifying_key(seed: &[u8; 32]) -> [u8; 32] {
    let signing = ed25519_dalek::SigningKey::from_bytes(seed);
    ed25519_dalek::VerifyingKey::from(&signing).to_bytes()
}

/// Sign `message` with the 32-byte seed (synthetic client-side passkey).
pub fn passkey_sign(seed: &[u8; 32], message: &[u8]) -> String {
    use ed25519_dalek::Signer;
    let signing = ed25519_dalek::SigningKey::from_bytes(seed);
    to_hex(&signing.sign(message).to_bytes())
}

/// `local_auth.confirm_and_authenticate` verification half: scrypt
/// n=2^15 r=8 p=1, 64-byte output, constant-time compare.
pub fn scrypt_matches(passphrase: &str, salt: &[u8], verifier: &[u8]) -> bool {
    let params = match scrypt::Params::new(15, 8, 1, 64) {
        Ok(params) => params,
        Err(_) => return false,
    };
    let mut actual = [0u8; 64];
    if scrypt::scrypt(passphrase.as_bytes(), salt, &params, &mut actual).is_err() {
        return false;
    }
    actual.ct_eq(verifier).into()
}

#[cfg(test)]
mod tests {
    use super::{
        canonical_utc, epoch_of, hmac_sha256_hex, passkey_sign, passkey_valid,
        passkey_verifying_key, random_hex, scrypt_matches, sha256_hex, totp_at, totp_valid,
    };

    #[test]
    fn rfc6238_sha1_vectors_truncate_to_six_digits() {
        // RFC 6238 test secret: ASCII "12345678901234567890".
        let secret = b"12345678901234567890";
        // T=59 -> counter 1 -> 8-digit 94287082; the 6-digit code is
        // binary mod 10^6, i.e. the last six digits.
        assert_eq!(totp_at(secret, 1), "287082");
        // T=1111111111 -> counter 37037037 -> 8-digit 14050471.
        assert_eq!(totp_at(secret, 37_037_037), "050471");
        // T=2000000000 -> counter 66666666 -> 8-digit 69279037.
        assert_eq!(totp_at(secret, 66_666_666), "279037");
        // T=20000000000 -> counter 666666666 -> 8-digit 65353130.
        assert_eq!(totp_at(secret, 666_666_666), "353130");
    }

    #[test]
    fn totp_accepts_the_neighbouring_windows_only() {
        let secret = b"12345678901234567890";
        let now = 1_111_111_111i64; // counter 37037037
        let current = totp_at(secret, now.div_euclid(30));
        let previous = totp_at(secret, now.div_euclid(30) - 1);
        let next = totp_at(secret, now.div_euclid(30) + 1);
        let far = totp_at(secret, now.div_euclid(30) + 2);
        assert!(totp_valid(secret, now, &current));
        assert!(totp_valid(secret, now, &previous));
        assert!(totp_valid(secret, now, &next));
        assert!(!totp_valid(secret, now, &far));
        assert!(!totp_valid(secret, now, "000000") || current == "000000");
        assert!(!totp_valid(secret, now, &format!("{current}0")));
    }

    #[test]
    fn ed25519_challenge_response_round_trip() {
        let seed = [7u8; 32];
        let key = passkey_verifying_key(&seed);
        let message = b"0123456789abcdef0123456789abcdef";
        let signature = passkey_sign(&seed, message);
        assert!(passkey_valid(&key, message, &signature));
        assert!(!passkey_valid(&key, b"tampered", &signature));
        let mut flipped = signature.clone();
        let first = flipped.remove(0);
        flipped.insert(0, if first == '0' { '1' } else { '0' });
        assert_eq!(flipped.len(), 128);
        assert!(!passkey_valid(&key, message, &flipped));
        assert!(!passkey_valid(&key, message, "zz"));
    }

    #[test]
    fn hmac_and_digests_are_stable() {
        assert_eq!(
            sha256_hex(b"12345678"),
            "ef797c8118f02dfb649607dd5d3f8c7623048c9c063d532cc95c5ed7a898a64f"
        );
        assert_eq!(hmac_sha256_hex(b"key", b"msg").len(), 64);
        assert_ne!(hmac_sha256_hex(b"key", b"msg"), hmac_sha256_hex(b"key2", b"msg"));
        assert_eq!(random_hex(16).len(), 32);
        assert_ne!(random_hex(16), random_hex(16));
    }

    #[test]
    fn canonical_time_round_trips() {
        let text = canonical_utc(1_765_000_000);
        assert_eq!(epoch_of(&text), Some(1_765_000_000));
        assert_eq!(epoch_of("2026-1-1T00:00:00Z"), None);
        assert_eq!(epoch_of("nope"), None);
    }

    #[test]
    fn scrypt_matches_only_the_right_passphrase() {
        // Synthetic fixed vector: scrypt("synthetic", salt=16 zero bytes).
        let salt = [0u8; 16];
        let params = scrypt::Params::new(15, 8, 1, 64).unwrap();
        let mut verifier = [0u8; 64];
        scrypt::scrypt(b"synthetic", &salt, &params, &mut verifier).unwrap();
        assert!(scrypt_matches("synthetic", &salt, &verifier));
        assert!(!scrypt_matches("wrong", &salt, &verifier));
    }
}
