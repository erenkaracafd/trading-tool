"""Trade Tool — Portfolio-level risk state evaluation and constraint validation (Phase 2D2)."""

from __future__ import annotations

import math
from typing import Optional

from trade_tool.models import Portfolio, TradeRecord
from trade_tool.risk.config import RiskConfig
from trade_tool.risk.models import (
    PortfolioRiskState,
    PositionSizingResult,
    RiskDecision,
    RiskReason,
)


def evaluate_portfolio_risk_state(
    portfolio: Portfolio,
    current_prices: Optional[dict[str, float]] = None,
    closed_trades_today: Optional[list[TradeRecord]] = None,
    starting_day_equity: Optional[float] = None,
    default_stop_loss_pct: float = 2.0,
) -> PortfolioRiskState:
    """Evaluate consolidated portfolio risk, mark-to-market equity, and exposure metrics.

    Calculates:
    - Mark-to-market total equity = cash + open_margin + unrealized_pnl
    - Open stop-loss risk across active positions
    - Today's cumulative realized + unrealized PnL and daily loss percentage
    - Directional (Long vs Short) and Gross exposures
    """
    prices = current_prices or {}
    closed_trades = closed_trades_today or []

    portfolio_cash = float(portfolio.cash)
    open_margin = 0.0
    long_exposure = 0.0
    short_exposure = 0.0
    daily_unrealized_pnl = 0.0
    open_risk_amount = 0.0

    for symbol, pos in portfolio.active_positions.items():
        margin = float(pos.margin)
        open_margin += margin
        price = prices.get(symbol, float(pos.entry_price))

        if pos.position_side == "LONG":
            pos_pnl = float(pos.amount) * (price - float(pos.entry_price))
            long_exposure += margin
        else:  # SHORT
            pos_pnl = float(pos.amount) * (float(pos.entry_price) - price)
            short_exposure += margin

        daily_unrealized_pnl += pos_pnl
        # Stop-loss risk estimation for active position
        pos_risk = margin * (default_stop_loss_pct / 100.0)
        open_risk_amount += pos_risk

    gross_exposure = long_exposure + short_exposure
    net_exposure = abs(long_exposure - short_exposure)

    # Realized PnL from trades closed today
    daily_realized_pnl = 0.0
    for t in closed_trades:
        if getattr(t, "side", None) == "CLOSE":
            if hasattr(t, "pnl") and t.pnl is not None:
                daily_realized_pnl += float(t.pnl)
            elif getattr(t, "pnl_pct", None) is not None and getattr(t, "entry_price", None) is not None:
                pos_margin = float(t.amount) * float(t.entry_price)
                daily_realized_pnl += (float(t.pnl_pct) / 100.0) * pos_margin

    total_equity = portfolio_cash + open_margin + daily_unrealized_pnl
    daily_total_pnl = daily_realized_pnl + daily_unrealized_pnl

    # Baseline reference for calculating daily loss percentage
    if starting_day_equity is not None and starting_day_equity > 0:
        base_equity = starting_day_equity
    else:
        inferred_start = total_equity - daily_total_pnl
        base_equity = inferred_start if inferred_start > 0 else max(1.0, total_equity)

    if daily_total_pnl < 0:
        daily_loss_pct = (abs(daily_total_pnl) / base_equity) * 100.0
    else:
        daily_loss_pct = 0.0

    open_risk_pct = (open_risk_amount / total_equity) * 100.0 if total_equity > 0 else 0.0

    return PortfolioRiskState(
        portfolio_cash=portfolio_cash,
        total_equity=total_equity,
        open_margin=open_margin,
        open_risk_amount=open_risk_amount,
        open_risk_pct=open_risk_pct,
        daily_realized_pnl=daily_realized_pnl,
        daily_unrealized_pnl=daily_unrealized_pnl,
        daily_total_pnl=daily_total_pnl,
        daily_loss_pct=daily_loss_pct,
        long_exposure=long_exposure,
        short_exposure=short_exposure,
        gross_exposure=gross_exposure,
        net_exposure=net_exposure,
        active_position_count=len(portfolio.active_positions),
    )


