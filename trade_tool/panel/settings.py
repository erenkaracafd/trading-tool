"""The settings of the panel: whether Borsa Istanbul is asked of Yahoo Finance (DEC-17).
Also where the maintainer's own list is kept, for the page and the daily message."""

from __future__ import annotations

import json
from pathlib import Path

from trade_tool.panel.positions import _replace

DEFAULT_PATH = Path("storage") / "panel" / "settings.json"
WATCHLIST_PATH = Path("storage") / "panel" / "watchlist.json"
_VERSION = 1


def load_yahoo(path: Path = DEFAULT_PATH) -> bool | None:
    """The choice for Yahoo: off without a file, ``None`` when the file cannot be read."""
    try:
        content = json.loads(path.read_bytes().decode("utf-8"))
    except FileNotFoundError:
        return False
    except (OSError, ValueError):
        return None
    if not isinstance(content, dict) or set(content) != {"version", "yahoo_finance"}:
        return None
    choice = content["yahoo_finance"]
    return choice if content["version"] == _VERSION and isinstance(choice, bool) else None


def save_yahoo(on: bool, path: Path = DEFAULT_PATH) -> None:
    """Write the choice; a file that cannot be read stays as it is (``ValueError``)."""
    if load_yahoo(path) is None:
        raise ValueError(f"{path} cannot be read and is not overwritten")
    path.parent.mkdir(parents=True, exist_ok=True)
    content = json.dumps({"version": _VERSION, "yahoo_finance": on}, indent=2) + "\n"
    _replace(path, content.encode("utf-8"))
