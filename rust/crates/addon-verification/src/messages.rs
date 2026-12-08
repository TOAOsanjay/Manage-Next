//! Block catalog loader: `locales/verification.{en,nl}.json`, the same files
//! the Python block reads. Duplicate keys are refused like the Python
//! `unique_keys` hook; every value must be a string.

use std::path::Path;

use mn_core::catalog::Messages;

pub fn load(root: &Path, lang: &str) -> Result<Messages, String> {
    let path = root
        .join("locales")
        .join(format!("verification.{lang}.json"));
    let raw = std::fs::read_to_string(&path).map_err(|error| error.to_string())?;
    mn_core::json::check_unique_keys(&raw)?;
    let value: serde_json::Value = serde_json::from_str(&raw).map_err(|error| error.to_string())?;
    let object = value
        .as_object()
        .ok_or_else(|| "catalog is not an object".to_string())?;
    let mut messages = Messages::new();
    for (key, value) in object {
        let text = value
            .as_str()
            .ok_or_else(|| format!("catalog key {key} is not a string"))?;
        messages.insert(key.clone(), text.to_string());
    }
    Ok(messages)
}

/// A loaded message must exist; a missing key is a bug in the shipped
/// catalog, and panicking beats printing an empty string as contract text.
pub fn message<'a>(messages: &'a Messages, key: &str) -> &'a str {
    messages
        .get(key)
        .unwrap_or_else(|| panic!("missing catalog key: {key}"))
}
