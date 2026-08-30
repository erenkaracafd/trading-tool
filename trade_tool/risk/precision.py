"""Trade Tool — Multi-asset precision, lot sizing, and minimum notional rules (Phase 2D3)."""

from __future__ import annotations

import math
from typing import Optional, Union

from trade_tool.risk.config import RiskConfig
from trade_tool.risk.models import (
    AssetClass,
    PositionSizingResult,
    RiskDecision,
    RiskReason,
)


def infer_asset_class(symbol: str) -> AssetClass:
    """Infer AssetClass from symbol canonical representation (e.g. BTC/USDT -> CRYPTO, AAPL -> EQUITY)."""
    if not isinstance(symbol, str) or not symbol.strip():
        raise ValueError(f"symbol must be a non-empty string, got {symbol!r}")
    if "/" in symbol:
        return AssetClass.CRYPTO
    return AssetClass.EQUITY


def quantize_amount_down(amount: float, step_size: float) -> float:
    """Quantize an amount downward to the nearest multiple of step_size."""
    if isinstance(step_size, bool) or not isinstance(step_size, (int, float)) or not math.isfinite(step_size) or step_size <= 0:
        raise ValueError(f"step_size must be a positive finite number, got {step_size!r}")
    if isinstance(amount, bool) or not isinstance(amount, (int, float)) or not math.isfinite(amount) or amount <= 0:
        return 0.0

    steps = math.floor(amount / step_size + 1e-12)
    # Determine precision from step_size string representation to avoid float inaccuracies
    precision = max(0, min(10, int(round(-math.log10(step_size))))) if step_size < 1.0 else 0
    return round(steps * step_size, precision)


def apply_asset_precision_and_limits(
    candidate_sizing: PositionSizingResult,
    symbol: str,
    portfolio_equity: float,
    asset_class: Optional[Union[AssetClass, str]] = None,
    step_size: Optional[float] = None,
    min_notional: Optional[float] = None,
    config: Optional[RiskConfig] = None,
) -> PositionSizingResult:
    """Apply asset-specific lot size, step size rounding, and minimum notional exchange filters.

    - For Equities: enforces integer shares (step_size=1.0) and min notional.
    - For Crypto: quantizes amount down to step size and enforces min notional (e.g. 10 USDT).
    - If quantized amount is 0: emits BLOCK_LOT_SIZE_ZERO.
    - If trade value is below min notional: emits BLOCK_MIN_NOTIONAL.
    - Recalculates margin, risk_amount, and risk_pct with strict consistency.
    """
    if candidate_sizing.decision is RiskDecision.BLOCK or candidate_sizing.stop_levels is None:
        return candidate_sizing

    cfg = config or RiskConfig()

    if isinstance(portfolio_equity, bool) or not isinstance(portfolio_equity, (int, float)) or not math.isfinite(portfolio_equity) or portfolio_equity <= 0:
        raise ValueError(f"portfolio_equity must be a positive finite number, got {portfolio_equity!r}")

    # Determine asset class
    if asset_class is None:
        try:
            ac = infer_asset_class(symbol)
        except ValueError as exc:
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
    elif isinstance(asset_class, AssetClass):
        ac = asset_class
    elif isinstance(asset_class, str) and asset_class.upper() in AssetClass.__members__:
        ac = AssetClass(asset_class.upper())
    else:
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

    quantized_margin = quantized_amount * entry_price

    # 2. Minimum Notional Filter
    if quantized_margin < active_min_notional:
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

