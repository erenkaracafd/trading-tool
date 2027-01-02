"""The settings of the panel: whether Borsa Istanbul is asked of Yahoo Finance (DEC-17).
Also where the maintainer's own list is kept, for the page and the daily message, and the
amounts of ``Toplam paran`` that the calculator keeps for the next visit."""

from __future__ import annotations

import json
from pathlib import Path

from trade_tool.panel.positions import _replace

DEFAULT_PATH = Path("storage") / "panel" / "settings.json"
WATCHLIST_PATH = Path("storage") / "panel" / "watchlist.json"
CALCULATOR_PATH = Path("storage") / "panel" / "calculator.json"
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


def load_money(path: Path = CALCULATOR_PATH) -> dict[str, str] | None:
    """The kept amounts of the calculator as they were typed, by their money: none without a
    file, ``None`` when the file cannot be read."""
    try:
        content = json.loads(path.read_bytes().decode("utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError):
        return None
    if (not isinstance(content, dict) or set(content) != {"version", "money"}
            or content["version"] != _VERSION or not isinstance(content["money"], dict)
            or not all(isinstance(typed, str) for typed in content["money"].values())):
        return None
    return content["money"]


def save_money(currency: str, typed: str, path: Path = CALCULATOR_PATH) -> None:
    """Keep *typed* as the amount of *currency*, or none of it when *typed* is empty. A file
    that cannot be read stays as it is (``ValueError``), and one that holds this already is not
    written."""
    kept = load_money(path)
    if kept is None:
        raise ValueError(f"{path} cannot be read and is not overwritten")
    money = {**kept, currency: typed}
    if not typed:
        del money[currency]
    if money == kept:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    content = json.dumps({"version": _VERSION, "money": money}, indent=2) + "\n"
    _replace(path, content.encode("utf-8"))
