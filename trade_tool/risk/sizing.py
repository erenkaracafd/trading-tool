"""Trade Tool — Deterministic ATR stop-loss calculation and risk-budget position sizing."""

from __future__ import annotations

import math
from typing import Optional

from trade_tool.config import VALID_SIDES
from trade_tool.risk.config import RiskConfig, validate_margin_leverage
from trade_tool.risk.models import PositionSizingResult, RiskDecision, RiskReason, StopLevels


def calculate_atr_stop_levels(
    side: str,
    entry_price: float,
    atr: float,
    atr_multiplier: float = 2.0,
    take_profit_multiplier: Optional[float] = 2.0,
    min_stop_pct: float = 0.5,
    max_stop_pct: float = 10.0,
) -> StopLevels:
    """Calculate deterministic direction-aware stop-loss and take-profit levels using ATR.

    Stop distance is calibrated as `atr * atr_multiplier` and clamped strictly within
    `[min_stop_pct, max_stop_pct]` percent of entry price. With
    `take_profit_multiplier=None` no take-profit is set (all take-profit fields None).
    """
    if side not in VALID_SIDES:
        raise ValueError(f"Unknown position side: {side!r}. Must be one of {VALID_SIDES}.")
    if isinstance(entry_price, bool) or not isinstance(entry_price, (int, float)) or not math.isfinite(entry_price) or entry_price <= 0:
        raise ValueError(f"entry_price must be a positive finite number, got {entry_price!r}")
    if isinstance(atr, bool) or not isinstance(atr, (int, float)) or not math.isfinite(atr) or atr <= 0:
        raise ValueError(f"atr must be a positive finite number, got {atr!r}")
    if isinstance(atr_multiplier, bool) or not isinstance(atr_multiplier, (int, float)) or not math.isfinite(atr_multiplier) or atr_multiplier <= 0:
        raise ValueError(f"atr_multiplier must be a positive finite number, got {atr_multiplier!r}")
    if take_profit_multiplier is not None and (isinstance(take_profit_multiplier, bool) or not isinstance(take_profit_multiplier, (int, float)) or not math.isfinite(take_profit_multiplier) or take_profit_multiplier <= 0):
        raise ValueError(f"take_profit_multiplier must be a positive finite number or None, got {take_profit_multiplier!r}")
    if isinstance(min_stop_pct, bool) or not isinstance(min_stop_pct, (int, float)) or not math.isfinite(min_stop_pct) or min_stop_pct <= 0:
        raise ValueError(f"min_stop_pct must be a positive finite number, got {min_stop_pct!r}")
    if isinstance(max_stop_pct, bool) or not isinstance(max_stop_pct, (int, float)) or not math.isfinite(max_stop_pct) or max_stop_pct < min_stop_pct:
        raise ValueError(f"invalid stop pct bounds: min={min_stop_pct}, max={max_stop_pct}")

    raw_distance = atr * atr_multiplier
    min_distance = entry_price * (min_stop_pct / 100.0)
    max_distance = entry_price * (max_stop_pct / 100.0)

    clamped_min = raw_distance < min_distance
    clamped_max = raw_distance > max_distance

    stop_distance = max(min_distance, min(raw_distance, max_distance))

    if take_profit_multiplier is None:
        if side == "LONG":
            stop_loss_price = max(0.0, entry_price - stop_distance)
        else:  # SHORT
            stop_loss_price = entry_price + stop_distance
        return StopLevels(
            entry_price=entry_price,
            stop_loss_price=stop_loss_price,
            take_profit_price=None,
            stop_distance=stop_distance,
            take_profit_distance=None,
            risk_reward_ratio=None,
            stop_distance_pct=(stop_distance / entry_price) * 100.0,
            take_profit_pct=None,
            clamped_min=clamped_min,
            clamped_max=clamped_max,
        )

    theoretical_tp_distance = stop_distance * take_profit_multiplier

    if side == "LONG":
        stop_loss_price = max(0.0, entry_price - stop_distance)
        take_profit_price = entry_price + theoretical_tp_distance
        if stop_loss_price > entry_price:
            raise ValueError(f"Invalid LONG stop geometry: stop {stop_loss_price} > entry {entry_price}")
        take_profit_distance = theoretical_tp_distance
        take_profit_pct = (take_profit_distance / entry_price) * 100.0
    else:  # SHORT
        stop_loss_price = entry_price + stop_distance
        if stop_loss_price < entry_price:
            raise ValueError(f"Invalid SHORT stop geometry: stop {stop_loss_price} < entry {entry_price}")
        raw_tp_price = entry_price - theoretical_tp_distance
        if raw_tp_price < 0.0:
            take_profit_price = 0.0
            take_profit_distance = entry_price
            take_profit_pct = 100.0
        else:
            take_profit_price = raw_tp_price
            take_profit_distance = theoretical_tp_distance
            take_profit_pct = (take_profit_distance / entry_price) * 100.0

    risk_reward_ratio = (take_profit_distance / stop_distance) if stop_distance > 0 else 0.0
    stop_distance_pct = (stop_distance / entry_price) * 100.0

    return StopLevels(
        entry_price=entry_price,
        stop_loss_price=stop_loss_price,
        take_profit_price=take_profit_price,
        stop_distance=stop_distance,
        take_profit_distance=take_profit_distance,
        risk_reward_ratio=risk_reward_ratio,
        stop_distance_pct=stop_distance_pct,
        take_profit_pct=take_profit_pct,
        clamped_min=clamped_min,
        clamped_max=clamped_max,
    )


