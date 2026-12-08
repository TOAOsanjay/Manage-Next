//! Synthetic crypto contract, byte-identical with `disclosure.py`:
//! SHA-256 / hand-rolled HMAC-SHA256, the sealed-report keystream scheme,
//! the scoped verification response, the canonical artifact payload and
//! scrypt (n=2^15, r=8, p=1, 64-byte output) fresh-authentication verifiers.
//! Local test keys only — never a production cryptographic policy.

use sha2::{Digest, Sha256};
use subtle::ConstantTimeEq;

pub fn sha256(data: &[u8]) -> [u8; 32] {
    let mut hasher = Sha256::new();
    hasher.update(data);
    hasher.finalize().into()
}

/// RFC 2104 HMAC over SHA-256 (keys here are always 32 bytes; longer keys
/// are hashed first, exactly like the stdlib `hmac` module).
pub fn hmac_sha256(key: &[u8], message: &[u8]) -> [u8; 32] {
    let mut block = [0u8; 64];
    if key.len() > 64 {
        block[..32].copy_from_slice(&sha256(key));
    } else {
        block[..key.len()].copy_from_slice(key);
    }
    let mut inner = Sha256::new();
    inner.update(block.iter().map(|b| b ^ 0x36).collect::<Vec<u8>>());
    inner.update(message);
    let inner = inner.finalize();
    let mut outer = Sha256::new();
    outer.update(block.iter().map(|b| b ^ 0x5c).collect::<Vec<u8>>());
    outer.update(inner);
    outer.finalize().into()
}

pub fn to_hex(bytes: &[u8]) -> String {
    bytes.iter().map(|b| format!("{b:02x}")).collect()
}

pub fn from_hex(value: &str) -> Option<Vec<u8>> {
    if value.len() % 2 != 0 {
        return None;
    }
    (0..value.len())
        .step_by(2)
        .map(|index| u8::from_str_radix(value.get(index..index + 2)?, 16).ok())
        .collect()
}

/// Report sealing key: SHA-256(key secret || nonce).
pub fn derive(secret: &[u8], nonce: &[u8]) -> [u8; 32] {
    let mut material = Vec::with_capacity(secret.len() + nonce.len());
    material.extend_from_slice(secret);
    material.extend_from_slice(nonce);
    sha256(&material)
}

fn keystream(dk: &[u8; 32], length: usize) -> Vec<u8> {
    let mut stream = Vec::with_capacity(length);
    let mut counter: u64 = 0;
    while stream.len() < length {
        let mut message = Vec::with_capacity(11);
        message.extend_from_slice(b"ctr");
        message.extend_from_slice(&counter.to_be_bytes());
        stream.extend_from_slice(&hmac_sha256(dk, &message));
        counter += 1;
    }
    stream.truncate(length);
    stream
}

pub fn seal_tag(dk: &[u8; 32], ciphertext: &[u8]) -> String {
    let mut message = Vec::with_capacity(3 + ciphertext.len());
    message.extend_from_slice(b"tag");
    message.extend_from_slice(ciphertext);
    to_hex(&hmac_sha256(dk, &message))
}

/// Open a sealed report: constant-time tag check, then the XOR keystream.
/// `None` means the seal failed verification (it is never decrypted).
pub fn open_sealed(secret: &[u8], nonce: &[u8], ciphertext: &[u8], tag: &str) -> Option<String> {
    let dk = derive(secret, nonce);
    let expected = seal_tag(&dk, ciphertext);
    if expected.as_bytes().ct_eq(tag.as_bytes()).unwrap_u8() != 1 {
        return None;
    }
    let stream = keystream(&dk, ciphertext.len());
    let plaintext: Vec<u8> = ciphertext
        .iter()
        .zip(stream.iter())
        .map(|(a, b)| a ^ b)
        .collect();
    String::from_utf8(plaintext).ok()
}

/// Recipient verification response: HMAC over the scoped challenge message.
pub fn verification_response(
    secret: &[u8],
    scope: &str,
    recipient: &str,
    challenge: &str,
) -> String {
    let message = format!("{scope}:{recipient}:{challenge}");
    to_hex(&hmac_sha256(secret, message.as_bytes()))
}

/// The canonical signed payload: alphabetically sorted keys, compact
/// separators, raw UTF-8 — byte-identical with Python
/// `json.dumps(..., sort_keys=True, separators=(",", ":"), ensure_ascii=False)`.
pub fn artifact_payload(
    scope: &str,
    key_id: &str,
    policy: &str,
    published: &str,
    until: &str,
) -> Vec<u8> {
    format!(
        "{{\"key_id\":{},\"policy\":{},\"published\":{},\"scope\":{},\"until\":{}}}",
        mn_core::json::dumps_string(key_id),
        mn_core::json::dumps_string(policy),
        mn_core::json::dumps_string(published),
        mn_core::json::dumps_string(scope),
        mn_core::json::dumps_string(until),
    )
    .into_bytes()
}

pub fn artifact_signature(secret: &[u8], payload: &[u8]) -> String {
    to_hex(&hmac_sha256(secret, payload))
}

/// scrypt verifier check with the local_auth.py parameters: n=2^15, r=8,
/// p=1, 64-byte output, constant-time compare.
pub fn scrypt_ok(password: &str, salt: &[u8], verifier: &[u8]) -> bool {
    let params = match scrypt::Params::new(15, 8, 1, 64) {
        Ok(params) => params,
        Err(_) => return false,
    };
    let mut output = vec![0u8; 64];
    if scrypt::scrypt(password.as_bytes(), salt, &params, &mut output).is_err() {
        return false;
    }
    output.ct_eq(verifier).into()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn hmac_matches_the_python_vectors() {
        // Python: hmac.new(b"key", b"message", hashlib.sha256).hexdigest()
        assert_eq!(
            hmac_sha256(b"key", b"message"),
            from_hex("6e9ef29b75fffc5b7abae527d58fdadb2fe42e7219011976917343065f58ed4a").unwrap()[..]
        );
        // A 64+ byte key exercises the hash-the-key branch.
        let long = vec![0x41u8; 100];
        assert_eq!(hmac_sha256(&long, b"x").len(), 32);
    }

    #[test]
    fn hex_round_trips() {
        assert_eq!(to_hex(&[0x00, 0x0f, 0xff]), "000fff");
        assert_eq!(from_hex("000fff").unwrap(), vec![0x00, 0x0f, 0xff]);
        assert_eq!(from_hex("0"), None);
        assert_eq!(from_hex("zz"), None);
    }

    #[test]
    fn payload_is_canonical_sorted_compact_json() {
        let payload = artifact_payload(
            "synthetic-workshop",
            "artifact-test-key",
            "Synthetic disclosure policy v1",
            "2026-12-08T10:00:00Z",
            "2026-12-10",
        );
        assert_eq!(
            String::from_utf8(payload).unwrap(),
            r#"{"key_id":"artifact-test-key","policy":"Synthetic disclosure policy v1","published":"2026-12-08T10:00:00Z","scope":"synthetic-workshop","until":"2026-12-10"}"#
        );
    }

    #[test]
    fn non_ascii_payload_stays_raw_utf8() {
        let payload = artifact_payload("s", "k", "café · 日本語", "p", "u");
        assert!(String::from_utf8(payload)
            .unwrap()
            .contains("café · 日本語"));
    }
}
