//! The reminder messaging adapter: send one JSON message to a
//! solution-local Unix receiver and require its acknowledgment. Mirrors
//! `messaging.deliver_local`; delivery follows no socket outside the
//! solution directory and treats a missing, refused or unacknowledged send
//! as one honest failure (never a silent drop, never a fake success).

use std::io::{Read, Write};
use std::os::unix::net::UnixStream;
use std::path::Path;
use std::time::Duration;

use crate::journal::solution_path;

/// Any connect, timeout, path-confinement or acknowledgment failure; the CLI
/// renders all of them as `messaging_unavailable`.
#[derive(Debug)]
pub struct DeliveryError;

/// `messaging.deliver_local`: connect to the confined socket, send one line
/// of JSON, close the write side and require the `OK` acknowledgment.
pub fn deliver_local(config: &Path, root: &Path, endpoint: &Path, message: &str) -> Result<(), DeliveryError> {
    let path = solution_path(endpoint, config, root).ok_or(DeliveryError)?;
    let mut stream = UnixStream::connect(&path).map_err(|_| DeliveryError)?;
    let timeout = Some(Duration::from_secs(3));
    stream
        .set_write_timeout(timeout)
        .map_err(|_| DeliveryError)?;
    stream
        .set_read_timeout(timeout)
        .map_err(|_| DeliveryError)?;
    stream
        .write_all(format!("{message}\n").as_bytes())
        .map_err(|_| DeliveryError)?;
    stream
        .shutdown(std::net::Shutdown::Write)
        .map_err(|_| DeliveryError)?;
    // Python `readline(4)`: at most four bytes, stopping after a newline.
    let mut acknowledgment: Vec<u8> = Vec::with_capacity(4);
    let mut byte = [0u8; 1];
    while acknowledgment.len() < 4 {
        match stream.read(&mut byte) {
            Ok(0) => break,
            Ok(_) => {
                acknowledgment.push(byte[0]);
                if byte[0] == b'\n' {
                    break;
                }
            }
            Err(_) => return Err(DeliveryError),
        }
    }
    if acknowledgment != b"OK\n" {
        return Err(DeliveryError);
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::deliver_local;
    use std::io::{BufRead, BufReader, Write};
    use std::os::unix::net::UnixListener;
    use std::path::PathBuf;
    use std::sync::atomic::{AtomicUsize, Ordering};
    use std::thread;

    static COUNTER: AtomicUsize = AtomicUsize::new(0);

    fn temp_dir(name: &str) -> PathBuf {
        let index = COUNTER.fetch_add(1, Ordering::SeqCst);
        let dir = std::env::temp_dir().join(format!(
            "mn-participation-delivery-{}-{}-{name}",
            std::process::id(),
            index
        ));
        let _ = std::fs::remove_dir_all(&dir);
        std::fs::create_dir_all(&dir).unwrap();
        dir
    }

    #[test]
    fn acknowledged_delivery_sends_one_json_line() {
        let dir = temp_dir("ok");
        let config = dir.join("participation.json");
        std::fs::write(&config, b"{}").unwrap();
        let socket = dir.join("receive.sock");
        let listener = UnixListener::bind(&socket).unwrap();
        let expected = socket.clone();
        let server = thread::spawn(move || {
            let (mut stream, _) = listener.accept().unwrap();
            let mut line = String::new();
            BufReader::new(&stream).read_line(&mut line).unwrap();
            stream.write_all(b"OK\n").unwrap();
            line
        });
        deliver_local(&config, &dir, &expected, r#"{"version":1}"#).unwrap();
        assert_eq!(server.join().unwrap(), "{\"version\":1}\n");
        let _ = std::fs::remove_dir_all(&dir);
    }

    #[test]
    fn a_missing_receiver_is_an_honest_failure() {
        let dir = temp_dir("missing");
        let config = dir.join("participation.json");
        std::fs::write(&config, b"{}").unwrap();
        let result = deliver_local(&config, &dir, &dir.join("receive.sock"), "{}");
        assert!(result.is_err());
        let _ = std::fs::remove_dir_all(&dir);
    }

    #[test]
    fn delivery_cannot_follow_a_socket_outside_the_solution() {
        let dir = temp_dir("escape");
        let config = dir.join("participation.json");
        std::fs::write(&config, b"{}").unwrap();
        let result = deliver_local(&config, &dir, &dir.join("..").join("other.sock"), "{}");
        assert!(result.is_err());
        let _ = std::fs::remove_dir_all(&dir);
    }
}
