//! Python `str.format(**kwargs)` for the catalog's named placeholders.
//!
//! Catalog messages use `{name}` placeholders only; `{{` and `}}` are
//! literal braces. A missing or malformed placeholder is an error, matching
//! Python's `KeyError`/`ValueError` behavior.

use std::collections::HashMap;

#[derive(Debug, PartialEq, Eq)]
pub enum FormatError {
    MissingKey(String),
    InvalidPlaceholder(usize),
}

/// Format `template` with named string values.
pub fn format(template: &str, values: &HashMap<String, String>) -> Result<String, FormatError> {
    let chars: Vec<char> = template.chars().collect();
    let mut out = String::with_capacity(template.len());
    let mut i = 0;
    while i < chars.len() {
        match chars[i] {
            '{' => {
                if i + 1 < chars.len() && chars[i + 1] == '{' {
                    out.push('{');
                    i += 2;
                    continue;
                }
                let start = i;
                i += 1;
                let name_start = i;
                while i < chars.len() && chars[i] != '}' {
                    i += 1;
                }
                if i >= chars.len() {
                    return Err(FormatError::InvalidPlaceholder(start));
                }
                let name: String = chars[name_start..i].iter().collect();
                i += 1;
                if name.is_empty() || !name.chars().all(|c| c == '_' || c.is_ascii_alphanumeric()) {
                    return Err(FormatError::InvalidPlaceholder(start));
                }
                match values.get(&name) {
                    Some(value) => out.push_str(value),
                    None => return Err(FormatError::MissingKey(name)),
                }
            }
            '}' => {
                if i + 1 < chars.len() && chars[i + 1] == '}' {
                    out.push('}');
                    i += 2;
                    continue;
                }
                return Err(FormatError::InvalidPlaceholder(i));
            }
            ch => {
                out.push(ch);
                i += 1;
            }
        }
    }
    Ok(out)
}

/// Format with inline named pairs (convenience over [`format`]).
pub fn format_with(template: &str, pairs: &[(&str, &str)]) -> Result<String, FormatError> {
    let values: HashMap<String, String> = pairs
        .iter()
        .map(|(key, value)| (key.to_string(), value.to_string()))
        .collect();
    format(template, &values)
}

#[cfg(test)]
mod tests {
    use super::{format, FormatError};
    use std::collections::HashMap;

    fn values(pairs: &[(&str, &str)]) -> HashMap<String, String> {
        pairs
            .iter()
            .map(|(k, v)| (k.to_string(), v.to_string()))
            .collect()
    }

    #[test]
    fn formats_named_placeholders() {
        let result = format(
            "Exact snapshot count: {total} (failed: {failed}; succeeded: {success}).",
            &values(&[("total", "24"), ("failed", "24"), ("success", "0")]),
        )
        .unwrap();
        assert_eq!(
            result,
            "Exact snapshot count: 24 (failed: 24; succeeded: 0)."
        );
    }

    #[test]
    fn escaped_braces_stay_literal() {
        assert_eq!(format("{{x}}", &values(&[])).unwrap(), "{x}");
    }

    #[test]
    fn missing_key_is_an_error() {
        assert_eq!(
            format("{url}", &values(&[])),
            Err(FormatError::MissingKey("url".into()))
        );
    }
}
