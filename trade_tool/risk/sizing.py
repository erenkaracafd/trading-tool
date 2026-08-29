"""Trade Tool — Deterministic ATR stop-loss calculation and risk-budget position sizing."""

from __future__ import annotations

import math
from typing import Optional

from trade_tool.config import VALID_SIDES
from trade_tool.risk.config import RiskConfig
from trade_tool.risk.models import PositionSizingResult, RiskDecision, RiskReason, StopLevels


def calculate_atr_stop_levels(
    side: str,
    entry_price: float,
    atr: float,
    atr_multiplier: float = 2.0,
    take_profit_multiplier: float = 2.0,
    min_stop_pct: float = 0.5,
    max_stop_pct: float = 10.0,
) -> StopLevels:
    """Calculate deterministic direction-aware stop-loss and take-profit levels using ATR.

    Stop distance is calibrated as `atr * atr_multiplier` and clamped strictly within
    `[min_stop_pct, max_stop_pct]` percent of entry price.
    """
    if side not in VALID_SIDES:
        raise ValueError(f"Unknown position side: {side!r}. Must be one of {VALID_SIDES}.")
    if entry_price <= 0 or not math.isfinite(entry_price):
        raise ValueError(f"entry_price must be positive and finite, got {entry_price}")
    if atr <= 0 or not math.isfinite(atr):
        raise ValueError(f"atr must be positive and finite, got {atr}")
    if atr_multiplier <= 0:
        raise ValueError(f"atr_multiplier must be positive, got {atr_multiplier}")
    if take_profit_multiplier <= 0:
        raise ValueError(f"take_profit_multiplier must be positive, got {take_profit_multiplier}")
    if min_stop_pct <= 0 or max_stop_pct < min_stop_pct:
        raise ValueError(f"invalid stop pct bounds: min={min_stop_pct}, max={max_stop_pct}")

    raw_distance = atr * atr_multiplier
    min_distance = entry_price * (min_stop_pct / 100.0)
    max_distance = entry_price * (max_stop_pct / 100.0)

    clamped_min = raw_distance < min_distance
    clamped_max = raw_distance > max_distance

    stop_distance = max(min_distance, min(raw_distance, max_distance))
    take_profit_distance = stop_distance * take_profit_multiplier

    if side == "LONG":
        stop_loss_price = max(0.0, entry_price - stop_distance)
        take_profit_price = entry_price + take_profit_distance
    else:  # SHORT
        stop_loss_price = entry_price + stop_distance
        take_profit_price = max(0.0, entry_price - take_profit_distance)

    risk_reward_ratio = (take_profit_distance / stop_distance) if stop_distance > 0 else 0.0
    stop_distance_pct = (stop_distance / entry_price) * 100.0
    take_profit_pct = (take_profit_distance / entry_price) * 100.0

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
    portfolio_cash: float,
    config: Optional[RiskConfig] = None,
    max_allocation: Optional[float] = None,
) -> PositionSizingResult:
    """Calculate volatility-adjusted position size based on portfolio risk budget.

    Position size is sized so that exiting at the stop loss loses exactly
    `max_risk_per_trade_pct` of portfolio equity. If the required margin exceeds
    available cash (or an explicit allocation cap), position size is scaled down (REDUCE).
    """
    cfg = config if config is not None else RiskConfig()

    # Fail-closed validations
    if portfolio_cash <= 0 or not math.isfinite(portfolio_cash):
        return PositionSizingResult(
            decision=RiskDecision.BLOCK,
            amount=0.0,
            margin=0.0,
            stop_levels=None,
            risk_amount=0.0,
            risk_pct=0.0,
            reasons=(RiskReason.BLOCK_INSUFFICIENT_CASH.value,),
        )

    if entry_price <= 0 or not math.isfinite(entry_price):
        return PositionSizingResult(
            decision=RiskDecision.BLOCK,
            amount=0.0,
            margin=0.0,
            stop_levels=None,
            risk_amount=0.0,
            risk_pct=0.0,
            reasons=(RiskReason.BLOCK_INVALID_PRICE.value,),
        )

    if atr <= 0 or not math.isfinite(atr):
        return PositionSizingResult(
            decision=RiskDecision.BLOCK,
            amount=0.0,
            margin=0.0,
            stop_levels=None,
            risk_amount=0.0,
            risk_pct=0.0,
            reasons=(RiskReason.BLOCK_INVALID_ATR.value,),
        )

    if side not in VALID_SIDES:
        return PositionSizingResult(
            decision=RiskDecision.BLOCK,
            amount=0.0,
            margin=0.0,
            stop_levels=None,
            risk_amount=0.0,
            risk_pct=0.0,
            reasons=(RiskReason.BLOCK_INVALID_SIDE.value,),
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
            stop_levels=None,
            risk_amount=0.0,
            risk_pct=0.0,
            reasons=(f"BLOCK_CALCULATION_ERROR: {exc}",),
        )

    if stop_levels.risk_reward_ratio < cfg.min_risk_reward_ratio:
        return PositionSizingResult(
            decision=RiskDecision.BLOCK,
            amount=0.0,
            margin=0.0,
            stop_levels=stop_levels,
            risk_amount=0.0,
            risk_pct=0.0,
            reasons=(RiskReason.BLOCK_RR_TOO_LOW.value,),
        )

    # Risk budget = portfolio_cash * (risk_pct / 100)
    risk_budget = portfolio_cash * (cfg.max_risk_per_trade_pct / 100.0)

    # Position amount = risk_budget / stop_distance
    target_amount = risk_budget / stop_levels.stop_distance
    required_margin = target_amount * entry_price

    # Determine allocation ceiling
    allocation_cap = max_allocation if max_allocation is not None else cfg.max_allocation_per_trade
    cash_ceiling = portfolio_cash if allocation_cap is None else min(portfolio_cash, allocation_cap)

    if cash_ceiling <= 0:
        return PositionSizingResult(
            decision=RiskDecision.BLOCK,
            amount=0.0,
            margin=0.0,
            stop_levels=stop_levels,
            risk_amount=0.0,
            risk_pct=0.0,
            reasons=(RiskReason.BLOCK_INSUFFICIENT_CASH.value,),
        )

    if required_margin > cash_ceiling:
        # Scale down position to fit available cash / allocation cap
        adjusted_amount = cash_ceiling / entry_price
        adjusted_margin = cash_ceiling
        adjusted_risk_amount = adjusted_amount * stop_levels.stop_distance
        adjusted_risk_pct = (adjusted_risk_amount / portfolio_cash) * 100.0
        
        reason = (
            RiskReason.REDUCED_BY_MAX_ALLOCATION.value
            if (allocation_cap is not None and allocation_cap < portfolio_cash and required_margin > allocation_cap)
            else RiskReason.REDUCED_BY_AVAILABLE_CASH.value
        )
        return PositionSizingResult(
            decision=RiskDecision.REDUCE,
            amount=adjusted_amount,
            margin=adjusted_margin,
            stop_levels=stop_levels,
            risk_amount=adjusted_risk_amount,
            risk_pct=adjusted_risk_pct,
            reasons=(reason,),
        )

    return PositionSizingResult(
        decision=RiskDecision.ALLOW,
        amount=target_amount,
        margin=required_margin,
        stop_levels=stop_levels,
        risk_amount=risk_budget,
        risk_pct=cfg.max_risk_per_trade_pct,
        reasons=(RiskReason.OK.value,),
    )
