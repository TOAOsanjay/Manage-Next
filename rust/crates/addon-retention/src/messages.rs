//! The block's bilingual message catalog: `locales/data-retention.<lang>.json`,
//! flat string values with `{name}` placeholders — the same convention as
//! `locales/upload-recovery.<lang>.json`.

use std::collections::HashMap;
use std::path::{Path, PathBuf};

pub struct Messages {
    values: HashMap<String, String>,
}

impl Messages {
    pub fn get(&self, key: &str) -> &str {
        self.values
            .get(key)
            .unwrap_or_else(|| panic!("message catalog is missing the key {key:?}"))
    }

    pub fn format(&self, key: &str, pairs: &[(&str, &str)]) -> String {
        mn_core::format::format_with(self.get(key), pairs)
            .unwrap_or_else(|_| self.get(key).to_string())
    }
}

/// Project root for catalog lookup: `MN_ROOT` when set, else the nearest
/// ancestor holding `locales/en.json` (mn-core parity).
pub fn project_root() -> Result<PathBuf, String> {
    mn_core::catalog::project_root().map_err(|error| error.to_string())
}

pub fn load(root: &Path, lang: &str) -> Result<Messages, String> {
    let path = root
        .join("locales")
        .join(format!("data-retention.{lang}.json"));
    let raw = std::fs::read_to_string(&path)
        .map_err(|error| format!("Cannot read {}: {error}", path.display()))?;
    let value: serde_json::Value =
        serde_json::from_str(&raw).map_err(|error| format!("Invalid catalog {path:?}: {error}"))?;
    let object = value
        .as_object()
        .ok_or_else(|| format!("Invalid catalog {path:?}: expected an object"))?;
    let mut values = HashMap::new();
    for (key, value) in object {
        let text = value
            .as_str()
            .ok_or_else(|| format!("Invalid catalog {path:?}: {key:?} is not a string"))?;
        values.insert(key.clone(), text.to_string());
    }
    Ok(Messages { values })
}

#[cfg(test)]
mod tests {
    use super::{load, project_root};

    #[test]
    fn ships_parity_catalogs_with_placeholders() {
        // Runs from the crate directory; walk up to the repository root.
        let root = project_root().expect("repository root");
        let en = load(&root, "en").expect("english catalog");
        let nl = load(&root, "nl").expect("dutch catalog");
        for key in [
            "heading",
            "summary",
            "outcome_line",
            "confirm_word",
            "missing_policy",
        ] {
            assert!(!en.get(key).is_empty());
            assert!(!nl.get(key).is_empty());
        }
        assert_eq!(en.get("confirm_word"), "CONFIRM");
        assert_eq!(nl.get("confirm_word"), "BEVESTIG");
        assert_eq!(
            en.format(
                "summary",
                &[
                    ("id", "x"),
                    ("name", "n"),
                    ("category", "c"),
                    ("state", "s"),
                    ("revision", "1")
                ]
            ),
            "x | n | c | s | revision 1"
        );
    }
}
