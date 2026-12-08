//! Typed confirmation + fresh passphrase authentication for sensitive
//! onboarding writes (completing a sensitive step, any skip). Parity with
//! `local_auth.confirm_and_authenticate`: the confirmation word is read from
//! `/dev/tty` (never stdin), the passphrase with echo suppressed, and the
//! verifier is scrypt (n=2^15, r=8, p=1) over the 16-byte salt compared in
//! constant time. Any failure leaves the journal untouched.

use std::io::{Read, Write};

use subtle::ConstantTimeEq;

use crate::config::Operator;
use crate::messages::Messages;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Failure {
    /// Message key: the operator did not type the confirmation word.
    NotConfirmed,
    /// Message key: no trusted terminal available.
    TerminalRequired,
    /// Message key: passphrase verification failed.
    AuthFailed,
}

impl Failure {
    pub fn message_key(self) -> &'static str {
        match self {
            Self::NotConfirmed => "not_confirmed",
            Self::TerminalRequired => "terminal_required",
            Self::AuthFailed => "auth_failed",
        }
    }
}

/// Python parity: the prompt goes to stderr with a trailing space, the word
/// is read from `/dev/tty` (max 256 bytes) and `\r\n` is stripped.
fn read_confirmation_word(prompt: &str, word: &str) -> Result<(), Failure> {
    eprint!("{prompt} ");
    let _ = std::io::stderr().flush();
    let mut tty = std::fs::OpenOptions::new()
        .read(true)
        .write(true)
        .open("/dev/tty")
        .map_err(|_| Failure::TerminalRequired)?;
    let mut bytes: Vec<u8> = Vec::new();
    let mut chunk = [0u8; 1];
    while bytes.len() < 256 {
        match tty.read(&mut chunk) {
            Ok(0) => break,
            Ok(_) => {
                if chunk[0] == b'\n' {
                    break;
                }
                bytes.push(chunk[0]);
            }
            Err(error) if error.kind() == std::io::ErrorKind::Interrupted => continue,
            Err(_) => return Err(Failure::TerminalRequired),
        }
    }
    if bytes.last() == Some(&b'\r') {
        bytes.pop();
    }
    let typed = String::from_utf8(bytes).map_err(|_| Failure::TerminalRequired)?;
    if typed != word {
        return Err(Failure::NotConfirmed);
    }
    Ok(())
}

fn verify(operator: &Operator, secret: &str) -> bool {
    let params = match scrypt::Params::new(15, 8, 1, 64) {
        Ok(params) => params,
        Err(_) => return false,
    };
    let mut actual = [0u8; 64];
    if scrypt::scrypt(
        secret.as_bytes(),
        &operator.credential.salt,
        &params,
        &mut actual,
    )
    .is_err()
    {
        return false;
    }
    actual.ct_eq(operator.credential.verifier.as_slice()).into()
}

/// The full confirmation gate. Returns the catalog message key of the
/// failure, or `Ok(())` when the operator confirmed and authenticated.
pub fn confirm_and_authenticate(messages: &Messages, operator: &Operator) -> Result<(), Failure> {
    read_confirmation_word(messages.get("confirm_prompt"), messages.get("confirm_word"))?;
    let secret = mn_core::tty::read_password(messages.get("password"))
        .map_err(|_| Failure::TerminalRequired)?;
    if secret.is_empty() || secret.len() > 1024 {
        return Err(Failure::AuthFailed);
    }
    if !verify(operator, &secret) {
        return Err(Failure::AuthFailed);
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::verify;
    use crate::config::valid_verifier;
    use crate::config::Operator;

    #[test]
    fn scrypt_parameters_match_the_python_verifier() {
        // Generated with Python hashlib.scrypt(b"exercise-passphrase",
        // salt=bytes(range(16)), n=2**15, r=8, p=1, maxmem=64 MiB).
        let value = serde_json::json!({
            "salt": "000102030405060708090a0b0c0d0e0f",
            "verifier": "74571591581829a5a032ab3c4e6fb9bbcfb290702f25b47eeb1f0cf58147e05cc3432352fe35f67d67900c0386debcf6c7bf651786fe1329781e3709f161b6bb"
        });
        let credential = valid_verifier(&value).expect("shape is valid");
        let operator = Operator {
            grants: vec!["advance".into()],
            credential,
        };
        assert!(verify(&operator, "exercise-passphrase"));
        assert!(!verify(&operator, "wrong-passphrase"));
    }
}
