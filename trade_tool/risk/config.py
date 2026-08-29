"""Trade Tool — Risk engine configuration."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional


@dataclass
class RiskConfig:
    """Configuration for deterministic risk budgeting and position sizing."""
    max_risk_per_trade_pct: float = 1.0       # Max portfolio equity risked on a single trade (%)
    atr_stop_multiplier: float = 2.0          # Multiplier on ATR to set stop-loss distance
    take_profit_risk_multiplier: float = 2.0  # Take-profit distance = stop_distance * multiplier
    min_stop_distance_pct: float = 0.5        # Minimum stop distance as % of price (clamp lower bound)
    max_stop_distance_pct: float = 10.0       # Maximum stop distance as % of price (clamp upper bound)
    min_risk_reward_ratio: float = 1.5        # Minimum required R:R ratio for a valid setup
    max_allocation_per_trade: Optional[float] = None  # Optional hard cash allocation ceiling (USDT)
