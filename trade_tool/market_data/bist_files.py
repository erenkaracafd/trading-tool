"""The official monthly price files of Borsa Istanbul as one checked daily history per share.

    python -m trade_tool.market_data.bist_files --source <folder>

The folder holds the files ``PP_GUNSONUFIYATHACIM.M.YYYYMM.csv`` or ``.zip`` of the
exchange, one per month, as they were downloaded by hand. They have two forms: the old one,
to 2015-11-27, has one row per share and session, the new one has one row per instrument
and day. Fields are found by their name. Other files in the folder are named and ignored.

The result is written to ``storage/history/bist/`` (gitignored): one CSV per share with one
row per day on which it traded, ``manifest.json``, ``check.json`` and ``check.md``. The same
input gives the same bytes. Nothing is written unless every step succeeds. Nothing is
repaired, filled or adjusted: all prices are the raw ones.

The agreement of the exchange allows own studies only. No price, volume or row of these files
goes into a message: an error names the file and the line, never its content, and the check
holds names, dates and counts only.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import math
import os
import re
import sys
import tempfile
import zipfile
import zlib
from collections import Counter, defaultdict, namedtuple
from datetime import date, timedelta
from itertools import pairwise
from operator import itemgetter
from pathlib import Path
from typing import NamedTuple, Optional

from trade_tool.market_data.calendar import day_kind
from trade_tool.market_data.stock_history import PRICE_LIMITS

HISTORY_DIR = Path("storage") / "history" / "bist"
JOIN_DAYS = 6  # trading days at most from the last trade of a code to the first one under its new name
RETURN_DAYS = 250  # a code that trades again after more trading days than this is reported
MOVE_TOLERANCE = 0.005  # beyond the limit by at most this much is the rounding of the limit price
BASE_GAP = 0.007  # the old form: a base further from the last average price marks an ex-date

_FILE = re.compile(r"PP_GUNSONUFIYATHACIM\.M\.(\d{4})(0[1-9]|1[0-2])\.(?:csv|zip)")
_MEMBER = r"(?:BISTECH_Oncesi_)?PP_GUNSONUFIYATHACIM\.M\.{}\.csv"  # the files inside a zip
_RESULT = re.compile(r"(?:manifest|check)\.json|check\.md|[A-Z0-9]{1,12}\.csv")
_CODE = re.compile(rb"[A-Z0-9]{1,12}")
_OLD_DATE = re.compile(rb"(?P<day>\d\d)\.(?P<month>\d\d)\.(?P<year>\d{4})")
_NEW_DATE = re.compile(rb"(?P<year>\d{4})-(?P<month>\d\d)-(?P<day>\d\d)")
_EX_CODES = re.compile(rb"(?:\d\d(?:[&-]\d\d)*)?")

# The fields that are read, by their name in the first header line.
_OLD = ("TARIH", "SEANS NO", "PAY KODU", "SERI KODU", "MIN FIYAT", "MAX FIYAT", "ONCEKI KAPANIS FIYAT",
        "KAPANIS FIYAT", "AOF", "ISLEM HACMI", "ISLEM MIKTARI", "BAZ FIYAT", "BSIT100 ENDEKS",
        "ACILIS SEANSI FIYAT")
_NEW = ("TARIH", "ISLEM KODU", "ENSTRUMAN TIPI", "BIST 100 ENDEKS", "BIST 30 ENDEKS", "OZSERMAYE HALI",
        "ONCEKI KAPANIS FIYATI", "ACILIS FIYATI", "EN DUSUK FIYAT", "EN YUKSEK FIYAT",
        "KAPANIS FIYATI", "A.O.F", "TOPLAM ISLEM HACMI", "TOPLAM ISLEM ADEDI")
# One row of the old form, for one share and session.
_Session = namedtuple("_Session", "number opening high low close previous wap value volume base member")


class BistFileError(Exception):
    """A source that cannot be read; the message never holds the content of a line."""


class Day(NamedTuple):
    """One share on one day with trades. ``previous`` is read but not written."""

    day: date
    open: float
    high: float
    low: float
    close: float
    volume: int
    value: float
    bist100: bool
    bist30: Optional[bool]  # None in the old form
    ex_codes: str
    base: Optional[float]
    wap: Optional[float]  # the old form: the average price of the last session with a trade
    open_marked: bool  # the opening is the average price, because there was no opening price
    previous: Optional[float]


class Source:
    """The rows of all files, per code and day, and the counts of what was read."""

    def __init__(self) -> None:
        self.histories: dict[str, list[Day]] = defaultdict(list)
        self.members: dict[date, list] = defaultdict(lambda: [0, None])  # BIST 100 and 30 per day
        self.listed: set[date] = set()  # days with share rows, traded or not
        self.counts: Counter = Counter()


# Reading.

def _number(text: bytes) -> float:
    number = float(text.replace(b",", b"."))
    if not 0 <= number < math.inf:
        raise ValueError("not a price or a volume")
    return number


def _volume(text: bytes) -> int:
    number = _number(text)
    if not number.is_integer():
        raise ValueError("not a whole number")
    return int(number)


def _day(text: bytes, pattern: re.Pattern, month: tuple[int, int]) -> date:
    match = pattern.fullmatch(text)
    if not match:
        raise ValueError("not a date")
    day = date(int(match["year"]), int(match["month"]), int(match["day"]))
    if (day.year, day.month) != month:
        raise ValueError("a date outside the month of the file")
    return day


def _fields(label: str, data: bytes):
    """The fields of the form, a function that picks them, and the numbered data lines."""
    lines = data.split(b"\n")
    if lines[-1] == b"":
        del lines[-1]
    try:
        names = [" ".join(name.split()) for name in lines[0].decode("utf-8-sig").split(";")]
    except (UnicodeDecodeError, IndexError):
        raise BistFileError(f"{label}, line 1: no header") from None
    wanted = _OLD if "SEANS NO" in names else _NEW
    if missing := [name for name in wanted if name not in names]:
        raise BistFileError(f"{label}, line 1: the header lacks {', '.join(missing)}")
    if len(lines) < 2 or lines[1][:1].isdigit():
        raise BistFileError(f"{label}, line 2: the English header is missing")
    width = len(names) - 1
    for number, line in enumerate(lines[2:], 3):
        if line.count(b";") != width:
            raise BistFileError(f"{label}, line {number}: {line.count(b';') + 1} fields, not {len(names)}")
    return wanted, itemgetter(*(names.index(name) for name in wanted)), enumerate(lines[2:], 3)


def _old_rows(source: Source, label: str, month: tuple[int, int], pick, lines) -> None:
    """Rows of the old form: one per share and session, put together per share and day."""
    days: dict[bytes, date] = {}
    sessions: dict[tuple[bytes, date], dict[int, _Session]] = defaultdict(dict)
    for number, line in lines:
        source.counts["old_lines"] += 1
        (day_text, session, code, series, low, high, previous, close, wap, value, volume, base, member,
         opening) = pick(line.rstrip(b"\r").split(b";"))
        try:
            day = days.get(day_text) or days.setdefault(day_text, _day(day_text, _OLD_DATE, month))
            if series != b"E":  # only the ordinary share
                continue
            record = _Session(
                {b"1": 1, b"2": 2}[session], _number(opening), _number(high), _number(low), _number(close),
                _number(previous), _number(wap), _number(value), _volume(volume), _number(base),
                {b"E": True, b"H": False}[member],
            )
            if not _CODE.fullmatch(code):
                raise ValueError("not a code")
        except (KeyError, ValueError):
            raise BistFileError(f"{label}, line {number}: an unknown date, code, flag or number") from None
        if record.number in sessions[code, day]:
            raise BistFileError(f"{label}, line {number}: a second row for this share, day and session")
        sessions[code, day][record.number] = record
        source.counts["old_share_lines"] += 1
    for (code, day), by_number in sessions.items():
        ordered = [by_number[i] for i in sorted(by_number)]
        source.listed.add(day)
        source.members[day][0] += any(s.member for s in ordered)
        volume = sum(s.volume for s in ordered)
        if not volume:
            continue
        priced = [s for s in ordered if s.volume and s.close]  # a few sessions have volume and no price
        if not priced:
            source.counts["days_with_volume_and_no_price"] += 1
            continue
        first = ordered[0]
        source.histories[code.decode()].append(Day(
            day, first.opening or priced[0].wap, max(s.high for s in priced), min(s.low for s in priced),
            priced[-1].close, volume, round(sum(s.value for s in ordered), 2), any(s.member for s in ordered),
            None, "", first.base or None, priced[-1].wap, not first.opening, first.previous or None,
        ))


def _new_rows(source: Source, label: str, month: tuple[int, int], pick, lines) -> None:
    """Rows of the new form: one per instrument and day; the shares are ``MSPOTEQT``."""
    days: dict[bytes, date] = {}
    for number, line in lines:
        source.counts["new_lines"] += 1
        if b";MSPOTEQT;" not in line:  # faster than splitting every line
            continue
        (day_text, code, kind, member100, member30, ex_codes, previous, opening, low, high, close, wap,
         value, volume) = pick(line.rstrip(b"\r").split(b";"))
        if kind != b"MSPOTEQT":
            continue
        try:
            day = days.get(day_text) or days.setdefault(day_text, _day(day_text, _NEW_DATE, month))
            flags = {b"1": True, b"0": False}
            member100, member30 = flags[member100], flags[member30]
            if not code.endswith(b".E") or not _CODE.fullmatch(code[:-2]) or not _EX_CODES.fullmatch(ex_codes):
                raise ValueError("not a code")
            volume = _volume(volume)
            previous = _number(previous) if previous.strip() else None
            if volume:
                opening = _number(opening) if opening.strip() else 0.0  # the first price of the day
                high, low, close, wap, value = map(_number, (high, low, close, wap, value))
        except (KeyError, ValueError):
            raise BistFileError(f"{label}, line {number}: an unknown date, code, flag or number") from None
        source.counts["new_share_rows"] += 1
        source.listed.add(day)
        members = source.members[day]
        members[0] += member100
        members[1] = (members[1] or 0) + member30
        if volume:
            source.counts["new_traded_share_rows"] += 1
            source.histories[code[:-2].decode()].append(Day(
                day, opening or wap, high, low, close, volume, value, member100, member30,
                "" if ex_codes == b"00" else ex_codes.decode(), None, None, not opening, previous or None,
            ))


def read(folder: Path) -> tuple[Source, list[dict]]:
    """Every row of the files in *folder*, and the manifest of the files; other files are printed."""
    months: dict[tuple[int, int], str] = {}
    for name in sorted(path.name for path in Path(folder).iterdir() if path.is_file()):
        if match := _FILE.fullmatch(name):
            month = int(match[1]), int(match[2])
            if month in months:
                raise BistFileError(f"two files for {month[0]}-{month[1]:02d}: {months[month]} and {name}")
            months[month] = name
        else:
            print(f"Ignored: {name}")
    if not months:
        raise BistFileError("no file named PP_GUNSONUFIYATHACIM.M.YYYYMM.csv or .zip in the folder")
    year, mon = min(months)
    while (year, mon) <= max(months):
        if (year, mon) not in months:
            raise BistFileError(f"the file of {year}-{mon:02d} is missing")
        year, mon = (year, mon + 1) if mon < 12 else (year + 1, 1)

    source, manifest = Source(), []
    for month in sorted(months):
        name = months[month]
        data = (Path(folder) / name).read_bytes()
        manifest.append({"name": name, "size": len(data), "sha256": hashlib.sha256(data).hexdigest()})
        parts = [(name, data, name)]
        if name.endswith(".zip"):
            try:
                with zipfile.ZipFile(io.BytesIO(data)) as archive:
                    parts = [(f"{name}: {member}", archive.read(member), member) for member in archive.namelist()]
            except (zipfile.BadZipFile, zlib.error, EOFError, RuntimeError):
                raise BistFileError(f"{name}: not a zip file that can be read") from None
        for label, content, member in parts:
            if not re.fullmatch(_MEMBER.format(f"{month[0]}{month[1]:02d}"), member):
                raise BistFileError(f"{label}: not a file of {month[0]}-{month[1]:02d}")
            wanted, pick, lines = _fields(label, content)
            (_old_rows if wanted is _OLD else _new_rows)(source, label, month, pick, lines)
    for code, rows in source.histories.items():
        rows.sort(key=itemgetter(0))
        for before, row in pairwise(rows):
            if before.day == row.day:
                raise BistFileError(f"{code}: two rows for {row.day}")
    return source, manifest


# Joins and bases.

def _limits(day: date) -> tuple[float, float]:
    """The factors of the highest and lowest close on *day*; before 2013 as in 2013."""
    return next(((up, down) for first, up, down in reversed(PRICE_LIMITS) if day >= first), PRICE_LIMITS[0][1:])


def _within_limit(ratio: float, day: date) -> bool:
    """Whether a price at *ratio* to the last close is within the limit of *day*, rounding allowed."""
    up, down = _limits(day)
    return down - MOVE_TOLERANCE <= ratio <= up + MOVE_TOLERANCE


def _only_partners(pairs: list[tuple[str, str]]) -> dict[str, str]:
    """``{old: new}`` of the pairs whose two codes have no other candidate: with two it could be
    a coincidence of prices, so neither is joined."""
    olds, news = Counter(old for old, _ in pairs), Counter(new for _, new in pairs)
    return {old: new for old, new in pairs if olds[old] == 1 and news[new] == 1}


def renames(histories: dict[str, list[Day]], position: dict[date, int]) -> dict[str, tuple[str, str]]:
    """``{old code: (new code, kind)}``: the old code never trades again and the new one follows it.

    ``previous close``: the new code starts at most ``JOIN_DAYS`` trading days later, and its
    first previous close is the last close of the old one. ``next day``: the new form gives no
    previous close on the first day of a code; there the new code starts on the next trading day,
    and its first opening is within the price limit of the last close of the old one.
    """
    ends: dict[float, list[str]] = defaultdict(list)  # last close: codes
    for code, rows in histories.items():
        ends[rows[-1].close].append(code)
    same = _only_partners([
        (old, new)
        for new, rows in histories.items()
        for old in ends.get(rows[0].previous, ())
        if 0 < position[rows[0].day] - position[histories[old][-1].day] <= JOIN_DAYS
    ])
    last_traded: dict[int, list[str]] = defaultdict(list)  # position of the last day: codes
    for code, rows in histories.items():
        if code not in same:
            last_traded[position[rows[-1].day]].append(code)
    following = _only_partners([
        (old, new)
        for new, rows in histories.items() if rows[0].bist30 is not None and rows[0].previous is None
        for old in last_traded.get(position[rows[0].day] - 1, ())
        if _within_limit(rows[0].open / histories[old][-1].close, rows[0].day)
    ])
    return ({old: (new, "previous close") for old, new in same.items()}
            | {old: (new, "next day") for old, new in following.items()})


def join(histories: dict[str, list[Day]], successor: dict[str, tuple[str, str]]) -> dict[str, list[Day]]:
    """The rows of each share under its newest code, with the base of the new form filled in:
    the previous close where it is not the last close."""
    shares: dict[str, list[Day]] = defaultdict(list)
    for code, rows in histories.items():
        newest = code
        while newest in successor:
            newest = successor[newest][0]
        shares[newest] += rows
    for code, rows in shares.items():
        rows.sort(key=itemgetter(0))
        last = None
        for i, row in enumerate(rows):
            if row.bist30 is not None and last and row.previous and row.previous != last:
                rows[i] = row._replace(base=row.previous)
            last = row.close
    return shares


# The check.

def _explanation(before: Day, row: Day) -> str:
    """What the exchange says about the price of *row*: ``code``, ``base`` or ``none``."""
    if row.ex_codes:
        return "code"
    if row.bist30 is not None:
        return "base" if row.base is not None else "none"
    if row.base and before.wap and abs(row.base / before.wap - 1) > BASE_GAP:
        return "base"
    return "none"


def large_moves(shares: dict[str, list[Day]]) -> list[dict]:
    """The days on which a close differs from the last close by more than the price limit."""
    found = []
    for code, rows in shares.items():
        for before, row in pairwise(rows):
            if not _within_limit(row.close / before.close, row.day):
                found.append({"code": code, "day": row.day.isoformat(), "bist100": row.bist100,
                              "explained_by": _explanation(before, row)})
    return sorted(found, key=lambda move: (move["day"], move["code"]))


def returns(histories: dict[str, list[Day]], position: dict[date, int]) -> list[dict]:
    """Codes that trade again after more than ``RETURN_DAYS`` trading days."""
    found = [{"code": code, "last_day": before.day.isoformat(), "first_day": row.day.isoformat(),
              "trading_days": position[row.day] - position[before.day]}
             for code, rows in histories.items() for before, row in pairwise(rows)
             if position[row.day] - position[before.day] > RETURN_DAYS]
    return sorted(found, key=lambda gap: (gap["first_day"], gap["code"]))


def check(source: Source, shares: dict[str, list[Day]], successor: dict[str, tuple[str, str]]) -> dict:
    """The check of the whole result: per year the counts, and the lists behind them."""
    trading = sorted({row.day for rows in shares.values() for row in rows})
    position = {day: i for i, day in enumerate(trading)}
    moves = large_moves(shares)
    joins = []
    for old, (new, kind) in successor.items():
        last, first = source.histories[old][-1].day, source.histories[new][0].day
        joins.append({"old": old, "new": new, "kind": kind, "trading_days": position[first] - position[last],
                      "last_day": last.isoformat(), "first_day": first.isoformat(),
                      "bist100": any(row.bist100 for row in source.histories[old] + source.histories[new])})
    joins.sort(key=lambda item: (item["first_day"], item["new"]))
    ended = sorted(code for code, rows in shares.items() if len(trading) - 1 - position[rows[-1].day] > JOIN_DAYS)
    rows_of: dict[int, list[Day]] = defaultdict(list)
    for rows in shares.values():
        for row in rows:
            rows_of[row.day.year].append(row)
    shares_in = Counter(year for rows in shares.values() for year in {row.day.year for row in rows})

    years = {}
    for year in range(trading[0].year, trading[-1].year + 1):
        days = [day for day in trading if day.year == year]
        first, last = max(trading[0], date(year, 1, 1)), min(trading[-1], date(year, 12, 31))
        kinds = {first + timedelta(n): day_kind("XIST", first + timedelta(n)) for n in range((last - first).days + 1)}
        calendar = None  # the calendar does not cover the year
        if "unknown" not in kinds.values():
            calendar = {day for day, kind in kinds.items() if kind != "closed"}
        rows = rows_of[year]
        of_year = [move for move in moves if move["day"].startswith(str(year))]
        hundreds = [source.members[day][0] for day in days]
        thirties = [source.members[day][1] for day in days if source.members[day][1] is not None]
        years[str(year)] = {
            "data_days": len(days),
            "calendar_days": None if calendar is None else len(calendar),
            "missing": [] if calendar is None else sorted(day.isoformat() for day in calendar - set(days)),
            "extra": [] if calendar is None else [day.isoformat() for day in days if day not in calendar],
            "days_with_rows_and_no_trade": sum(day.year == year and day not in position for day in source.listed),
            "shares": shares_in[year],
            "rows": len(rows),
            "bist100_members": [min(hundreds), max(hundreds)],
            "bist30_members": [min(thirties), max(thirties)] if thirties else None,
            "days_without_100_or_30_members": sum(
                source.members[day][0] != 100 or source.members[day][1] not in (None, 30) for day in days),
            "impossible": sum(not (row.low <= row.open <= row.high and row.low <= row.close <= row.high)
                              for row in rows),
            "marked_openings": sum(row.open_marked for row in rows),
            "marked_openings_bist100": sum(row.open_marked and row.bist100 for row in rows),
            "moves": dict(Counter(move["explained_by"] for move in of_year)),
            "moves_bist100": dict(Counter(move["explained_by"] for move in of_year if move["bist100"])),
            "joins": sum(item["first_day"].startswith(str(year)) for item in joins),
            "codes_that_end": sum(shares[code][-1].day.year == year for code in ended),
        }
    return {
        "format_version": 1,
        "price_limits": [{"from": first.isoformat(), "up": round(up - 1, 4), "down": round(down - 1, 4)}
                         for first, up, down in PRICE_LIMITS],
        "move_tolerance": MOVE_TOLERANCE,
        "years": years,
        "days_with_volume_and_no_price": source.counts["days_with_volume_and_no_price"],
        "moves": moves,
        "joins": joins,
        "returns": returns(source.histories, position),
        "codes_that_end": ended,
    }


# The result.

def _table(title: str, head: str, rows: list[list]) -> list[str]:
    cells = head.split("|")
    return ["", f"## {title}", "", f"| {' | '.join(cells)} |", "|" + " ---: |" * len(cells),
            *(f"| {' | '.join(map(str, row))} |" for row in rows)]


def _explained(moves: dict) -> str:
    return f"{sum(moves.values())} ({moves.get('code', 0)}, {moves.get('base', 0)}, {moves.get('none', 0)})"


def _span(pair: Optional[list]) -> str:
    return "-" if pair is None else f"{pair[0]}-{pair[1]}"


def _markdown(report: dict) -> str:
    years = report["years"].items()
    lines = ["# Check of the files of Borsa Istanbul"]
    lines += _table("Days", "Year|Days with trades|Days of the calendar|Missing|Extra|Rows without any trade",
                    [[year, y["data_days"], y["calendar_days"] or "-", len(y["missing"]), len(y["extra"]),
                      y["days_with_rows_and_no_trade"]] for year, y in years])
    lines += _table("Shares and rows", "Year|Shares|Rows|BIST 100 members|BIST 30 members|Days not 100 and 30"
                    "|Impossible rows|Marked openings|of BIST 100|Joins|Codes that end",
                    [[year, y["shares"], y["rows"], _span(y["bist100_members"]), _span(y["bist30_members"]),
                      y["days_without_100_or_30_members"], y["impossible"], y["marked_openings"],
                      y["marked_openings_bist100"], y["joins"], y["codes_that_end"]] for year, y in years])
    lines += _table("Raw moves beyond the price limit: all (by code, by base, unexplained)", "Year|All shares|BIST 100",
                    [[year, _explained(y["moves"]), _explained(y["moves_bist100"])] for year, y in years])
    lines += _table("Joined codes", "Old|New|Kind|Last day|First day|Trading days|BIST 100",
                    [[j["old"], j["new"], j["kind"], j["last_day"], j["first_day"], j["trading_days"],
                      "yes" if j["bist100"] else "no"] for j in report["joins"]])
    lines += _table("Codes that trade again after a long gap", "Code|Last day|First day|Trading days",
                    [[r["code"], r["last_day"], r["first_day"], r["trading_days"]] for r in report["returns"]])
    lines += ["", f"Share-days with volume and no price, not used: {report['days_with_volume_and_no_price']}."]
    return "\n".join(lines) + "\n"


def _csv(rows: list[Day]) -> bytes:
    lines = ["day,open,high,low,close,volume,value,bist100,bist30,ex_codes,base,wap,open_marked"]
    for row in rows:
        lines.append(
            f"{row.day},{row.open!r},{row.high!r},{row.low!r},{row.close!r},{row.volume},{row.value!r},"
            f"{int(row.bist100)},{'' if row.bist30 is None else int(row.bist30)},{row.ex_codes},"
            f"{'' if row.base is None else repr(row.base)},{'' if row.wap is None else repr(row.wap)},"
            f"{int(row.open_marked)}"
        )
    return ("\n".join(lines) + "\n").encode("ascii")


def _json(value: dict) -> bytes:
    return (json.dumps(value, indent=1, allow_nan=False) + "\n").encode("ascii")


def results(source: Source, files: list[dict]) -> dict[str, bytes]:
    """Every file of the result, by name, computed before anything is written."""
    trading = sorted({row.day for rows in source.histories.values() for row in rows})
    successor = renames(source.histories, {day: i for i, day in enumerate(trading)})
    shares = join(source.histories, successor)
    report = check(source, shares, successor)
    counts = dict(sorted(source.counts.items())) | {
        "files": len(files), "codes_with_a_trade": len(source.histories), "shares": len(shares),
        "joins": len(successor), "share_days": sum(map(len, shares.values())),
    }
    manifest = {"format_version": 1, "source": "BORSA_ISTANBUL_DATASTORE", "files": files, "counts": counts}
    return {f"{code}.csv": _csv(shares[code]) for code in sorted(shares)} | {
        "manifest.json": _json(manifest), "check.json": _json(report), "check.md": _markdown(report).encode("utf-8")}


def write(directory: Path, out: dict[str, bytes]) -> None:
    """Put the files into *directory* in place of an earlier result, all of them or none."""
    directory = Path(directory)
    if directory.exists() and not all(p.is_file() and _RESULT.fullmatch(p.name) for p in directory.iterdir()):
        raise BistFileError(f"{directory} holds files that are not of an earlier result")
    directory.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=directory.parent, prefix=".bist-") as temporary:
        new, old = Path(temporary) / "new", Path(temporary) / "old"
        new.mkdir()
        for name, data in out.items():
            (new / name).write_bytes(data)
        if directory.exists():
            os.replace(directory, old)
        try:
            os.replace(new, directory)
        except OSError:
            if old.exists():
                os.replace(old, directory)
            raise


def main(argv: Optional[list[str]] = None, *, directory: Path = HISTORY_DIR) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m trade_tool.market_data.bist_files",
        description="Read and check the official price files of Borsa Istanbul.",
    )
    parser.add_argument("--source", type=Path, required=True, metavar="FOLDER", help="the folder of the files")
    args = parser.parse_args(argv)
    try:
        source, files = read(args.source)
        out = results(source, files)
        write(directory, out)
    except (BistFileError, OSError) as exc:
        print(f"FAILED: {exc}", file=sys.stderr)
        return 1
    counts = json.loads(out["manifest.json"])["counts"]
    print(f"Read {counts.pop('files')} files; " + ", ".join(f"{key} {value}" for key, value in counts.items()))
    print(f"Written: {Path(directory).resolve()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
