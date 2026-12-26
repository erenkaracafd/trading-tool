"""Pure calculation helpers for position PnL, close proceeds, and stop triggers.

Neutral domain module shared across decision, risk, and execution layers.
Contains no side effects, no I/O, and no dependencies on the execution engine.
"""

from __future__ import annotations

import math
from typing import Optional, TYPE_CHECKING

from trade_tool.config import VALID_SIDES

if TYPE_CHECKING:
    from trade_tool.config import StrategyConfig
    from trade_tool.models import PositionRecord


def calculate_position_pnl_pct(position_side: str, entry_price: float, current_price: float) -> float:
    """Pure calculation of position PnL percentage given entry and current price."""
    if entry_price <= 0:
        return 0.0
    if position_side == "LONG":
        return ((current_price - entry_price) / entry_price) * 100.0
    elif position_side == "SHORT":
        return ((entry_price - current_price) / entry_price) * 100.0
    raise ValueError(f"Unknown position side: {position_side!r}. Must be one of {VALID_SIDES}.")


def calculate_close_proceeds(
    position_side: str,
    entry_price: float,
    current_price: float,
    amount: float,
    margin: float,
    leverage: float = 1.0,
) -> tuple[float, float]:
    """Pure calculation of closed position PnL % and returned cash proceeds.

    ``pnl_pct`` is the price move in the position's favour. PnL accrues on
    the notional (``margin * leverage``), so proceeds are
    ``margin * (1 + leverage * pnl_pct / 100)``, floored at 0.0 (maximum loss
    is the allocated margin). Returns (pnl_pct, proceeds).
    """
    pnl_pct = calculate_position_pnl_pct(position_side, entry_price, current_price)
    proceeds = max(margin * (1.0 + leverage * pnl_pct / 100.0), 0.0)
    return pnl_pct, proceeds


def calculate_trailing_stop(
    position_side: str,
    extreme_price: float,
    atr: float,
    atr_multiplier: float,
) -> Optional[float]:
    """ATR trailing stop level: ``extreme - k*ATR`` for LONG (extreme = highest
    price since entry), ``extreme + k*ATR`` for SHORT (lowest price since
    entry). Returns None when an input is missing or invalid, or when a LONG
    level would not be a positive price."""
    values = (extreme_price, atr, atr_multiplier)
    if any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) for v in values):
        return None
    if extreme_price <= 0 or atr <= 0 or atr_multiplier <= 0:
        return None
    if position_side == "LONG":
        level = extreme_price - atr_multiplier * atr
        return level if level > 0 else None
    if position_side == "SHORT":
        return extreme_price + atr_multiplier * atr
    raise ValueError(f"Unknown position side: {position_side!r}. Must be one of {VALID_SIDES}.")


def ratchet_stop(position_side: str, current_stop: float, candidate_stop: float) -> float:
    """A stop only ever moves in the position's favour: up for LONG, down for SHORT."""
    if position_side == "LONG":
        return max(current_stop, candidate_stop)
    if position_side == "SHORT":
        return min(current_stop, candidate_stop)
    raise ValueError(f"Unknown position side: {position_side!r}. Must be one of {VALID_SIDES}.")


def calculate_candle_stop_fill(
    position_side: str,
    stop: float,
    open_price: Optional[float],
    high: float,
    low: float,
) -> Optional[float]:
    """Price at which one closed candle fills a stop standing at ``stop``, or None.

    A candle that opened beyond the stop fills it at the opening price, one that
    only reached it at the stop price. ``open_price`` is None for the candle in
    which the position was opened: its opening price is older than the position.
    """
    if position_side == "LONG":
        if not low <= stop:
            return None
        return open_price if open_price is not None and open_price < stop else stop
    if position_side == "SHORT":
        if not high >= stop:
            return None
        return open_price if open_price is not None and open_price > stop else stop
    raise ValueError(f"Unknown position side: {position_side!r}. Must be one of {VALID_SIDES}.")


def check_position_stop_trigger(
    position: PositionRecord,
    current_price: float,
    cfg: Optional[StrategyConfig] = None,
) -> Optional[tuple[str, str, float, Optional[float]]]:
    """Pure evaluation of dynamic stop loss / take profit and legacy percentage fallback.

    Returns (reason, note, pnl_pct, target_price) if triggered, else None.
    reason is either 'STOP_LOSS' or 'TAKE_PROFIT'.
    """
    if current_price <= 0 or position.entry_price <= 0:
        return None

    pnl_pct = calculate_position_pnl_pct(position.position_side, position.entry_price, current_price)

    # 1. Dynamic ATR price levels are authoritative when recorded on position
    if position.stop_loss_price is not None:
        if position.position_side == "LONG" and current_price <= position.stop_loss_price:
            return (
                "STOP_LOSS",
                f"Dynamic Stop-Loss triggered at price {current_price:.2f} (SL: {position.stop_loss_price:.2f}, PnL: {pnl_pct:.2f}%)",
                pnl_pct,
                position.stop_loss_price,
            )
        elif position.position_side == "SHORT" and current_price >= position.stop_loss_price:
            return (
                "STOP_LOSS",
                f"Dynamic Stop-Loss triggered at price {current_price:.2f} (SL: {position.stop_loss_price:.2f}, PnL: {pnl_pct:.2f}%)",
                pnl_pct,
                position.stop_loss_price,
            )

    if position.take_profit_price is not None:
        if position.position_side == "LONG" and current_price >= position.take_profit_price:
            return (
                "TAKE_PROFIT",
                f"Dynamic Take-Profit triggered at price {current_price:.2f} (TP: {position.take_profit_price:.2f}, PnL: {pnl_pct:.2f}%)",
                pnl_pct,
                position.take_profit_price,
            )
        elif position.position_side == "SHORT" and current_price <= position.take_profit_price:
            return (
                "TAKE_PROFIT",
                f"Dynamic Take-Profit triggered at price {current_price:.2f} (TP: {position.take_profit_price:.2f}, PnL: {pnl_pct:.2f}%)",
                pnl_pct,
                position.take_profit_price,
            )

    # 2. Percentage-based stop/take-profit applies only when dynamic targets are absent (legacy positions).
    # A position with a dynamic stop but no take-profit is a deliberate
    # trend-following position (exits by stop / trailing stop only), so it
    # never falls back to the percentage take-profit.
    if cfg is not None:
        if position.stop_loss_price is None and cfg.stop_loss_pct is not None:
            if pnl_pct <= -abs(cfg.stop_loss_pct):
                return (
                    "STOP_LOSS",
                    f"Auto Stop-Loss triggered at {pnl_pct:.2f}%",
                    pnl_pct,
                    None,
                )
        if (
            position.take_profit_price is None
            and position.stop_loss_price is None
            and cfg.take_profit_pct is not None
        ):
            if pnl_pct >= abs(cfg.take_profit_pct):
                return (
                    "TAKE_PROFIT",
                    f"Auto Take-Profit triggered at {pnl_pct:.2f}%",
                    pnl_pct,
                    None,
                )

    return None
