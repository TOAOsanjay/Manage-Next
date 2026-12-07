"""First-party messages. Never substitute English for a missing Dutch entry."""
import json
import os
from pathlib import Path
import sys

LANGUAGE = 'nl' if os.environ.get('MANAGE_NEXT_LANG') == 'nl' else 'en'
CATALOG = json.loads((Path(__file__).parent / 'locales/messages.json').read_text())


def message(key, **fields):
    text = CATALOG[key][LANGUAGE]
    return text.format(**fields) if fields else text


if __name__ == '__main__':
    if sys.argv[1] == '--json':
        print(json.dumps({key: pair[LANGUAGE] for key, pair in CATALOG.items()}))
    else:
        print(message(sys.argv[1], **dict(field.split('=', 1) for field in sys.argv[2:])))
