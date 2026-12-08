//! The optional messaging adapter: send one JSON report to a solution-local
//! Unix receiver and require its acknowledgment. Mirrors `messaging.py`;
//! delivery follows no socket outside the solution directory and treats a
//! missing, refused or unacknowledged send as one honest failure.

use std::io::{Read, Write};
use std::os::unix::net::UnixStream;
use std::path::Path;
use std::time::Duration;

use crate::solution::solution_path;

/// Any connect, timeout, path-confinement or acknowledgment failure; the CLI
/// renders all of them as `delivery_failed`.
#[derive(Debug)]
pub struct DeliveryError;

/// `messaging.deliver_local`: connect to the confined socket, send one line
/// of JSON, close the write side and require the `OK` acknowledgment.
pub fn deliver_local(config: &Path, endpoint: &Path, message: &str) -> Result<(), DeliveryError> {
    let path = solution_path(
        &config.parent().ok_or(DeliveryError)?.join(endpoint),
        config,
    )
    .ok_or(DeliveryError)?;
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
    use std::io::Write;
    use std::os::unix::net::UnixListener;
    use std::path::PathBuf;

    fn temp(name: &str) -> PathBuf {
        let dir = std::env::temp_dir().join(format!("mn-delivery-{}-{}", std::process::id(), name));
        let _ = std::fs::remove_dir_all(&dir);
        std::fs::create_dir_all(&dir).unwrap();
        dir
    }

    fn receive(dir: &std::path::Path, ack: &'static [u8]) -> std::thread::JoinHandle<Vec<u8>> {
        let socket = dir.join("receive.sock");
        let listener = UnixListener::bind(&socket).unwrap();
        std::thread::spawn(move || {
            let (peer, _) = listener.accept().unwrap();
            let mut payload = Vec::new();
            let mut reader = peer.try_clone().unwrap();
            std::io::Read::read_to_end(&mut reader, &mut payload).unwrap();
            let mut writer = peer.try_clone().unwrap();
            writer.write_all(ack).unwrap();
            payload
        })
    }

    #[test]
    fn acknowledged_delivery_sends_one_json_line() {
        let dir = temp("ack");
        std::fs::write(dir.join("report.json"), "{}").unwrap();
        let handle = receive(&dir, b"OK\n");
        deliver_local(
            &dir.join("report.json"),
            &PathBuf::from("receive.sock"),
            r#"{"version": 1}"#,
        )
        .unwrap();
        assert_eq!(
            handle.join().unwrap(),
            br#"{"version": 1}"#.to_vec().into_iter().chain(b"\n".iter().copied()).collect::<Vec<u8>>()
        );
        std::fs::remove_dir_all(dir).unwrap();
    }

    #[test]
    fn a_refusing_receiver_is_a_failed_delivery() {
        let dir = temp("refuse");
        std::fs::write(dir.join("report.json"), "{}").unwrap();
        let handle = receive(&dir, b"NO\n");
        let result = deliver_local(
            &dir.join("report.json"),
            &PathBuf::from("receive.sock"),
            r#"{"version": 1}"#,
        );
        assert!(result.is_err());
        handle.join().unwrap();
        std::fs::remove_dir_all(dir).unwrap();
    }

    #[test]
    fn delivery_cannot_follow_a_socket_outside_the_solution() {
        let base = temp("escape");
        let inner = base.join("solution");
        std::fs::create_dir_all(&inner).unwrap();
        std::fs::write(inner.join("report.json"), "{}").unwrap();
        let handle = receive(&base, b"OK\n");
        std::os::unix::fs::symlink(base.join("receive.sock"), inner.join("receive.sock")).unwrap();
        let result = deliver_local(
            &inner.join("report.json"),
            &PathBuf::from("receive.sock"),
            r#"{"version": 1}"#,
        );
        assert!(result.is_err());
        // The outside receiver was never contacted: the join would hang on
        // accept if it had been, so drop the listener thread by failing it.
        drop(handle);
        std::fs::remove_dir_all(base).unwrap();
    }

    #[test]
    fn a_missing_receiver_is_a_failed_delivery() {
        let dir = temp("absent");
        std::fs::write(dir.join("report.json"), "{}").unwrap();
        let result = deliver_local(
            &dir.join("report.json"),
            &PathBuf::from("receive.sock"),
            r#"{"version": 1}"#,
        );
        assert!(result.is_err());
        std::fs::remove_dir_all(dir).unwrap();
    }
}
