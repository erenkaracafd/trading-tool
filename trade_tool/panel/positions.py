"""The purchases that the maintainer enters by hand, and their file (DEC-17).

The file is the only copy of these entries.  So it is never written in place: a new version goes to
a temporary file beside it and is then moved onto it, after the version before it was kept the same
way as ``positions.previous.json``.  A file that cannot be read is left as it is.
"""

from __future__ import annotations

import json
import os
import tempfile
from dataclasses import asdict, dataclass, replace
from datetime import date
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

from trade_tool.instruments import instrument_from_canonical_id

DEFAULT_PATH = Path("storage") / "panel" / "positions.json"
_VERSION = 1
# How each field is read back from its text; the other fields are text themselves.
_FROM_TEXT = {"quantity": Decimal, "price": Decimal, "day": date.fromisoformat,
              "stop": Decimal, "sold_price": Decimal, "sold_day": date.fromisoformat}


class PositionFileError(Exception):
    """The file of the positions cannot be read or written; its entries are as they were."""


class MoreThanHeld(ValueError):
    """A sale of more than the file holds of a purchase."""

    def __init__(self, held: Decimal) -> None:
        super().__init__(f"only {held} are held")
        self.held = held


@dataclass(frozen=True)
class Position:
    """One purchase, and its sale once it is sold.

    ``price`` and ``sold_price`` are for one unit, in the money of the instrument's market.  The
    stop may lie above the price: a stop can be raised.
    """

    id: str
    instrument: str  # canonical ID, such as EQUITY:XIST:THYAO
    quantity: Decimal
    price: Decimal
    day: date
    stop: Decimal | None = None
    sold_price: Decimal | None = None
    sold_day: date | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.id, str) or not self.id:
            raise ValueError("id has to be a non-empty string")
        instrument_from_canonical_id(self.instrument)  # refuses with ValueError
        for name in ("quantity", "price", "stop", "sold_price"):
            amount = getattr(self, name)
            if amount is None and name in ("stop", "sold_price"):
                continue
            if not (isinstance(amount, Decimal) and amount.is_finite() and amount > 0):
                raise ValueError(f"{name} has to be a finite Decimal above 0, got {amount!r}")
        if type(self.day) is not date or type(self.sold_day) not in (date, type(None)):
            raise ValueError("day and sold_day have to be dates")
        if (self.sold_price is None) != (self.sold_day is None):
            raise ValueError("a sale needs both its price and its day")
        if self.sold_day is not None and self.sold_day < self.day:
            raise ValueError("a sale cannot be before its purchase")


def _object(pairs: list) -> dict:
    """A JSON object; a key that stands twice is refused, because one value would be lost."""
    found = dict(pairs)
    if len(found) != len(pairs):
        raise ValueError("a key stands twice")
    return found


def _from_text(entry: dict) -> Position:
    if not all(text is None or isinstance(text, str) for text in entry.values()):
        raise ValueError("every value is text or null")
    return Position(**{name: text if text is None else _FROM_TEXT.get(name, str)(text)
                       for name, text in entry.items()})


def _replace(path: Path, data: bytes) -> None:
    """Put *data* at *path* in one step: *path* holds the old or the new content, never a part."""
    handle, temporary = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}-", suffix=".tmp")
    try:
        with os.fdopen(handle, "wb") as file:
            file.write(data)
            file.flush()
            os.fsync(file.fileno())
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)  # nothing to remove after a move


class PositionFile:
    """The positions in one JSON file, which is read again before each change."""

    def __init__(self, path: str | Path = DEFAULT_PATH) -> None:
        self._path = Path(path)
        if self._path.name.lower() == "trades.json":
            raise ValueError("the positions never go into trades.json, the paper ledger")
        self._previous = self._path.with_name(f"{self._path.stem}.previous{self._path.suffix}")

    def load(self) -> list[Position]:
        """The positions in the order in which they were entered; none without a file."""
        return self._read()[1]

    def add(
        self, *, instrument: str, quantity: Decimal, price: Decimal, day: date,
        stop: Decimal | None = None, sold_price: Decimal | None = None,
        sold_day: date | None = None,
    ) -> Position:
        """Enter a purchase and return it with its new ``id``."""
        added = Position(uuid4().hex, instrument, quantity, price, day, stop, sold_price, sold_day)
        before, positions = self._read()
        self._write(before, [*positions, added])
        return added

    def replace(self, position: Position) -> None:
        """Put *position* in the place of the one with its ``id``."""
        before, positions = self._read()
        ids = [old.id for old in positions]
        if position.id not in ids:
            raise ValueError(f"no position has the id {position.id!r}")
        positions[ids.index(position.id)] = position
        self._write(before, positions)

    def sell(self, id: str, quantity: Decimal, price: Decimal, day: date) -> None:
        """Sell all of the open purchase with this ``id``, or a part of it.

        A part becomes a purchase of its own, with the sale and a new ``id``, right before the
        rest.  The file is written once, so that no half of a sale can be left.
        """
        before, positions = self._read()
        opened = [old.id if old.sold_day is None else None for old in positions]
        if id not in opened:
            raise ValueError(f"no open position has the id {id!r}")
        at = opened.index(id)
        held = positions[at]
        if quantity > held.quantity:
            raise MoreThanHeld(held.quantity)
        sold = replace(held, sold_price=price, sold_day=day)
        if quantity == held.quantity:
            positions[at] = sold
        else:
            positions[at:at + 1] = [
                replace(sold, id=uuid4().hex, quantity=quantity),
                replace(held, quantity=held.quantity - quantity),
            ]
        self._write(before, positions)

    def remove(self, id: str) -> None:
        """Take out the position with this ``id``."""
        before, positions = self._read()
        kept = [old for old in positions if old.id != id]
        if len(kept) == len(positions):
            raise ValueError(f"no position has the id {id!r}")
        self._write(before, kept)

    def _read(self) -> tuple[bytes | None, list[Position]]:
        """The bytes of the file and its positions; ``None`` and none without a file."""
        try:
            raw = self._path.read_bytes()
        except FileNotFoundError:
            return None, []
        except OSError as error:
            raise PositionFileError(f"{self._path} cannot be read: {error}") from error
        try:
            content = json.loads(raw.decode("utf-8"), object_pairs_hook=_object)
            if (set(content) != {"version", "positions"} or content["version"] != _VERSION
                    or not isinstance(content["positions"], list)):
                raise ValueError("another form or version")
            positions = [_from_text(entry) for entry in content["positions"]]
            if len({position.id for position in positions}) != len(positions):
                raise ValueError("an id stands twice")
        except (ArithmeticError, AttributeError, KeyError, TypeError, ValueError) as error:
            raise PositionFileError(f"{self._path} cannot be read: {error!r}") from error
        return raw, positions

    def _write(self, before: bytes | None, positions: list[Position]) -> None:
        """Write *positions*, after keeping *before*, the content that they replace."""
        entries = [
            {name: None if value is None else str(value) for name, value in asdict(each).items()}
            for each in positions
        ]
        text = json.dumps({"version": _VERSION, "positions": entries}, indent=2) + "\n"
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            if before is not None:
                _replace(self._previous, before)
            _replace(self._path, text.encode("utf-8"))
        except OSError as error:
            raise PositionFileError(f"{self._path} cannot be written: {error}") from error
