"""Loads the single tuning config file (data/config.toml)."""

from __future__ import annotations

import tomllib
from functools import lru_cache
from pathlib import Path
from typing import Any

DATA_DIR = Path(__file__).parent / "data"
DEFAULT_CONFIG_PATH = DATA_DIR / "config.toml"


def load_config(path: Path | str | None = None) -> dict[str, Any]:
    """Read a config file. Pass a path to use an alternate tuning file."""
    with open(path or DEFAULT_CONFIG_PATH, "rb") as fh:
        return tomllib.load(fh)


@lru_cache(maxsize=1)
def default_config() -> dict[str, Any]:
    return load_config()
