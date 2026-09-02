"""Validation utilities for normalized market data (Gate A).

Provides reusable, deterministic validation functions for daily OHLCV
data frames and market data results.
"""

from __future__ import annotations

import math
import numpy as np
import pandas as pd

from trade_tool.market_data.provider import _REQUIRED_COLUMNS, _is_utc_datetimeindex


def validate_daily_ohlcv(candles: pd.DataFrame) -> None:
    """Strictly validate that a DataFrame satisfies the normalized daily OHLCV contract.

    Args:
        candles: pandas DataFrame containing daily OHLCV data.

    Raises:
        TypeError: If *candles* is not a pandas DataFrame.
        ValueError: If *candles* is empty, missing required columns, has an invalid
            or unaligned index, contains non-finite numbers, non-positive prices,
            negative volumes, or violated OHLC price consistency invariants.
    """
    if not isinstance(candles, pd.DataFrame):
        raise TypeError(f"candles must be a pd.DataFrame, got {type(candles).__name__}")

    if candles.empty:
        raise ValueError("candles DataFrame must not be empty")

    missing_cols = _REQUIRED_COLUMNS - set(candles.columns)
    if missing_cols:
        raise ValueError(f"candles missing required columns: {sorted(missing_cols)}")

    # Index validation: timezone-aware UTC DatetimeIndex
    if not _is_utc_datetimeindex(candles.index):
        raise ValueError("candles index must be a timezone-aware UTC DatetimeIndex")

    if not candles.index.is_monotonic_increasing:
        raise ValueError("candles index must be sorted ascending by timestamp")

    if candles.index.duplicated().any():
        raise ValueError("candles index must not contain duplicate timestamps")

    # Values validation: finite numeric checks
    for col in ("open", "high", "low", "close", "volume"):
        series = candles[col]
        # Check numeric type
        if not pd.api.types.is_numeric_dtype(series):
            raise ValueError(f"Column '{col}' must be numeric")

        # Check for NaN / null values
        if series.isna().any():
            raise ValueError(f"Column '{col}' contains NaN or missing values")

        # Check for inf
        if np.isinf(series).any():
            raise ValueError(f"Column '{col}' contains infinite values (inf)")

    # Price positivity checks (prices must be strictly positive)
    for col in ("open", "high", "low", "close"):
        if (candles[col] <= 0).any():
            min_val = candles[col].min()
            raise ValueError(
                f"Column '{col}' prices must be strictly positive (> 0.0), "
                f"found minimum value {min_val}"
            )

    # Volume non-negativity check (volume must be >= 0.0)
    if (candles["volume"] < 0).any():
        min_vol = candles["volume"].min()
        raise ValueError(f"Volume must be non-negative (>= 0.0), found {min_vol}")

    # OHLC price relationship invariants:
    # high must be >= open, close, low
    # low must be <= open, close, high
    if (candles["high"] < candles["low"]).any():
        raise ValueError("OHLC invariant violation: high is less than low")

    if (candles["high"] < candles["open"]).any():
        raise ValueError("OHLC invariant violation: high is less than open")

    if (candles["high"] < candles["close"]).any():
        raise ValueError("OHLC invariant violation: high is less than close")

    if (candles["low"] > candles["open"]).any():
        raise ValueError("OHLC invariant violation: low is greater than open")

    if (candles["low"] > candles["close"]).any():
        raise ValueError("OHLC invariant violation: low is greater than close")
