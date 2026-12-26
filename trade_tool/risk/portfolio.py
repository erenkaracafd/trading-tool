"""Trade Tool — Portfolio-level risk state evaluation and constraint validation (Phase 2D2)."""

from __future__ import annotations

import math
from typing import Optional, Union

from trade_tool.config import VALID_SIDES
from trade_tool.models import Portfolio, TradeRecord
from trade_tool.risk.config import RiskConfig, validate_margin_leverage
from trade_tool.risk.models import (
    OpenPositionRiskInput,
    PortfolioRiskState,
    PositionSizingResult,
    RiskDecision,
    RiskReason,
)


def evaluate_portfolio_risk_state(
    portfolio: Portfolio,
    current_prices: Optional[dict[str, float]] = None,
    open_positions_risk: Optional[Union[dict[str, OpenPositionRiskInput], list[OpenPositionRiskInput], tuple[OpenPositionRiskInput, ...]]] = None,
    starting_day_equity: Optional[float] = None,
    net_external_cashflow_today: float = 0.0,
    closed_trades_today: Optional[list[TradeRecord]] = None,
    realized_pnl_today: Optional[float] = None,
) -> PortfolioRiskState:
    """Evaluate consolidated portfolio risk, mark-to-market equity, and exposure metrics.

    Calculates:
    - Mark-to-market total equity strictly matching Portfolio.total_value() accounting semantics
    - Valuation completeness across active positions (missing/invalid prices marked fail-closed)
    - Exact open stop-loss risk from OpenPositionRiskInput (missing metadata marked fail-closed)
    - True daily loss percentage from start-of-day equity delta without double-counting closed trades
    - Realized daily loss percentage (the kill-switch input) from ``realized_pnl_today``
      when given, otherwise from ``closed_trades_today``
    - Directional (Long vs Short) and Gross exposures on position notional (margin * leverage)
    """
    prices = current_prices or {}
    closed_trades = closed_trades_today or []

    # 1. External cashflow validation
    if (
        isinstance(net_external_cashflow_today, bool)
        or not isinstance(net_external_cashflow_today, (int, float))
        or not math.isfinite(net_external_cashflow_today)
    ):
        raise ValueError(
            f"net_external_cashflow_today must be a finite number, got {net_external_cashflow_today!r}"
        )

    # 2. Valuation and Current Marks completeness check
    missing_price_symbols: list[str] = []
    for sym in portfolio.active_positions:
        if sym not in prices:
            missing_price_symbols.append(sym)
            continue
        p = prices[sym]
        if isinstance(p, bool) or not isinstance(p, (int, float)) or not math.isfinite(p) or p <= 0:
            missing_price_symbols.append(sym)

    valuation_complete = len(missing_price_symbols) == 0

    # 3. Total Equity Calculation (single source of truth with Portfolio.total_value)
    if valuation_complete:
        total_equity = float(portfolio.total_value(prices))
    else:
        # Fallback valuation using entry prices when marks are incomplete (marked incomplete)
        entry_prices = {sym: float(pos.entry_price) for sym, pos in portfolio.active_positions.items()}
        total_equity = float(portfolio.total_value(entry_prices))

    portfolio_cash = float(portfolio.cash)
    open_margin = 0.0
    long_exposure = 0.0
    short_exposure = 0.0
    current_unrealized_pnl = 0.0

    for sym, pos in portfolio.active_positions.items():
        margin = float(pos.margin)
        open_margin += margin
        notional = margin * float(getattr(pos, "leverage", 1.0))
        price = prices.get(sym, float(pos.entry_price))

        if pos.position_side == "LONG":
            pos_pnl = float(pos.amount) * (price - float(pos.entry_price))
            long_exposure += notional
        elif pos.position_side == "SHORT":
            pos_pnl = float(pos.amount) * (float(pos.entry_price) - price)
            short_exposure += notional
        else:
            raise ValueError(f"Invalid position_side {pos.position_side!r} for active position {sym}")

        current_unrealized_pnl += pos_pnl

    gross_exposure = long_exposure + short_exposure
    net_exposure = abs(long_exposure - short_exposure)

    # 4. Exact Open Position Risk Calculation & Identity Verification
    risk_map: dict[str, OpenPositionRiskInput] = {}
    if isinstance(open_positions_risk, dict):
        for k, r in open_positions_risk.items():
            if not isinstance(r, OpenPositionRiskInput):
                raise ValueError(f"Expected OpenPositionRiskInput in risk dict, got {r!r}")
            if k != r.symbol:
                raise ValueError(f"Dictionary key {k!r} does not match risk input symbol {r.symbol!r}")
            risk_map[k] = r
    elif isinstance(open_positions_risk, (list, tuple)):
        for r in open_positions_risk:
            if not isinstance(r, OpenPositionRiskInput):
                raise ValueError(f"Expected OpenPositionRiskInput, got {r!r}")
            if r.symbol in risk_map:
                raise ValueError(f"Duplicate risk input for symbol {r.symbol!r}")
            risk_map[r.symbol] = r
    elif open_positions_risk is not None:
        raise ValueError(f"Invalid open_positions_risk type: {type(open_positions_risk)}")

    open_risk_amount = 0.0
    missing_risk_symbols: list[str] = []

    for sym, pos in portfolio.active_positions.items():
        if sym not in risk_map:
            missing_risk_symbols.append(sym)
            continue
        risk_in = risk_map[sym]

        # Strict identity and side verification
        if risk_in.symbol != pos.symbol or risk_in.side != pos.position_side:
            missing_risk_symbols.append(sym)
            continue

        sl = risk_in.stop_loss_price

        # Downside risk from entry baseline
        if pos.position_side == "LONG":
            # If stop >= entry, downside risk from entry is 0 (trailing stop in profit)
            pos_risk = max(0.0, float(pos.entry_price) - float(sl)) * float(pos.amount)
        elif pos.position_side == "SHORT":
            # If stop <= entry, downside risk from entry is 0
            pos_risk = max(0.0, float(sl) - float(pos.entry_price)) * float(pos.amount)
        else:
            missing_risk_symbols.append(sym)
            continue

        open_risk_amount += pos_risk

    open_risk_complete = len(missing_risk_symbols) == 0
    open_risk_pct = (open_risk_amount / total_equity) * 100.0 if total_equity > 0 else 0.0

    # 5. True Daily Loss Calculation (Start-of-Day Equity Delta)
    if (
        starting_day_equity is None
        or isinstance(starting_day_equity, bool)
        or not isinstance(starting_day_equity, (int, float))
        or not math.isfinite(starting_day_equity)
        or starting_day_equity <= 0
    ):
        daily_loss_available = False
        daily_pnl = None
        daily_loss_pct = 0.0
    else:
        daily_loss_available = True
        daily_pnl = total_equity - float(starting_day_equity) - float(net_external_cashflow_today)
        daily_loss_pct = (abs(daily_pnl) / float(starting_day_equity)) * 100.0 if daily_pnl < 0 else 0.0

    # Realized PnL today: authoritative figure from the caller when given,
    # otherwise derived from the trades closed today.
    if realized_pnl_today is not None:
        if (
            isinstance(realized_pnl_today, bool)
            or not isinstance(realized_pnl_today, (int, float))
            or not math.isfinite(realized_pnl_today)
        ):
            raise ValueError(f"realized_pnl_today must be a finite number, got {realized_pnl_today!r}")
        daily_realized_pnl = float(realized_pnl_today)
    else:
        daily_realized_pnl = 0.0
        for t in closed_trades:
            if getattr(t, "side", None) == "CLOSE":
                if getattr(t, "pnl_pct", None) is not None and getattr(t, "entry_price", None) is not None:
                    pos_margin = float(t.amount) * float(t.entry_price)
                    daily_realized_pnl += (float(t.pnl_pct) / 100.0) * pos_margin

    if daily_loss_available and daily_realized_pnl < 0:
        daily_realized_loss_pct = (abs(daily_realized_pnl) / float(starting_day_equity)) * 100.0
    else:
        daily_realized_loss_pct = 0.0

    return PortfolioRiskState(
        portfolio_cash=portfolio_cash,
        total_equity=total_equity,
        open_margin=open_margin,
        open_risk_amount=open_risk_amount,
        open_risk_pct=open_risk_pct,
        open_risk_complete=open_risk_complete,
        missing_risk_symbols=tuple(missing_risk_symbols),
        valuation_complete=valuation_complete,
        missing_price_symbols=tuple(missing_price_symbols),
        daily_loss_available=daily_loss_available,
        daily_pnl=daily_pnl,
        daily_loss_pct=daily_loss_pct,
        daily_realized_pnl=daily_realized_pnl,
        current_unrealized_pnl=current_unrealized_pnl,
        long_exposure=long_exposure,
        short_exposure=short_exposure,
        gross_exposure=gross_exposure,
        net_exposure=net_exposure,
        active_position_count=len(portfolio.active_positions),
        daily_realized_loss_pct=daily_realized_loss_pct,
    )


