"""Daily candles of BIST stocks on disk, and a check of their quality.

    python -m trade_tool.market_data.stock_history --symbols THYAO ASELS
    python -m trade_tool.market_data.stock_history --symbols-file symbols.txt --offline

The rows are stored as Yahoo Finance sends them, one CSV and one manifest per stock under
``storage/history/xist/`` (gitignored). Only days before today, by the date in Istanbul,
are stored. Each download replaces both files, because a split changes all earlier prices.

Every weekday from 2013-01-01, or from the first row of the stock, gets one of ``KINDS``;
only ``normal`` and ``no volume`` days are used. Nothing is repaired, filled or adjusted.
The check reads the stored files only, so it gives the same result without the network.
The full result is written beside the candles, as ``data_check.json`` and ``data_check.md``.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import sys
import tempfile
import zoneinfo
from bisect import bisect_right
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from statistics import median
from typing import NamedTuple, Optional

import pandas as pd

from trade_tool.market_data.calendar import day_kind
from trade_tool.market_data.provider import InvalidResponseError, MarketDataError
from trade_tool.market_data.providers.yahoo_finance import request_history

HISTORY_DIR = Path("storage") / "history" / "xist"
FIRST_CHECKED_DAY = date(2013, 1, 1)  # the calendar starts there
KINDS = ("closed", "no data", "impossible", "thin", "doubtful", "no volume", "normal")
USED = ("normal", "no volume")
USUAL_DAYS = 10  # the trading days before and after a day that give its usual volume
THIN_SHARE = 0.05  # of the usual volume: the row covers only a small part of the day
QUIET_SHARE = 1 / 3  # of the usual volume, for the median stock: a quiet day of the market
TOLERANCE = 0.02  # Yahoo's close need not be that of the closing auction

# The daily price limits of shares on the large markets, as the factors a close can move by
# in one trading day, with the announcements of Borsa Istanbul.
PRICE_LIMITS = (
    # Two sessions a day with a margin of 10% each, so the two multiply:
    # https://borsaistanbul.com/duyuru/11699/borsa-istanbulda-tek-seans-donemi
    (FIRST_CHECKED_DAY, 1.10 * 1.10, 0.90 * 0.90),
    # One session with a margin of 20%, the same announcement of 2015-11-30.
    (date(2015, 11, 30), 1.20, 0.80),
    # 10%, announcement 2020/20 of 2020-03-12:
    # https://borsaistanbul.com/en/announcement/13357/changes-price-limits-equity-and-derivatives-markets
    (date(2020, 3, 13), 1.10, 0.90),
)

_ISTANBUL = zoneinfo.ZoneInfo("Europe/Istanbul")
_SYMBOL = re.compile(r"[A-Z0-9]{1,12}")
_ISO = "%Y-%m-%dT%H:%M:%SZ"
_YAHOO_COLUMNS = ["Open", "High", "Low", "Close", "Volume", "Dividends", "Stock Splits"]


class StockDataError(Exception):
    """Stored or received rows that cannot be checked."""


class Row(NamedTuple):
    day: date
    open: float
    high: float
    low: float
    close: float
    volume: float
    dividend: float
    split: float


@dataclass
class Checked:
    """The check of one stock."""

    rows: dict[date, Row]
    kinds: dict[date, str]  # every weekday from the first checked day to the last one
    usual: dict[date, float]  # the usual volume around a trading day
    usable_from: date
    jumps: dict[date, float]  # day: the change that no price limit allows
    doubtful: dict[date, float]  # day with a wrong close: the change that came after it
    contradictions: list[date]  # closed days with volume and moving prices


# Download and store.

def download(symbol: str, *, today: date, ticker_factory=None) -> list[Row]:
    """All daily rows of Yahoo Finance before *today*, one per day, oldest first."""
    raw = request_history(
        f"{symbol}.IS", ticker_factory=ticker_factory, period="max", interval="1d",
        start=None, end=None, prepost=False, actions=True, auto_adjust=False,
        back_adjust=False, repair=False, keepna=False, rounding=False, timeout=30.0,
    )
    if not isinstance(raw, pd.DataFrame) or not raw.columns.is_unique or not set(_YAHOO_COLUMNS) <= set(raw.columns):
        raise InvalidResponseError("Yahoo Finance history has missing or duplicate columns")
    if not isinstance(raw.index, pd.DatetimeIndex) or raw.index.isna().any():
        raise InvalidResponseError("Yahoo Finance history has invalid daily timestamps")
    try:
        values = raw[_YAHOO_COLUMNS].apply(pd.to_numeric, errors="raise").astype("float64")
    except (TypeError, ValueError) as exc:
        raise InvalidResponseError("Yahoo Finance returned values that are not numbers") from exc
    rows: dict[date, Row] = {}
    # The day of a row is its date in the exchange's time; of two rows of a day the last counts.
    for day, numbers in zip(raw.index.date, values.itertuples(index=False, name=None)):
        rows[day] = Row(day, *map(float, numbers))
    return [rows[day] for day in sorted(rows) if day < today]


def _paths(directory: Path, symbol: str) -> tuple[Path, Path]:
    return Path(directory) / f"{symbol}.csv", Path(directory) / f"{symbol}.manifest.json"


def _manifest(symbol: str, rows: list[Row], data: bytes, downloaded_at: str) -> dict:
    """What the manifest of *data* must say; used to write it and to check it."""
    return {
        "format_version": 1,
        "source": "YAHOO_FINANCE",
        "symbol": symbol,
        "downloaded_at": downloaded_at,
        "first_day": rows[0].day.isoformat(),
        "last_day": rows[-1].day.isoformat(),
        "count": len(rows),
        "sha256": hashlib.sha256(data).hexdigest(),
    }


def _write_atomically(path: Path, data: bytes) -> None:
    handle, temporary = tempfile.mkstemp(dir=path.parent, prefix=".stock-", suffix=".tmp")
    try:
        with os.fdopen(handle, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def store(directory: Path, symbol: str, rows: list[Row], downloaded_at: datetime) -> None:
    csv_path, manifest_path = _paths(directory, symbol)
    lines = [",".join(Row._fields), *(",".join([row.day.isoformat(), *map(repr, row[1:])]) for row in rows)]
    data = ("\n".join(lines) + "\n").encode("ascii")
    manifest = _manifest(symbol, rows, data, downloaded_at.astimezone(timezone.utc).strftime(_ISO))
    csv_path.parent.mkdir(parents=True, exist_ok=True)
    # A stop between the two writes leaves a mismatch, which the next read refuses.
    _write_atomically(csv_path, data)
    _write_atomically(manifest_path, (json.dumps(manifest, indent=2) + "\n").encode("utf-8"))


def load(directory: Path, symbol: str) -> tuple[list[Row], datetime]:
    """The stored rows of a stock and the time of their download, or ``StockDataError``."""
    csv_path, manifest_path = _paths(directory, symbol)
    try:
        data = csv_path.read_bytes()
        manifest = json.loads(manifest_path.read_bytes())
        rows = []
        for line in data.decode("ascii").splitlines()[1:]:  # after the header
            day, *numbers = line.split(",")
            rows.append(Row(date.fromisoformat(day), *map(float, numbers)))
        if not rows or any(later.day <= earlier.day for earlier, later in zip(rows, rows[1:])):
            raise ValueError("there are no rows, or their days are out of order")
        downloaded_at = datetime.strptime(manifest["downloaded_at"], _ISO).replace(tzinfo=timezone.utc)
        if manifest != _manifest(symbol, rows, data, manifest["downloaded_at"]):
            raise ValueError("the manifest does not describe this file")
    except (OSError, KeyError, TypeError, ValueError) as exc:
        raise StockDataError(f"the stored files of {symbol} cannot be used: {exc}") from exc
    return rows, downloaded_at


# The check.

def _moves(row: Row) -> bool:
    return row.high > row.low


def _kind(row: Optional[Row], usual: Optional[float]) -> str:
    """The kind of a trading day before the changes are looked at."""
    if row is None:
        return "no data"
    prices = (row.open, row.high, row.low, row.close)
    if not (all(map(math.isfinite, prices)) and row.low > 0
            and row.low <= min(row.open, row.close) and max(row.open, row.close) <= row.high):
        return "impossible"
    if not row.volume > 0:
        return "no volume" if _moves(row) else "no data"
    if _moves(row) and usual is not None and row.volume < THIN_SHARE * usual:
        return "thin"
    return "normal"


def _usual_volumes(trading: list[date], rows: dict[date, Row]) -> dict[date, float]:
    volumes = [rows[day].volume if day in rows else 0.0 for day in trading]
    usual = {}
    for i, day in enumerate(trading):
        around = [v for v in volumes[max(0, i - USUAL_DAYS):i] + volumes[i + 1:i + 1 + USUAL_DAYS] if v > 0]
        if around:
            usual[day] = median(around)
    return usual


def _level_changes(trading: list[date], kinds: dict[date, str], rows: list[Row]):
    """The jumps and the doubtful days; a doubtful day also gets that kind in *kinds*."""
    row_days = [row.day for row in rows]
    by_day = {row.day: row for row in rows}
    position = {day: i for i, day in enumerate(trading)}

    def change(before: date, day: date) -> float:
        since = rows[bisect_right(row_days, before):bisect_right(row_days, day)]
        paid = sum(row.dividend for row in since if math.isfinite(row.dividend))
        return (by_day[day].close + paid) / by_day[before].close - 1

    def possible(before: date, day: date) -> bool:
        highest = lowest = 1.0
        for between in trading[position[before] + 1:position[day] + 1]:
            up, down = next((up, down) for first, up, down in reversed(PRICE_LIMITS) if between >= first)
            highest, lowest = highest * up, lowest * down
        return lowest - 1 - TOLERANCE - 1e-9 <= change(before, day) <= highest - 1 + TOLERANCE + 1e-9

    used: list[date] = []
    jumps: dict[date, float] = {}
    doubtful: dict[date, float] = {}
    for day in trading:
        if kinds[day] not in USED:
            continue
        if used and not possible(used[-1], day):
            move = change(used[-1], day)
            if len(used) > 1 and possible(used[-2], day):  # the last close is wrong
                wrong = used.pop()
                kinds[wrong] = "doubtful"
                jumps.pop(wrong, None)
                doubtful[wrong] = move
            else:
                jumps[day] = move
        used.append(day)
    return jumps, doubtful


def check(rows: list[Row], last_day: date) -> Checked:
    """Give every weekday up to *last_day* its kind, and find the jumps."""
    by_day = {row.day: row for row in rows}
    start = max(FIRST_CHECKED_DAY, rows[0].day)
    kinds: dict[date, str] = {}
    trading: list[date] = []
    contradictions: list[date] = []
    day = start
    while day <= last_day:
        calendar = day_kind("XIST", day)
        if calendar == "unknown":
            raise StockDataError(f"the calendar of XIST does not cover {day.year}")
        if calendar != "closed":
            trading.append(day)
        else:
            if day.weekday() < 5:
                kinds[day] = "closed"
            row = by_day.get(day)
            if row is not None and row.volume > 0 and _moves(row):
                contradictions.append(day)
        day += timedelta(days=1)
    usual = _usual_volumes(trading, by_day)
    for day in trading:
        kinds[day] = _kind(by_day.get(day), usual.get(day))
    jumps, doubtful = _level_changes(trading, kinds, rows)
    return Checked(by_day, kinds, usual, max(jumps, default=start), jumps, doubtful, contradictions)


# The result.

def _changes(changes: dict[date, float]) -> list[dict]:
    return [{"day": day.isoformat(), "change": round(move, 4)} for day, move in sorted(changes.items())]


def summary(checked: Checked) -> dict:
    """What the JSON file says of one stock. Counts and runs start at ``usable_from``."""
    since = [day for day in sorted(checked.kinds) if day >= checked.usable_from]
    counts = Counter(checked.kinds[day] for day in since)
    longest = run = 0
    for day in since:
        if checked.kinds[day] != "closed":
            run = 0 if checked.kinds[day] in USED else run + 1
            longest = max(longest, run)
    return {
        "first_row": min(checked.rows).isoformat(),
        "last_row": max(checked.rows).isoformat(),
        "usable_from": checked.usable_from.isoformat(),
        "trading_days": len(since) - counts["closed"],
        "counts": {kind: counts[kind] for kind in KINDS},
        "longest_unusable_run": longest,
        "jumps": _changes(checked.jumps),
        "doubtful": _changes(checked.doubtful),
        "contradictions": [day.isoformat() for day in checked.contradictions],
        "days": {day.isoformat(): kind for day, kind in sorted(checked.kinds.items())
                 if kind not in ("normal", "closed")},
    }


def market(checks: list[Checked]) -> dict:
    """The quiet days of all stocks together, and by year the gaps and ranges of the used days."""
    shares: dict[date, list[float]] = defaultdict(list)
    gaps: dict[int, list[float]] = defaultdict(list)
    ranges: dict[int, list[float]] = defaultdict(list)
    for checked in checks:
        before: Optional[Row] = None  # the row of the trading day before, if it is used
        for day, kind in sorted(checked.kinds.items()):
            if kind == "closed":
                continue
            row = checked.rows.get(day)
            if day in checked.usual:
                volume = row.volume if row is not None and row.volume > 0 else 0.0
                shares[day].append(volume / checked.usual[day])
            if kind not in USED:
                before = None
                continue
            ranges[day.year].append((row.high - row.low) / row.close)
            if before is not None:
                gaps[day.year].append(abs(row.open / before.close - 1))
            before = row
    return {
        "quiet_days": {day.isoformat(): round(median(values), 3) for day, values in sorted(shares.items())
                       if median(values) < QUIET_SHARE},
        "years": {str(year): {"gap": round(median(gaps[year]), 5) if gaps[year] else None,
                              "range": round(median(values), 5)}
                  for year, values in sorted(ranges.items())},
    }


def _markdown(report: dict) -> str:
    lines = [
        "# Check of the stored daily candles",
        "",
        "| Symbol | First row | Usable from | Trading days | No data | Impossible | Thin | Doubtful "
        "| No volume | Longest unusable run | Jumps |",
        "| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |",
    ]
    for symbol, stock in report["stocks"].items():
        counts = stock["counts"]
        jumps = ", ".join(f"{jump['day']} {jump['change']:+.1%}" for jump in stock["jumps"])
        lines.append(
            f"| {symbol} | {stock['first_row']} | {stock['usable_from']} | {stock['trading_days']} "
            f"| {counts['no data']} | {counts['impossible']} | {counts['thin']} | {counts['doubtful']} "
            f"| {counts['no volume']} | {stock['longest_unusable_run']} | {jumps} |"
        )
    contradictions = [f"- {symbol}: {', '.join(stock['contradictions'])}"
                      for symbol, stock in report["stocks"].items() if stock["contradictions"]]
    if contradictions:
        lines += ["", "## Closed days with volume and moving prices", "", *contradictions]
    lines += ["", "## Days on which the median stock traded less than a third of its usual volume", "",
              "| Day | Share of the usual volume |", "| --- | ---: |"]
    lines += [f"| {day} | {share:.0%} |" for day, share in report["market"]["quiet_days"].items()]
    lines += ["", "## By year", "", "| Year | Median gap, close to next open | Median daily range |",
              "| --- | ---: | ---: |"]
    for year, values in report["market"]["years"].items():
        gap = "-" if values["gap"] is None else f"{values['gap']:.2%}"
        lines.append(f"| {year} | {gap} | {values['range']:.2%} |")
    if report["failed"]:
        lines += ["", "## Failed", "", *(f"- {symbol}: {why}" for symbol, why in report["failed"].items())]
    return "\n".join(lines) + "\n"


# The command.

def _symbols(names: list[str]) -> list[str]:
    symbols: list[str] = []
    for name in names:
        symbol = name.strip().upper()
        if not symbol:
            continue
        if not _SYMBOL.fullmatch(symbol):
            raise ValueError(f"not a symbol of Borsa Istanbul: {name!r}")
        if symbol not in symbols:
            symbols.append(symbol)
    if not symbols:
        raise ValueError("no symbol was given")
    return symbols


def main(
    argv: Optional[list[str]] = None,
    *,
    ticker_factory=None,
    directory: Path = HISTORY_DIR,
    now: Optional[datetime] = None,
) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m trade_tool.market_data.stock_history",
        description="Store the daily candles of BIST stocks and check their quality.",
    )
    which = parser.add_mutually_exclusive_group(required=True)
    which.add_argument("--symbols", nargs="+", metavar="SYMBOL")
    which.add_argument("--symbols-file", type=Path, metavar="FILE", help="one symbol per line")
    parser.add_argument("--offline", action="store_true", help="check the stored files again, without the network")
    args = parser.parse_args(argv)
    try:
        names = args.symbols or args.symbols_file.read_text(encoding="utf-8-sig").splitlines()
        symbols = _symbols(names)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))

    directory = Path(directory)
    checks: dict[str, Checked] = {}
    stocks: dict[str, dict] = {}
    failed: dict[str, str] = {}
    for symbol in sorted(symbols):
        try:
            if not args.offline:
                moment = now or datetime.now(timezone.utc)
                today = moment.astimezone(_ISTANBUL).date()
                rows = download(symbol, today=today, ticker_factory=ticker_factory)
                if not rows:
                    raise StockDataError("Yahoo Finance has no rows before today")
                store(directory, symbol, rows, moment)
            rows, downloaded_at = load(directory, symbol)
            checks[symbol] = check(rows, downloaded_at.astimezone(_ISTANBUL).date() - timedelta(days=1))
        except (MarketDataError, StockDataError, OSError) as exc:
            failed[symbol] = str(exc)
            print(f"{symbol}: FAILED: {exc}", file=sys.stderr)
            continue
        stock = stocks[symbol] = summary(checks[symbol])
        counts = stock["counts"]
        print(
            f"{symbol}: usable from {stock['usable_from']}, {stock['trading_days']} trading days up to "
            f"{stock['last_row']}, not used: {counts['no data']} no data, {counts['impossible']} impossible, "
            f"{counts['thin']} thin, {counts['doubtful']} doubtful; {len(stock['jumps'])} jumps"
        )

    report = {
        "price_limits": [{"from": first.isoformat(), "up": round(up - 1, 4), "down": round(down - 1, 4)}
                         for first, up, down in PRICE_LIMITS],
        "tolerance": TOLERANCE,
        "stocks": stocks,
        "failed": failed,
        "market": market(list(checks.values())),
    }
    directory.mkdir(parents=True, exist_ok=True)
    _write_atomically(directory / "data_check.json",
                      (json.dumps(report, indent=2, allow_nan=False) + "\n").encode("utf-8"))
    _write_atomically(directory / "data_check.md", _markdown(report).encode("utf-8"))
    print(f"Written: {(directory / 'data_check.json').resolve()} and data_check.md")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
