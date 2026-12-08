//! Python `json.dump(events, file, indent=2)` byte parity for the journal:
//! two-space indent, `": "` key separators, `",\n"` item separators,
//! `ensure_ascii=True` string escaping, and `[]` for an empty array. The
//! trailing newline is appended by the writer.

/// Escape one string value exactly like Python's `json.dumps` with
/// `ensure_ascii=True`: short escapes for the common control characters,
/// lowercase `\uXXXX` for the rest of the BMP, and surrogate pairs for
/// astral characters.
pub fn dumps_string(value: &str, out: &mut String) {
    out.push('"');
    for c in value.chars() {
        match c {
            '"' => out.push_str("\\\""),
            '\\' => out.push_str("\\\\"),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            '\t' => out.push_str("\\t"),
            '\u{8}' => out.push_str("\\b"),
            '\u{c}' => out.push_str("\\f"),
            c => {
                let code = c as u32;
                if code < 0x20 {
                    push_escape(out, code);
                } else if code < 0x7f {
                    out.push(c);
                } else if code <= 0xffff {
                    push_escape(out, code);
                } else {
                    let value = code - 0x1_0000;
                    push_escape(out, 0xd800 + (value >> 10));
                    push_escape(out, 0xdc00 + (value & 0x3ff));
                }
            }
        }
    }
    out.push('"');
}

fn push_escape(out: &mut String, code: u32) {
    out.push_str("\\u");
    for shift in (0..4).rev() {
        let digit = ((code >> (shift * 4)) & 0xf) as u8;
        out.push(char::from_digit(u32::from(digit), 16).expect("hex digit"));
    }
}

/// Dump an array of flat string-valued objects with Python `indent=2`
/// formatting. Field order is the map insertion order (`preserve_order`).
pub fn dump_events(
    events: &[serde_json::Map<String, serde_json::Value>],
) -> Result<String, String> {
    if events.is_empty() {
        return Ok("[]".to_string());
    }
    let mut out = String::from("[\n");
    for (index, event) in events.iter().enumerate() {
        if index > 0 {
            out.push_str(",\n");
        }
        out.push_str("  {\n");
        for (field, (key, value)) in event.iter().enumerate() {
            if field > 0 {
                out.push_str(",\n");
            }
            let Some(text) = value.as_str() else {
                return Err(format!("journal field {key} is not a string"));
            };
            out.push_str("    ");
            dumps_string(key, &mut out);
            out.push_str(": ");
            dumps_string(text, &mut out);
        }
        out.push_str("\n  }");
    }
    out.push_str("\n]");
    Ok(out)
}

/// Dump a single flat string-valued object with Python `indent=2`
/// formatting (the client credential and finalization receipt files).
pub fn dump_object(fields: &[(String, String)]) -> String {
    let mut out = String::from("{\n");
    for (index, (key, value)) in fields.iter().enumerate() {
        if index > 0 {
            out.push_str(",\n");
        }
        out.push_str("  ");
        dumps_string(key, &mut out);
        out.push_str(": ");
        dumps_string(value, &mut out);
    }
    out.push_str("\n}");
    out
}

#[cfg(test)]
mod tests {
    use super::{dump_events, dump_object, dumps_string};

    fn object(pairs: &[(&str, &str)]) -> serde_json::Map<String, serde_json::Value> {
        let mut map = serde_json::Map::new();
        for (key, value) in pairs {
            map.insert(
                (*key).to_string(),
                serde_json::Value::String((*value).to_string()),
            );
        }
        map
    }

    #[test]
    fn escaping_matches_python_ensure_ascii() {
        // Verified against: python3 -c 'import json; print(json.dumps(...))'
        let cases = [
            ("plain", "\"plain\""),
            ("a\"b\\c", "\"a\\\"b\\\\c\""),
            ("line\nbreak\ttab", "\"line\\nbreak\\ttab\""),
            ("café", "\"caf\\u00e9\""),
            ("日本語", "\"\\u65e5\\u672c\\u8a9e\""),
            ("\u{1}bell", "\"\\u0001bell\""),
            ("emoji \u{1f600}", "\"emoji \\ud83d\\ude00\""),
        ];
        for (value, expected) in cases {
            let mut out = String::new();
            dumps_string(value, &mut out);
            assert_eq!(out, expected, "value {value:?}");
        }
    }

    #[test]
    fn dump_matches_python_indent_two() {
        assert_eq!(dump_events(&[]).unwrap(), "[]");
        let events = vec![
            object(&[
                ("actor", "lead"),
                ("action", "verification.subject.registered"),
            ]),
            object(&[("actor", "ada"), ("subject", "ada-v")]),
        ];
        let expected = "[\n  {\n    \"actor\": \"lead\",\n    \"action\": \"verification.subject.registered\"\n  },\n  {\n    \"actor\": \"ada\",\n    \"subject\": \"ada-v\"\n  }\n]";
        assert_eq!(dump_events(&events).unwrap(), expected);
    }

    #[test]
    fn dump_object_matches_python_indent_two() {
        let fields = vec![
            ("client".to_string(), "client-a".to_string()),
            ("token".to_string(), "café".to_string()),
        ];
        assert_eq!(
            dump_object(&fields),
            "{\n  \"client\": \"client-a\",\n  \"token\": \"caf\\u00e9\"\n}"
        );
    }
}
