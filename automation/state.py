"""Small JSON record of what the local automation did. Lives outside the repository."""
from __future__ import annotations

from .common import STATE, read_json, write_json

FILE = STATE / "state.json"


def load() -> dict:
    return read_json(FILE, {})


def update(**changes) -> None:
    write_json(FILE, {**load(), **changes})
