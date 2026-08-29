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
    REDUCED_BY_PORTFOLIO_RISK_CAP = "REDUCED_BY_PORTFOLIO_RISK_CAP"
    REDUCED_BY_EXPOSURE_CAP = "REDUCED_BY_EXPOSURE_CAP"
    BLOCK_INSUFFICIENT_CASH = "BLOCK_INSUFFICIENT_CASH"
    BLOCK_INVALID_PRICE = "BLOCK_INVALID_PRICE"
    BLOCK_INVALID_ATR = "BLOCK_INVALID_ATR"
    BLOCK_INVALID_SIDE = "BLOCK_INVALID_SIDE"
    BLOCK_RR_TOO_LOW = "BLOCK_RR_TOO_LOW"
    BLOCK_STOP_OUT_OF_BOUNDS = "BLOCK_STOP_OUT_OF_BOUNDS"
    BLOCK_DAILY_LOSS_EXCEEDED = "BLOCK_DAILY_LOSS_EXCEEDED"
    BLOCK_MAX_PORTFOLIO_RISK_EXCEEDED = "BLOCK_MAX_PORTFOLIO_RISK_EXCEEDED"
    BLOCK_GROSS_EXPOSURE_EXCEEDED = "BLOCK_GROSS_EXPOSURE_EXCEEDED"
    BLOCK_DIRECTIONAL_EXPOSURE_EXCEEDED = "BLOCK_DIRECTIONAL_EXPOSURE_EXCEEDED"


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


@dataclass(frozen=True)
class PortfolioRiskState:
    """Consolidated snapshot of portfolio risk and exposure metrics."""
    portfolio_cash: float
    total_equity: float
    open_margin: float
    open_risk_amount: float
    open_risk_pct: float
    daily_realized_pnl: float
    daily_unrealized_pnl: float
    daily_total_pnl: float
    daily_loss_pct: float
    long_exposure: float
    short_exposure: float
    gross_exposure: float
    net_exposure: float
    active_position_count: int

    def to_dict(self) -> dict:
        return {
            "portfolio_cash": self.portfolio_cash,
            "total_equity": self.total_equity,
            "open_margin": self.open_margin,
            "open_risk_amount": self.open_risk_amount,
            "open_risk_pct": self.open_risk_pct,
            "daily_realized_pnl": self.daily_realized_pnl,
            "daily_unrealized_pnl": self.daily_unrealized_pnl,
            "daily_total_pnl": self.daily_total_pnl,
            "daily_loss_pct": self.daily_loss_pct,
            "long_exposure": self.long_exposure,
            "short_exposure": self.short_exposure,
            "gross_exposure": self.gross_exposure,
            "net_exposure": self.net_exposure,
            "active_position_count": self.active_position_count,
        }
