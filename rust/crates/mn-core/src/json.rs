//! JSON contract helpers: duplicate-key refusal and Python `json.dumps`
//! format parity (`ensure_ascii=False`, default separators `", "` / `": "`).

use serde::Deserialize;

use std::collections::HashSet;

/// Reject duplicate object keys at any depth (Python `unique_keys` hook).
/// serde_json would silently keep the last value.
pub fn check_unique_keys(raw: &str) -> Result<(), String> {
    let mut deserializer = serde_json::Deserializer::from_str(raw);
    Unique::deserialize(&mut deserializer)
        .map(|_| ())
        .map_err(|error| error.to_string())
}

struct Unique;

impl<'de> serde::Deserialize<'de> for Unique {
    fn deserialize<D: serde::Deserializer<'de>>(deserializer: D) -> Result<Self, D::Error> {
        struct Visitor;
        impl<'de> serde::de::Visitor<'de> for Visitor {
            type Value = Unique;

            fn expecting(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
                f.write_str("any JSON value with unique object keys")
            }

            fn visit_map<A: serde::de::MapAccess<'de>>(
                self,
                mut map: A,
            ) -> Result<Unique, A::Error> {
                let mut seen = HashSet::new();
                while let Some(key) = map.next_key::<String>()? {
                    if !seen.insert(key.clone()) {
                        return Err(serde::de::Error::custom(format!("duplicate key: {key}")));
                    }
                    map.next_value::<Unique>()?;
                }
                Ok(Unique)
            }

            fn visit_seq<A: serde::de::SeqAccess<'de>>(
                self,
                mut seq: A,
            ) -> Result<Unique, A::Error> {
                while seq.next_element::<Unique>()?.is_some() {}
                Ok(Unique)
            }

            fn visit_bool<E>(self, _: bool) -> Result<Unique, E> {
                Ok(Unique)
            }
            fn visit_i64<E>(self, _: i64) -> Result<Unique, E> {
                Ok(Unique)
            }
            fn visit_u64<E>(self, _: u64) -> Result<Unique, E> {
                Ok(Unique)
            }
            fn visit_f64<E>(self, _: f64) -> Result<Unique, E> {
                Ok(Unique)
            }
            fn visit_str<E>(self, _: &str) -> Result<Unique, E> {
                Ok(Unique)
            }
            fn visit_unit<E>(self) -> Result<Unique, E> {
                Ok(Unique)
            }
        }
        deserializer.deserialize_any(Visitor)
    }
}

/// Escape one JSON string exactly like Python `json.dumps(ensure_ascii=False)`.
pub fn dumps_string(value: &str) -> String {
    // serde_json escapes quotes, backslash and control characters with the
    // same short forms and lowercase \u00xx as Python; non-ASCII stays raw.
    serde_json::to_string(value).expect("string serialization cannot fail")
}

/// Escape one JSON string exactly like Python `json.dumps` with the default
/// `ensure_ascii=True`: non-ASCII becomes lowercase `\uXXXX` (surrogate
/// pairs for astral characters). Used for the catalog token payload, which
/// Python encodes to ASCII before the HMAC.
pub fn dumps_string_ascii(value: &str) -> String {
    let mut out = String::with_capacity(value.len() + 2);
    out.push('"');
    for ch in value.chars() {
        match ch {
            '"' => out.push_str("\\\""),
            '\\' => out.push_str("\\\\"),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            '\t' => out.push_str("\\t"),
            '\u{8}' => out.push_str("\\b"),
            '\u{c}' => out.push_str("\\f"),
            c if (c as u32) < 0x20 => out.push_str(&format!("\\u{:04x}", c as u32)),
            c if c.is_ascii() => out.push(c),
            c if (c as u32) <= 0xffff => out.push_str(&format!("\\u{:04x}", c as u32)),
            c => {
                let value = c as u32 - 0x10000;
                out.push_str(&format!(
                    "\\u{:04x}\\u{:04x}",
                    0xd800 + (value >> 10),
                    0xdc00 + (value & 0x3ff)
                ));
            }
        }
    }
    out.push('"');
    out
}

/// Serialize records (ordered string fields) as a Python-style JSON array:
/// `[{"a": "1", "b": "2"}, {"a": "3", "b": "4"}]`; empty input gives `[]`.
pub fn dumps_records(records: &[Vec<(String, String)>]) -> String {
    let mut out = String::from("[");
    for (index, record) in records.iter().enumerate() {
        if index > 0 {
            out.push_str(", ");
        }
        out.push('{');
        for (field, (key, value)) in record.iter().enumerate() {
            if field > 0 {
                out.push_str(", ");
            }
            out.push_str(&dumps_string(key));
            out.push_str(": ");
            out.push_str(&dumps_string(value));
        }
        out.push('}');
    }
    out.push(']');
    out
}

/// Serialize any JSON value with Python `json.dumps(value)` formatting:
/// default separators `", "` / `": "`, compact (no newlines). The resource
/// API fixtures compare these exact bytes. Non-ASCII stays UTF-8 (the
/// resource API projects only ASCII, matching Python `ensure_ascii=True`).
pub fn dumps(value: &serde_json::Value) -> String {
    let mut out = String::new();
    write_compact(value, &mut out);
    out
}

