//! RFC 6238 time-based one-time codes (HMAC-SHA1, 30-second step, six
//! digits) and RFC 4648 base32 display. The secret is 20 random bytes,
//! shown once as base32 and stored server-side as hex verification
//! material, exactly like the synthetic passkey credentials: this is a
//! local rehearsal contract, not a production key store.

use hmac::{Hmac, Mac};
use sha1::Sha1;
use subtle::ConstantTimeEq;

pub const STEP_SECONDS: i64 = 30;
pub const DIGITS: u32 = 6;
/// Verification window: the previous, current and next step are accepted.
pub const WINDOW: i64 = 1;

/// RFC 4648 base32 with padding.
pub fn base32(bytes: &[u8]) -> String {
    const ALPHABET: &[u8; 32] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZ234567";
    let mut out = String::new();
    let mut buffer = 0u32;
    let mut bits = 0u32;
    for byte in bytes {
        buffer = (buffer << 8) | u32::from(*byte);
        bits += 8;
        while bits >= 5 {
            bits -= 5;
            out.push(ALPHABET[((buffer >> bits) & 0x1f) as usize] as char);
        }
    }
    if bits > 0 {
        out.push(ALPHABET[((buffer << (5 - bits)) & 0x1f) as usize] as char);
    }
    while !out.len().is_multiple_of(8) {
        out.push('=');
    }
    out
}

/// RFC 4648 base32 decode (padding optional); `None` on any invalid input.
pub fn base32_decode(text: &str) -> Option<Vec<u8>> {
    let value: String = text.trim_end_matches('=').to_ascii_uppercase();
    let mut buffer = 0u32;
    let mut bits = 0u32;
    let mut out = Vec::new();
    for character in value.chars() {
        let index = match character {
            'A'..='Z' => (character as u32) - ('A' as u32),
            '2'..='7' => (character as u32) - ('2' as u32) + 26,
            _ => return None,
        };
        buffer = (buffer << 5) | index;
        bits += 5;
        if bits >= 8 {
            bits -= 8;
            out.push(((buffer >> bits) & 0xff) as u8);
        }
    }
    Some(out)
}

fn hotp(secret: &[u8], counter: u64, digits: u32) -> String {
    let mut mac = Hmac::<Sha1>::new_from_slice(secret).expect("HMAC accepts any key length");
    mac.update(&counter.to_be_bytes());
    let result = mac.finalize().into_bytes();
    let offset = (result[result.len() - 1] & 0x0f) as usize;
    let binary = u32::from_be_bytes([
        result[offset],
        result[offset + 1],
        result[offset + 2],
        result[offset + 3],
    ]) & 0x7fff_ffff;
    let code = binary % 10u32.pow(digits);
    let width = digits as usize;
    format!("{code:0width$}")
}

/// The six-digit code for `secret_hex` at unix time `now`.
pub fn totp_at(secret_hex: &str, now: i64) -> String {
    let secret = hex_bytes(secret_hex);
    let counter = now.div_euclid(STEP_SECONDS) as u64;
    hotp(&secret, counter, DIGITS)
}

/// True when `code` matches the current, previous or next step
/// (constant-time compare per candidate).
pub fn totp_valid(secret_hex: &str, now: i64, code: &str) -> bool {
    let secret = hex_bytes(secret_hex);
    let counter = now.div_euclid(STEP_SECONDS);
    (-WINDOW..=WINDOW).any(|offset| {
        let expected = hotp(&secret, (counter + offset) as u64, DIGITS);
        expected.as_bytes().ct_eq(code.as_bytes()).into()
    })
}

pub fn hex_bytes(hex: &str) -> Vec<u8> {
    (0..hex.len())
        .step_by(2)
        .filter_map(|index| u8::from_str_radix(hex.get(index..index + 2)?, 16).ok())
        .collect()
}

pub fn to_hex(bytes: &[u8]) -> String {
    bytes.iter().map(|byte| format!("{byte:02x}")).collect()
}

#[cfg(test)]
mod tests {
    use super::{base32, base32_decode, hex_bytes, hotp, totp_at, totp_valid};

    /// RFC 6238 appendix B, SHA1 secret "12345678901234567890".
    const RFC_SECRET: &str = "3132333435363738393031323334353637383930";

    #[test]
    fn matches_the_rfc_6238_sha1_vectors_at_eight_digits() {
        assert_eq!(hotp(&hex_bytes(RFC_SECRET), 1, 8), "94287082"); // T = 59
        assert_eq!(hotp(&hex_bytes(RFC_SECRET), 37037036, 8), "07081804"); // T = 1111111109
        assert_eq!(hotp(&hex_bytes(RFC_SECRET), 37037037, 8), "14050471"); // T = 1111111111
        assert_eq!(hotp(&hex_bytes(RFC_SECRET), 41152263, 8), "89005924"); // T = 1234567890
        assert_eq!(hotp(&hex_bytes(RFC_SECRET), 66666666, 8), "69279037"); // T = 2000000000
    }

    #[test]
    fn six_digit_codes_derive_from_the_same_truncation() {
        // The six-digit code is the eight-digit RFC value modulo 10^6.
        assert_eq!(totp_at(RFC_SECRET, 59), "287082");
        assert_eq!(totp_at(RFC_SECRET, 1111111109), "081804");
    }

    #[test]
    fn window_accepts_adjacent_steps_and_refuses_outside() {
        let now = 1_800_000_000;
        let current = totp_at(RFC_SECRET, now);
        assert!(totp_valid(RFC_SECRET, now, &current));
        let previous = totp_at(RFC_SECRET, now - 30);
        let next = totp_at(RFC_SECRET, now + 30);
        assert!(totp_valid(RFC_SECRET, now, &previous));
        assert!(totp_valid(RFC_SECRET, now, &next));
        // Two steps away (an "expired" code) is refused.
        let stale = totp_at(RFC_SECRET, now - 120);
        if stale != previous && stale != current {
            assert!(!totp_valid(RFC_SECRET, now, &stale));
        }
        assert!(!totp_valid(RFC_SECRET, now, "000000") && !totp_valid(RFC_SECRET, now, ""));
        assert!(!totp_valid(RFC_SECRET, now, &format!("{current}1")));
    }

    #[test]
    fn base32_round_trips_the_rfc_vectors() {
        assert_eq!(
            base32(b"12345678901234567890"),
            "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"
        );
        assert_eq!(base32(b"f"), "MY======");
        assert_eq!(base32(b"fo"), "MZXQ====");
        assert_eq!(base32(b"foo"), "MZXW6===");
        assert_eq!(base32(b"foob"), "MZXW6YQ=");
        assert_eq!(base32(b"fooba"), "MZXW6YTB");
        assert_eq!(base32(b"foobar"), "MZXW6YTBOI======");
        assert_eq!(base32_decode("MZXW6YTBOI======"), Some(b"foobar".to_vec()));
        assert_eq!(base32_decode("MZXW6YTBOI"), Some(b"foobar".to_vec()));
        assert_eq!(base32_decode("MZXW6YTBO1======"), None);
        assert_eq!(base32_decode("mzxw6ytboi======"), Some(b"foobar".to_vec()));
    }
}
