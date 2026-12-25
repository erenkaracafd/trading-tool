"""Trade Tool — Multi-asset precision, lot sizing, and minimum notional rules (Phase 2D3/Phase 2D final)."""

from __future__ import annotations

import math
from decimal import Decimal, ROUND_DOWN
from typing import Optional, Union

from trade_tool.risk.config import RiskConfig, validate_margin_leverage
from trade_tool.risk.models import (
    AssetClass,
    PositionSizingResult,
    RiskDecision,
    RiskReason,
)


def infer_asset_class(symbol: str) -> AssetClass:
    """Infer AssetClass from symbol representation (compatibility helper).

    Canonical contracts should pass explicit AssetClass whenever available.
    """
    if not isinstance(symbol, str) or not symbol.strip():
        raise ValueError(f"symbol must be a non-empty string, got {symbol!r}")
    if "/" in symbol:
        return AssetClass.CRYPTO
    return AssetClass.EQUITY


def quantize_amount_down(amount: float, step_size: float) -> float:
    """Quantize an amount downward to the nearest exact multiple of step_size.

    Guarantees:
    - 0 <= quantized <= amount (never rounds up)
    - Output is an exact non-negative multiple of step_size
    - Supports arbitrary positive step sizes (e.g. 0.05, 0.025, 0.5, 2.5, 0.00025, 1.0)
    """
    if isinstance(step_size, bool) or not isinstance(step_size, (int, float)) or not math.isfinite(step_size) or step_size <= 0:
        raise ValueError(f"step_size must be a positive finite number, got {step_size!r}")
    if isinstance(amount, bool) or not isinstance(amount, (int, float)) or not math.isfinite(amount) or amount <= 0:
        return 0.0

    d_amount = Decimal(str(amount))
    d_step = Decimal(str(step_size))
    # Number of whole steps without upward rounding
    steps = (d_amount / d_step).to_integral_value(rounding=ROUND_DOWN)
    if steps <= Decimal(0):
        return 0.0

    quantized_decimal = steps * d_step
    result = float(quantized_decimal)
    if result > amount:
        # Extra safety clamp in case of floating edge artifacts
        result = float((steps - Decimal(1)) * d_step) if steps > Decimal(1) else 0.0
    return max(0.0, result)


def normalize_asset_class(val: object) -> AssetClass | None:
    """Normalize an AssetClass enum instance or case-insensitive string into canonical AssetClass."""
    if isinstance(val, AssetClass):
        return val
    if isinstance(val, str):
        clean = val.strip()
        if not clean:
            return None
        if clean.upper() in AssetClass.__members__:
            return AssetClass[clean.upper()]
        try:
            return AssetClass(clean.lower())
        except ValueError:
            return None
    return None


