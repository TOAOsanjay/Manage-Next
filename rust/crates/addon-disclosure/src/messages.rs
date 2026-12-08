//! Per-block catalog loading: `locales/disclosure.{lang}.json` under the
//! project root (MN_ROOT or the nearest ancestor). The shared mn-core
//! catalog loader serves `{lang}.json` only, so the block catalog gets its
//! own additive loader with the same string-only contract.

use std::collections::HashMap;
use std::path::Path;

pub type Messages = HashMap<String, String>;

pub fn load_block(root: &Path, block: &str, lang: &str) -> Result<Messages, String> {
    let path = root
        .join("locales")
        .join(format!("{block}.{lang}.json"));
    let raw = std::fs::read_to_string(&path).map_err(|error| error.to_string())?;
    let value: serde_json::Value =
        serde_json::from_str(&raw).map_err(|error| error.to_string())?;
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

/// Python `str.format(**values)` for catalog messages.
pub fn message(messages: &Messages, key: &str, values: &[(&str, &str)]) -> String {
    let template = &messages[key];
    mn_core::format::format_with(template, values).unwrap_or_else(|_| template.clone())
}
