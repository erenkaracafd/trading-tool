"""Trade Tool — Risk engine configuration."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Optional


def _validate_positive_finite(name: str, val: object) -> None:
    if isinstance(val, bool) or not isinstance(val, (int, float)) or not math.isfinite(val) or val <= 0:
        raise ValueError(f"{name} must be a positive finite number, got {val!r}")


def _validate_non_negative_finite(name: str, val: object) -> None:
    if isinstance(val, bool) or not isinstance(val, (int, float)) or not math.isfinite(val) or val < 0:
        raise ValueError(f"{name} must be a non-negative finite number, got {val!r}")


@dataclass(frozen=True)
class RiskConfig:
    """Immutable, strictly validated configuration for deterministic risk budgeting and position sizing."""
    # Trade-level risk parameters
    max_risk_per_trade_pct: float = 1.0       # Max portfolio equity risked on a single trade (%)
    atr_stop_multiplier: float = 2.0          # Multiplier on ATR to set stop-loss distance
    take_profit_risk_multiplier: float = 2.0  # Take-profit distance = stop_distance * multiplier
    min_stop_distance_pct: float = 0.5        # Minimum stop distance as % of price (clamp lower bound)
    max_stop_distance_pct: float = 10.0       # Maximum stop distance as % of price (clamp upper bound)
    min_risk_reward_ratio: float = 1.5        # Minimum required R:R ratio for a valid setup
    max_allocation_per_trade: Optional[float] = None  # Optional hard cash allocation ceiling (USDT)

    # Portfolio-level risk parameters (Phase 2D2)
    max_daily_loss_pct: float = 3.0           # Maximum cumulative daily loss (%) before blocking entries
    max_portfolio_risk_pct: float = 6.0       # Maximum total open stop-loss risk (%) across all positions
    max_gross_exposure_pct: float = 100.0     # Maximum total open position margin as % of equity
    max_directional_exposure_pct: float = 75.0  # Maximum net Long or Short exposure as % of total equity

    # Multi-asset precision and notional parameters (Phase 2D3)
    min_notional_crypto: float = 10.0         # Minimum notional order value for crypto (USDT)
    min_notional_equity: float = 1.0          # Minimum notional order value for equity ($)
    default_crypto_step_size: float = 0.0001  # Default quantity precision step size for crypto
    default_equity_step_size: float = 1.0     # Default integer share step size for equity

    def __post_init__(self) -> None:
        _validate_positive_finite("max_risk_per_trade_pct", self.max_risk_per_trade_pct)
        _validate_positive_finite("atr_stop_multiplier", self.atr_stop_multiplier)
        _validate_positive_finite("take_profit_risk_multiplier", self.take_profit_risk_multiplier)
        _validate_positive_finite("min_stop_distance_pct", self.min_stop_distance_pct)
        _validate_positive_finite("max_stop_distance_pct", self.max_stop_distance_pct)

        if self.max_stop_distance_pct < self.min_stop_distance_pct:
            raise ValueError(
                f"max_stop_distance_pct ({self.max_stop_distance_pct}) cannot be less than "
                f"min_stop_distance_pct ({self.min_stop_distance_pct})"
            )

        _validate_positive_finite("min_risk_reward_ratio", self.min_risk_reward_ratio)

        if self.max_allocation_per_trade is not None:
            _validate_positive_finite("max_allocation_per_trade", self.max_allocation_per_trade)

        _validate_positive_finite("max_daily_loss_pct", self.max_daily_loss_pct)
        _validate_positive_finite("max_portfolio_risk_pct", self.max_portfolio_risk_pct)
        _validate_positive_finite("max_gross_exposure_pct", self.max_gross_exposure_pct)
        _validate_positive_finite("max_directional_exposure_pct", self.max_directional_exposure_pct)

        _validate_positive_finite("min_notional_crypto", self.min_notional_crypto)
        _validate_positive_finite("min_notional_equity", self.min_notional_equity)
        _validate_positive_finite("default_crypto_step_size", self.default_crypto_step_size)
        _validate_positive_finite("default_equity_step_size", self.default_equity_step_size)
