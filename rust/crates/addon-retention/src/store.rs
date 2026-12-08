//! The payload store: the data dependency disposal removes records from.
//! It is read and written only in the purge phase, so a broken store is a
//! testable dependency failure that leaves the journal's durable intent intact.

use std::path::Path;

use mn_core::json::check_unique_keys;

/// Read and validate the store: exactly `{scope, payloads}` with hex-keyed
/// string payloads and a matching scope.
pub fn read(
    path: &Path,
    scope: &str,
) -> Result<serde_json::Map<String, serde_json::Value>, &'static str> {
    let metadata = std::fs::metadata(path).map_err(|_| "io")?;
    if !metadata.is_file() {
        return Err("schema");
    }
    let raw = std::fs::read(path).map_err(|_| "io")?;
    let text = std::str::from_utf8(&raw).map_err(|_| "io")?;
    check_unique_keys(text).map_err(|_| "io")?;
    let value: serde_json::Value = serde_json::from_str(text).map_err(|_| "io")?;
    let object = value.as_object().ok_or("schema")?;
    if object.len() != 2 || object.get("scope").and_then(serde_json::Value::as_str) != Some(scope) {
        return Err("schema");
    }
    let payloads = object
        .get("payloads")
        .and_then(serde_json::Value::as_object)
        .ok_or("schema")?
        .clone();
    for (id, payload) in &payloads {
        if id.len() != 32 || !id.bytes().all(|b| matches!(b, b'0'..=b'9' | b'a'..=b'f')) {
            return Err("schema");
        }
        if !payload.is_string() {
            return Err("schema");
        }
    }
    Ok(payloads)
}

pub fn to_value(
    scope: &str,
    payloads: &serde_json::Map<String, serde_json::Value>,
) -> serde_json::Value {
    serde_json::json!({ "scope": scope, "payloads": serde_json::Value::Object(payloads.clone()) })
}

#[cfg(test)]
mod tests {
    use super::{read, to_value};
    use serde_json::json;

    #[test]
    fn accepts_the_contract_and_refuses_defects() {
        let dir = std::env::temp_dir().join(format!("mn-retention-store-{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        let id = "0a1b2c3d4e5f60718293a4b5c6d7e8f0";
        let valid = json!({"scope": "workshop", "payloads": {id: "synthetic rows"}});
        let path = dir.join("store.json");
        std::fs::write(&path, serde_json::to_string_pretty(&valid).unwrap()).unwrap();
        let payloads = read(&path, "workshop").unwrap();
        assert_eq!(payloads.len(), 1);
        // Round-trip is stable.
        let again = to_value("workshop", &payloads);
        assert_eq!(again, valid);

        for defect in [
            json!({"scope": "library", "payloads": {id: "x"}}), // foreign scope
            json!({"scope": "workshop", "payloads": {"nothex": "x"}}), // bad key
            json!({"scope": "workshop", "payloads": {id: 42}}), // non-string payload
            json!({"scope": "workshop"}),                       // missing payloads
        ] {
            std::fs::write(&path, defect.to_string()).unwrap();
            assert!(read(&path, "workshop").is_err(), "accepted {defect}");
        }
        std::fs::write(&path, "{ not json").unwrap();
        assert!(read(&path, "workshop").is_err());
        std::fs::remove_dir_all(&dir).unwrap();
    }
}
