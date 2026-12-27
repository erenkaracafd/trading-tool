"""Trade Tool — configuration and constants."""

from __future__ import annotations

import math
import os
from dataclasses import dataclass
from typing import Any, Mapping, Optional



# ---------------------------------------------------------------------------
# Strategy configuration
# ---------------------------------------------------------------------------

@dataclass
class StrategyConfig:
    rsi_period: int = 14
    rsi_oversold: float = 35.0
    rsi_overbought: float = 70.0
    macd_fast: int = 12
    macd_slow: int = 26
    macd_signal: int = 9
    sma_period: int = 200
    # Legacy percentage exits: apply only to positions opened without the risk
    # engine (no dynamic stop recorded on the position).
    stop_loss_pct: float = 2.0          # % adverse move from entry that triggers an automatic exit
    take_profit_pct: float = 5.0        # % favorable move from entry that triggers an automatic exit
    initial_cash: float = 1000.0        # starting shared simulated USDT balance
    max_concurrent_positions: int = 4   # max number of symbols with an open position at once
    allocation_per_trade: float = 250.0  # fixed USDT margin per new position (legacy path without the risk engine)

    # Sentiment filter. Off by default since the Phase 1 trend-breakout
    # decision: news/sentiment is recorded alongside entries but never blocks
    # them (shadow mode).
    enable_sentiment_filter: bool = False
    sentiment_reject_threshold: float = 0.2   # |score| beyond this blocks an entry against it
    sentiment_fng_weight: float = 0.6          # weight of the global Fear & Greed Index
    sentiment_news_weight: float = 0.4          # weight of asset-specific news headline scoring

    def __post_init__(self) -> None:
        if self.rsi_oversold >= self.rsi_overbought:
            raise ValueError(f"rsi_oversold ({self.rsi_oversold}) must be < rsi_overbought ({self.rsi_overbought})")
        if self.macd_fast >= self.macd_slow:
            raise ValueError(f"macd_fast ({self.macd_fast}) must be < macd_slow ({self.macd_slow})")

    def to_dict(self) -> dict[str, Any]:
        """Serialize complete strategy configuration to a dictionary."""
        return {
            "rsi_period": self.rsi_period,
            "rsi_oversold": self.rsi_oversold,
            "rsi_overbought": self.rsi_overbought,
            "macd_fast": self.macd_fast,
            "macd_slow": self.macd_slow,
            "macd_signal": self.macd_signal,
            "sma_period": self.sma_period,
            "stop_loss_pct": self.stop_loss_pct,
            "take_profit_pct": self.take_profit_pct,
            "initial_cash": self.initial_cash,
            "max_concurrent_positions": self.max_concurrent_positions,
            "allocation_per_trade": self.allocation_per_trade,
            "enable_sentiment_filter": self.enable_sentiment_filter,
            "sentiment_reject_threshold": self.sentiment_reject_threshold,
            "sentiment_fng_weight": self.sentiment_fng_weight,
            "sentiment_news_weight": self.sentiment_news_weight,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> StrategyConfig:
        """Strictly deserialize and validate strategy configuration from a dictionary.

        Rejects missing keys, unknown keys, bool numeric coercion, non-finite floats,
        and invalid bounds. Never silently inserts defaults.
        """
        if not isinstance(data, (dict, Mapping)):
            raise ValueError(f"Expected mapping for StrategyConfig, got {type(data).__name__}")

        schema_keys = frozenset({
            "rsi_period",
            "rsi_oversold",
            "rsi_overbought",
            "macd_fast",
            "macd_slow",
            "macd_signal",
            "sma_period",
            "stop_loss_pct",
            "take_profit_pct",
            "initial_cash",
            "max_concurrent_positions",
            "allocation_per_trade",
            "enable_sentiment_filter",
            "sentiment_reject_threshold",
            "sentiment_fng_weight",
            "sentiment_news_weight",
        })

        extra_keys = set(data.keys()) - schema_keys
        if extra_keys:
            raise ValueError(f"Unknown keys in StrategyConfig payload: {sorted(extra_keys)}")

        missing_keys = schema_keys - set(data.keys())
        if missing_keys:
            raise ValueError(f"Missing required keys in StrategyConfig payload: {sorted(missing_keys)}")

        def _get_int(key: str, min_val: int = 1) -> int:
            val = data[key]
            if isinstance(val, bool) or not isinstance(val, int):
                raise ValueError(f"StrategyConfig.{key} must be an integer, got {val!r}")
            if val < min_val:
                raise ValueError(f"StrategyConfig.{key} must be >= {min_val}, got {val}")
            return val

        def _get_float(key: str, min_val: Optional[float] = 0.0) -> float:
            import math
            val = data[key]
            if isinstance(val, bool) or not isinstance(val, (int, float)) or not math.isfinite(val):
                raise ValueError(f"StrategyConfig.{key} must be a finite number, got {val!r}")
            f_val = float(val)
            if min_val is not None and f_val < min_val:
                raise ValueError(f"StrategyConfig.{key} must be >= {min_val}, got {f_val}")
            return f_val

        def _get_bool(key: str) -> bool:
            val = data[key]
            if not isinstance(val, bool):
                raise ValueError(f"StrategyConfig.{key} must be a boolean, got {val!r}")
            return val

        return cls(
            rsi_period=_get_int("rsi_period", 1),
            rsi_oversold=_get_float("rsi_oversold", 0.0),
            rsi_overbought=_get_float("rsi_overbought", 0.0),
            macd_fast=_get_int("macd_fast", 1),
            macd_slow=_get_int("macd_slow", 1),
            macd_signal=_get_int("macd_signal", 1),
            sma_period=_get_int("sma_period", 1),
            stop_loss_pct=_get_float("stop_loss_pct", 0.0),
            take_profit_pct=_get_float("take_profit_pct", 0.0),
            initial_cash=_get_float("initial_cash", 0.0),
            max_concurrent_positions=_get_int("max_concurrent_positions", 1),
            allocation_per_trade=_get_float("allocation_per_trade", 0.0),
            enable_sentiment_filter=_get_bool("enable_sentiment_filter"),
            sentiment_reject_threshold=_get_float("sentiment_reject_threshold", 0.0),
            sentiment_fng_weight=_get_float("sentiment_fng_weight", 0.0),
            sentiment_news_weight=_get_float("sentiment_news_weight", 0.0),
        )




# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

# Phase 1 fixed crypto universe (reviewed every 3 months).
WATCHLIST = [
    "BTC/USDT", "ETH/USDT", "SOL/USDT", "XRP/USDT",
    "DOGE/USDT", "ADA/USDT", "AVAX/USDT", "LINK/USDT",
]
SUPPORTED_TIMEFRAMES = ["15m", "1h", "4h", "1d"]
DEFAULT_TIMEFRAME = "1h"
DEFAULT_LIMIT = 300
# Crypto scans need a long 1H history so the BTC EMA400 regime filter is
# warmed up (Binance serves at most 1000 candles per request).
CRYPTO_DEFAULT_LIMIT = 1000
# The paper ledger. When TRADE_TOOL_STATE_DIR is set, the ledger lives in that
# folder, and its lock file and the decision audit follow it. When it is not set
# or empty, the ledger is trades.json in the working directory.
STATE_DIR_ENV = "TRADE_TOOL_STATE_DIR"
STATE_DIR = os.environ.get(STATE_DIR_ENV, "")
STORAGE_PATH = os.path.join(STATE_DIR, "trades.json")
VALID_SIDES = ("LONG", "SHORT")
# An entry whose risk, after cash and the portfolio limits, would be below this
# share of the planned risk per trade is skipped (RiskConfig.min_planned_risk_share).
MIN_PLANNED_RISK_SHARE = 0.35


# ---------------------------------------------------------------------------
# Phase 1 crypto strategy: 1H trend breakout with a BTC regime filter
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class TrendBreakoutConfig:
    """Rules of the Phase 1 crypto strategy (1H closed candles, paper trading).

    LONG  when the BTC regime is BULL, close > highest high of the previous
          ``breakout_lookback`` closed candles, close > EMA(``trend_ema_period``)
          and ADX(``adx_period``) > ``adx_threshold``.
    SHORT mirrors it in a BEAR regime (lowest low, below the EMA).
    BTC regime: BULL when BTC close > EMA(slow) and EMA(fast) > EMA(slow);
          BEAR when both are below; otherwise no new positions.
    There is no strategy exit signal and no fixed take-profit: positions
    leave through the initial ATR stop or the ATR trailing stop
    (extreme price since entry -/+ ``trailing_atr_multiplier`` x ATR14).
    When entries on one candle compete for capacity, the freshest breakout
    (fewest ATR14 past the broken level) goes first, then the higher
    volume / SMA20 volume, then the ``entry_priority`` liquidity order.
    An entry is booked at the live price of the cycle that opens it, and only
    until ``max_entry_delay_minutes`` after its signal candle closed; after
    that the signal is cancelled and the next closed candle counts.
    Two further entry conditions are off (``None``) unless set; the app sets
    neither. ``min_volume_ratio``: the signal candle's volume is above this many
    times its SMA20 volume. ``min_atr_pct``: ATR14 is at least this percentage
    of the signal candle's close. Both count for LONG and SHORT, and a missing
    value fails them.
    """
    timeframe: str = "1h"
    breakout_lookback: int = 20
    trend_ema_period: int = 200
    adx_period: int = 14
    adx_threshold: float = 20.0
    regime_symbol: str = "BTC/USDT"
    regime_fast_ema: int = 100
    regime_slow_ema: int = 400
    trailing_atr_multiplier: float = 2.5
    entry_priority: tuple[str, ...] = ("BTC", "ETH", "SOL", "XRP", "DOGE", "ADA", "AVAX", "LINK")
    max_entry_delay_minutes: int = 10
    min_volume_ratio: Optional[float] = None
    min_atr_pct: Optional[float] = None

    def __post_init__(self) -> None:
        for name in ("breakout_lookback", "trend_ema_period", "adx_period",
                     "regime_fast_ema", "regime_slow_ema", "max_entry_delay_minutes"):
            val = getattr(self, name)
            if isinstance(val, bool) or not isinstance(val, int) or val < 1:
                raise ValueError(f"{name} must be a positive integer, got {val!r}")
        if self.regime_fast_ema >= self.regime_slow_ema:
            raise ValueError(
                f"regime_fast_ema ({self.regime_fast_ema}) must be < regime_slow_ema ({self.regime_slow_ema})"
            )
        optional = [name for name in ("min_volume_ratio", "min_atr_pct")
                    if getattr(self, name) is not None]
        for name in ("adx_threshold", "trailing_atr_multiplier", *optional):
            val = getattr(self, name)
            if isinstance(val, bool) or not isinstance(val, (int, float)) or not math.isfinite(val) or val <= 0:
                raise ValueError(f"{name} must be a positive finite number, got {val!r}")
        if not isinstance(self.regime_symbol, str) or not self.regime_symbol.strip():
            raise ValueError(f"regime_symbol must be a non-empty string, got {self.regime_symbol!r}")
        if self.timeframe not in SUPPORTED_TIMEFRAMES:
            raise ValueError(f"timeframe must be one of {SUPPORTED_TIMEFRAMES}, got {self.timeframe!r}")

    @property
    def min_history_bars(self) -> int:
        """Closed candles a traded symbol needs before entries are allowed
        (EMAs are given two periods to converge)."""
        return max(2 * self.trend_ema_period, 2 * self.adx_period, self.breakout_lookback + 1)

    @property
    def regime_min_history_bars(self) -> int:
        """Closed BTC candles needed before the regime is trusted."""
        return 2 * self.regime_slow_ema


TREND_BREAKOUT = TrendBreakoutConfig()

# DEC-1 (DEVELOPMENT_PLAN.md) retired this strategy on 2026-12-27: neither its rules nor any of
# the six versions met the limits in both periods (docs/CRYPTO_STRATEGY_ROUNDS.md). While this is
# False the app opens no new crypto positions: signals are still shown and recorded, and open
# positions are managed until their stop. An approved new strategy sets it back to True.
CRYPTO_ENTRIES_ENABLED = False
CRYPTO_ENTRIES_DISABLED_NOTICE = (
    "New crypto positions are off: the strategy is retired after its test "
    "(docs/CRYPTO_STRATEGY_ROUNDS.md). Open positions run until their stop."
)


# ---------------------------------------------------------------------------
# Configuration helper
# ---------------------------------------------------------------------------

def state_dir_error() -> Optional[str]:
    """Why the ledger must not be opened, or None.

    A state folder that is set has to exist. The app does not create it, because
    a typing error would otherwise start an empty ledger.
    """
    if not STATE_DIR or os.path.isdir(STATE_DIR):
        return None
    # Backticks keep the backslashes of a Windows path on the dashboard.
    return (f"{STATE_DIR_ENV} points to `{STATE_DIR}`, which is not an existing folder. "
            "Create the folder first; the app does not create it.")


def sentiment_label(score: Optional[float], threshold: float) -> str:
    """Human-readable bucket for a sentiment score, using the same threshold
    the entry filter uses, so the label always matches what the filter did."""
    if score is None:
        return "Unavailable"
    if score >= threshold:
        return "Bullish"
    if score <= -threshold:
        return "Bearish"
    return "Neutral"
