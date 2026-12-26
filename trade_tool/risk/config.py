"""Trade Tool — Risk engine configuration."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Mapping, Optional



def validate_margin_leverage(leverage: object) -> float:
    """Return a margin leverage as float; it must be a finite number >= 1.0."""
    if (
        isinstance(leverage, bool)
        or not isinstance(leverage, (int, float))
        or not math.isfinite(leverage)
        or leverage < 1.0
    ):
        raise ValueError(f"leverage must be a finite number >= 1.0, got {leverage!r}")
    return float(leverage)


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
    max_risk_per_trade_pct: float = 0.5       # Max portfolio equity risked on a single trade (%)
    atr_stop_multiplier: float = 2.0          # Multiplier on ATR to set stop-loss distance
    # Take-profit distance = stop_distance * multiplier. None = no fixed
    # take-profit (Phase 1 default: positions exit by stop / trailing stop).
    take_profit_risk_multiplier: Optional[float] = None
    min_stop_distance_pct: float = 0.5        # Minimum stop distance as % of price (clamp lower bound)
    max_stop_distance_pct: float = 8.0        # Maximum stop distance as % of price (clamp upper bound)
    min_risk_reward_ratio: float = 1.5        # Minimum R:R when a take-profit is configured
    max_allocation_per_trade: Optional[float] = None  # Optional hard cash allocation ceiling (USDT)

    # Portfolio-level risk parameters (Phase 2D2)
    max_daily_loss_pct: float = 5.0           # Maximum REALIZED loss today (% of start-of-day equity) before blocking entries
    max_portfolio_risk_pct: float = 6.0       # Maximum total open stop-loss risk (%) across all positions
    max_gross_exposure_pct: float = 150.0     # Maximum total open position notional as % of equity
    max_directional_exposure_pct: float = 150.0  # Maximum net Long or Short notional as % of total equity

    # Multi-asset precision and notional parameters (Phase 2D3)
    min_notional_crypto: float = 10.0         # Minimum notional order value for crypto (USDT)
    min_notional_equity: float = 1.0          # Minimum notional order value for equity ($)
    default_crypto_step_size: float = 0.0001  # Default quantity precision step size for crypto
    default_equity_step_size: float = 1.0     # Default integer share step size for equity

    # Smallest share of max_risk_per_trade_pct an entry may still risk after
    # cash and the portfolio limits reduced it; a smaller one is blocked.
    # None = off. Written to a record only when set, so older records load as off.
    min_planned_risk_share: Optional[float] = None

    def __post_init__(self) -> None:
        _validate_positive_finite("max_risk_per_trade_pct", self.max_risk_per_trade_pct)
        _validate_positive_finite("atr_stop_multiplier", self.atr_stop_multiplier)
        if self.take_profit_risk_multiplier is not None:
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

        if self.min_planned_risk_share is not None:
            _validate_positive_finite("min_planned_risk_share", self.min_planned_risk_share)
            if self.min_planned_risk_share > 1.0:
                raise ValueError(f"min_planned_risk_share must be at most 1.0, got {self.min_planned_risk_share!r}")

    @property
    def margin_leverage(self) -> float:
        """Isolated-margin leverage for new crypto positions: ``margin = notional / leverage``.

        Derived from the gross exposure cap as the smallest leverage that lets
        equity fund the whole cap: 1.0 up to a 100% cap, 1.5 for 150%. PnL
        always accrues on the full notional. Other asset classes stay
        cash-funded (see ``RiskEngine.margin_leverage_for``).
        """
        return max(1.0, self.max_gross_exposure_pct / 100.0)

    def to_dict(self) -> dict[str, Any]:
        """Serialize complete risk configuration to a dictionary."""
        return {
            "max_risk_per_trade_pct": self.max_risk_per_trade_pct,
            "atr_stop_multiplier": self.atr_stop_multiplier,
            "take_profit_risk_multiplier": self.take_profit_risk_multiplier,
            "min_stop_distance_pct": self.min_stop_distance_pct,
            "max_stop_distance_pct": self.max_stop_distance_pct,
            "min_risk_reward_ratio": self.min_risk_reward_ratio,
            "max_allocation_per_trade": self.max_allocation_per_trade,
            "max_daily_loss_pct": self.max_daily_loss_pct,
            "max_portfolio_risk_pct": self.max_portfolio_risk_pct,
            "max_gross_exposure_pct": self.max_gross_exposure_pct,
            "max_directional_exposure_pct": self.max_directional_exposure_pct,
            "min_notional_crypto": self.min_notional_crypto,
            "min_notional_equity": self.min_notional_equity,
            "default_crypto_step_size": self.default_crypto_step_size,
            "default_equity_step_size": self.default_equity_step_size,
            **(
                {"min_planned_risk_share": self.min_planned_risk_share}
                if self.min_planned_risk_share is not None
                else {}
            ),
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> RiskConfig:
        """Strictly deserialize and validate risk configuration from a dictionary.

        Rejects missing keys, unknown keys, bool numeric coercion, non-finite floats,
        and invalid bounds. Never silently inserts defaults; the one optional key,
        ``min_planned_risk_share``, is read as off when a record does not have it.
        """
        if not isinstance(data, (dict, Mapping)):
            raise ValueError(f"Expected mapping for RiskConfig, got {type(data).__name__}")

        schema_keys = frozenset({
            "max_risk_per_trade_pct",
            "atr_stop_multiplier",
            "take_profit_risk_multiplier",
            "min_stop_distance_pct",
            "max_stop_distance_pct",
            "min_risk_reward_ratio",
            "max_allocation_per_trade",
            "max_daily_loss_pct",
            "max_portfolio_risk_pct",
            "max_gross_exposure_pct",
            "max_directional_exposure_pct",
            "min_notional_crypto",
            "min_notional_equity",
            "default_crypto_step_size",
            "default_equity_step_size",
        })

        extra_keys = set(data.keys()) - schema_keys - {"min_planned_risk_share"}
        if extra_keys:
            raise ValueError(f"Unknown keys in RiskConfig payload: {sorted(extra_keys)}")

        missing_keys = schema_keys - set(data.keys())
        if missing_keys:
            raise ValueError(f"Missing required keys in RiskConfig payload: {sorted(missing_keys)}")

        def _get_float(key: str) -> float:
            val = data[key]
            if isinstance(val, bool) or not isinstance(val, (int, float)) or not math.isfinite(val):
                raise ValueError(f"RiskConfig.{key} must be a finite number, got {val!r}")
            return float(val)

        def _get_optional_float(key: str) -> Optional[float]:
            val = data[key]
            if val is None:
                return None
            if isinstance(val, bool) or not isinstance(val, (int, float)) or not math.isfinite(val):
                raise ValueError(f"RiskConfig.{key} must be a finite number or None, got {val!r}")
            return float(val)

        return cls(
            max_risk_per_trade_pct=_get_float("max_risk_per_trade_pct"),
            atr_stop_multiplier=_get_float("atr_stop_multiplier"),
            take_profit_risk_multiplier=_get_optional_float("take_profit_risk_multiplier"),
            min_stop_distance_pct=_get_float("min_stop_distance_pct"),
            max_stop_distance_pct=_get_float("max_stop_distance_pct"),
            min_risk_reward_ratio=_get_float("min_risk_reward_ratio"),
            max_allocation_per_trade=_get_optional_float("max_allocation_per_trade"),
            max_daily_loss_pct=_get_float("max_daily_loss_pct"),
            max_portfolio_risk_pct=_get_float("max_portfolio_risk_pct"),
            max_gross_exposure_pct=_get_float("max_gross_exposure_pct"),
            max_directional_exposure_pct=_get_float("max_directional_exposure_pct"),
            min_notional_crypto=_get_float("min_notional_crypto"),
            min_notional_equity=_get_float("min_notional_equity"),
            default_crypto_step_size=_get_float("default_crypto_step_size"),
            default_equity_step_size=_get_float("default_equity_step_size"),
            min_planned_risk_share=(
                _get_optional_float("min_planned_risk_share")
                if "min_planned_risk_share" in data
                else None
            ),
        )
