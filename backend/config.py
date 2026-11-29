import os
from pathlib import Path


ENV_FILES = (
    Path(__file__).with_name(".env"),
    Path(__file__).resolve().parent.parent / ".env",
)

_loaded = False


def load_env_file(paths=None):
    global _loaded

    if paths is None:
        if _loaded:
            return
        paths = ENV_FILES
        _loaded = True

    for path in paths:
        path = Path(path)
        if not path.is_file():
            continue
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except OSError:
            continue
        for raw in lines:
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            key = key.strip()
            if not key or key in os.environ:
                continue
            os.environ[key] = value.strip().strip('"').strip("'")
