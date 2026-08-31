"""Pure calculation helpers for position PnL, close proceeds, and stop triggers.

Neutral domain module shared across decision, risk, and execution layers.
Contains no side effects, no I/O, and no dependencies on the execution engine.
"""

from __future__ import annotations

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
) -> tuple[float, float]:
    """Pure calculation of closed position PnL % and returned cash proceeds.

    Proceeds are floored at 0.0 (maximum loss is allocated margin).
    Returns (pnl_pct, proceeds).
    """
    pnl_pct = calculate_position_pnl_pct(position_side, entry_price, current_price)
    proceeds = max(margin * (1.0 + pnl_pct / 100.0), 0.0)
    return pnl_pct, proceeds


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

    # 2. Percentage-based stop/take-profit applies only when dynamic targets are absent (legacy positions)
    if cfg is not None:
        if position.stop_loss_price is None and cfg.stop_loss_pct is not None:
            if pnl_pct <= -abs(cfg.stop_loss_pct):
                return (
                    "STOP_LOSS",
                    f"Auto Stop-Loss triggered at {pnl_pct:.2f}%",
                    pnl_pct,
                    None,
                )
        if position.take_profit_price is None and cfg.take_profit_pct is not None:
            if pnl_pct >= abs(cfg.take_profit_pct):
                return (
                    "TAKE_PROFIT",
                    f"Auto Take-Profit triggered at {pnl_pct:.2f}%",
                    pnl_pct,
                    None,
                )

    return None
