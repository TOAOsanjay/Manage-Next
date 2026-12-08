//! The local device adapter: a solution-owned JSON file of synthetic
//! devices (`[{"id": …, "kind": "display"|"door", "online": true|false}]`).
//! The adapter is the honest device plane of the exercise: an offline
//! device is data, never a simulated success, and a missing, symlinked or
//! malformed adapter fails closed (`devices_unavailable`, exit 1) instead
//! of inventing status. No network, no polling, no physical control.

use std::path::Path;

use crate::workspace::is_identifier;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Kind {
    Display,
    Door,
}

impl Kind {
    pub fn parse(value: &str) -> Option<Kind> {
        match value {
            "display" => Some(Kind::Display),
            "door" => Some(Kind::Door),
            _ => None,
        }
    }

    pub fn as_str(self) -> &'static str {
        match self {
            Kind::Display => "display",
            Kind::Door => "door",
        }
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Device {
    pub id: String,
    pub kind: Kind,
    pub online: bool,
}

/// Read and validate the adapter. Order is preserved for rendering.
pub fn read(path: &Path) -> Result<Vec<Device>, String> {
    match std::fs::symlink_metadata(path) {
        Err(_) => return Err("Device adapter could not be read.".into()),
        Ok(metadata) if metadata.file_type().is_symlink() => {
            return Err("Device adapter must not be a symlink".into())
        }
        Ok(metadata) if !metadata.is_file() => {
            return Err("Expected a regular file".into());
        }
        Ok(_) => {}
    }
    let raw = std::fs::read(path).map_err(|error| error.to_string())?;
    let text = std::str::from_utf8(&raw).map_err(|_| "adapter is not valid UTF-8".to_string())?;
    mn_core::json::check_unique_keys(text)?;
    let value: serde_json::Value = serde_json::from_str(text).map_err(|error| error.to_string())?;
    let array = value
        .as_array()
        .ok_or_else(|| "Invalid device adapter".to_string())?;
    let mut devices = Vec::with_capacity(array.len());
    for entry in array {
        let object = entry
            .as_object()
            .ok_or_else(|| "Invalid object fields".to_string())?;
        let keys: std::collections::HashSet<&str> = object.keys().map(String::as_str).collect();
        if keys != ["id", "kind", "online"].into_iter().collect() {
            return Err("Invalid object fields".into());
        }
        let id = object["id"]
            .as_str()
            .filter(|id| is_identifier(id))
            .ok_or_else(|| "Invalid device ID".to_string())?;
        if devices.iter().any(|device: &Device| device.id == id) {
            return Err("Device recorded twice".into());
        }
        let kind = object["kind"]
            .as_str()
            .and_then(Kind::parse)
            .ok_or_else(|| "Invalid device kind".to_string())?;
        let online = object["online"]
            .as_bool()
            .ok_or_else(|| "Invalid device status".to_string())?;
        devices.push(Device {
            id: id.to_string(),
            kind,
            online,
        });
    }
    Ok(devices)
}

#[cfg(test)]
mod tests {
    use super::{read, Kind};
    use std::path::PathBuf;

    fn setup(name: &str, contents: &str) -> PathBuf {
        let dir = std::env::temp_dir().join(format!(
            "mn-partners-devices-{}-{}",
            std::process::id(),
            name
        ));
        let _ = std::fs::remove_dir_all(&dir);
        std::fs::create_dir_all(&dir).unwrap();
        let path = dir.join("devices.json");
        std::fs::write(&path, contents).unwrap();
        path
    }

    #[test]
    fn reads_valid_adapters_in_order() {
        let path = setup(
            "valid",
            r#"[{"id": "display-a", "kind": "display", "online": true},
               {"id": "door-a", "kind": "door", "online": false}]"#,
        );
        let devices = read(&path).unwrap();
        assert_eq!(devices.len(), 2);
        assert_eq!(devices[0].kind, Kind::Display);
        assert!(devices[0].online);
        assert_eq!(devices[1].kind, Kind::Door);
        assert!(!devices[1].online);
        std::fs::remove_dir_all(path.parent().unwrap()).unwrap();
    }

    #[test]
    fn fails_closed_on_broken_adapters() {
        let cases = [
            ("object", "{}"),
            ("fields", r#"[{"id": "display-a", "kind": "display"}]"#),
            (
                "extra",
                r#"[{"id": "display-a", "kind": "display", "online": true, "x": 1}]"#,
            ),
            (
                "kind",
                r#"[{"id": "display-a", "kind": "camera", "online": true}]"#,
            ),
            (
                "id",
                r#"[{"id": "Display", "kind": "display", "online": true}]"#,
            ),
            (
                "online",
                r#"[{"id": "display-a", "kind": "display", "online": "yes"}]"#,
            ),
            (
                "duplicate",
                r#"[{"id": "display-a", "kind": "display", "online": true},
                   {"id": "display-a", "kind": "door", "online": true}]"#,
            ),
            (
                "duplicate-key",
                r#"[{"id": "display-a", "id": "display-b", "kind": "display", "online": true}]"#,
            ),
        ];
        for (name, contents) in cases {
            let path = setup(name, contents);
            assert!(read(&path).is_err(), "{name} accepted");
            std::fs::remove_dir_all(path.parent().unwrap()).unwrap();
        }
        let dir = std::env::temp_dir().join(format!(
            "mn-partners-devices-{}-missing",
            std::process::id()
        ));
        assert!(read(&dir.join("absent.json")).is_err());
    }

    #[test]
    fn symlinked_adapter_is_refused() {
        let dir = std::env::temp_dir().join(format!(
            "mn-partners-devices-{}-symlink",
            std::process::id()
        ));
        let _ = std::fs::remove_dir_all(&dir);
        std::fs::create_dir_all(&dir).unwrap();
        let target = dir.join("real.json");
        std::fs::write(&target, "[]").unwrap();
        let link = dir.join("devices.json");
        std::os::unix::fs::symlink(&target, &link).unwrap();
        assert!(read(&link).is_err());
        std::fs::remove_dir_all(dir).unwrap();
    }
}
