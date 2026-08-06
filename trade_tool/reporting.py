"""End-of-Day Analyst Report — position pairing, post-mortem analysis, and
export formatting.

All functions are pure: they accept data and return reports. No side effects
on portfolio state, persistence, or network.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional

import pandas as pd

from trade_tool.config import StrategyConfig, sentiment_label
from trade_tool.models import Portfolio, TradeRecord


# ---------------------------------------------------------------------------
# Position pairing
# ---------------------------------------------------------------------------

def _pair_trades_by_position(trade_log: list[TradeRecord]) -> list[dict]:
    """Group OPEN/CLOSE trades into closed (and possibly open) positions.

    `position_id` is unique across ALL symbols and BOTH directions, so this
    pairing is correct even when multiple different assets — some long, some
    short — are open at once.
    """
    positions: dict[int, dict] = {}
    for t in trade_log:
        pos = positions.setdefault(t.position_id, {"open": None, "close": None})
        if t.side == "OPEN":
            pos["open"] = t
        else:
            pos["close"] = t
    return [positions[k] for k in sorted(positions.keys())]


# ---------------------------------------------------------------------------
# Per-position post-mortem
# ---------------------------------------------------------------------------

def _postmortem_for_position(pos: dict, symbol_df: Optional[pd.DataFrame], cfg: StrategyConfig) -> dict:
    open_t: Optional[TradeRecord] = pos.get("open")
    close_t: Optional[TradeRecord] = pos.get("close")

    if open_t is None:
        return {}  # malformed, shouldn't happen

    side = open_t.position_side
    sentiment_note = ""
    if open_t.sentiment_score is not None:
        sentiment_note = f" Entry sentiment score was {open_t.sentiment_score:+.2f} ({sentiment_label(open_t.sentiment_score, cfg.sentiment_reject_threshold).lower()})."

    if close_t is None:
        # Still open
        return {
            "position_id": open_t.position_id,
            "symbol": open_t.symbol,
            "side": side,
            "entry_time": open_t.timestamp,
            "exit_time": None,
            "entry_price": open_t.price,
            "exit_price": None,
            "pnl_pct": None,
            "reason": "OPEN",
            "analysis": (
                f"Position still open ({side} {open_t.symbol} entered at ${open_t.price:,.2f}, "
                f"RSI {open_t.rsi:.1f}).{sentiment_note} No post-mortem yet — will be evaluated once "
                f"closed by SELL/SIGNAL, Stop-Loss, or Take-Profit."
            ),
        }

    pnl = close_t.pnl_pct or 0.0
    analysis_parts: list[str] = []
    direction_word = "rose" if side == "LONG" else "fell"
    adverse_word = "fell" if side == "LONG" else "rose"

    if close_t.reason == "STOP_LOSS":
        analysis_parts.append(f"Hit Stop-Loss on {side} {close_t.symbol} for {pnl:.2f}% "
                               f"(price {adverse_word} against the position).")
        if side == "LONG" and open_t.rsi >= cfg.rsi_oversold - 5:
            analysis_parts.append(
                f"Entry RSI ({open_t.rsi:.1f}) was fairly close to the oversold threshold "
                f"({cfg.rsi_oversold:.0f}) rather than deeply oversold — the bounce may have been weak, "
                "making a fast reversal into the stop more likely."
            )
        elif side == "SHORT" and open_t.rsi <= cfg.rsi_overbought + 5:
            analysis_parts.append(
                f"Entry RSI ({open_t.rsi:.1f}) was fairly close to the overbought threshold "
                f"({cfg.rsi_overbought:.0f}) rather than deeply overbought — the rejection may have been weak, "
                "making a fast reversal into the stop more likely."
            )
        else:
            analysis_parts.append(
                "Entry conditions looked technically valid; the loss is more likely due to a sharp, "
                "fast move against the position rather than a flawed entry signal."
            )
        analysis_parts.append(
            f"Consider whether a wider stop (> {cfg.stop_loss_pct:.1f}%) or a volatility-based stop "
            "would have avoided a premature exit — check the data to confirm."
        )

    elif close_t.reason == "TAKE_PROFIT":
        analysis_parts.append(f"Take-Profit hit on {side} {close_t.symbol} for +{pnl:.2f}% — target achieved "
                               f"(price {direction_word} in the position's favor).")
        if symbol_df is not None and not symbol_df.empty:
            try:
                exit_ts = pd.to_datetime(close_t.timestamp)
                after = symbol_df[symbol_df.index > exit_ts]
                if not after.empty:
                    if side == "LONG":
                        extreme_after = after["high"].max()
                        upside_missed = ((extreme_after - close_t.price) / close_t.price) * 100.0
                    else:
                        extreme_after = after["low"].min()
                        upside_missed = ((close_t.price - extreme_after) / close_t.price) * 100.0
                    if upside_missed > cfg.take_profit_pct * 0.5:
                        analysis_parts.append(
                            f"Price continued moving in the position's favor to ${extreme_after:,.2f} after the "
                            f"exit (+{upside_missed:.2f}% beyond the close price) — the take-profit target may "
                            "have been set too tight, leaving additional gains on the table."
                        )
                    else:
                        analysis_parts.append("Price did not meaningfully extend beyond the exit level afterward — target sizing looked reasonable.")
            except Exception:  # noqa: BLE001 - post-mortem must never crash the report
                pass

    else:  # normal SIGNAL-based close
        if pnl > 0:
            analysis_parts.append(f"Profitable {side} exit on {close_t.symbol} (+{pnl:.2f}%).")
            trend_ok = (side == "LONG" and close_t.sma200 and close_t.price > close_t.sma200) or \
                       (side == "SHORT" and close_t.sma200 and close_t.price < close_t.sma200)
            if trend_ok:
                analysis_parts.append(f"Price stayed on the correct side of SMA200 for the duration — the "
                                       f"long-term trend filter worked as intended for this {side.lower()}.")
            analysis_parts.append("Exit was triggered by an RSI extreme or an opposing MACD cross, consistent "
                                   "with the strategy's exit rules.")
        else:
            analysis_parts.append(f"Losing {side} exit on {close_t.symbol} ({pnl:.2f}%) via strategy signal (not SL/TP).")
            momentum_against = (side == "LONG" and close_t.macd is not None and close_t.macd_signal is not None
                                 and close_t.macd < close_t.macd_signal) or \
                                (side == "SHORT" and close_t.macd is not None and close_t.macd_signal is not None
                                 and close_t.macd > close_t.macd_signal)
            if momentum_against:
                analysis_parts.append("MACD crossed against the position shortly after entry — momentum may not "
                                       "have been strong enough to confirm the entry.")
            analysis_parts.append("Review whether the RSI/MACD confirmation window was too early relative to the "
                                   "actual trend change.")

    analysis_parts.append(sentiment_note.strip())

    return {
        "position_id": open_t.position_id,
        "symbol": open_t.symbol,
        "side": side,
        "entry_time": open_t.timestamp,
        "exit_time": close_t.timestamp,
        "entry_price": open_t.price,
        "exit_price": close_t.price,
        "pnl_pct": pnl,
        "reason": close_t.reason,
        "analysis": " ".join(p for p in analysis_parts if p),
    }


# ---------------------------------------------------------------------------
# Report generation
# ---------------------------------------------------------------------------

def generate_eod_report(trade_log: list[TradeRecord], data: dict[str, pd.DataFrame], cfg: StrategyConfig) -> list[dict]:
    """Build the full End-of-Day Analyst Report: one row per position (open or
    closed, LONG or SHORT), across every symbol traded this session."""
    positions = _pair_trades_by_position(trade_log)
    report = []
    for p in positions:
        open_t = p.get("open")
        symbol_df = data.get(open_t.symbol) if open_t else None
        r = _postmortem_for_position(p, symbol_df, cfg)
        if r:
            report.append(r)
    return report


# ---------------------------------------------------------------------------
# Export formatters
# ---------------------------------------------------------------------------

def eod_report_to_markdown(report: list[dict], portfolio: Portfolio, live_prices: dict[str, float], cfg: StrategyConfig) -> str:
    total_value = portfolio.total_value(live_prices)
    net_pnl_pct = ((total_value - cfg.initial_cash) / cfg.initial_cash) * 100.0

    lines = [
        "# End-of-Day Analyst Report",
        f"_Generated: {datetime.now(timezone.utc).isoformat()}_",
        "",
        f"- Starting balance: ${cfg.initial_cash:,.2f}",
        f"- Current portfolio value: ${total_value:,.2f}",
        f"- Net P/L: {net_pnl_pct:+.2f}%",
        f"- Remaining cash: ${portfolio.cash:,.2f}",
        f"- Active positions: {len(portfolio.active_positions)} / {cfg.max_concurrent_positions}",
        f"- Closed positions: {sum(1 for r in report if r['reason'] != 'OPEN')}",
        "",
        "| # | Symbol | Side | Entry Time | Exit Time | Entry $ | Exit $ | PnL % | Reason | Analysis |",
        "|---|--------|------|-----------|-----------|---------|--------|-------|--------|----------|",
    ]
    for r in report:
        exit_price = f"{r['exit_price']:.2f}" if r["exit_price"] is not None else "—"
        exit_time = r["exit_time"] or "—"
        pnl = f"{r['pnl_pct']:+.2f}%" if r["pnl_pct"] is not None else "—"
        lines.append(
            f"| {r['position_id']} | {r['symbol']} | {r['side']} | {r['entry_time']} | {exit_time} | "
            f"{r['entry_price']:.2f} | {exit_price} | {pnl} | {r['reason']} | {r['analysis'].replace('|', '/')} |"
        )
    return "\n".join(lines)


def eod_report_to_csv(report: list[dict]) -> str:
    if not report:
        return "position_id,symbol,side,entry_time,exit_time,entry_price,exit_price,pnl_pct,reason,analysis\n"
    df = pd.DataFrame(report)
    return df.to_csv(index=False)
