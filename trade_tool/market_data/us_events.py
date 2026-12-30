"""What the free source lacks or gives wrongly about US stocks, from ``us_events.csv`` (#257).

``#`` lines, the header ``day,kind,ticker,other,ratio,source,note``, one event a line. ``spin_off``
and ``ticker_change`` have ``other``; those two, ``split`` and ``dividend`` have a ``ratio``.
"""

from __future__ import annotations

import csv
import re
from dataclasses import dataclass
from datetime import date
from pathlib import Path

KINDS = ("spin_off", "split", "wrong_split", "ticker_change", "new_company", "dividend", "failure")
TICKER = re.compile(r"[A-Z0-9][A-Z0-9.\-]*")

_COLUMNS = ["day", "kind", "ticker", "other", "ratio", "source", "note"]
_WITH_OTHER = ("spin_off", "ticker_change")
_WITH_RATIO = ("spin_off", "split", "ticker_change", "dividend")


class EventsError(ValueError):
    """A line of the events file that cannot be true."""


@dataclass(frozen=True)
class Event:
    day: date
    kind: str
    ticker: str
    other: str
    ratio: float | None
    source: str
    note: str


def read(path: Path) -> tuple[Event, ...]:
    """Every event of the file; a line that cannot be true raises :class:`EventsError`."""
    events: list[Event] = []
    header = False
    for number, line in enumerate(Path(path).read_text(encoding="utf-8-sig").splitlines(), 1):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        fields = [field.strip() for field in next(csv.reader([line]))]
        if header:
            events.append(_event(fields, number))
        elif fields == _COLUMNS:
            header = True
        else:
            raise EventsError(f"line {number}: the header must be {','.join(_COLUMNS)}")
    if not header:
        raise EventsError(f"the header {','.join(_COLUMNS)} is missing")
    return tuple(events)


def _event(fields: list[str], number: int) -> Event:
    def cannot(what: str) -> EventsError:
        return EventsError(f"line {number}: {what}")

    if len(fields) != len(_COLUMNS):
        raise cannot(f"{len(fields)} fields, not {len(_COLUMNS)}")
    day, kind, ticker, other, ratio, source, note = fields
    if kind not in KINDS:
        raise cannot(f"unknown kind {kind!r}")
    try:
        on = date.fromisoformat(day)
    except ValueError:
        raise cannot(f"{day!r} is not a day") from None
    if not TICKER.fullmatch(ticker):
        raise cannot(f"{ticker!r} is not a ticker")
    if kind in _WITH_OTHER:
        if not TICKER.fullmatch(other):
            raise cannot(f"{kind} needs the other ticker")
    elif other:
        raise cannot(f"{kind} has no other ticker")
    value = None
    if kind in _WITH_RATIO:
        try:
            value = float(ratio)
        except ValueError:
            value = 0.0
        if not 0 < value < float("inf"):
            raise cannot(f"{kind} needs a ratio above 0")
    elif ratio:
        raise cannot(f"{kind} has no ratio")
    return Event(on, kind, ticker, other, value, source, note)
