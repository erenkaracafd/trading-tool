"""The prepared data of the BIST rules on disk (M5-7).

A folder holds ``market.csv``, one row per trading day of the exchange (``day``, the price
index ``bist100``, the return index ``bist100_return`` and ``usd_try``, the TRY for one
dollar), and ``stocks/<CODE>.csv``, one row per day on which the stock traded (``day`` and
``STOCK_COLUMNS``; ``split`` and ``dividend`` as in ``Bar``, ``member`` 1 on a day in the
BIST 100). ``read`` refuses data that cannot be true. Its messages name a file and a day,
never a price.
"""

from __future__ import annotations

import hashlib
import io
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Mapping, Optional

import numpy as np
import pandas as pd

from trade_tool.stocks.model import Bar

MARKET_COLUMNS = ("bist100", "bist100_return", "usd_try")
STOCK_COLUMNS = (
    "open", "high", "low", "close", "volume", "value", "split", "dividend", "member",
)


class MarketDataError(ValueError):
    """The data folder cannot be used."""


@dataclass(frozen=True)
class Market:
    """What the exchange and each stock did, indexed by day.

    ``index`` has ``MARKET_COLUMNS`` and one row per trading day; ``stocks`` maps a code to
    its rows with ``STOCK_COLUMNS``. ``sha256`` covers the files that ``read`` read.
    """

    index: pd.DataFrame
    stocks: Mapping[str, pd.DataFrame]
    sha256: Optional[str] = None

    @property
    def days(self) -> list[date]:
        return list(self.index.index.date)

    def by_day(self, column: str) -> dict[date, float]:
        """One column of ``index``, as ``figures`` takes it."""
        return dict(zip(self.days, self.index[column].tolist()))

    def bars(self) -> dict[str, dict[date, Bar]]:
        """Every bar of every stock, as the engine takes them."""
        columns = ("open", "high", "low", "close", "split", "dividend")
        return {
            code: dict(zip(
                frame.index.date,
                map(Bar, *(frame[column].tolist() for column in columns)),
            ))
            for code, frame in self.stocks.items()
        }


def write(folder: Path | str, market: Market) -> None:
    """Write *market*, and remove the files of stocks that it does not hold."""
    folder = Path(folder)
    (folder / "stocks").mkdir(parents=True, exist_ok=True)
    for path in (folder / "stocks").glob("*.csv"):
        if path.stem not in market.stocks:
            path.unlink()
    _write_csv(folder / "market.csv", market.index[list(MARKET_COLUMNS)])
    for code, frame in market.stocks.items():
        rows = frame[list(STOCK_COLUMNS)]
        if rows["member"].dtype == bool:
            rows = rows.assign(member=rows["member"].astype(int))
        _write_csv(folder / "stocks" / f"{code}.csv", rows)


def read(folder: Path | str) -> Market:
    """The data of *folder*, checked."""
    folder = Path(folder)
    digest = hashlib.sha256()
    index = _read_csv(folder, "market.csv", MARKET_COLUMNS, digest)
    names = sorted(path.name for path in (folder / "stocks").glob("*.csv"))
    if not names:
        raise MarketDataError(f"{(folder / 'stocks').as_posix()}: no stock files")
    stocks = {}
    for name in names:
        frame = _read_csv(folder, f"stocks/{name}", STOCK_COLUMNS, digest)
        _refuse(f"stocks/{name}", frame.index, ~frame.index.isin(index.index),
                "the day is not in market.csv")
        high, low = frame["high"], frame["low"]
        _refuse(f"stocks/{name}", frame.index,
                (high < frame[["open", "low", "close"]].max(axis=1))
                | (low > frame[["open", "high", "close"]].min(axis=1)),
                "the high or the low is on the wrong side")
        stocks[Path(name).stem] = frame
    return Market(index, stocks, digest.hexdigest())


def _write_csv(path: Path, frame: pd.DataFrame) -> None:
    frame.to_csv(path, index_label="day", date_format="%Y-%m-%d", lineterminator="\n")


def _read_csv(folder: Path, name: str, columns: tuple[str, ...], digest) -> pd.DataFrame:
    """One file, indexed by its days: sorted, none twice, and every value one that can be."""
    try:
        content = (folder / name).read_bytes()
    except FileNotFoundError:
        raise MarketDataError(f"{(folder / name).as_posix()}: the file is missing") from None
    digest.update(f"{name}\0{len(content)}\0".encode() + content)
    try:
        frame = pd.read_csv(
            io.BytesIO(content), index_col=False, dtype={"day": str}, float_precision="round_trip"
        )
    except ValueError:  # pandas' parser errors, and bytes that are not text
        raise MarketDataError(f"{name}: not a CSV file") from None
    for column in ("day", *columns):
        if column not in frame.columns:
            raise MarketDataError(f"{name}: the column {column} is missing")
    if frame.empty:
        raise MarketDataError(f"{name}: no rows")

    days = pd.DatetimeIndex(pd.to_datetime(frame["day"], format="%Y-%m-%d", errors="coerce"))
    if days.hasnans:
        row = int(np.flatnonzero(days.isna())[0]) + 2  # the header is row 1
        raise MarketDataError(f"{name} row {row}: the day is missing or not a date")
    _refuse(name, days, np.r_[False, days[1:] <= days[:-1]],
            "the days are not sorted, or one is there twice")

    for column in columns:
        numbers = pd.to_numeric(frame[column], errors="coerce")
        if column == "member":
            wrong, problem = ~numbers.isin((0, 1)), "is not 0 or 1"
        elif column == "dividend":
            wrong, problem = ~(np.isfinite(numbers) & (numbers >= 0)), "is missing or negative"
        else:
            wrong, problem = ~(np.isfinite(numbers) & (numbers > 0)), "is missing or not positive"
        _refuse(name, days, wrong, f"{column} {problem}")
    values = frame[list(columns)]
    values.index = days.rename("day")
    return values


def _refuse(name: str, days: pd.DatetimeIndex, wrong, problem: str) -> None:
    """Raise for the first day of *days* on which *wrong* holds."""
    found = np.flatnonzero(np.asarray(wrong))
    if found.size:
        raise MarketDataError(f"{name} {days[found[0]]:%Y-%m-%d}: {problem}")
