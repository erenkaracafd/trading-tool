"""Trade Tool — Risk engine domain models and value objects."""

from __future__ import annotations

import math
from dataclasses import dataclass
from enum import Enum
from typing import Optional

from trade_tool.config import VALID_SIDES
from trade_tool.instruments import AssetClass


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
    REDUCED_BY_STEP_SIZE_ROUNDING = "REDUCED_BY_STEP_SIZE_ROUNDING"
    BLOCK_INSUFFICIENT_CASH = "BLOCK_INSUFFICIENT_CASH"
    BLOCK_INVALID_PRICE = "BLOCK_INVALID_PRICE"
    BLOCK_INVALID_ATR = "BLOCK_INVALID_ATR"
    BLOCK_INVALID_SIDE = "BLOCK_INVALID_SIDE"
    BLOCK_RR_TOO_LOW = "BLOCK_RR_TOO_LOW"
    BLOCK_STOP_OUT_OF_BOUNDS = "BLOCK_STOP_OUT_OF_BOUNDS"
    BLOCK_DAILY_BASELINE_UNAVAILABLE = "BLOCK_DAILY_BASELINE_UNAVAILABLE"
    BLOCK_PORTFOLIO_VALUATION_INCOMPLETE = "BLOCK_PORTFOLIO_VALUATION_INCOMPLETE"
    BLOCK_MISSING_OPEN_POSITION_RISK_DATA = "BLOCK_MISSING_OPEN_POSITION_RISK_DATA"
    BLOCK_DAILY_LOSS_EXCEEDED = "BLOCK_DAILY_LOSS_EXCEEDED"
    BLOCK_MAX_PORTFOLIO_RISK_EXCEEDED = "BLOCK_MAX_PORTFOLIO_RISK_EXCEEDED"
    BLOCK_GROSS_EXPOSURE_EXCEEDED = "BLOCK_GROSS_EXPOSURE_EXCEEDED"
    BLOCK_DIRECTIONAL_EXPOSURE_EXCEEDED = "BLOCK_DIRECTIONAL_EXPOSURE_EXCEEDED"
    BLOCK_SIDE_MISMATCH = "BLOCK_SIDE_MISMATCH"
    BLOCK_INVALID_PORTFOLIO_RISK_STATE = "BLOCK_INVALID_PORTFOLIO_RISK_STATE"
    BLOCK_MIN_NOTIONAL = "BLOCK_MIN_NOTIONAL"
    BLOCK_LOT_SIZE_ZERO = "BLOCK_LOT_SIZE_ZERO"
    BLOCK_INVALID_ASSET_TYPE = "BLOCK_INVALID_ASSET_TYPE"
    BLOCK_UNSUPPORTED_ASSET_CLASS = "BLOCK_UNSUPPORTED_ASSET_CLASS"
    BLOCK_STALE_MARKET_DATA = "BLOCK_STALE_MARKET_DATA"
    BLOCK_INVALID_STEP_SIZE = "BLOCK_INVALID_STEP_SIZE"
    BLOCK_INVALID_MIN_NOTIONAL = "BLOCK_INVALID_MIN_NOTIONAL"
    BLOCK_INVALID_MAX_ALLOCATION = "BLOCK_INVALID_MAX_ALLOCATION"