def validate_new_position_risk(
    candidate_sizing: PositionSizingResult,
    symbol: str,
    portfolio_state: PortfolioRiskState,
    config: Optional[RiskConfig] = None,
    side: Optional[str] = None,
    leverage: float = 1.0,
) -> PositionSizingResult:
    """Validate and potentially scale down a candidate trade against portfolio risk limits.

    ``leverage`` is the candidate's margin leverage (margin = notional / leverage);
    exposure caps compare notional.

    Constraint evaluation order:
    1. Authoritative side validation (mismatch -> BLOCK)
    2. Prior block propagation
    3. Portfolio state numeric integrity check
    4. Portfolio valuation completeness (missing/invalid prices -> BLOCK)
    5. Start-of-day baseline availability (unavailable -> BLOCK)
    6. Daily Loss Limit Kill Switch (realized loss today exceeded -> BLOCK)
    7. Active position risk completeness (missing stop metadata -> BLOCK)
    8. Current available cash & max allocation revalidation
    9. Gross Exposure Cap (exceeded -> REDUCE or BLOCK)
    10. Portfolio Open Risk Cap (exceeded -> REDUCE or BLOCK)
    11. Directional Exposure Limit (exceeded -> BLOCK)
    12. Minimum share of the planned risk, when configured: what is left after
        all reductions is below it -> BLOCK
    """
    cand_side = candidate_sizing.side

    # 1. Authoritative side validation
    if cand_side not in VALID_SIDES:
        return PositionSizingResult(
            decision=RiskDecision.BLOCK,
            amount=0.0,
            margin=0.0,
            side=str(cand_side),
            stop_levels=candidate_sizing.stop_levels,
            risk_amount=0.0,
            risk_pct=0.0,
            reasons=(RiskReason.BLOCK_INVALID_SIDE.value,),
        )

    if side is not None:
        if side not in VALID_SIDES or side != cand_side:
            return PositionSizingResult(
                decision=RiskDecision.BLOCK,
                amount=0.0,
                margin=0.0,
                side=cand_side,
                stop_levels=candidate_sizing.stop_levels,
                risk_amount=0.0,
                risk_pct=0.0,
                reasons=(RiskReason.BLOCK_SIDE_MISMATCH.value,),
            )

    # 2. Prior block propagation
    if candidate_sizing.decision is RiskDecision.BLOCK or candidate_sizing.stop_levels is None:
        return candidate_sizing

    # 3. Portfolio state numeric integrity check
    if (
        isinstance(portfolio_state.total_equity, bool)
        or not isinstance(portfolio_state.total_equity, (int, float))
        or not math.isfinite(portfolio_state.total_equity)
        or portfolio_state.total_equity <= 0
        or isinstance(portfolio_state.portfolio_cash, bool)
        or not isinstance(portfolio_state.portfolio_cash, (int, float))
        or not math.isfinite(portfolio_state.portfolio_cash)
        or portfolio_state.portfolio_cash < 0
        or isinstance(portfolio_state.gross_exposure, bool)
        or not isinstance(portfolio_state.gross_exposure, (int, float))
        or not math.isfinite(portfolio_state.gross_exposure)
        or portfolio_state.gross_exposure < 0
        or isinstance(portfolio_state.open_risk_amount, bool)
        or not isinstance(portfolio_state.open_risk_amount, (int, float))
        or not math.isfinite(portfolio_state.open_risk_amount)
        or portfolio_state.open_risk_amount < 0
    ):
        return PositionSizingResult(
            decision=RiskDecision.BLOCK,
            amount=0.0,
            margin=0.0,
            side=cand_side,
            stop_levels=candidate_sizing.stop_levels,
            risk_amount=0.0,
            risk_pct=0.0,
            reasons=(RiskReason.BLOCK_INVALID_PORTFOLIO_RISK_STATE.value,),
        )

    cfg = config or RiskConfig()
    entry_price = candidate_sizing.stop_levels.entry_price
    stop_distance = candidate_sizing.stop_levels.stop_distance
    current_reasons = list(candidate_sizing.reasons)

    # 4. Portfolio Valuation Completeness Check
    if not portfolio_state.valuation_complete:
        return PositionSizingResult(
            decision=RiskDecision.BLOCK,
            amount=0.0,
            margin=0.0,
            side=cand_side,
            stop_levels=candidate_sizing.stop_levels,
            risk_amount=0.0,
            risk_pct=0.0,
            reasons=(RiskReason.BLOCK_PORTFOLIO_VALUATION_INCOMPLETE.value,),
        )

    # 5. Daily Loss Baseline Availability Check
    if not portfolio_state.daily_loss_available:
        return PositionSizingResult(
            decision=RiskDecision.BLOCK,
            amount=0.0,
            margin=0.0,
            side=cand_side,
            stop_levels=candidate_sizing.stop_levels,
            risk_amount=0.0,
            risk_pct=0.0,
            reasons=(RiskReason.BLOCK_DAILY_BASELINE_UNAVAILABLE.value,),
        )

    # 6. Daily Loss Limit Kill Switch (realized losses only)
    if portfolio_state.daily_realized_loss_pct >= cfg.max_daily_loss_pct:
        return PositionSizingResult(
            decision=RiskDecision.BLOCK,
            amount=0.0,
            margin=0.0,
            side=cand_side,
            stop_levels=candidate_sizing.stop_levels,
            risk_amount=0.0,
            risk_pct=0.0,
            reasons=(RiskReason.BLOCK_DAILY_LOSS_EXCEEDED.value,),
        )

    # 7. Active Position Open Risk Completeness Check
    if not portfolio_state.open_risk_complete:
        return PositionSizingResult(
            decision=RiskDecision.BLOCK,
            amount=0.0,
            margin=0.0,
            side=cand_side,
            stop_levels=candidate_sizing.stop_levels,
            risk_amount=0.0,
            risk_pct=0.0,
            reasons=(RiskReason.BLOCK_MISSING_OPEN_POSITION_RISK_DATA.value,),
        )

    # Multi-cap scaling tracking. Margin funds notional / leverage; exposure
    # caps compare notional (margin * leverage).
    leverage = validate_margin_leverage(leverage)
    current_amount = candidate_sizing.amount
    current_margin = candidate_sizing.margin
    current_risk_amount = candidate_sizing.risk_amount
    current_decision = candidate_sizing.decision

    # 8. Current Available Cash & Max Allocation Revalidation
    cash_ceiling = (
        portfolio_state.portfolio_cash
        if cfg.max_allocation_per_trade is None
        else min(portfolio_state.portfolio_cash, cfg.max_allocation_per_trade)
    )

    if cash_ceiling <= 0.0 or math.isclose(cash_ceiling, 0.0):
        return PositionSizingResult(
            decision=RiskDecision.BLOCK,
            amount=0.0,
            margin=0.0,
            side=cand_side,
            stop_levels=candidate_sizing.stop_levels,
            risk_amount=0.0,
            risk_pct=0.0,
            reasons=(RiskReason.BLOCK_INSUFFICIENT_CASH.value,),
        )

    if current_margin > cash_ceiling:
        current_margin = cash_ceiling
        current_amount = current_margin * leverage / entry_price
        current_risk_amount = current_amount * stop_distance
        current_decision = RiskDecision.REDUCE
        reason = (
            RiskReason.REDUCED_BY_MAX_ALLOCATION.value
            if (
                cfg.max_allocation_per_trade is not None
                and cfg.max_allocation_per_trade < portfolio_state.portfolio_cash
                and candidate_sizing.margin > cfg.max_allocation_per_trade
            )
            else RiskReason.REDUCED_BY_AVAILABLE_CASH.value
        )
        current_reasons = [reason]

    # 9. Gross Exposure Cap
    max_gross_allowed = portfolio_state.total_equity * (cfg.max_gross_exposure_pct / 100.0)
    available_gross = max(0.0, max_gross_allowed - portfolio_state.gross_exposure)

    if current_margin * leverage > available_gross:
        if available_gross <= 0.0 or math.isclose(available_gross, 0.0):
            return PositionSizingResult(
                decision=RiskDecision.BLOCK,
                amount=0.0,
                margin=0.0,
                side=cand_side,
                stop_levels=candidate_sizing.stop_levels,
                risk_amount=0.0,
                risk_pct=0.0,
                reasons=(RiskReason.BLOCK_GROSS_EXPOSURE_EXCEEDED.value,),
            )
        # Scale down to available gross capacity
        current_margin = available_gross / leverage
        current_amount = available_gross / entry_price
        current_risk_amount = current_amount * stop_distance
        current_decision = RiskDecision.REDUCE
        current_reasons = [RiskReason.REDUCED_BY_EXPOSURE_CAP.value]

    # 10. Portfolio Open Risk Cap
    max_risk_allowed = portfolio_state.total_equity * (cfg.max_portfolio_risk_pct / 100.0)
    available_risk = max(0.0, max_risk_allowed - portfolio_state.open_risk_amount)

    if current_risk_amount > available_risk:
        if available_risk <= 0.0 or math.isclose(available_risk, 0.0):
            return PositionSizingResult(
                decision=RiskDecision.BLOCK,
                amount=0.0,
                margin=0.0,
                side=cand_side,
                stop_levels=candidate_sizing.stop_levels,
                risk_amount=0.0,
                risk_pct=0.0,
                reasons=(RiskReason.BLOCK_MAX_PORTFOLIO_RISK_EXCEEDED.value,),
            )
        # Scale down to available risk capacity
        current_risk_amount = available_risk
        current_amount = current_risk_amount / stop_distance
        current_margin = current_amount * entry_price / leverage
        current_decision = RiskDecision.REDUCE
        current_reasons = [RiskReason.REDUCED_BY_PORTFOLIO_RISK_CAP.value]

    # 11. Directional Exposure Limit
    proposed_notional = current_margin * leverage
    proposed_long = portfolio_state.long_exposure + (proposed_notional if cand_side == "LONG" else 0.0)
    proposed_short = portfolio_state.short_exposure + (proposed_notional if cand_side == "SHORT" else 0.0)
    proposed_net = abs(proposed_long - proposed_short)
    max_directional_allowed = portfolio_state.total_equity * (cfg.max_directional_exposure_pct / 100.0)

    if proposed_net > max_directional_allowed:
        return PositionSizingResult(
            decision=RiskDecision.BLOCK,
            amount=0.0,
            margin=0.0,
            side=cand_side,
            stop_levels=candidate_sizing.stop_levels,
            risk_amount=0.0,
            risk_pct=0.0,
            reasons=(RiskReason.BLOCK_DIRECTIONAL_EXPOSURE_EXCEEDED.value,),
        )

    risk_pct = (current_risk_amount / portfolio_state.total_equity) * 100.0 if portfolio_state.total_equity > 0 else 0.0

    # 12. Minimum share of the planned risk. An entry at exactly the share may
    # come out a hair lower in the calculation, so that one passes.
    if cfg.min_planned_risk_share is not None:
        min_risk_pct = cfg.max_risk_per_trade_pct * cfg.min_planned_risk_share
        if risk_pct < min_risk_pct and not math.isclose(risk_pct, min_risk_pct):
            return PositionSizingResult(
                decision=RiskDecision.BLOCK,
                amount=0.0,
                margin=0.0,
                side=cand_side,
                stop_levels=candidate_sizing.stop_levels,
                risk_amount=0.0,
                risk_pct=0.0,
                reasons=(RiskReason.BLOCK_RISK_BELOW_MINIMUM.value,),
            )

    return PositionSizingResult(
        decision=current_decision,
        amount=current_amount,
        margin=current_margin,
        side=cand_side,
        stop_levels=candidate_sizing.stop_levels,
        risk_amount=current_risk_amount,
        risk_pct=risk_pct,
        reasons=tuple(current_reasons),
    )
