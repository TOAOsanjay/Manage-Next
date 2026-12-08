//! Bilingual catalog loader: the shared `locales/{en,nl}.json` data files.
//!
//! Catalogs stay shared, unchanged contract data; the Rust addons read the
//! same files the Python blocks read.

use std::collections::HashMap;
use std::path::{Path, PathBuf};

pub type Messages = HashMap<String, String>;

#[derive(Debug)]
pub enum CatalogError {
    RootNotFound,
    Io(std::io::Error),
    Parse(String),
}

impl std::fmt::Display for CatalogError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            Self::RootNotFound => write!(
                f,
                "cannot locate the project root (locales/en.json); set MN_ROOT"
            ),
            Self::Io(error) => write!(f, "{error}"),
            Self::Parse(detail) => write!(f, "{detail}"),
        }
    }
}

impl std::error::Error for CatalogError {}

impl From<std::io::Error> for CatalogError {
    fn from(error: std::io::Error) -> Self {
        Self::Io(error)
    }
}

/// Locate the project root: `MN_ROOT` when set, else the nearest ancestor of
/// the working directory containing `locales/en.json`.
pub fn project_root() -> Result<PathBuf, CatalogError> {
    if let Some(root) = std::env::var_os("MN_ROOT") {
        return Ok(PathBuf::from(root));
    }
    let mut dir = std::env::current_dir()?;
    loop {
        if dir.join("locales").join("en.json").is_file() {
            return Ok(dir);
        }
        if !dir.pop() {
            return Err(CatalogError::RootNotFound);
        }
    }
}

/// Load one language catalog; every value must be a string.
pub fn load(root: &Path, lang: &str) -> Result<Messages, CatalogError> {
    load_named(root, "", lang)
}

/// Load one language catalog from a named data file: `locales/{lang}.json`
/// when `name` is empty, else the block's own `locales/{name}.{lang}.json`
/// (additive registration for ported families; the files stay shared,
/// unchanged contract data).
pub fn load_named(root: &Path, name: &str, lang: &str) -> Result<Messages, CatalogError> {
    let file = if name.is_empty() {
        format!("{lang}.json")
    } else {
        format!("{name}.{lang}.json")
    };
    let path = root.join("locales").join(file);
    let raw = std::fs::read_to_string(path)?;
    let value: serde_json::Value =
        serde_json::from_str(&raw).map_err(|error| CatalogError::Parse(error.to_string()))?;
    let object = value
        .as_object()
        .ok_or_else(|| CatalogError::Parse("catalog is not an object".into()))?;
    let mut messages = Messages::new();
    for (key, value) in object {
        let text = value
            .as_str()
            .ok_or_else(|| CatalogError::Parse(format!("catalog key {key} is not a string")))?;
        messages.insert(key.clone(), text.to_string());
    }
    Ok(messages)
}

#[cfg(test)]
mod tests {
    use super::{load, project_root};

    #[test]
    fn loads_the_shared_bilingual_catalogs() {
        let root = project_root().expect("project root");
        let en = load(&root, "en").unwrap();
        let nl = load(&root, "nl").unwrap();
        assert_eq!(en["audit_log"], "Audit log");
        assert_eq!(nl["audit_log"], "Auditlog");
        let mut en_keys: Vec<&String> = en.keys().collect();
        let mut nl_keys: Vec<&String> = nl.keys().collect();
        en_keys.sort();
        nl_keys.sort();
        assert_eq!(en_keys, nl_keys);
    }
}
