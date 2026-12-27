"""Which days Borsa Istanbul was closed or open for half a day.

The days are data: ``calendars/xist.csv`` lists each weekday that differed from a normal
session, with its source. A year that the file does not cover is unknown, never guessed.
The file is checked as a whole when it is read. Nothing in the app uses this module yet.
"""

from __future__ import annotations

import csv
from datetime import date, datetime
from functools import cache
from pathlib import Path

_FILES = {"XIST": Path(__file__).parent / "calendars" / "xist.csv"}
_HEADER = ["date", "kind", "name", "source"]
_KINDS = ("closed", "half")

# A year is complete when it lists every fixed holiday of Law 2429 that falls on a
# weekday (15 July since 2017, Law 6752) and days of both religious feasts, not only
# their eves, which are named "Eve of ...".
_FIXED = ((1, 1), (4, 23), (5, 1), (5, 19), (7, 15), (8, 30), (10, 28), (10, 29))
_FEASTS = ("Ramadan Feast", "Eid Al-Adha")


class CalendarError(ValueError):
    """A calendar file that cannot be trusted."""


def _row(row: list[str]) -> tuple[date, str, str]:
    if len(row) != len(_HEADER):
        raise ValueError(f"expected {len(_HEADER)} columns, found {len(row)}")
    text, kind, name, source = row
    day = date.fromisoformat(text)
    if day.isoformat() != text:
        raise ValueError(f"{text!r} is not a date like 2024-01-31")
    if day.weekday() >= 5:
        raise ValueError(f"{day} is a weekend")
    if kind not in _KINDS:
        raise ValueError(f"unknown kind {kind!r}")
    if not name.strip() or not source.strip():
        raise ValueError("a name and a source are required")
    return day, kind, name


def read_calendar(path: Path) -> dict[date, str]:
    """The listed weekdays of a calendar file, day to kind, after every check."""
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise CalendarError(f"{path}: cannot be read: {exc}") from exc
    lines = [(number, line) for number, line in enumerate(text.splitlines(), 1)
             if not line.startswith("#")]
    if not lines or next(csv.reader([lines[0][1]]), []) != _HEADER:
        raise CalendarError(f"{path}: the first row must be {','.join(_HEADER)}")

    days: dict[date, str] = {}
    names: dict[int, list[str]] = {}  # per year: the name of each listed day
    for number, line in lines[1:]:
        try:
            day, kind, name = _row(next(csv.reader([line]), []))
            if day in days:
                raise ValueError(f"{day} is there twice")
        except ValueError as exc:
            raise CalendarError(f"{path}, line {number}: {exc}") from exc
        days[day] = kind
        names.setdefault(day.year, []).append(name)

    for year, listed in names.items():
        fixed = [date(year, month, number) for month, number in _FIXED
                 if month != 7 or year >= 2017]
        missing = [str(day) for day in fixed if day.weekday() < 5 and day not in days]
        missing += [feast for feast in _FEASTS
                    if not any(name.startswith(feast) for name in listed)]
        if missing:
            raise CalendarError(f"{path}: {year} is not complete, missing {', '.join(missing)}")
    return days


@cache
def _calendar(venue: str) -> tuple[dict[date, str], frozenset[int]]:
    days = read_calendar(_FILES[venue])
    return days, frozenset(day.year for day in days)


def day_kind(venue: str, day: date) -> str:
    """``"full"``, ``"half"``, ``"closed"`` or ``"unknown"`` for a day in the exchange's time.

    A weekend is closed. A venue without a calendar, or a year that its file does not
    cover, is unknown.
    """
    if not isinstance(day, date) or isinstance(day, datetime):
        raise TypeError("day must be a date, not a moment")
    if venue not in _FILES:
        return "unknown"
    if day.weekday() >= 5:
        return "closed"
    days, years = _calendar(venue)
    if day.year not in years:
        return "unknown"
    return days.get(day, "full")
