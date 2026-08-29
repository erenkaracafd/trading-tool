"""Trade Tool — Risk engine domain models and value objects."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Optional


class RiskDecision(str, Enum):
    """Decision emitted by the deterministic risk engine."""
    ALLOW = "ALLOW"
    REDUCE = "REDUCE"
    BLOCK = "BLOCK"


class RiskReason(str, Enum):
    """Standard reason codes for risk decisions."""
    OK = "OK"
    REDUCED_BY_AVAILABLE_CASH = "REDUCED_BY_AVAILABLE_CASH"
    REDUCED_BY_MAX_ALLOCATION = "REDUCED_BY_MAX_ALLOCATION"
    BLOCK_INSUFFICIENT_CASH = "BLOCK_INSUFFICIENT_CASH"
    BLOCK_INVALID_PRICE = "BLOCK_INVALID_PRICE"
    BLOCK_INVALID_ATR = "BLOCK_INVALID_ATR"
    BLOCK_INVALID_SIDE = "BLOCK_INVALID_SIDE"
    BLOCK_RR_TOO_LOW = "BLOCK_RR_TOO_LOW"
    BLOCK_STOP_OUT_OF_BOUNDS = "BLOCK_STOP_OUT_OF_BOUNDS"


@dataclass(frozen=True)
class StopLevels:
    """Deterministic stop-loss and take-profit levels for a trade setup."""
    entry_price: float
    stop_loss_price: float
    take_profit_price: float
    stop_distance: float
    take_profit_distance: float
    risk_reward_ratio: float
    stop_distance_pct: float
    take_profit_pct: float
    clamped_min: bool = False
    clamped_max: bool = False

    def to_dict(self) -> dict:
        return {
            "entry_price": self.entry_price,
            "stop_loss_price": self.stop_loss_price,
            "take_profit_price": self.take_profit_price,
            "stop_distance": self.stop_distance,
            "take_profit_distance": self.take_profit_distance,
            "risk_reward_ratio": self.risk_reward_ratio,
            "stop_distance_pct": self.stop_distance_pct,
            "take_profit_pct": self.take_profit_pct,
            "clamped_min": self.clamped_min,
            "clamped_max": self.clamped_max,
        }


@dataclass(frozen=True)
class PositionSizingResult:
    """Outcome of risk budget position sizing calculation."""
    decision: RiskDecision
    amount: float
    margin: float
    stop_levels: Optional[StopLevels]
    risk_amount: float
    risk_pct: float
    reasons: tuple[str, ...]

    def to_dict(self) -> dict:
        return {
            "decision": self.decision.value,
            "amount": self.amount,
            "margin": self.margin,
            "stop_levels": self.stop_levels.to_dict() if self.stop_levels else None,
            "risk_amount": self.risk_amount,
            "risk_pct": self.risk_pct,
            "reasons": list(self.reasons),
        }
