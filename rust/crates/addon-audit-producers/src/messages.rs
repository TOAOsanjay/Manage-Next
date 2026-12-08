//! The block's own bilingual catalog: `locales/audit-producers.{en,nl}.json`.
//! Self-contained (the block owns every key it renders); the shared
//! `locales/{en,nl}.json` audit catalog is not read, so shared catalog data
//! stays untouched.

use std::path::{Path, PathBuf};

use mn_core::catalog::{project_root, CatalogError, Messages};

pub const CATALOG_FILE: &str = "audit-producers";
pub const LANG_VARIABLE: &str = "AUDIT_PRODUCERS_LANG";

/// Load one language catalog for this block.
pub fn load(root: &Path, lang: &str) -> Result<Messages, CatalogError> {
    let path = root
        .join("locales")
        .join(format!("{CATALOG_FILE}.{lang}.json"));
    let raw = std::fs::read_to_string(&path)?;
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

/// Load both catalogs from the project root.
pub fn load_pair() -> Result<(PathBuf, Messages, Messages), CatalogError> {
    let root = project_root()?;
    let en = load(&root, "en")?;
    let nl = load(&root, "nl")?;
    Ok((root, en, nl))
}

#[cfg(test)]
mod tests {
    use super::{load, load_pair, CATALOG_FILE};

    #[test]
    fn loads_the_block_catalogs_with_parity() {
        let (root, en, nl) = load_pair().expect("block catalogs");
        assert!(root
            .join("locales")
            .join(format!("{CATALOG_FILE}.en.json"))
            .is_file());
        let mut en_keys: Vec<&String> = en.keys().collect();
        let mut nl_keys: Vec<&String> = nl.keys().collect();
        en_keys.sort();
        nl_keys.sort();
        assert_eq!(en_keys, nl_keys);
        for key in en_keys {
            // Bilingual parity: non-blank Dutch, never identical to English.
            assert!(!nl[key].trim().is_empty(), "blank Dutch for {key}");
            assert_ne!(en[key], nl[key], "untranslated key {key}");
        }
        assert_eq!(en["audit_producers"], "Audit producers");
        assert_eq!(nl["audit_producers"], "Auditbronnen");
        let _ = load(&root, "en").unwrap();
    }
}