def calculate_risk_budget_sizing(
    side: str,
    entry_price: float,
    atr: float,
    portfolio_equity: float,
    available_cash: Optional[float] = None,
    config: Optional[RiskConfig] = None,
    max_allocation: Optional[float] = None,
    leverage: float = 1.0,
) -> PositionSizingResult:
    """Calculate volatility-adjusted position size based on portfolio risk budget.

    - Risk budget is calculated from total portfolio equity (`portfolio_equity * max_risk_per_trade_pct`).
    - Position margin (`notional / leverage`) is separately constrained by available cash
      (`available_cash`) and optional allocation caps.
    - If required margin exceeds available cash ceiling, position is scaled down (REDUCE).
    """
    leverage = validate_margin_leverage(leverage)
    cfg = config if config is not None else RiskConfig()
    cash = available_cash if available_cash is not None else portfolio_equity

    # Fail-closed validations
    if side not in VALID_SIDES:
        return PositionSizingResult(
            decision=RiskDecision.BLOCK,
            amount=0.0,
            margin=0.0,
            side=str(side),
            stop_levels=None,
            risk_amount=0.0,
            risk_pct=0.0,
            reasons=(RiskReason.BLOCK_INVALID_SIDE.value,),
        )

    if (
        isinstance(portfolio_equity, bool)
        or not isinstance(portfolio_equity, (int, float))
        or not math.isfinite(portfolio_equity)
        or portfolio_equity <= 0
    ):
        return PositionSizingResult(
            decision=RiskDecision.BLOCK,
            amount=0.0,
            margin=0.0,
            side=side,
            stop_levels=None,
            risk_amount=0.0,
            risk_pct=0.0,
            reasons=(RiskReason.BLOCK_INSUFFICIENT_CASH.value,),
        )

    if (
        isinstance(cash, bool)
        or not isinstance(cash, (int, float))
        or not math.isfinite(cash)
        or cash <= 0
    ):
        return PositionSizingResult(
            decision=RiskDecision.BLOCK,
            amount=0.0,
            margin=0.0,
            side=side,
            stop_levels=None,
            risk_amount=0.0,
            risk_pct=0.0,
            reasons=(RiskReason.BLOCK_INSUFFICIENT_CASH.value,),
        )

    if (
        isinstance(entry_price, bool)
        or not isinstance(entry_price, (int, float))
        or not math.isfinite(entry_price)
        or entry_price <= 0
    ):
        return PositionSizingResult(
            decision=RiskDecision.BLOCK,
            amount=0.0,
            margin=0.0,
            side=side,
            stop_levels=None,
            risk_amount=0.0,
            risk_pct=0.0,
            reasons=(RiskReason.BLOCK_INVALID_PRICE.value,),
        )

    if (
        isinstance(atr, bool)
        or not isinstance(atr, (int, float))
        or not math.isfinite(atr)
        or atr <= 0
    ):
        return PositionSizingResult(
            decision=RiskDecision.BLOCK,
            amount=0.0,
            margin=0.0,
            side=side,
            stop_levels=None,
            risk_amount=0.0,
            risk_pct=0.0,
            reasons=(RiskReason.BLOCK_INVALID_ATR.value,),
        )

    try:
        stop_levels = calculate_atr_stop_levels(
            side=side,
            entry_price=entry_price,
            atr=atr,
            atr_multiplier=cfg.atr_stop_multiplier,
            take_profit_multiplier=cfg.take_profit_risk_multiplier,
            min_stop_pct=cfg.min_stop_distance_pct,
            max_stop_pct=cfg.max_stop_distance_pct,
        )
    except ValueError as exc:
        return PositionSizingResult(
            decision=RiskDecision.BLOCK,
            amount=0.0,
            margin=0.0,
            side=side,
            stop_levels=None,
            risk_amount=0.0,
            risk_pct=0.0,
            reasons=(f"BLOCK_CALCULATION_ERROR: {exc}",),
        )

    # The R:R gate only applies when a fixed take-profit exists.
    if stop_levels.risk_reward_ratio is not None and stop_levels.risk_reward_ratio < cfg.min_risk_reward_ratio:
        return PositionSizingResult(
            decision=RiskDecision.BLOCK,
            amount=0.0,
            margin=0.0,
            side=side,
            stop_levels=stop_levels,
            risk_amount=0.0,
            risk_pct=0.0,
            reasons=(RiskReason.BLOCK_RR_TOO_LOW.value,),
        )

    # Risk budget = portfolio_equity * (max_risk_per_trade_pct / 100)
    risk_budget = portfolio_equity * (cfg.max_risk_per_trade_pct / 100.0)

    # Position amount = risk_budget / stop_distance; margin funds notional / leverage
    target_amount = risk_budget / stop_levels.stop_distance
    required_margin = target_amount * entry_price / leverage

    # Determine allocation ceiling
    if max_allocation is not None:
        if (
            isinstance(max_allocation, bool)
            or not isinstance(max_allocation, (int, float))
            or not math.isfinite(max_allocation)
            or max_allocation <= 0
        ):
            return PositionSizingResult(
                decision=RiskDecision.BLOCK,
                amount=0.0,
                margin=0.0,
                side=side,
                stop_levels=None,
                risk_amount=0.0,
                risk_pct=0.0,
                reasons=(RiskReason.BLOCK_INVALID_MAX_ALLOCATION.value,),
            )
        allocation_cap = max_allocation
    else:
        allocation_cap = cfg.max_allocation_per_trade

    cash_ceiling = cash if allocation_cap is None else min(cash, allocation_cap)

    if cash_ceiling <= 0:
        return PositionSizingResult(
            decision=RiskDecision.BLOCK,
            amount=0.0,
            margin=0.0,
            side=side,
            stop_levels=stop_levels,
            risk_amount=0.0,
            risk_pct=0.0,
            reasons=(RiskReason.BLOCK_INSUFFICIENT_CASH.value,),
        )


    if required_margin > cash_ceiling:
        # Scale down position to fit available cash / allocation cap
        adjusted_amount = cash_ceiling * leverage / entry_price
        adjusted_margin = cash_ceiling
        adjusted_risk_amount = adjusted_amount * stop_levels.stop_distance
        adjusted_risk_pct = (adjusted_risk_amount / portfolio_equity) * 100.0

        reason = (
            RiskReason.REDUCED_BY_MAX_ALLOCATION.value
            if (allocation_cap is not None and allocation_cap < cash and required_margin > allocation_cap)
            else RiskReason.REDUCED_BY_AVAILABLE_CASH.value
        )
        return PositionSizingResult(
            decision=RiskDecision.REDUCE,
            amount=adjusted_amount,
            margin=adjusted_margin,
            side=side,
            stop_levels=stop_levels,
            risk_amount=adjusted_risk_amount,
            risk_pct=adjusted_risk_pct,
            reasons=(reason,),
        )

    return PositionSizingResult(
        decision=RiskDecision.ALLOW,
        amount=target_amount,
        margin=required_margin,
        side=side,
        stop_levels=stop_levels,
        risk_amount=risk_budget,
        risk_pct=cfg.max_risk_per_trade_pct,
        reasons=(RiskReason.OK.value,),
    )
