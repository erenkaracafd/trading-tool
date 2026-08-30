"""Deterministic candle freshness classification for 24/7 crypto markets.

This module provides pure, UI-independent market data timing classification.
It does not import Streamlit, CLI, execution, or risk modules.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from enum import Enum
from typing import Callable, Optional

import pandas as pd

from trade_tool.signals import get_confirmed_row


class FreshnessState(str, Enum):
    """Observed 24/7 crypto candle freshness classification."""

    FRESH = "FRESH"
    STALE = "STALE"
    FUTURE = "FUTURE"
    UNKNOWN = "UNKNOWN"


@dataclass(frozen=True)
class CandleFreshness:
    """Normalized timestamps and age for a symbol's candle data."""

    state: FreshnessState
    live_at: Optional[datetime] = None
    confirmed_at: Optional[datetime] = None
    age: Optional[timedelta] = None


_CRYPTO_TIMEFRAME_DURATIONS = {
    "15m": timedelta(minutes=15),
    "1h": timedelta(hours=1),
    "4h": timedelta(hours=4),
    "1d": timedelta(days=1),
}
_DATETIME_TYPE = datetime


def _aware_utc(value) -> Optional[datetime]:
    """Return an aware UTC datetime, rejecting malformed and naive values."""
    if not isinstance(value, _DATETIME_TYPE) or value.tzinfo is None:
        return None
    try:
        if value.utcoffset() is None:
            return None
        return value.astimezone(timezone.utc)
    except (OverflowError, TypeError, ValueError):
        return None


def classify_crypto_freshness(
    df: pd.DataFrame,
    timeframe: str,
    *,
    now: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
) -> CandleFreshness:
    """Classify observed 24/7 crypto candle timing without changing behavior.

    - FRESH: candle age <= 2 * timeframe duration
    - STALE: candle age > 2 * timeframe duration
    - FUTURE: candle timestamp is more than 60s in the future
    - UNKNOWN: invalid DataFrame, missing duration, or negative/unparseable age
    """
    duration = _CRYPTO_TIMEFRAME_DURATIONS.get(timeframe)
    if duration is None or not isinstance(df, pd.DataFrame) or df.empty:
        return CandleFreshness(FreshnessState.UNKNOWN)

    try:
        observed_now = _aware_utc(now())
        live_at = _aware_utc(df.index[-1])
        confirmed_at = _aware_utc(get_confirmed_row(df).name)
    except (IndexError, KeyError, TypeError, ValueError):
        return CandleFreshness(FreshnessState.UNKNOWN)
    if observed_now is None or live_at is None or confirmed_at is None:
        return CandleFreshness(FreshnessState.UNKNOWN)

    try:
        age = observed_now - live_at
    except (OverflowError, TypeError):
        return CandleFreshness(FreshnessState.UNKNOWN)
    if age < -timedelta(seconds=60):
        state = FreshnessState.FUTURE
    elif age < timedelta(0):
        state = FreshnessState.UNKNOWN
    elif age <= 2 * duration:
        state = FreshnessState.FRESH
    else:
        state = FreshnessState.STALE
    return CandleFreshness(state, live_at, confirmed_at, age)


def _format_utc(value: Optional[datetime]) -> str:
    return value.isoformat().replace("+00:00", "Z") if value is not None else "Unknown"


def _format_age(age: Optional[timedelta]) -> str:
    if age is None or age < timedelta(0):
        return "Unknown/anomaly"
    total_seconds = int(age.total_seconds())
    days, remainder = divmod(total_seconds, 86400)
    hours, remainder = divmod(remainder, 3600)
    minutes, seconds = divmod(remainder, 60)
    if days:
        return f"{days}d {hours}h"
    if hours:
        return f"{hours}h {minutes}m"
    if minutes:
        return f"{minutes}m {seconds}s"
    return f"{seconds}s"
