//! HTML escaping with Python `html.escape(s, quote=True)` semantics.

/// Escape `&`, `<`, `>`, `"` and `'` exactly like Python's `html.escape`.
pub fn html_escape(value: &str) -> String {
    let mut out = String::with_capacity(value.len());
    for ch in value.chars() {
        match ch {
            '&' => out.push_str("&amp;"),
            '<' => out.push_str("&lt;"),
            '>' => out.push_str("&gt;"),
            '"' => out.push_str("&quot;"),
            '\'' => out.push_str("&#x27;"),
            _ => out.push(ch),
        }
    }
    out
}

#[cfg(test)]
mod tests {
    use super::html_escape;

    #[test]
    fn escapes_markup_and_quotes_like_python() {
        assert_eq!(
            html_escape(r#"<i>Tester</i> & "q" 's'"#),
            "&lt;i&gt;Tester&lt;/i&gt; &amp; &quot;q&quot; &#x27;s&#x27;"
        );
        assert_eq!(html_escape("Review <Workshop>"), "Review &lt;Workshop&gt;");
        assert_eq!(html_escape("plain text"), "plain text");
    }
}
