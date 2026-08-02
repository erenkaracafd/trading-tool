"""Trade Tool — configuration and constants."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional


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
