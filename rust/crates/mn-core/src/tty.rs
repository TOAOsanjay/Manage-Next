//! Echo-suppressed password read from `/dev/tty` with Python `getpass`
//! parity: no terminal or EOF is an error (the launcher refuses to fall
//! back to an unprotected stdin), termios is always restored.

use std::io::{Read, Write};

use rustix::fs::{Mode, OFlags};
use rustix::termios::{LocalModes, OptionalActions};

#[derive(Debug)]
pub enum PasswordError {
    /// No controlling terminal (Python GetPassWarning path).
    NoTerminal,
    /// EOF before a line was read.
    Eof,
    Io(String),
}

/// Read one line from `/dev/tty` with echo disabled, after writing `prompt`.
pub fn read_password(prompt: &str) -> Result<String, PasswordError> {
    let fd = rustix::fs::open("/dev/tty", OFlags::RDWR, Mode::empty())
        .map_err(|_| PasswordError::NoTerminal)?;
    let mut tty = std::fs::File::from(fd);
    tty.write_all(prompt.as_bytes())
        .map_err(|error| PasswordError::Io(error.to_string()))?;

    let original =
        rustix::termios::tcgetattr(&tty).map_err(|error| PasswordError::Io(error.to_string()))?;
    let mut quiet = original.clone();
    quiet.local_modes.remove(LocalModes::ECHO);
    rustix::termios::tcsetattr(&tty, OptionalActions::Now, &quiet)
        .map_err(|error| PasswordError::Io(error.to_string()))?;

    let result = read_line(&mut tty);
    // Restore even when the read failed.
    let _ = rustix::termios::tcsetattr(&tty, OptionalActions::Now, &original);
    let _ = tty.write_all(b"\n");
    result
}

fn read_line(tty: &mut std::fs::File) -> Result<String, PasswordError> {
    let mut bytes: Vec<u8> = Vec::new();
    let mut chunk = [0u8; 1];
    loop {
        match tty.read(&mut chunk) {
            Ok(0) => {
                return if bytes.is_empty() {
                    Err(PasswordError::Eof)
                } else {
                    finish(bytes)
                };
            }
            Ok(_) => {
                if chunk[0] == b'\n' {
                    return finish(bytes);
                }
                bytes.push(chunk[0]);
            }
            Err(error) if error.kind() == std::io::ErrorKind::Interrupted => continue,
            Err(error) => return Err(PasswordError::Io(error.to_string())),
        }
    }
}

fn finish(mut bytes: Vec<u8>) -> Result<String, PasswordError> {
    if bytes.last() == Some(&b'\r') {
        bytes.pop();
    }
    String::from_utf8(bytes).map_err(|_| PasswordError::Io("password is not valid UTF-8".into()))
}
