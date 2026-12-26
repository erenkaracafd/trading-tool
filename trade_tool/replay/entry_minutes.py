"""The one-minute candles after each signal, for the limit orders of round 2 (M2-3).

An order stands at the signal candle's closing price for the minutes that the
rules allow for an entry. This command finds every signal candle of V4 in both
periods of DEC-1 in the stored candles, downloads the one-minute candles after its
close and keeps one row for each such window: the pair, the opening time, the
number of candles, the lowest low and the highest high (``nan`` where the exchange
had no candle). A later run downloads only the missing windows. One CSV and its
manifest go to ``storage/history/`` in the working directory.

    python -m trade_tool.replay.entry_minutes
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from typing import Mapping, Optional

import pandas as pd

from trade_tool.config import StrategyConfig, TrendBreakoutConfig
from trade_tool.market_data.history import HISTORY_DIR, HistoryDataError, _checked, _write_atomically
from trade_tool.market_data.provider import MarketDataError
from trade_tool.market_data.providers.ccxt_history import CcxtHistorySource
from trade_tool.replay import report
from trade_tool.replay.runner import entry_signals, load_candles, signals_of_the_steps
from trade_tool.replay.versions import VERSIONS

_COLUMNS = ["symbol", "timestamp", "count", "low", "high"]
_MINUTE_MS = 60_000
_COMMAND = "python -m trade_tool.replay.entry_minutes"


def signal_windows(
    candles: Mapping[str, pd.DataFrame], start: datetime, end: datetime, params: TrendBreakoutConfig
) -> dict[str, pd.DatetimeIndex]:
    """For each pair, the opening times of the candles after its signal candles.

    Only those whose entry would lie from ``start`` up to ``end``. The signals are
    those of ``run_replay`` over these candles and dates with the app's strategy
    settings, so no signal of such a run lacks its window.
    """
    start, end = pd.Timestamp(start).tz_convert("UTC"), pd.Timestamp(end).tz_convert("UTC")
    _, _, signals = signals_of_the_steps(candles, start, end, list(candles), StrategyConfig(), params)
    windows = {}
    for symbol, frame in signals.items():
        after = frame.index[1:][entry_signals(frame)[:-1]]
        windows[symbol] = after[after >= start]
    return windows


def update_entry_minutes(
    source: CcxtHistorySource,
    windows: Mapping[str, pd.DatetimeIndex],
    minutes: int,
    directory: Path = HISTORY_DIR,
) -> tuple[dict, int]:
    """Download the windows that are not stored yet; return the manifest and how many.

    A window is the ``minutes`` minutes from its opening time. Stored windows
    never change. If a request still fails after its retries, the file stays as
    it was.
    """
    stored = _read(directory, minutes)
    rows, manifest = ({}, None) if stored is None else stored
    if manifest is not None and manifest["source"] != source.source_id:
        raise HistoryDataError(
            f"entry minutes: stored from {manifest['source']}, not {source.source_id}"
        )
    missing = [
        (symbol, int(opened))
        for symbol, times in windows.items()
        for opened in times.as_unit("ms").asi8
        if (symbol, int(opened)) not in rows
    ]
    for symbol, opened in missing:
        candles = source.fetch_closed(symbol, "1m", opened, opened + minutes * _MINUTE_MS)
        candles = _checked(candles, _MINUTE_MS, symbol)  # (time, open, high, low, close, volume)
        low = min((candle[3] for candle in candles), default=math.nan)
        high = max((candle[2] for candle in candles), default=math.nan)
        rows[symbol, opened] = symbol, opened, len(candles), low, high
    if missing or manifest is None:
        manifest = _write(directory, minutes, [rows[key] for key in sorted(rows)], source.source_id)
    return manifest, len(missing)


def load_entry_minutes(directory: Path, minutes: int) -> dict[str, pd.DataFrame]:
    """The stored windows of ``minutes`` minutes, in the form that ``LimitOrders`` takes."""
    return read_entry_minutes(directory, minutes)[0]


def read_entry_minutes(directory: Path, minutes: int) -> tuple[dict[str, pd.DataFrame], dict]:
    """The same windows and the manifest of the file they were read from."""
    stored = _read(directory, minutes)
    if stored is None:
        raise HistoryDataError(
            f"no minutes after the signals in {directory}; download them with {_COMMAND}"
        )
    rows, manifest = stored
    table = pd.DataFrame(list(rows.values()), columns=_COLUMNS)
    table.index = pd.to_datetime(table["timestamp"], unit="ms", utc=True)
    windows = {symbol: group[["low", "high"]] for symbol, group in table.groupby("symbol")}
    return windows, manifest


def _paths(directory: Path, minutes: int) -> tuple[Path, Path]:
    stem = f"entry_minutes_{minutes}m"
    return Path(directory) / f"{stem}.csv", Path(directory) / f"{stem}.manifest.json"


def _manifest(rows: list[tuple], data: bytes, source_id: str, minutes: int) -> dict:
    """What the manifest of *data* must say; used to write it and to check it."""
    return {
        "format_version": 1,
        "source": source_id,
        "minutes": minutes,
        "windows": len(rows),
        "empty_windows": sum(row[2] == 0 for row in rows),
        "sha256": hashlib.sha256(data).hexdigest(),
    }


def _parsed(fields: list[str], minutes: int) -> tuple:
    symbol, timestamp, count, low, high = fields
    row = (symbol, int(timestamp), int(count), float(low), float(high))
    _, timestamp, count, low, high = row
    if count:
        possible = 0 < count <= minutes and 0 < low <= high < math.inf
    else:
        possible = count == 0 and math.isnan(low) and math.isnan(high)
    if timestamp % _MINUTE_MS or not possible:
        raise ValueError(f"impossible window {','.join(fields)}")
    return row


def _read(directory: Path, minutes: int) -> Optional[tuple[dict, dict]]:
    """The windows as ``{(pair, opening time): row}`` and the manifest, or ``None``."""
    csv_path, manifest_path = _paths(directory, minutes)
    if not csv_path.exists() and not manifest_path.exists():
        return None
    try:
        data = csv_path.read_bytes()
        manifest = json.loads(manifest_path.read_bytes())
        if manifest["sha256"] != hashlib.sha256(data).hexdigest():
            raise ValueError("the SHA-256 does not match the manifest")
        lines = data.decode("ascii").split("\n")
        if lines[0] != ",".join(_COLUMNS) or lines[-1] != "":
            raise ValueError("the header or the last line end is missing")
        rows = [_parsed(line.split(","), minutes) for line in lines[1:-1]]
        keys = [row[:2] for row in rows]
        if keys != sorted(set(keys)):
            raise ValueError("the windows are out of order or stored twice")
        if manifest != _manifest(rows, data, manifest["source"], minutes):
            raise ValueError("the manifest does not describe this file")
    except (OSError, KeyError, OverflowError, TypeError, ValueError) as exc:
        raise HistoryDataError(
            f"{csv_path.name}: {exc}. Delete {csv_path.name} and {manifest_path.name} "
            "to download it again."
        ) from exc
    return dict(zip(keys, rows)), manifest


def _write(directory: Path, minutes: int, rows: list[tuple], source_id: str) -> dict:
    csv_path, manifest_path = _paths(directory, minutes)
    lines = [",".join(_COLUMNS), *(",".join(map(str, row)) for row in rows)]
    data = ("\n".join(lines) + "\n").encode("ascii")
    manifest = _manifest(rows, data, source_id, minutes)
    csv_path.parent.mkdir(parents=True, exist_ok=True)
    # A stop between the two writes leaves a mismatch, which the next read refuses.
    _write_atomically(csv_path, data)
    _write_atomically(manifest_path, (json.dumps(manifest, indent=2) + "\n").encode("utf-8"))
    return manifest


def main(
    argv: Optional[list[str]] = None,
    *,
    source: Optional[CcxtHistorySource] = None,
    directory: Path = HISTORY_DIR,
    today: Optional[date] = None,
) -> int:
    parser = argparse.ArgumentParser(
        prog=_COMMAND,
        description="Download the one-minute candles after each signal of V4, "
        "for the limit orders of round 2.",
    )
    parser.parse_args(argv)
    today = today or datetime.now(timezone.utc).date()
    later_end = today.replace(day=1) - timedelta(days=1)  # the end of the last full month
    rules = VERSIONS["V4"].rules  # V5 and V6 have them too
    windows: dict[str, pd.DatetimeIndex] = {}
    try:
        for first, last in (report.FIRST_PERIOD, (report.LATER_PERIOD_FIRST_DAY, later_end)):
            start = datetime.combine(first, time(), timezone.utc)
            end = datetime.combine(last + timedelta(days=1), time(), timezone.utc)
            candles = load_candles(start, end, params=rules, directory=directory)
            for symbol, opened in signal_windows(candles, start, end, rules).items():
                windows[symbol] = windows.get(symbol, opened[:0]).union(opened)
    except HistoryDataError as exc:
        print(f"FAILED: {exc}", file=sys.stderr)
        return 1

    if source is None:
        source = CcxtHistorySource()
    minutes = rules.max_entry_delay_minutes
    failed = 0
    for symbol, opened in windows.items():
        try:
            _, added = update_entry_minutes(source, {symbol: opened}, minutes, directory)
        except (HistoryDataError, MarketDataError, OSError) as exc:
            failed += 1
            print(f"{symbol}: FAILED: {exc}", file=sys.stderr)
            continue
        print(
            f"{symbol}: {len(opened)} signal windows of {minutes} minutes, {added} downloaded",
            flush=True,
        )
    print(f"History folder: {Path(directory).resolve()}")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
