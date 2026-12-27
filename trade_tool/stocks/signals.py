"""Which stocks a version of the BIST rules wants to buy and sell at each close (M5-6).

The histories keep the prices and shares of each day. For the indicators they are adjusted
without looking ahead: with C the product of the splits up to and including a day, prices are
multiplied by C and volumes divided by it. Dividends are never adjusted for. ``atr`` and the
candidates answer in the prices of the day again.
"""

from __future__ import annotations

from datetime import date
from typing import Mapping, Sequence

import numpy as np
import pandas as pd

from trade_tool.indicators import TechnicalIndicators
from trade_tool.stocks.model import Candidate, Decision
from trade_tool.stocks.rules import (
    ADX_DAYS,
    ATR_DAYS,
    DEVIATION_DAYS,
    KEPT_RANKS,
    MEDIAN_DAYS,
    RETURN_DAYS,
    RSI_DAYS,
    STOCKS_PER_DAY,
    VOLUME_DAYS,
    Version,
)

# A split must leave no trace in the adjusted numbers, or equal prices stop being equal.
_PRICE_DECIMALS = 8
_VOLUME_DECIMALS = 2
_NO_DEVIATION = 1e-6  # in percent: below it is rounding; one tick in 20 days is far above


def _days(values, name: str) -> pd.DatetimeIndex:
    """*values* as days, in order and none twice."""
    days = pd.DatetimeIndex(values)
    if days.tz is not None or not (days == days.normalize()).all():
        raise ValueError(f"{name}: days are needed, not times")
    if not (days.is_monotonic_increasing and days.is_unique):
        raise ValueError(f"{name}: the days are not sorted, or one is there twice")
    return days


def _indicators(history: pd.DataFrame, version: Version) -> dict[str, np.ndarray]:
    """What the rules need to know about one stock, for each day on which it traded.

    ``met``: every condition of a purchase holds. ``key``: the smaller, the more wanted.
    An indicator counts only when the stock has enough rows of its own.
    """
    factor = history["split"].cumprod()
    adjusted = pd.DataFrame(
        {name: (history[name] * factor).round(_PRICE_DECIMALS) for name in ("open", "high", "low", "close")}
    )
    adjusted["volume"] = (history["volume"] / factor).round(_VOLUME_DECIMALS)
    close = adjusted["close"]
    rows = np.arange(1, len(history) + 1)
    atr = TechnicalIndicators.atr(adjusted, ATR_DAYS).where(rows >= ATR_DAYS)
    rsi = TechnicalIndicators.rsi(adjusted, RSI_DAYS)

    # A candidate carries its ATR14, so its 14 rows are asked for, and they cover RSI(5) too.
    met = pd.Series(rows >= ATR_DAYS, index=history.index)
    if version.breakout_days:
        high = TechnicalIndicators.prior_high(adjusted, version.breakout_days)  # NaN until enough
        met &= close > high
    if version.trend_ema:
        trend = TechnicalIndicators.ema(adjusted, version.trend_ema)
        met &= (rows >= version.trend_ema) & (close > trend)
        if version.fast_ema:
            met &= TechnicalIndicators.ema(adjusted, version.fast_ema) > trend
    if version.trend_sma:
        met &= (rows >= version.trend_sma) & (close > TechnicalIndicators.sma(adjusted, version.trend_sma))
    if version.min_adx is not None:
        met &= TechnicalIndicators.adx(adjusted, ADX_DAYS) > version.min_adx  # NaN until 28 rows
    if version.min_volume_ratio is not None:
        average = TechnicalIndicators.volume_sma(adjusted, VOLUME_DAYS)
        met &= (rows >= VOLUME_DAYS) & (adjusted["volume"] > version.min_volume_ratio * average)
    if version.max_rsi is not None:
        met &= rsi < version.max_rsi
    if version.close_above_open:
        met &= close > adjusted["open"]

    if version.rebalance_days:  # the rank: the return over the deviation, the highest first
        daily = TechnicalIndicators.returns(adjusted).where(rows > 1)  # the first day has none
        deviation = daily.rolling(DEVIATION_DAYS).std()
        gain = TechnicalIndicators.returns(adjusted, RETURN_DAYS).where(rows > RETURN_DAYS)
        key = -gain / deviation.where(deviation > _NO_DEVIATION)
    elif version.breakout_days:  # the distance above the broken high in ATR14, the smallest first
        key = (close - high) / atr
    else:  # the lowest RSI(5) first
        key = rsi
    return {
        "met": met.to_numpy(dtype=bool),
        "key": key.to_numpy(dtype=float),
        "relative_volume": TechnicalIndicators.relative_volume(adjusted, VOLUME_DAYS).to_numpy(dtype=float),
        "close": history["close"].to_numpy(dtype=float),
        "atr": (atr / factor).to_numpy(dtype=float),
    }


def _index_above_average(days: pd.DatetimeIndex, closes: pd.Series, period: int) -> np.ndarray:
    """Per trading day, whether the BIST 100 closes above the average of its last *period* closes."""
    closes = closes.dropna()
    numbers = days.get_indexer(_days(closes.index, "BIST 100"))
    average = TechnicalIndicators.sma(closes.to_frame("close"), period)
    above = (closes > average) & (np.arange(1, len(closes) + 1) >= period)
    open_days = np.zeros(len(days), bool)  # a day without a close of the index stays shut
    open_days[numbers[numbers >= 0]] = above.to_numpy()[numbers >= 0]
    return open_days


