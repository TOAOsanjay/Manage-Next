//! Synthetic crypto contract, byte-identical with `participation.py`:
//! SHA-256 capability digests, the derived reminder idempotency key and
//! scrypt (n=2^15, r=8, p=1, 64-byte output) fresh-authentication
//! verifiers. Local synthetic exercise only.

use sha2::{Digest, Sha256};
use subtle::ConstantTimeEq;

pub fn sha256(data: &[u8]) -> [u8; 32] {
    let mut hasher = Sha256::new();
    hasher.update(data);
    hasher.finalize().into()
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

/// Python `token_digest`: the journal stores only the SHA-256 of the token.
pub fn token_digest(token: &str) -> String {
    to_hex(&sha256(token.as_bytes()))
}

/// Python `reminder_key`: stable per participant and reminder number so a
/// retry after a failed delivery carries the same idempotency key.
pub fn reminder_key(scope: &str, participant: &str, count: usize) -> String {
    to_hex(&sha256(format!("reminder:{scope}:{participant}:{count}").as_bytes()))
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
    fn hex_round_trips() {
        assert_eq!(to_hex(&[0x00, 0x0f, 0xff]), "000fff");
        assert_eq!(from_hex("000fff").unwrap(), vec![0x00, 0x0f, 0xff]);
        assert_eq!(from_hex("0"), None);
        assert_eq!(from_hex("zz"), None);
    }
}
