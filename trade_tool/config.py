"""Trade Tool — configuration and constants."""

from __future__ import annotations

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
    stop_loss_pct: float = 2.0          # % adverse move from entry that triggers an automatic exit
    take_profit_pct: float = 5.0        # % favorable move from entry that triggers an automatic exit
    initial_cash: float = 1000.0        # starting shared simulated USDT balance
    max_concurrent_positions: int = 4   # max number of symbols with an open position at once
    allocation_per_trade: float = 250.0  # fixed USDT margin per new position

    # Sentiment filter
    enable_sentiment_filter: bool = True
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

WATCHLIST = ["BTC/USDT", "ETH/USDT", "SOL/USDT", "BNB/USDT", "XRP/USDT", "ADA/USDT", "DOT/USDT"]
SUPPORTED_TIMEFRAMES = ["15m", "1h", "4h", "1d"]
DEFAULT_TIMEFRAME = "1h"
DEFAULT_LIMIT = 300
STORAGE_PATH = "trades.json"
VALID_SIDES = ("LONG", "SHORT")


# ---------------------------------------------------------------------------
# Configuration helper
# ---------------------------------------------------------------------------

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
