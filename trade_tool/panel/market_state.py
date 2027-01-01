"""The state of a market, from its closed daily candles (DEC-17).

No page and no network: pandas and the indicators, nothing else. What each word
means stands in the plan under "For DEC-17"; the page puts it into Turkish.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta

import pandas as pd

from trade_tool.indicators import TechnicalIndicators

_AVERAGE_DAYS = 200
_PEAK_WINDOW = timedelta(days=364)  # 52 weeks


@dataclass(frozen=True)
class MarketState:
    """A market after its last closed day. ``None`` where the history is too short."""

    day: date
    close: float
    distance_pct: float | None  # of the close from the average of the last 200 closes
    rising: bool | None
    volatility_pct: float  # ATR14 in percent of the close
    volatility: str | None  # "calm", "normal" or "restless"
    peak_day: date
    fall_pct: float  # of the close from the peak: 0 or negative


def market_state(candles: pd.DataFrame, *, year: int) -> MarketState:
    """The state after the last of *candles*: closed days, oldest first.

    *year* is the number of daily candles in a year: 365 for crypto, 252 for stocks
    and funds. *candles* are not changed.
    """
    close = candles["close"]
    last = float(close.iloc[-1])

    distance = rising = None
    if len(close) >= _AVERAGE_DAYS:
        average = float(close.iloc[-_AVERAGE_DAYS:].mean())
        distance = (last / average - 1) * 100
        rising = last > average

    atr = TechnicalIndicators.atr_pct(candles)
    now = float(atr.iloc[-1])
    volatility = None
    if len(atr) >= year / 2:  # half a year of values
        past = atr.iloc[-year:]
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
        distance_pct=distance,
        rising=rising,
        volatility_pct=now,
        volatility=volatility,
        peak_day=recent[recent == peak].index[-1].date(),  # of equal peaks the latest
        fall_pct=(last / peak - 1) * 100,
    )
