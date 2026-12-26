"""Local candle history for the replay: one CSV and one manifest per pair and timeframe.

Files are under ``storage/history/`` (gitignored) in the working directory, such as
``BTC-USDT_1h.csv`` and ``BTC-USDT_1h.manifest.json``. A CSV holds closed candles
only, oldest first, with the open time in UTC milliseconds. A later run adds only the
candles that are missing before or after the stored ones; stored candles never change.

A file is refused, and left as it is, when it does not match its manifest (SHA-256,
count, range, gaps), when its candles are out of order or off the timeframe grid, or
when a price is impossible. Gaps of the exchange are recorded, never filled.

    python -m trade_tool.market_data.history --from 2020-10-01 --timeframe 1h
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
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Iterable, Optional

import pandas as pd

from trade_tool.config import WATCHLIST
from trade_tool.instruments import Timeframe
from trade_tool.market_data.provider import MarketDataError
from trade_tool.market_data.providers.ccxt_history import CcxtHistorySource
from trade_tool.market_data.timing import timeframe_to_timedelta

HISTORY_DIR = Path("storage") / "history"
TIMEFRAMES = ("1h", "4h")

_COLUMNS = ["timestamp", "open", "high", "low", "close", "volume"]
_HEADER = ",".join(_COLUMNS)
_PAIR = re.compile(r"[A-Z0-9]+/[A-Z0-9]+")
_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)
_MILLISECOND = timedelta(milliseconds=1)
_ISO = "%Y-%m-%dT%H:%M:%SZ"


class HistoryDataError(Exception):
    """Candle data that cannot be trusted or does not cover what was asked for."""


def _step_ms(timeframe: str) -> int:
    if timeframe not in TIMEFRAMES:
        raise ValueError(f"timeframe must be one of {TIMEFRAMES}, got {timeframe!r}")
    return timeframe_to_timedelta(Timeframe(timeframe)) // _MILLISECOND


def _to_ms(moment: datetime) -> int:
    if moment.tzinfo is None:
        raise ValueError(f"a time zone is required, got {moment!r}")
    return (moment - _EPOCH) // _MILLISECOND


def _iso(ms: int) -> str:
    return (_EPOCH + ms * _MILLISECOND).strftime(_ISO)


def _from_iso(text: str) -> int:
    return _to_ms(datetime.strptime(text, _ISO).replace(tzinfo=timezone.utc))


def _paths(directory: Path, symbol: str, timeframe: str) -> tuple[Path, Path]:
    if not _PAIR.fullmatch(symbol):
        raise ValueError(f"not a trading pair: {symbol!r}")
    stem = f"{symbol.replace('/', '-')}_{timeframe}"
    return Path(directory) / f"{stem}.csv", Path(directory) / f"{stem}.manifest.json"


def _checked(candles: Iterable, step_ms: int, label: str) -> list[tuple]:
    """Return the candles as ``(open time, open, high, low, close, volume)``, or refuse them."""
    rows: list[tuple] = []
    for candle in candles:
        try:
            timestamp, open_, high, low, close, volume = candle
            timestamp = int(timestamp)
            prices = (float(open_), float(high), float(low), float(close), float(volume))
        except (OverflowError, TypeError, ValueError) as exc:
            raise HistoryDataError(f"{label}: unreadable candle {candle!r}") from exc
        open_, high, low, close, volume = prices
        if timestamp % step_ms:
            raise HistoryDataError(f"{label}: candle at {_iso(timestamp)} is off the timeframe grid")
        if rows and timestamp <= rows[-1][0]:
            raise HistoryDataError(f"{label}: wrong order at {_iso(timestamp)}")
        if not (
            all(map(math.isfinite, prices))
            and 0 < low <= min(open_, close)
            and max(open_, close) <= high
            and volume >= 0
        ):
            raise HistoryDataError(f"{label}: impossible prices at {_iso(timestamp)}: {prices}")
        rows.append((timestamp, *prices))
    return rows


def _manifest(
    symbol: str, timeframe: str, rows: list[tuple], data: bytes, source_id: str, requested_ms: int
) -> dict:
    """What the manifest of *data* must say; used to write it and to check it."""
    step_ms = _step_ms(timeframe)
    return {
        "format_version": 1,
        "source": source_id,
        "symbol": symbol,
        "timeframe": timeframe,
        "requested_from": _iso(requested_ms),
        "first_candle": _iso(rows[0][0]),
        "last_candle": _iso(rows[-1][0]),
        "count": len(rows),
        "gaps": [
            {"after": _iso(before), "before": _iso(after), "missing": (after - before) // step_ms - 1}
            for (before, *_), (after, *_) in zip(rows, rows[1:])
            if after - before > step_ms
        ],
        "sha256": hashlib.sha256(data).hexdigest(),
    }


def _read(directory: Path, symbol: str, timeframe: str) -> Optional[tuple[list[tuple], dict]]:
    """One stored file as ``(rows, manifest)``, ``None`` if it was never downloaded."""
    csv_path, manifest_path = _paths(directory, symbol, timeframe)
    step_ms = _step_ms(timeframe)
    if not csv_path.exists() and not manifest_path.exists():
        return None
    label = f"{symbol} {timeframe}"
    advice = f"Delete {csv_path.name} and {manifest_path.name} to download it again."
    try:
        data = csv_path.read_bytes()
        manifest = json.loads(manifest_path.read_bytes())
        if manifest["sha256"] != hashlib.sha256(data).hexdigest():
            raise ValueError("the SHA-256 does not match the manifest")
        lines = data.decode("ascii").split("\n")
        if lines[0] != _HEADER or lines[-1] != "" or len(lines) < 3:
            raise ValueError("the header, the last line end or the candles are missing")
        rows = _checked((line.split(",") for line in lines[1:-1]), step_ms, label)
        requested_ms = _from_iso(manifest["requested_from"])
        if manifest != _manifest(symbol, timeframe, rows, data, manifest["source"], requested_ms):
            raise ValueError("the manifest does not describe this file")
    except HistoryDataError as exc:
        raise HistoryDataError(f"{exc}. {advice}") from exc
    except (OSError, KeyError, OverflowError, TypeError, ValueError) as exc:
        raise HistoryDataError(f"{label}: {exc}. {advice}") from exc
    return rows, manifest


def _write_atomically(path: Path, data: bytes) -> None:
    handle, temporary = tempfile.mkstemp(dir=path.parent, prefix=".history-", suffix=".tmp")
    try:
        with os.fdopen(handle, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def _write(
    directory: Path, symbol: str, timeframe: str, rows: list[tuple], source_id: str, requested_ms: int
) -> dict:
    csv_path, manifest_path = _paths(directory, symbol, timeframe)
    lines = [_HEADER, *(",".join(map(repr, row)) for row in rows)]
    data = ("\n".join(lines) + "\n").encode("ascii")
    manifest = _manifest(symbol, timeframe, rows, data, source_id, requested_ms)
    csv_path.parent.mkdir(parents=True, exist_ok=True)
    # A stop between the two writes leaves a mismatch, which the next read refuses.
    _write_atomically(csv_path, data)
    _write_atomically(manifest_path, (json.dumps(manifest, indent=2) + "\n").encode("utf-8"))
    return manifest


def update_history(
    source: CcxtHistorySource,
    symbol: str,
    timeframe: str,
    start: datetime,
    now_ms: int,
    directory: Path = HISTORY_DIR,
) -> tuple[dict, int]:
    """Add the missing closed candles from *start* on; return the manifest and how many.

    A damaged file is refused and not overwritten. If a request still fails after its
    retries, this file stays as it was and the next run asks for the same candles. The
    same holds when the answer for older candles does not reach the first stored one.
    """
    step_ms = _step_ms(timeframe)
    label = f"{symbol} {timeframe}"
    start_ms = _to_ms(start)
    stored = _read(directory, symbol, timeframe)
    if stored is None:
        rows, manifest, requested_ms = [], None, start_ms
        older = []
        newer = source.fetch_closed(symbol, timeframe, start_ms, now_ms)
    else:
        rows, manifest = stored
        if manifest["source"] != source.source_id:
            raise HistoryDataError(f"{label}: stored from {manifest['source']}, not {source.source_id}")
        requested_ms = _from_iso(manifest["requested_from"])
        older = []
        if start_ms < requested_ms:
            # Ask up to the first stored candle: an empty or short answer must not move
            # requested_from back, or the missing candles would never be asked for again.
            older = source.fetch_closed(symbol, timeframe, start_ms, rows[0][0] + step_ms)
            if not older or older[-1][0] != rows[0][0]:
                raise HistoryDataError(
                    f"{label}: the older candles do not reach {_iso(rows[0][0])}; nothing was changed"
                )
            older = older[:-1]
        newer = source.fetch_closed(symbol, timeframe, rows[-1][0] + step_ms, now_ms)
    combined = _checked([*older, *rows, *newer], step_ms, label)
    if not combined:
        raise HistoryDataError(f"{label}: no closed candle since {_iso(start_ms)}")
    added = len(combined) - len(rows)
    if added or start_ms < requested_ms:
        manifest = _write(
            directory, symbol, timeframe, combined, source.source_id, min(start_ms, requested_ms)
        )
    return manifest, added


def load_history(
    symbol: str,
    timeframe: str,
    start: Optional[datetime] = None,
    end: Optional[datetime] = None,
    directory: Path = HISTORY_DIR,
) -> pd.DataFrame:
    """Stored candles with ``start <= open time < end``, shaped like ``DataFetcher.fetch_ohlcv``.

    ``None`` means from the first or up to the last stored candle. A range that is not
    inside the download (also an empty or reversed one) is refused instead of being
    returned short.
    """
    stored = _read(directory, symbol, timeframe)
    if stored is None:
        raise HistoryDataError(f"{symbol} {timeframe}: no history in {directory}; download it first")
    rows, manifest = stored
    requested_ms = _from_iso(manifest["requested_from"])
    covered_until_ms = rows[-1][0] + _step_ms(timeframe)
    start_ms = requested_ms if start is None else _to_ms(start)
    end_ms = covered_until_ms if end is None else _to_ms(end)
    if not requested_ms <= start_ms < end_ms <= covered_until_ms:
        raise HistoryDataError(
            f"{symbol} {timeframe}: the range is not inside the download, which runs from "
            f"{manifest['requested_from']} up to {_iso(covered_until_ms)}"
        )
    frame = pd.DataFrame(rows, columns=_COLUMNS)
    frame["timestamp"] = pd.to_datetime(frame["timestamp"], unit="ms", utc=True)
    frame.set_index("timestamp", inplace=True)
    if start is not None:
        frame = frame[frame.index >= start]
    if end is not None:
        frame = frame[frame.index < end]
    return frame


def _utc_date(text: str) -> datetime:
    try:
        day = date.fromisoformat(text)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"expected YYYY-MM-DD, got {text!r}") from exc
    return datetime(day.year, day.month, day.day, tzinfo=timezone.utc)


def main(
    argv: Optional[list[str]] = None,
    *,
    source: Optional[CcxtHistorySource] = None,
    directory: Path = HISTORY_DIR,
) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m trade_tool.market_data.history",
        description="Download closed candles of the watchlist pairs, adding only missing ones.",
    )
    parser.add_argument("--from", dest="start", required=True, type=_utc_date, metavar="YYYY-MM-DD")
    parser.add_argument("--timeframe", required=True, choices=TIMEFRAMES)
    args = parser.parse_args(argv)

    if source is None:
        source = CcxtHistorySource()
    try:
        now_ms = source.server_time_ms()
    except MarketDataError as exc:
        print(f"FAILED: {exc}", file=sys.stderr)
        return 1
    failed = 0
    for symbol in WATCHLIST:
        try:
            manifest, added = update_history(
                source, symbol, args.timeframe, args.start, now_ms, directory
            )
        except (HistoryDataError, MarketDataError, OSError) as exc:
            failed += 1
            print(f"{symbol} {args.timeframe}: FAILED: {exc}", file=sys.stderr)
            continue
        print(
            f"{symbol} {args.timeframe}: {manifest['count']} candles (+{added}), "
            f"{manifest['first_candle']} .. {manifest['last_candle']}, {len(manifest['gaps'])} gaps"
        )
    print(f"History folder: {Path(directory).resolve()}")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
