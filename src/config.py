"""Environment and TOML configuration loaders using Python stdlib only."""

from __future__ import annotations

import os
import tomllib
from pathlib import Path
from typing import Any


def load_dotenv(env_path: Path) -> None:
    """Load key-value pairs from a .env file without overriding existing env vars."""
    if not env_path.is_file():
        return
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export ") :].strip()
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if not key:
            continue
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ('"', "'"):
            value = value[1:-1]
        os.environ.setdefault(key, value)


def load_movie_config(path: Path) -> dict[str, Any]:
    """Load movie monitoring configuration from TOML."""
    with path.open("rb") as fh:
        return tomllib.load(fh)


def load_cinemas_config(path: Path) -> list[dict[str, Any]]:
    """Load curated auditorium list from TOML."""
    with path.open("rb") as fh:
        data = tomllib.load(fh)
    cinemas = data.get("cinemas", [])
    if not isinstance(cinemas, list):
        raise ValueError(f"Expected [[cinemas]] array in {path}")
    return cinemas
