"""Terminal output helpers — radar summary and EOD report console rendering."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional

import pandas as pd

from trade_tool.config import StrategyConfig
from trade_tool.execution import TradeExecutor
from trade_tool.reporting import eod_report_to_markdown, generate_eod_report
from trade_tool.signals import SignalGenerator, get_confirmed_row, get_live_row


def print_radar_summary(data: dict[str, pd.DataFrame], errors: dict[str, str], executor: TradeExecutor,
                         sentiment_data: Optional[dict[str, dict]] = None, fng: Optional[dict] = None) -> None:
    live_prices = {sym: float(get_live_row(df)["close"]) for sym, df in data.items()}
    total_value = executor.portfolio.total_value(live_prices)
    net_pnl_pct = ((total_value - executor.cfg.initial_cash) / executor.cfg.initial_cash) * 100.0

    print("=" * 112)
    print(f"Trade Tool — Multi-Asset Long/Short Radar  ({datetime.now(timezone.utc).isoformat()})")
    if fng is not None:
        fng_txt = (f"{fng['value']} ({fng['classification']})" if fng.get("value") is not None
                   else f"unavailable ({fng.get('error', 'unknown error')})")
        print(f"Global Fear & Greed Index: {fng_txt}")
    print("=" * 112)
    header = f"{'Symbol':<10}{'Price':>12}{'RSI':>8}{'MACD':>10}{'Position':>10}{'Sentiment':>12}{'Signal':>26}"
    print(header)
    print("-" * 112)
    for symbol in data:
        df = data[symbol]
        live_row = get_live_row(df)
        confirmed_row = get_confirmed_row(df)
        current_side = executor.portfolio.side_of(symbol)
        sent = (sentiment_data or {}).get(symbol, {})
        sent_score = sent.get("sentiment_score")
        status = SignalGenerator.evaluate(
            confirmed_row, current_side,
            sentiment_score=sent_score,
            sentiment_reject_threshold=executor.cfg.sentiment_reject_threshold,
            enable_sentiment_filter=executor.cfg.enable_sentiment_filter,
        )
        position_txt = current_side if current_side else "flat"
        sent_txt = f"{sent_score:+.2f}" if sent_score is not None else "n/a"
        print(f"{symbol:<10}{live_row['close']:>12.2f}{live_row['rsi']:>8.1f}"
              f"{live_row['macd']:>10.4f}{position_txt:>10}{sent_txt:>12}{status['label']:>26}")
    for symbol, err in errors.items():
        print(f"{symbol:<10}  ERROR: {err}")
    print("-" * 112)
    print(f"Cash: ${executor.portfolio.cash:,.2f}   Active positions: "
          f"{len(executor.portfolio.active_positions)}/{executor.cfg.max_concurrent_positions}   "
          f"Total value: ${total_value:,.2f}   Net P/L: {net_pnl_pct:+.2f}%")
    if executor.portfolio.active_positions:
        all_stops_present = all(
            pos.stop_loss_price is not None for pos in executor.portfolio.active_positions.values()
        )
        if all_stops_present:
            open_risk_val = sum(
                max(0.0, pos.amount * (pos.entry_price - pos.stop_loss_price))
                if pos.position_side == "LONG"
                else max(0.0, pos.amount * (pos.stop_loss_price - pos.entry_price))
                for pos in executor.portfolio.active_positions.values()
            )
            risk_val_str = f"${open_risk_val:,.2f}"
            risk_pct_str = f"{(open_risk_val / max(total_value, 1e-9)) * 100.0:.2f}%"
        else:
            risk_val_str = "N/A (Missing stop metadata)"
            risk_pct_str = "N/A"
        gross_margin = sum(p.margin for p in executor.portfolio.active_positions.values())
        print(f"Open Stop Risk: {risk_val_str} ({risk_pct_str})   "
              f"Gross Exposure: ${gross_margin:,.2f} ({(gross_margin / max(total_value, 1e-9)) * 100.0:.1f}%)")
    last_attempt = getattr(executor, "last_entry_attempt", None)
    from trade_tool.models import EntryAttemptResult
    if isinstance(last_attempt, EntryAttemptResult) and not last_attempt.executed:
        reasons_str = ", ".join(last_attempt.reasons) if last_attempt.reasons else "NONE"
        print(f"Last Entry Blocked: {last_attempt.symbol} ({last_attempt.side}) -> {reasons_str}")
    print("=" * 112)



def print_eod_report_to_console(executor: TradeExecutor, data: dict[str, pd.DataFrame], cfg: StrategyConfig) -> None:
    report = generate_eod_report(executor.trade_log, data, cfg)
    live_prices = {sym: float(get_live_row(df)["close"]) for sym, df in data.items()} if data else {}
    print(eod_report_to_markdown(report, executor.portfolio, live_prices, cfg))