fn write_compact(value: &serde_json::Value, out: &mut String) {
    match value {
        serde_json::Value::Null => out.push_str("null"),
        serde_json::Value::Bool(true) => out.push_str("true"),
        serde_json::Value::Bool(false) => out.push_str("false"),
        serde_json::Value::Number(number) => out.push_str(&number.to_string()),
        serde_json::Value::String(text) => out.push_str(&dumps_string(text)),
        serde_json::Value::Array(items) => {
            out.push('[');
            for (index, item) in items.iter().enumerate() {
                if index > 0 {
                    out.push_str(", ");
                }
                write_compact(item, out);
            }
            out.push(']');
        }
        serde_json::Value::Object(fields) => {
            out.push('{');
            for (index, (key, item)) in fields.iter().enumerate() {
                if index > 0 {
                    out.push_str(", ");
                }
                out.push_str(&dumps_string(key));
                out.push_str(": ");
                write_compact(item, out);
            }
            out.push('}');
        }
    }
}

/// Serialize with Python `json.dump(value, indent=2, ensure_ascii=False)`
/// formatting, as written by `snapshot.write_snapshot`. Two-space indent,
/// `": "` key separator, `","` line-broken item separator; empty containers
/// stay `[]` / `{}`. The caller appends the trailing newline.
pub fn dumps_indent2(value: &serde_json::Value) -> String {
    let mut out = String::new();
    write_indent(value, 0, &mut out);
    out
}

fn write_indent(value: &serde_json::Value, depth: usize, out: &mut String) {
    let pad = "  ".repeat(depth);
    let inner = "  ".repeat(depth + 1);
    match value {
        serde_json::Value::Array(items) if !items.is_empty() => {
            out.push_str("[\n");
            for (index, item) in items.iter().enumerate() {
                if index > 0 {
                    out.push_str(",\n");
                }
                out.push_str(&inner);
                write_indent(item, depth + 1, out);
            }
            out.push('\n');
            out.push_str(&pad);
            out.push(']');
        }
        serde_json::Value::Object(fields) if !fields.is_empty() => {
            out.push_str("{\n");
            for (index, (key, item)) in fields.iter().enumerate() {
                if index > 0 {
                    out.push_str(",\n");
                }
                out.push_str(&inner);
                out.push_str(&dumps_string(key));
                out.push_str(": ");
                write_indent(item, depth + 1, out);
            }
            out.push('\n');
            out.push_str(&pad);
            out.push('}');
        }
        other => write_compact(other, out),
    }
}

#[cfg(test)]
mod tests {
    use super::{check_unique_keys, dumps, dumps_indent2, dumps_records, dumps_string};

    #[test]
    fn duplicate_keys_are_refused_at_any_depth() {
        assert!(check_unique_keys(r#"{"a": 1, "a": 2}"#).is_err());
        assert!(check_unique_keys(r#"{"a": {"b": 1, "b": 2}}"#).is_err());
        assert!(check_unique_keys(r#"[{"a": 1}, {"a": 1}]"#).is_ok());
        assert!(check_unique_keys(r#"{"a": 1}"#).is_ok());
    }

    #[test]
    fn records_use_python_default_separators_and_field_order() {
        let records = vec![
            vec![
                ("time".to_string(), "2026-03-01T12:00:00Z".to_string()),
                ("actor".to_string(), "Owner".to_string()),
            ],
            vec![
                ("time".to_string(), "2026-03-02T12:00:00Z".to_string()),
                ("actor".to_string(), "Two".to_string()),
            ],
        ];
        assert_eq!(
            dumps_records(&records),
            r#"[{"time": "2026-03-01T12:00:00Z", "actor": "Owner"}, {"time": "2026-03-02T12:00:00Z", "actor": "Two"}]"#
        );
        assert_eq!(dumps_records(&[]), "[]");
    }

    #[test]
    fn dumps_uses_python_default_separators() {
        let value: serde_json::Value = serde_json::from_str(
            r#"{"state": "available", "resources": [{"id": "a", "kind": "service"}], "n": 0, "f": 1.5, "e": [], "o": {}}"#,
        )
        .unwrap();
        assert_eq!(
            dumps(&value),
            r#"{"state": "available", "resources": [{"id": "a", "kind": "service"}], "n": 0, "f": 1.5, "e": [], "o": {}}"#
        );
    }

    #[test]
    fn dumps_indent2_matches_python_snapshot_format() {
        let value: serde_json::Value = serde_json::from_str(
            r#"[{"time": "2026-03-01T12:00:00Z", "actor": "A", "action": "catalog.open:x", "outcome": "success"}]"#,
        )
        .unwrap();
        assert_eq!(
            dumps_indent2(&value),
            "[\n  {\n    \"time\": \"2026-03-01T12:00:00Z\",\n    \"actor\": \"A\",\n    \"action\": \"catalog.open:x\",\n    \"outcome\": \"success\"\n  }\n]"
        );
        let empty: serde_json::Value = serde_json::from_str("[]").unwrap();
        assert_eq!(dumps_indent2(&empty), "[]");
    }

    #[test]
    fn string_escaping_matches_python() {
        assert_eq!(dumps_string("a\"b\\c\nd\te"), "\"a\\\"b\\\\c\\nd\\te\"");
        assert_eq!(dumps_string("café · 日本語"), "\"café · 日本語\"");
        assert_eq!(dumps_string("\u{1}"), "\"\\u0001\"");
    }
}
