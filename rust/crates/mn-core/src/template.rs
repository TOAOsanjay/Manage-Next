//! `string.Template.substitute` semantics (delimiter `$`).
//!
//! `$$` is a literal dollar, `$name` and `${name}` substitute from the
//! mapping. A valid placeholder missing from the mapping is an error
//! (Python `KeyError`); any other dollar sequence is invalid (Python
//! `ValueError`). No template engine: the contract templates only use
//! this exact grammar.

use std::collections::HashMap;

#[derive(Debug, PartialEq, Eq)]
pub enum TemplateError {
    /// A valid placeholder has no value in the mapping.
    MissingKey(String),
    /// A dollar sequence is not `$$`, `$name` or `${name}`.
    InvalidPlaceholder(usize),
}

fn is_id_start(ch: char) -> bool {
    ch == '_' || ch.is_ascii_alphabetic()
}

fn is_id_continue(ch: char) -> bool {
    ch == '_' || ch.is_ascii_alphanumeric()
}

/// Substitute every placeholder in `template` from `values`.
pub fn substitute(
    template: &str,
    values: &HashMap<String, String>,
) -> Result<String, TemplateError> {
    let chars: Vec<char> = template.chars().collect();
    let mut out = String::with_capacity(template.len());
    let mut i = 0;
    while i < chars.len() {
        if chars[i] != '$' {
            out.push(chars[i]);
            i += 1;
            continue;
        }
        let dollar = i;
        i += 1;
        if i < chars.len() && chars[i] == '$' {
            out.push('$');
            i += 1;
            continue;
        }
        let braced = i < chars.len() && chars[i] == '{';
        if braced {
            i += 1;
        }
        let start = i;
        if i < chars.len() && is_id_start(chars[i]) {
            i += 1;
            while i < chars.len() && is_id_continue(chars[i]) {
                i += 1;
            }
        }
        let name: String = chars[start..i].iter().collect();
        let valid = !name.is_empty() && (!braced || (i < chars.len() && chars[i] == '}'));
        if !valid {
            return Err(TemplateError::InvalidPlaceholder(dollar));
        }
        if braced {
            i += 1;
        }
        match values.get(&name) {
            Some(value) => out.push_str(value),
            None => return Err(TemplateError::MissingKey(name)),
        }
    }
    Ok(out)
}

#[cfg(test)]
mod tests {
    use super::{substitute, TemplateError};
    use std::collections::HashMap;

    fn values(pairs: &[(&str, &str)]) -> HashMap<String, String> {
        pairs
            .iter()
            .map(|(k, v)| (k.to_string(), v.to_string()))
            .collect()
    }

    #[test]
    fn substitutes_named_and_braced_placeholders() {
        let template = "<html lang=\"$lang\">$title · ${name}</html>";
        let result = substitute(
            template,
            &values(&[("lang", "en"), ("title", "Audit log"), ("name", "Workshop")]),
        )
        .unwrap();
        assert_eq!(result, "<html lang=\"en\">Audit log · Workshop</html>");
    }

    #[test]
    fn double_dollar_is_literal() {
        assert_eq!(substitute("cost: $$5", &values(&[])).unwrap(), "cost: $5");
    }

    #[test]
    fn missing_key_is_an_error() {
        assert_eq!(
            substitute("$missing", &values(&[])),
            Err(TemplateError::MissingKey("missing".into()))
        );
    }

    #[test]
    fn invalid_dollar_sequences_are_errors() {
        assert_eq!(
            substitute("$1", &values(&[])),
            Err(TemplateError::InvalidPlaceholder(0))
        );
        assert_eq!(
            substitute("${1}", &values(&[])),
            Err(TemplateError::InvalidPlaceholder(0))
        );
        assert_eq!(
            substitute("x $", &values(&[])),
            Err(TemplateError::InvalidPlaceholder(2))
        );
    }
}
