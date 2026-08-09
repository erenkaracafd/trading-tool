"""Market-data timing utilities — pure functions, no I/O, no provider imports.

Phase 2A4A: timeframe duration, candle completion, expected candle-open
boundary, freshness classification, and gap detection for 24/7 markets.

All functions accept explicit timestamps.  No ``datetime.now()`` calls.
No session registry.  No venue constants.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone

import pandas as pd

from trade_tool.instruments import Timeframe
from trade_tool.market_data.provider import DataFreshness

# ---------------------------------------------------------------------------
# Timeframe → timedelta
# ---------------------------------------------------------------------------

_TIMEFRAME_RE = re.compile(r"^([1-9]\d*)([mhd])$")

_UNIT_TO_KW = {"m": "minutes", "h": "hours", "d": "days"}


def timeframe_to_timedelta(timeframe: Timeframe) -> timedelta:
    """Return the duration of *timeframe* as a ``timedelta``.

    Supported units: ``m`` (minutes), ``h`` (hours), ``d`` (days).

    Raises:
        TypeError: *timeframe* is not a ``Timeframe``.
        ValueError: *timeframe* has an unsupported unit.
    """
    if not isinstance(timeframe, Timeframe):
        raise TypeError(
            f"timeframe must be Timeframe, got {type(timeframe).__name__!r}"
        )
    m = _TIMEFRAME_RE.match(timeframe.value)
    # Timeframe guarantees the value matches at construction time
    amount = int(m.group(1))  # type: ignore[union-attr]
    unit = m.group(2)  # type: ignore[union-attr]
    if unit not in _UNIT_TO_KW:
        raise ValueError(f"unsupported timeframe unit: {unit!r}")
    return timedelta(**{_UNIT_TO_KW[unit]: amount})


# ---------------------------------------------------------------------------
# Candle completion
# ---------------------------------------------------------------------------

_UTC = timezone.utc


def _check_utc_datetime(dt: datetime, label: str) -> None:
    """Raise ``ValueError`` if *dt* is not timezone-aware UTC."""
    if dt.tzinfo is None:
        raise ValueError(f"{label} must be timezone-aware, got naive datetime")
    if dt.utcoffset() != timedelta(0):
        raise ValueError(
            f"{label} must be UTC, got offset {dt.utcoffset()}"
        )


def is_last_candle_complete(
    last_candle_time: datetime,
    timeframe: Timeframe,
    received_at: datetime,
) -> bool:
    """Return ``True`` if the candle that opened at *last_candle_time* has closed.

    A candle is complete when ``received_at >= last_candle_time + duration``.
    Equality means complete.

    Args:
        last_candle_time: Candle-open timestamp (UTC).
        timeframe: Candle interval.
        received_at: Time the data was received (UTC).

    Raises:
        ValueError: Timestamps are not UTC, or *received_at* precedes
            *last_candle_time*.
        TypeError: *timeframe* is not a ``Timeframe``.
    """
    _check_utc_datetime(last_candle_time, "last_candle_time")
    _check_utc_datetime(received_at, "received_at")
    if received_at < last_candle_time:
        raise ValueError(
            f"received_at {received_at!r} must not precede "
            f"last_candle_time {last_candle_time!r}"
        )

    duration = timeframe_to_timedelta(timeframe)
    close_time = last_candle_time + duration
    return received_at >= close_time


# ---------------------------------------------------------------------------
# Expected current candle open (UTC-aligned buckets)
# ---------------------------------------------------------------------------

_EPOCH = datetime(1970, 1, 1, tzinfo=_UTC)


def expected_current_candle_open(
    received_at: datetime,
    timeframe: Timeframe,
) -> datetime:
    """Return the UTC candle-open boundary that contains *received_at*.

    Uses epoch-aligned flooring: the returned value is the most recent
    ``N × duration`` boundary (measured from the Unix epoch) that is
    ≤ *received_at*.

    Args:
        received_at: UTC-aware datetime.
        timeframe: Candle interval.

    Raises:
        ValueError: *received_at* is not UTC.
        TypeError: *timeframe* is not a ``Timeframe``.
    """
    _check_utc_datetime(received_at, "received_at")
    duration = timeframe_to_timedelta(timeframe)
    intervals_since_epoch = (received_at - _EPOCH) // duration
    return _EPOCH + intervals_since_epoch * duration


# ---------------------------------------------------------------------------
# Freshness classification (24/7 markets)
# ---------------------------------------------------------------------------


def classify_freshness_24_7(
    last_candle_time: datetime,
    timeframe: Timeframe,
    received_at: datetime,
) -> DataFreshness:
    """Classify data freshness for a 24/7 market.

    The returned data is **FRESH** when ``last_candle_time`` is either the
    **current** candle open (the provider included the forming candle) or the
    **previous** candle open (the provider returned only completed candles).

    The data is **STALE** when ``last_candle_time`` is older than the
    previous candle open.

    ``last_candle_time > current_open`` is logically impossible and raises
    ``ValueError``.

    Args:
        last_candle_time: Candle-open timestamp of the last row in the
            returned data (UTC).
        timeframe: Candle interval.
        received_at: Time the data was received (UTC).

    Returns:
        ``DataFreshness.FRESH`` or ``DataFreshness.STALE`` (never ``UNKNOWN``).

    Raises:
        ValueError: Timestamps are not UTC, or *last_candle_time* is in
            the future relative to *received_at*.
    """
    _check_utc_datetime(last_candle_time, "last_candle_time")
    _check_utc_datetime(received_at, "received_at")

    # -- candle-grid alignment ------------------------------------------------
    # *last_candle_time* must itself sit on the timeframe's UTC candle grid.
    # A timestamp like 14:30 is not a valid 1h candle open.
    aligned = expected_current_candle_open(last_candle_time, timeframe)
    if last_candle_time != aligned:
        raise ValueError(
            f"last_candle_time {last_candle_time!r} is not aligned to the "
            f"{timeframe.value} candle grid (expected {aligned!r})"
        )

    current_open = expected_current_candle_open(received_at, timeframe)
    duration = timeframe_to_timedelta(timeframe)
    previous_open = current_open - duration

    if last_candle_time > current_open:
        raise ValueError(
            f"last_candle_time {last_candle_time!r} is after "
            f"current candle open {current_open!r}"
        )

    if last_candle_time == current_open or last_candle_time == previous_open:
        return DataFreshness.FRESH

    # last_candle_time < previous_open
    return DataFreshness.STALE


# ---------------------------------------------------------------------------
# Gap detection (24/7)
# ---------------------------------------------------------------------------


def _is_utc_datetimeindex(idx: pd.Index) -> bool:
    return (
        isinstance(idx, pd.DatetimeIndex)
        and idx.tz is not None
        and str(idx.tz) == "UTC"
    )


def detect_gaps_24_7(
    candles: pd.DataFrame,
    timeframe: Timeframe,
) -> bool:
    """Return ``True`` if consecutive candle timestamps have a gap > one interval.

    For 24/7 markets, every missing candle is a genuine data gap — there are
    no session breaks.  Single-row and empty DataFrames are gap-free.

    Args:
        candles: OHLCV DataFrame with a UTC ``DatetimeIndex``.
        timeframe: Expected candle interval.

    Raises:
        ValueError: Index is not a UTC ``DatetimeIndex``.
        TypeError: *timeframe* is not a ``Timeframe``.
    """
    if len(candles) == 0:
        return False

    if not _is_utc_datetimeindex(candles.index):
        raise ValueError("candles index must be a timezone-aware UTC DatetimeIndex")

    if len(candles) == 1:
        return False

    expected = timeframe_to_timedelta(timeframe)
    deltas = candles.index.to_series().diff().dropna()
    return bool((deltas > expected).any())
