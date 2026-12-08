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

#[cfg(test)]
mod tests {
    use super::{check_unique_keys, dumps_records, dumps_string};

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
    fn string_escaping_matches_python() {
        assert_eq!(dumps_string("a\"b\\c\nd\te"), "\"a\\\"b\\\\c\\nd\\te\"");
        assert_eq!(dumps_string("café · 日本語"), "\"café · 日本語\"");
        assert_eq!(dumps_string("\u{1}"), "\"\\u0001\"");
    }
}
