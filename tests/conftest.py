"""Shared fixtures for Phase 0 characterization tests.

All fixtures use deterministic data — fixed seeds, known values, zero network calls.
"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path
from typing import Optional
from unittest.mock import MagicMock, patch

import numpy as np
import pandas as pd
import pytest

# Ensure the project root is on sys.path so tests can import from app.py.
sys.path.insert(0, str(Path(__file__).parent.parent))

# Tests must never open the ledger of a real paper run: drop its state folder
# before anything imports the configuration, which reads it once.
os.environ.pop("TRADE_TOOL_STATE_DIR", None)

from app import (  # noqa: E402
    DEFAULT_LIMIT,
    STORAGE_PATH,
    Portfolio,
    PositionRecord,
    SentimentAnalyzer,
    SignalGenerator,
    StrategyConfig,
    TechnicalIndicators,
    TradeExecutor,
    TradeRecord,
    compute_signals,
)


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

@pytest.fixture
def config() -> StrategyConfig:
    """Default strategy configuration."""
    return StrategyConfig()


# ---------------------------------------------------------------------------
# Deterministic OHLCV DataFrames
# ---------------------------------------------------------------------------

def _make_ohlcv(
    n: int,
    seed: int = 42,
    start_price: float = 100.0,
    drift: float = 0.0003,
    volatility: float = 0.018,
    start_date: str = "2024-01-01",
    freq: str = "1h",
) -> pd.DataFrame:
    """Build a deterministic OHLCV DataFrame from a seeded random walk.

    The close price follows a log-normal random walk. High/low are derived
    from close with small random spreads. Open is the previous close plus
    a tiny drift. Volume is log-normally distributed.

    All randomness is controlled by `seed` so the output is reproducible.

    Args:
        n: Number of rows.
        seed: Numpy random seed.
        start_price: Initial close price.
        drift: Mean log-return per period.
        volatility: Standard deviation of log-returns per period.
        start_date: First timestamp (UTC).
        freq: Pandas frequency string.

    Returns:
        DataFrame with columns [open, high, low, close, volume] and a
        UTC DatetimeIndex.
    """
    rng = np.random.default_rng(seed)
    log_returns = rng.normal(drift, volatility, n)
    close = start_price * np.cumprod(1 + log_returns)

    high_spread = np.abs(rng.normal(0, 0.004, n))
    low_spread = np.abs(rng.normal(0, 0.004, n))
    open_jitter = rng.normal(0, 0.001, n)

    df = pd.DataFrame(
        {
            "open": np.roll(close, 1) * (1 + open_jitter),
            "high": close * (1 + high_spread),
            "low": close * (1 - low_spread),
            "close": close,
            "volume": rng.lognormal(10, 0.8, n),
        },
        index=pd.date_range(start_date, periods=n, freq=freq, tz="UTC"),
    )

    # Fix row 0 open (np.roll wraps the last value).
    df.iloc[0, df.columns.get_loc("open")] = close[0] * 0.999

    # Ensure high >= max(open, close) and low <= min(open, close) on every row.
    for i in range(n):
        o = df["open"].iloc[i]
        c = df["close"].iloc[i]
        h = df["high"].iloc[i]
        l = df["low"].iloc[i]
        df.iloc[i, df.columns.get_loc("high")] = max(h, o, c)
        df.iloc[i, df.columns.get_loc("low")] = min(l, o, c)

    return df


@pytest.fixture
def ohlcv_300() -> pd.DataFrame:
    """300-row deterministic OHLCV DataFrame (seed=42)."""
    return _make_ohlcv(300, seed=42)


@pytest.fixture
def ohlcv_short() -> pd.DataFrame:
    """10-row DataFrame for warm-up edge-case tests."""
    return _make_ohlcv(10, seed=99)


@pytest.fixture
def ohlcv_flat() -> pd.DataFrame:
    """Flat prices — every close is exactly 100.0."""
    rng = np.random.default_rng(123)
    n = 100
    return pd.DataFrame(
        {
            "open": [100.0] * n,
            "high": [100.05] * n,
            "low": [99.95] * n,
            "close": [100.0] * n,
            "volume": rng.lognormal(10, 0.5, n),
        },
        index=pd.date_range("2024-06-01", periods=n, freq="1h", tz="UTC"),
    )


@pytest.fixture
def ohlcv_rising() -> pd.DataFrame:
    """Monotonically rising prices — close increases 1% per period."""
    n = 100
    close = 100.0 * (1.01 ** np.arange(n))
    return pd.DataFrame(
        {
            "open": np.roll(close, 1) * 1.001,
            "high": close * 1.005,
            "low": close * 0.995,
            "close": close,
            "volume": np.full(n, 1000.0),
        },
        index=pd.date_range("2024-07-01", periods=n, freq="1h", tz="UTC"),
    )


@pytest.fixture
def ohlcv_falling() -> pd.DataFrame:
    """Monotonically falling prices — close decreases 1% per period."""
    n = 100
    close = 100.0 * (0.99 ** np.arange(n))
    return pd.DataFrame(
        {
            "open": np.roll(close, 1) * 0.999,
            "high": close * 1.005,
            "low": close * 0.995,
            "close": close,
            "volume": np.full(n, 1000.0),
        },
        index=pd.date_range("2024-08-01", periods=n, freq="1h", tz="UTC"),
    )


# ---------------------------------------------------------------------------
# Signal-tagged DataFrames
# ---------------------------------------------------------------------------

@pytest.fixture
def signal_tagged_df(config: StrategyConfig, ohlcv_300: pd.DataFrame) -> pd.DataFrame:
    """300-row DataFrame with indicators and signal columns applied."""
    return compute_signals(ohlcv_300, config)


# ---------------------------------------------------------------------------
# Manually constructed rows for specific signal conditions
# ---------------------------------------------------------------------------

def _make_row(**overrides) -> pd.Series:
    """Create a single-row pd.Series with indicator defaults, overridden as needed.

    Defaults represent a neutral market — no signal should fire.
    """
    defaults = {
        "open": 100.0,
        "high": 102.0,
        "low": 98.0,
        "close": 100.0,
        "volume": 5000.0,
        "rsi": 50.0,
        "macd": 0.0,
        "macd_signal": 0.0,
        "macd_hist": 0.0,
        "sma200": 100.0,
        "long_entry": False,
        "long_exit": False,
        "short_entry": False,
        "short_exit": False,
    }
    defaults.update(overrides)
    return pd.Series(defaults)


@pytest.fixture
def row_long_entry_ready() -> pd.Series:
    """Row where all LONG entry conditions are met."""
    return _make_row(
        close=105.0,  # > sma200
        rsi=30.0,  # < 35 (oversold)
        macd=1.0,
        macd_signal=0.5,
        sma200=100.0,
        long_entry=True,
    )


@pytest.fixture
def row_short_entry_ready() -> pd.Series:
    """Row where all SHORT entry conditions are met."""
    return _make_row(
        close=95.0,  # < sma200
        rsi=75.0,  # > 70 (overbought)
        macd=-1.0,
        macd_signal=-0.5,
        sma200=100.0,
        short_entry=True,
    )


@pytest.fixture
def row_long_exit_ready() -> pd.Series:
    """Row where LONG exit conditions are met (RSI > 70)."""
    return _make_row(
        rsi=75.0,  # > 70
        long_exit=True,
    )


@pytest.fixture
def row_short_exit_ready() -> pd.Series:
    """Row where SHORT exit conditions are met (RSI < 35)."""
    return _make_row(
        rsi=30.0,  # < 35
        short_exit=True,
    )


# ---------------------------------------------------------------------------
# Temporary storage
# ---------------------------------------------------------------------------

@pytest.fixture
def temp_storage(tmp_path: Path) -> str:
    """Path to a temporary trades.json (does not exist yet)."""
    return str(tmp_path / "trades.json")


@pytest.fixture
def temp_storage_with_file(tmp_path: Path) -> str:
    """Path to a temporary trades.json that already exists (empty valid state)."""
    path = str(tmp_path / "trades.json")
    state = {
        "portfolio": {"cash": 1000.0, "active_positions": {}},
        "trade_log": [],
        "next_trade_id": 1,
        "next_position_id": 1,
        "last_processed_ts": {},
        "initial_cash": 1000.0,
    }
    with open(path, "w", encoding="utf-8") as f:
        json.dump(state, f)
    return path


# ---------------------------------------------------------------------------
# TradeExecutor fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def executor(config: StrategyConfig, temp_storage: str) -> TradeExecutor:
    """Fresh TradeExecutor backed by a temporary (nonexistent) file."""
    return TradeExecutor(config, storage_path=temp_storage, live=False)


@pytest.fixture
def executor_with_file(config: StrategyConfig, temp_storage_with_file: str) -> TradeExecutor:
    """TradeExecutor backed by a temporary file that already exists (valid empty state)."""
    return TradeExecutor(config, storage_path=temp_storage_with_file, live=False)


@pytest.fixture
def executor_with_long(config: StrategyConfig, temp_storage: str) -> TradeExecutor:
    """TradeExecutor with one open LONG position on BTC/USDT."""
    ex = TradeExecutor(config, storage_path=temp_storage, live=False)
    row = _make_row(close=50000.0, rsi=30.0, macd=1.0, macd_signal=0.5, sma200=48000.0)
    ex.open_position("BTC/USDT", "LONG", 50000.0, row, note="Test LONG entry")
    return ex


@pytest.fixture
def executor_with_short(config: StrategyConfig, temp_storage: str) -> TradeExecutor:
    """TradeExecutor with one open SHORT position on BTC/USDT."""
    ex = TradeExecutor(config, storage_path=temp_storage, live=False)
    row = _make_row(close=50000.0, rsi=75.0, macd=-1.0, macd_signal=-0.5, sma200=52000.0)
    ex.open_position("BTC/USDT", "SHORT", 50000.0, row, note="Test SHORT entry")
    return ex


@pytest.fixture
def executor_full_positions(config: StrategyConfig, temp_storage: str) -> TradeExecutor:
    """TradeExecutor with max_concurrent_positions (4) positions open.

    Symbols: BTC, ETH, SOL, BNB — all LONG.
    """
    ex = TradeExecutor(config, storage_path=temp_storage, live=False)
    prices = {"BTC/USDT": 50000.0, "ETH/USDT": 3000.0, "SOL/USDT": 150.0, "BNB/USDT": 400.0}
    for sym, price in prices.items():
        row = _make_row(close=price, rsi=30.0, macd=1.0, macd_signal=0.5, sma200=price * 0.95)
        ex.open_position(sym, "LONG", price, row, note=f"Test entry {sym}")
    return ex


# ---------------------------------------------------------------------------
# State dicts for persistence tests
# ---------------------------------------------------------------------------

@pytest.fixture
def valid_modern_state() -> dict:
    """A valid, modern-format trades.json state."""
    return {
        "portfolio": {
            "cash": 750.0,
            "active_positions": {
                "BTC/USDT": {
                    "symbol": "BTC/USDT",
                    "position_side": "LONG",
                    "amount": 0.005,
                    "entry_price": 50000.0,
                    "margin": 250.0,
                    "position_id": 1,
                    "entry_time": "2024-06-15T12:00:00+00:00",
                    "entry_rsi": 28.5,
                    "entry_macd": 15.2,
                    "entry_sma200": 48000.0,
                    "entry_sentiment_score": 0.35,
                }
            },
        },
        "trade_log": [
            {
                "id": 1,
                "position_id": 1,
                "side": "OPEN",
                "position_side": "LONG",
                "reason": "SIGNAL",
                "symbol": "BTC/USDT",
                "price": 50000.0,
                "amount": 0.005,
                "cash_after": 750.0,
                "timestamp": "2024-06-15T12:00:00+00:00",
                "rsi": 28.5,
                "macd": 15.2,
                "macd_signal": 10.1,
                "sma200": 48000.0,
                "entry_price": None,
                "pnl_pct": None,
                "sentiment_score": 0.35,
                "note": "Strategy signal (closed candle)",
            }
        ],
        "next_trade_id": 2,
        "next_position_id": 2,
        "last_processed_ts": {"BTC/USDT": "2024-06-15T11:00:00+00:00"},
        "initial_cash": 1000.0,
    }


@pytest.fixture
def legacy_state() -> dict:
    """State file from an older version: BUY/SELL, no position_side, no margin, no sentiment."""
    return {
        "portfolio": {
            "cash": 500.0,
            "active_positions": {},
        },
        "trade_log": [
            {
                "id": 1,
                "position_id": 1,
                "side": "BUY",
                "symbol": "ETH/USDT",
                "price": 3000.0,
                "amount": 0.1666,
                "cash_after": 500.0,
                "timestamp": "2024-01-15T10:00:00+00:00",
                "rsi": 32.0,
                "macd": 0.8,
                "macd_signal": 0.5,
                "sma200": 2800.0,
            },
            {
                "id": 2,
                "position_id": 1,
                "side": "SELL",
                "symbol": "ETH/USDT",
                "price": 3300.0,
                "amount": 0.1666,
                "cash_after": 1050.0,
                "timestamp": "2024-01-16T14:00:00+00:00",
                "rsi": 68.0,
                "macd": 1.2,
                "macd_signal": 1.0,
                "sma200": 2850.0,
                "entry_price": 3000.0,
                "pnl_pct": 10.0,
            },
        ],
        "next_trade_id": 3,
        "next_position_id": 2,
        "last_processed_ts": {},
        "initial_cash": 1000.0,
    }


@pytest.fixture
def corrupt_json_state() -> str:
    """Not valid JSON at all."""
    return "this is not json {{{"


@pytest.fixture
def empty_file_state() -> str:
    """Empty file."""
    return ""


@pytest.fixture
def wrong_type_state() -> str:
    """Valid JSON but wrong top-level type (list instead of dict)."""
    return "[1, 2, 3]"


@pytest.fixture
def missing_keys_state() -> str:
    """Valid JSON dict but missing required keys."""
    return '{"portfolio": {"cash": 100}}'


# ---------------------------------------------------------------------------
# Mock HTTP responses for sentiment tests
# ---------------------------------------------------------------------------

@pytest.fixture
def mock_fng_response() -> dict:
    """Mock Fear & Greed Index API response — fear (value=25)."""
    return {
        "data": [
            {
                "value": "25",
                "value_classification": "Fear",
                "timestamp": str(int(time.time())),
            }
        ]
    }


@pytest.fixture
def mock_fng_greed_response() -> dict:
    """Mock Fear & Greed Index API response — greed (value=75)."""
    return {
        "data": [
            {
                "value": "75",
                "value_classification": "Greed",
                "timestamp": str(int(time.time())),
            }
        ]
    }


@pytest.fixture
def mock_cryptopanic_response() -> dict:
    """Mock CryptoPanic API response with bullish headlines."""
    return {
        "results": [
            {"title": "Bitcoin surges past $50,000 resistance"},
            {"title": "Ethereum rally continues as adoption grows"},
            {"title": "Market update: prices stable across the board"},
            {"title": "New partnership announced for major blockchain"},
        ]
    }


@pytest.fixture
def mock_cryptopanic_bearish_response() -> dict:
    """Mock CryptoPanic API response with bearish headlines."""
    return {
        "results": [
            {"title": "Bitcoin crashes below support level"},
            {"title": "Major exchange hacked, funds at risk"},
            {"title": "Regulatory crackdown fears mount"},
            {"title": "Market selloff accelerates"},
        ]
    }


@pytest.fixture
def mock_cryptocompare_response() -> dict:
    """Mock CryptoCompare news API response."""
    return {
        "Data": [
            {"title": "Bitcoin adoption reaches new milestone"},
            {"title": "Institutional inflows hit record high"},
            {"title": "Crypto market shows signs of recovery"},
        ]
    }
