"""The state of a market, from its closed days (DEC-17).

No page and no network: pandas and the indicators, nothing else. What each word
means stands in the plan under "For DEC-17"; the page puts it into Turkish.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta

import pandas as pd

from trade_tool.indicators import TechnicalIndicators

_AVERAGE_DAYS = 200
_CHANGE_DAYS = 14  # daily changes of the volatility where there are closes only
_ATR_DAYS = 14  # the days that ATR14 needs
_PEAK_WINDOW = timedelta(days=364)  # 52 weeks


@dataclass(frozen=True)
class MarketState:
    """A market after its last closed day. ``None`` where the history is too short."""

    day: date
    close: float
    change_pct: float | None  # of the close from the close before it
    distance_pct: float | None  # of the close from the average of the last 200 closes
    rising: bool | None
    turned: bool  # the close before was on the other side of the average of its day
    volatility_pct: float | None  # what volatility_measure names
    volatility: str | None  # "calm", "normal" or "restless"
    volatility_measure: str  # "atr": ATR14 in percent of the close; "daily_change": see below
    peak_day: date
    fall_pct: float  # of the close from the peak: 0 or negative


def market_state(candles: pd.DataFrame, *, year: int) -> MarketState:
    """The state after the last of *candles*: closed days, oldest first.

    *year* is the number of daily candles in a year: 365 for crypto, 252 for stocks
    and funds. *candles* are not changed.
    """
    # atr_pct has a value from the first candle on; ATR14 is there from the 14th
    atr = TechnicalIndicators.atr_pct(candles).iloc[_ATR_DAYS - 1:]
    return _state(candles["close"], atr, "atr", year)


def closes_state(closes: pd.Series, *, year: int) -> MarketState:
    """The state of a market that has closes only, such as the BIST 100 of the central bank.

    As ``market_state``, but the volatility is the average size of the last 14 daily changes in
    percent (``"daily_change"``). *closes* is a series by day, oldest first, and is not changed.
    """
    closes = closes.set_axis(pd.to_datetime(closes.index))  # days may come as dates
    changes = closes.pct_change().abs() * 100
    movement = changes.rolling(_CHANGE_DAYS).mean().dropna()
    return _state(closes, movement, "daily_change", year)


def _state(close: pd.Series, movement: pd.Series, measure: str, year: int) -> MarketState:
    """What both kinds of history share; *movement* is the volatility of each day."""
    last = float(close.iloc[-1])
    change = (last / float(close.iloc[-2]) - 1) * 100 if len(close) > 1 else None

    distance = rising = None
    turned = False
    if len(close) >= _AVERAGE_DAYS:
        average = float(close.iloc[-_AVERAGE_DAYS:].mean())
        distance = (last / average - 1) * 100
        rising = last > average
        if len(close) > _AVERAGE_DAYS:  # the day before has a direction of its own
            before = float(close.iloc[-_AVERAGE_DAYS - 1:-1].mean())
            turned = (float(close.iloc[-2]) > before) != rising

    now = float(movement.iloc[-1]) if len(movement) else None
    volatility = None
    if len(movement) >= year / 2:  # half a year of values
        past = movement.iloc[-year:]
        if now < past.quantile(1 / 3):
            volatility = "calm"
        elif now > past.quantile(2 / 3):
            volatility = "restless"
        else:
            volatility = "normal"

    recent = close[close.index >= close.index[-1] - _PEAK_WINDOW]
    peak = float(recent.max())
    return MarketState(
        day=close.index[-1].date(),
        close=last,
        change_pct=change,
        distance_pct=distance,
        rising=rising,
        turned=turned,
        volatility_pct=now,
        volatility=volatility,
        volatility_measure=measure,
        peak_day=recent[recent == peak].index[-1].date(),  # of equal peaks the latest
        fall_pct=(last / peak - 1) * 100,
    )