class RuleStrategy:
    """The ``Strategy`` of ``model.py`` for one version of the rules.

    *histories*: per stock, one row per day on which it traded, indexed by day, with ``open``,
    ``high``, ``low``, ``close``, ``volume``, ``value``, ``split``, ``dividend`` and
    ``member``. *index_closes*: the closes of the BIST 100, indexed by day. *trading_days*: the
    days of the exchange. *first_day*: one of them, the first day of the run, from which B4
    counts its rebalancing days.
    """

    def __init__(
        self,
        version: Version,
        histories: Mapping[str, pd.DataFrame],
        index_closes: pd.Series,
        trading_days: Sequence[date],
        first_day: date,
    ) -> None:
        days = _days(trading_days, "trading days")
        self._version = version
        self._numbers = {day: number for number, day in enumerate(days.date)}
        self._first = self._number(first_day)
        self._symbols = sorted(histories)  # the columns, so that a tie ends with the name
        self._columns = {symbol: column for column, symbol in enumerate(self._symbols)}
        shape = (len(days), len(self._symbols))
        self._traded = np.zeros(shape, bool)
        self._member = np.zeros(shape, bool)
        self._table = {"met": np.zeros(shape, bool)}
        self._table.update({name: np.full(shape, np.nan) for name in ("key", "relative_volume", "close", "atr")})
        value = np.zeros(shape)  # a day on which a stock did not trade counts as 0
        for column, symbol in enumerate(self._symbols):
            history = histories[symbol]
            numbers = days.get_indexer(_days(history.index, symbol))  # -1: not a trading day
            known = numbers >= 0
            rows = numbers[known]
            self._traded[rows, column] = True
            self._member[rows, column] = history["member"].to_numpy(dtype=bool)[known]
            value[rows, column] = history["value"].to_numpy(dtype=float)[known]
            for name, values in _indicators(history, version).items():
                self._table[name][rows, column] = values[known]
        self._median = pd.DataFrame(value).rolling(MEDIAN_DAYS, min_periods=1).median().to_numpy()
        self._index_open = _index_above_average(days, index_closes, version.index_days)

    def atr(self, day: date, symbol: str) -> float:
        atr = float(self._table["atr"][self._number(day), self._columns[symbol]])
        if np.isnan(atr):
            raise ValueError(f"{symbol} has no ATR{ATR_DAYS} on {day}")
        return atr

    def decide(self, day: date, held: Sequence[str]) -> Decision:
        today = self._number(day)
        if self._version.rebalance_days:
            return self._rebalance(today, held)
        if not self._index_open[today]:
            return Decision()
        met = self._table["met"]
        wanted = [c for c in self._stocks_of_the_day(today) if met[today, c] and self._symbols[c] not in held]
        return Decision(buys=self._candidates(today, self._ordered(today, wanted)))

    def _rebalance(self, today: int, held: Sequence[str]) -> Decision:
        since_start = today - self._first
        if since_start < 0 or since_start % self._version.rebalance_days:
            return Decision()
        of_the_day = self._stocks_of_the_day(today)
        held_and_traded = [c for c in (self._columns[s] for s in held) if self._traded[today, c]]
        met, key = self._table["met"], self._table["key"]
        together = {*of_the_day, *held_and_traded}
        rankable = [c for c in together if met[today, c] and not np.isnan(key[today, c])]
        ranked = self._ordered(today, rankable)
        rank = {c: number for number, c in enumerate(ranked, start=1)}
        # A stock above its average that has no rank (no deviation) is neither sold nor bought.
        sells = tuple(
            self._symbols[c] for c in held_and_traded if not met[today, c] or rank.get(c, 0) > KEPT_RANKS
        )
        buys: tuple[Candidate, ...] = ()
        if self._index_open[today]:  # what is not held is a stock of the day
            buys = self._candidates(today, [c for c in ranked if self._symbols[c] not in held])
        return Decision(buys=buys, sells=sells)

    def _stocks_of_the_day(self, today: int) -> list[int]:
        """Of the members that traded today, those with the highest median of value."""
        members = np.flatnonzero(self._member[today])
        order = np.argsort(-self._median[today, members], kind="stable")  # ties: the name
        return members[order][:STOCKS_PER_DAY].tolist()

    def _ordered(self, today: int, columns: list[int]) -> list[int]:
        """The most wanted first. Ties: relative volume, then median of value, then name."""
        key, volume = self._table["key"], self._table["relative_volume"]
        return sorted(columns, key=lambda c: (key[today, c], -volume[today, c], -self._median[today, c], c))

    def _candidates(self, today: int, columns: list[int]) -> tuple[Candidate, ...]:
        close, atr = self._table["close"], self._table["atr"]
        return tuple(
            Candidate(self._symbols[c], float(close[today, c]), float(atr[today, c])) for c in columns
        )

    def _number(self, day: date) -> int:
        if day not in self._numbers:
            raise ValueError(f"{day} is not a trading day")
        return self._numbers[day]