def is_risk_reason_retryable(reasons: tuple[str, ...] | list[str] | set[str]) -> bool:
    """Classify whether risk blocking reasons can clear within the same candle.

    Dynamic conditions (insufficient cash, daily loss limit, portfolio risk capacity,
    exposure caps, stale market data, temporary missing baseline/valuation) can clear
    without a new candle (e.g. cash freed by an exit, price movement updating daily PnL,
    market data refreshing).
    Terminal conditions (invalid price, invalid ATR, invalid side, R:R too low,
    stop out of bounds, lot size 0, min notional, unsupported asset class, invalid overrides)
    cannot change on the same closed candle and fail closed as non-retryable.
    """
    terminal_reasons = {
        RiskReason.BLOCK_INVALID_PRICE.value,
        RiskReason.BLOCK_INVALID_ATR.value,
        RiskReason.BLOCK_INVALID_SIDE.value,
        RiskReason.BLOCK_RR_TOO_LOW.value,
        RiskReason.BLOCK_STOP_OUT_OF_BOUNDS.value,
        RiskReason.BLOCK_LOT_SIZE_ZERO.value,
        RiskReason.BLOCK_MIN_NOTIONAL.value,
        RiskReason.BLOCK_INVALID_ASSET_TYPE.value,
        RiskReason.BLOCK_UNSUPPORTED_ASSET_CLASS.value,
        RiskReason.BLOCK_INVALID_PORTFOLIO_RISK_STATE.value,
        RiskReason.BLOCK_INVALID_STEP_SIZE.value,
        RiskReason.BLOCK_INVALID_MIN_NOTIONAL.value,
        RiskReason.BLOCK_INVALID_MAX_ALLOCATION.value,
    }
    dynamic_reasons = {
        RiskReason.BLOCK_INSUFFICIENT_CASH.value,
        "BLOCK_MAX_CONCURRENT_POSITIONS",
        RiskReason.BLOCK_DAILY_BASELINE_UNAVAILABLE.value,
        RiskReason.BLOCK_PORTFOLIO_VALUATION_INCOMPLETE.value,
        RiskReason.BLOCK_MISSING_OPEN_POSITION_RISK_DATA.value,
        RiskReason.BLOCK_DAILY_LOSS_EXCEEDED.value,
        RiskReason.BLOCK_MAX_PORTFOLIO_RISK_EXCEEDED.value,
        RiskReason.BLOCK_GROSS_EXPOSURE_EXCEEDED.value,
        RiskReason.BLOCK_DIRECTIONAL_EXPOSURE_EXCEEDED.value,
        RiskReason.BLOCK_STALE_MARKET_DATA.value,
        "BLOCKED_SENTIMENT",
        "SENTIMENT_REJECTED",
        "SENTIMENT_VETO",
    }

    reason_set = set(reasons or ())
    if any(r in terminal_reasons for r in reason_set):
        return False
    if any(r in dynamic_reasons for r in reason_set):
        return True
    return False  # Unknown reasons fail closed as non-retryable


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

    def __post_init__(self) -> None:
        for name, val in [
            ("entry_price", self.entry_price),
            ("stop_loss_price", self.stop_loss_price),
            ("take_profit_price", self.take_profit_price),
            ("stop_distance", self.stop_distance),
            ("take_profit_distance", self.take_profit_distance),
            ("risk_reward_ratio", self.risk_reward_ratio),
            ("stop_distance_pct", self.stop_distance_pct),
            ("take_profit_pct", self.take_profit_pct),
        ]:
            if isinstance(val, bool) or not isinstance(val, (int, float)) or not math.isfinite(val) or val < 0:
                raise ValueError(f"{name} must be a non-negative finite number, got {val!r}")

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

    @classmethod
    def from_dict(cls, d: Mapping[str, Any]) -> StopLevels:
        return cls(
            entry_price=float(d["entry_price"]),
            stop_loss_price=float(d["stop_loss_price"]),
            take_profit_price=float(d["take_profit_price"]),
            stop_distance=float(d["stop_distance"]),
            take_profit_distance=float(d["take_profit_distance"]),
            risk_reward_ratio=float(d["risk_reward_ratio"]),
            stop_distance_pct=float(d["stop_distance_pct"]),
            take_profit_pct=float(d["take_profit_pct"]),
            clamped_min=bool(d.get("clamped_min", False)),
            clamped_max=bool(d.get("clamped_max", False)),
        )


@dataclass(frozen=True)
class PositionSizingResult:
    """Outcome of risk budget position sizing calculation with authoritative side."""
    decision: RiskDecision
    amount: float
    margin: float
    side: str
    stop_levels: Optional[StopLevels]
    risk_amount: float
    risk_pct: float
    reasons: tuple[str, ...]

    def to_dict(self) -> dict:
        return {
            "decision": self.decision.value,
            "amount": self.amount,
            "margin": self.margin,
            "side": self.side,
            "stop_levels": self.stop_levels.to_dict() if self.stop_levels else None,
            "risk_amount": self.risk_amount,
            "risk_pct": self.risk_pct,
            "reasons": list(self.reasons),
        }

    @classmethod
    def from_dict(cls, d: Mapping[str, Any]) -> PositionSizingResult:
        dec_raw = d["decision"]
        decision = dec_raw if isinstance(dec_raw, RiskDecision) else RiskDecision(str(dec_raw))
        sl_dict = d.get("stop_levels")
        stop_levels = StopLevels.from_dict(sl_dict) if sl_dict is not None else None
        return cls(
            decision=decision,
            amount=float(d["amount"]),
            margin=float(d["margin"]),
            side=str(d.get("side", "LONG")),
            stop_levels=stop_levels,
            risk_amount=float(d.get("risk_amount", 0.0)),
            risk_pct=float(d.get("risk_pct", 0.0)),
            reasons=tuple(str(r) for r in d.get("reasons", ())),
        )