def apply_asset_precision_and_limits(
    candidate_sizing: PositionSizingResult,
    symbol: str,
    portfolio_equity: float,
    asset_class: Optional[AssetClass | str] = None,
    step_size: Optional[float] = None,
    min_notional: Optional[float] = None,
    config: Optional[RiskConfig] = None,
    leverage: float = 1.0,
) -> PositionSizingResult:
    """Apply asset-specific step size quantization and minimum notional constraints.

    Minimum notional applies to the order notional; the returned margin is
    ``notional / leverage``.
    """
    leverage = validate_margin_leverage(leverage)
    if candidate_sizing.decision is RiskDecision.BLOCK or candidate_sizing.stop_levels is None:
        return candidate_sizing

    cfg = config or RiskConfig()

    if isinstance(portfolio_equity, bool) or not isinstance(portfolio_equity, (int, float)) or not math.isfinite(portfolio_equity) or portfolio_equity <= 0:
        raise ValueError(f"portfolio_equity must be a positive finite number, got {portfolio_equity!r}")

    # Validate explicit overrides if supplied
    if step_size is not None:
        if isinstance(step_size, bool) or not isinstance(step_size, (int, float)) or not math.isfinite(step_size) or step_size <= 0:
            return PositionSizingResult(
                decision=RiskDecision.BLOCK,
                amount=0.0,
                margin=0.0,
                side=candidate_sizing.side,
                stop_levels=candidate_sizing.stop_levels,
                risk_amount=0.0,
                risk_pct=0.0,
                reasons=(RiskReason.BLOCK_INVALID_STEP_SIZE.value,),
            )

    if min_notional is not None:
        if isinstance(min_notional, bool) or not isinstance(min_notional, (int, float)) or not math.isfinite(min_notional) or min_notional <= 0:
            return PositionSizingResult(
                decision=RiskDecision.BLOCK,
                amount=0.0,
                margin=0.0,
                side=candidate_sizing.side,
                stop_levels=candidate_sizing.stop_levels,
                risk_amount=0.0,
                risk_pct=0.0,
                reasons=(RiskReason.BLOCK_INVALID_MIN_NOTIONAL.value,),
            )

    # Determine asset class
    if asset_class is None:
        try:
            ac = infer_asset_class(symbol)
        except ValueError:
            return PositionSizingResult(
                decision=RiskDecision.BLOCK,
                amount=0.0,
                margin=0.0,
                side=candidate_sizing.side,
                stop_levels=candidate_sizing.stop_levels,
                risk_amount=0.0,
                risk_pct=0.0,
                reasons=(RiskReason.BLOCK_INVALID_ASSET_TYPE.value,),
            )
    else:
        ac = normalize_asset_class(asset_class)
        if ac is None:
            return PositionSizingResult(
                decision=RiskDecision.BLOCK,
                amount=0.0,
                margin=0.0,
                side=candidate_sizing.side,
                stop_levels=candidate_sizing.stop_levels,
                risk_amount=0.0,
                risk_pct=0.0,
                reasons=(RiskReason.BLOCK_INVALID_ASSET_TYPE.value,),
            )

    # Deterministically block unsupported asset classes for Phase 2D execution
    if ac not in (AssetClass.CRYPTO, AssetClass.EQUITY):
        return PositionSizingResult(
            decision=RiskDecision.BLOCK,
            amount=0.0,
            margin=0.0,
            side=candidate_sizing.side,
            stop_levels=candidate_sizing.stop_levels,
            risk_amount=0.0,
            risk_pct=0.0,
            reasons=(RiskReason.BLOCK_UNSUPPORTED_ASSET_CLASS.value,),
        )

    # Determine step size and min notional
    if ac is AssetClass.EQUITY:
        active_step_size = step_size if step_size is not None else cfg.default_equity_step_size
        active_min_notional = min_notional if min_notional is not None else cfg.min_notional_equity
    else:  # CRYPTO
        active_step_size = step_size if step_size is not None else cfg.default_crypto_step_size
        active_min_notional = min_notional if min_notional is not None else cfg.min_notional_crypto

    entry_price = candidate_sizing.stop_levels.entry_price
    stop_distance = candidate_sizing.stop_levels.stop_distance

    # 1. Step-size downward quantization
    quantized_amount = quantize_amount_down(candidate_sizing.amount, active_step_size)

    if quantized_amount <= 0.0 or math.isclose(quantized_amount, 0.0):
        return PositionSizingResult(
            decision=RiskDecision.BLOCK,
            amount=0.0,
            margin=0.0,
            side=candidate_sizing.side,
            stop_levels=candidate_sizing.stop_levels,
            risk_amount=0.0,
            risk_pct=0.0,
            reasons=(RiskReason.BLOCK_LOT_SIZE_ZERO.value,),
        )

    # Exchange minimums apply to the order notional; margin funds notional / leverage.
    quantized_notional = quantized_amount * entry_price
    quantized_margin = quantized_notional / leverage

    # 2. Minimum Notional Filter
    if quantized_notional < active_min_notional:
        return PositionSizingResult(
            decision=RiskDecision.BLOCK,
            amount=0.0,
            margin=0.0,
            side=candidate_sizing.side,
            stop_levels=candidate_sizing.stop_levels,
            risk_amount=0.0,
            risk_pct=0.0,
            reasons=(RiskReason.BLOCK_MIN_NOTIONAL.value,),
        )

    # 3. Metric Recomputation
    quantized_risk_amount = quantized_amount * stop_distance
    quantized_risk_pct = (quantized_risk_amount / portfolio_equity) * 100.0

    # If amount was reduced due to precision flooring, record decision
    was_reduced = not math.isclose(quantized_amount, candidate_sizing.amount, rel_tol=1e-9)
    if was_reduced:
        decision = RiskDecision.REDUCE
        reasons = (
            candidate_sizing.reasons
            if candidate_sizing.decision is RiskDecision.REDUCE
            else (RiskReason.REDUCED_BY_STEP_SIZE_ROUNDING.value,)
        )
    else:
        decision = candidate_sizing.decision
        reasons = candidate_sizing.reasons

    return PositionSizingResult(
        decision=decision,
        amount=quantized_amount,
        margin=quantized_margin,
        side=candidate_sizing.side,
        stop_levels=candidate_sizing.stop_levels,
        risk_amount=quantized_risk_amount,
        risk_pct=quantized_risk_pct,
        reasons=reasons,
    )
