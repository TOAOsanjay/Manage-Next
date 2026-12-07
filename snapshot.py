"""Local JSON snapshot persistence for solution-owned files."""

import json
from pathlib import Path
from tempfile import NamedTemporaryFile


def write_snapshot(path, value):
    with NamedTemporaryFile(mode='w', encoding='utf-8', dir=path.parent, delete=False) as file:
        temporary = Path(file.name)
        try:
            json.dump(value, file, ensure_ascii=False, indent=2)
            file.write('\n')
            file.close()
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)