@dataclass(frozen=True)
class OpenPositionRiskInput:
    """Explicit, strictly validated risk parameters for an active open position."""
    symbol: str
    side: str
    stop_loss_price: float

    def __post_init__(self) -> None:
        if not isinstance(self.symbol, str) or not self.symbol.strip():
            raise ValueError(f"symbol must be a non-empty string, got {self.symbol!r}")
        if self.side not in VALID_SIDES:
            raise ValueError(f"side must be one of {VALID_SIDES}, got {self.side!r}")
        if (
            isinstance(self.stop_loss_price, bool)
            or not isinstance(self.stop_loss_price, (int, float))
            or not math.isfinite(self.stop_loss_price)
            or self.stop_loss_price <= 0
        ):
            raise ValueError(f"stop_loss_price must be a positive finite number, got {self.stop_loss_price!r}")

    def to_dict(self) -> dict:
        return {
            "symbol": self.symbol,
            "side": self.side,
            "stop_loss_price": self.stop_loss_price,
        }


@dataclass(frozen=True)
class PortfolioRiskState:
    """Consolidated snapshot of portfolio risk, valuation completeness, and exposure metrics."""
    portfolio_cash: float
    total_equity: float
    open_margin: float
    open_risk_amount: float
    open_risk_pct: float
    open_risk_complete: bool
    missing_risk_symbols: tuple[str, ...]
    valuation_complete: bool
    missing_price_symbols: tuple[str, ...]
    daily_loss_available: bool
    daily_pnl: Optional[float]
    daily_loss_pct: float
    daily_realized_pnl: float
    current_unrealized_pnl: float
    long_exposure: float
    short_exposure: float
    gross_exposure: float
    net_exposure: float
    active_position_count: int

    def __post_init__(self) -> None:
        for name, val in [
            ("portfolio_cash", self.portfolio_cash),
            ("total_equity", self.total_equity),
            ("open_margin", self.open_margin),
            ("open_risk_amount", self.open_risk_amount),
            ("open_risk_pct", self.open_risk_pct),
            ("daily_loss_pct", self.daily_loss_pct),
            ("long_exposure", self.long_exposure),
            ("short_exposure", self.short_exposure),
            ("gross_exposure", self.gross_exposure),
            ("net_exposure", self.net_exposure),
        ]:
            if isinstance(val, bool) or not isinstance(val, (int, float)) or not math.isfinite(val) or val < 0:
                raise ValueError(f"{name} must be a non-negative finite number, got {val!r}")

        for name, val in [
            ("daily_realized_pnl", self.daily_realized_pnl),
            ("current_unrealized_pnl", self.current_unrealized_pnl),
        ]:
            if isinstance(val, bool) or not isinstance(val, (int, float)) or not math.isfinite(val):
                raise ValueError(f"{name} must be a finite number, got {val!r}")

    def to_dict(self) -> dict:
        return {
            "portfolio_cash": self.portfolio_cash,
            "total_equity": self.total_equity,
            "open_margin": self.open_margin,
            "open_risk_amount": self.open_risk_amount,
            "open_risk_pct": self.open_risk_pct,
            "open_risk_complete": self.open_risk_complete,
            "missing_risk_symbols": list(self.missing_risk_symbols),
            "valuation_complete": self.valuation_complete,
            "missing_price_symbols": list(self.missing_price_symbols),
            "daily_loss_available": self.daily_loss_available,
            "daily_pnl": self.daily_pnl,
            "daily_loss_pct": self.daily_loss_pct,
            "daily_realized_pnl": self.daily_realized_pnl,
            "current_unrealized_pnl": self.current_unrealized_pnl,
            "long_exposure": self.long_exposure,
            "short_exposure": self.short_exposure,
            "gross_exposure": self.gross_exposure,
            "net_exposure": self.net_exposure,
            "active_position_count": self.active_position_count,
        }
