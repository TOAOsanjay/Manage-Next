"""Validate complete English and Dutch copy for local publication workflows."""

LANGUAGES = ("en", "nl")


def bilingual_copy(data):
    if not isinstance(data, dict) or data.keys() != set(LANGUAGES):
        raise ValueError("Expected two translations")
    for text in data.values():
        if not isinstance(text, dict) or text.keys() != {"title", "body"}:
            raise ValueError("Expected title and body")
        for field, limit in (("title", 120), ("body", 4000)):
            value = text[field]
            if (not isinstance(value, str) or not value.strip() or len(value) > limit
                    or not all(char.isprintable() or (field == "body" and char == "\n") for char in value)):
                raise ValueError("Invalid publication text")
    return data
