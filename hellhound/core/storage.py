"""Private, atomic writes for local state and user exports."""

import json
import os
from pathlib import Path
import tempfile


def write_private(path, content, *, replace=True):
    path = Path(path).expanduser()
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as tmp:
        try:
            tmp.write(content)
            tmp.flush()
            os.fsync(tmp.fileno())
            if replace:
                os.replace(tmp.name, path)
            else:
                os.link(tmp.name, path)
        finally:
            Path(tmp.name).unlink(missing_ok=True)


def save_json(path, data):
    write_private(path, json.dumps(data, ensure_ascii=False, indent=2) + "\n")
