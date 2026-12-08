//! Terminal ceremony and scrypt verification: `local_auth.py` parity, the
//! same primitive the verification register carries in-crate (gate G2 keeps
//! it per write block until a promotion review). The confirmation word is
//! read from `/dev/tty` with echo on after the prompt goes to stderr; the
//! passphrase is read with echo suppressed (mn-core tty) and verified
//! against the solution's salted scrypt verifier in constant time. Also
//! owns the OS actor name (`pwd.getpwuid` parity) and the canonical UTC
//! clock the journal writes with.

use std::io::{Read, Write};

use subtle::ConstantTimeEq;

use mn_core::catalog::Messages;

use crate::config::Credential;
use crate::messages::message;

/// Canonical UTC now: `%Y-%m-%dT%H:%M:%SZ`.
pub fn now() -> String {
    chrono::Utc::now().format("%Y-%m-%dT%H:%M:%SZ").to_string()
}

/// The current OS account name (`pwd.getpwuid(os.getuid()).pw_name`).
pub fn actor() -> Option<String> {
    // SAFETY: getpwuid returns a pointer into static/thread-local state that
    // stays valid until the next call; the name is copied immediately.
    unsafe {
        let entry = libc::getpwuid(libc::getuid());
        if entry.is_null() || (*entry).pw_name.is_null() {
            return None;
        }
        Some(
            std::ffi::CStr::from_ptr((*entry).pw_name)
                .to_string_lossy()
                .into_owned(),
        )
    }
}

/// Read one echoed line from the tty file, up to 256 bytes like Python's
/// `terminal.readline(256)`; a longer line simply fails the word compare.
fn read_confirm_line(tty: &mut std::fs::File) -> Result<String, ()> {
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
            Err(_) => return Err(()),
        }
    }
    while bytes.last() == Some(&b'\r') {
        bytes.pop();
    }
    String::from_utf8(bytes).map_err(|_| ())
}

/// `confirm_and_authenticate`: `Ok(())` on success, otherwise the catalog
/// key of the refusal message (`not_confirmed`, `terminal_required` or
/// `auth_failed`).
pub fn confirm_and_authenticate(
    messages: &Messages,
    credential: &Credential,
) -> Result<(), &'static str> {
    let confirm_word = message(messages, "confirm_word");
    {
        let fd = rustix::fs::open(
            "/dev/tty",
            rustix::fs::OFlags::RDWR,
            rustix::fs::Mode::empty(),
        )
        .map_err(|_| "terminal_required")?;
        let mut tty = std::fs::File::from(fd);
        // The prompt goes to stderr exactly like the Python blocks.
        eprint!("{} ", message(messages, "confirm_prompt"));
        std::io::stderr().flush().ok();
        let line = read_confirm_line(&mut tty).map_err(|_| "terminal_required")?;
        if line != confirm_word {
            return Err("not_confirmed");
        }
    }
    let secret = mn_core::tty::read_password(message(messages, "password"))
        .map_err(|_| "terminal_required")?;
    if secret.is_empty() || secret.chars().count() > 1024 {
        return Err("auth_failed");
    }
    let params = scrypt::Params::new(15, 8, 1, 64).map_err(|_| "auth_failed")?;
    let mut actual = [0u8; 64];
    scrypt::scrypt(secret.as_bytes(), &credential.salt, &params, &mut actual)
        .map_err(|_| "auth_failed")?;
    if actual.ct_eq(&credential.verifier).into() {
        Ok(())
    } else {
        Err("auth_failed")
    }
}

/// Cryptographic randomness for capability tokens.
pub fn random_bytes(buffer: &mut [u8]) {
    rustix::rand::getrandom(buffer, rustix::rand::GetRandomFlags::empty()).expect("system entropy");
}