def validate_new_position_risk(
    candidate_sizing: PositionSizingResult,
    symbol: str,
    side: str,
    portfolio_state: PortfolioRiskState,
    config: Optional[RiskConfig] = None,
) -> PositionSizingResult:
    """Validate and potentially scale down a candidate trade against portfolio risk limits.

    Enforces:
    1. Daily Loss Limit (Kill switch): blocks entries if daily loss exceeds threshold.
    2. Gross Exposure Cap: scales down or blocks if gross exposure would exceed limit.
    3. Portfolio Open Risk Cap: scales down or blocks if total stop-loss risk would exceed cap.
    4. Directional Exposure Limit: blocks entries that create unbalanced Long or Short concentration.
    """
    if candidate_sizing.decision is RiskDecision.BLOCK:
        return candidate_sizing

    if candidate_sizing.stop_levels is None:
        return candidate_sizing

    cfg = config or RiskConfig()
    entry_price = candidate_sizing.stop_levels.entry_price
    stop_distance = candidate_sizing.stop_levels.stop_distance
    current_reasons = list(candidate_sizing.reasons)

    # 1. Daily Loss Limit Kill Switch
    if portfolio_state.daily_loss_pct >= cfg.max_daily_loss_pct:
        return PositionSizingResult(
            decision=RiskDecision.BLOCK,
            amount=0.0,
            margin=0.0,
            stop_levels=candidate_sizing.stop_levels,
            risk_amount=0.0,
            risk_pct=0.0,
            reasons=(RiskReason.BLOCK_DAILY_LOSS_EXCEEDED.value,),
        )

    # Working values that may be scaled down by subsequent constraints
    current_amount = candidate_sizing.amount
    current_margin = candidate_sizing.margin
    current_risk_amount = candidate_sizing.risk_amount
    current_decision = candidate_sizing.decision

    # 2. Gross Exposure Cap
    max_gross_allowed = portfolio_state.total_equity * (cfg.max_gross_exposure_pct / 100.0)
    available_gross = max(0.0, max_gross_allowed - portfolio_state.gross_exposure)

    if current_margin > available_gross:
        if available_gross <= 0.0 or math.isclose(available_gross, 0.0):
            return PositionSizingResult(
                decision=RiskDecision.BLOCK,
                amount=0.0,
                margin=0.0,
                stop_levels=candidate_sizing.stop_levels,
                risk_amount=0.0,
                risk_pct=0.0,
                reasons=(RiskReason.BLOCK_GROSS_EXPOSURE_EXCEEDED.value,),
            )
        # Scale down to available gross capacity
        current_margin = available_gross
        current_amount = current_margin / entry_price
        current_risk_amount = current_amount * stop_distance
        current_decision = RiskDecision.REDUCE
        current_reasons = [RiskReason.REDUCED_BY_EXPOSURE_CAP.value]

    # 3. Portfolio Open Risk Cap
    max_risk_allowed = portfolio_state.total_equity * (cfg.max_portfolio_risk_pct / 100.0)
    available_risk = max(0.0, max_risk_allowed - portfolio_state.open_risk_amount)

    if current_risk_amount > available_risk:
        if available_risk <= 0.0 or math.isclose(available_risk, 0.0):
            return PositionSizingResult(
                decision=RiskDecision.BLOCK,
                amount=0.0,
                margin=0.0,
                stop_levels=candidate_sizing.stop_levels,
                risk_amount=0.0,
                risk_pct=0.0,
                reasons=(RiskReason.BLOCK_MAX_PORTFOLIO_RISK_EXCEEDED.value,),
            )
        # Scale down to available risk capacity
        current_risk_amount = available_risk
        current_amount = current_risk_amount / stop_distance
        current_margin = current_amount * entry_price
        current_decision = RiskDecision.REDUCE
        current_reasons = [RiskReason.REDUCED_BY_PORTFOLIO_RISK_CAP.value]

    # 4. Directional Exposure Limit
    proposed_long = portfolio_state.long_exposure + (current_margin if side == "LONG" else 0.0)
    proposed_short = portfolio_state.short_exposure + (current_margin if side == "SHORT" else 0.0)
    proposed_net = abs(proposed_long - proposed_short)
    max_directional_allowed = portfolio_state.total_equity * (cfg.max_directional_exposure_pct / 100.0)

    if proposed_net > max_directional_allowed:
        return PositionSizingResult(
            decision=RiskDecision.BLOCK,
            amount=0.0,
            margin=0.0,
            stop_levels=candidate_sizing.stop_levels,
            risk_amount=0.0,
            risk_pct=0.0,
            reasons=(RiskReason.BLOCK_DIRECTIONAL_EXPOSURE_EXCEEDED.value,),
        )

    risk_pct = (current_risk_amount / portfolio_state.total_equity) * 100.0 if portfolio_state.total_equity > 0 else 0.0

    return PositionSizingResult(
        decision=current_decision,
        amount=current_amount,
        margin=current_margin,
        stop_levels=candidate_sizing.stop_levels,
        risk_amount=current_risk_amount,
        risk_pct=risk_pct,
        reasons=tuple(current_reasons),
    )
