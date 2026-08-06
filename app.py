"""
Trade Tool — Multi-Asset Long/Short Trading Radar & Portfolio Manager
=======================================================================

A modular cryptocurrency technical-analysis and paper-trading tool that:
  - Scans a watchlist of symbols on Binance via ccxt (public endpoints, no API
    key needed), computing RSI(14), MACD(12,26,9) and SMA(200) for each
  - Generates independent LONG and SHORT entry/exit signals per symbol from a
    triple-confirmation strategy, evaluated ONLY on completed candles to
    prevent repainting
  - Cross-checks every entry signal against a zero-cost SENTIMENT layer (the
    public Crypto Fear & Greed Index + lightweight keyword-scored news
    headlines), rejecting LONG entries into bearish sentiment and SHORT
    entries into bullish sentiment
  - Runs a simulated $1,000 shared-cash margin account, PARTITIONED across up
    to `max_concurrent_positions` simultaneous positions (LONG or SHORT), each
    sized at a fixed `allocation_per_trade` margin — no hedge mode, at most one
    open position (either direction) per symbol at any time
  - Independently monitors every open position (LONG or SHORT) against its own
    entry price for automatic Stop-Loss / Take-Profit exits
  - Persists all portfolio & trade state to `trades.json`, tolerant of legacy
    (long-only, pre-sentiment) files from earlier versions of this tool
  - Produces an End-of-Day Analyst Report with a rule-based, direction-aware
    "post-mortem" for every closed position across every symbol, exportable to
    CSV / Markdown

Run modes
---------
  Web dashboard          :  streamlit run app.py
  Terminal (one-shot scan):  python app.py
  Terminal (unattended)   :  python app.py --loop          (poll every 60s)
  End-of-day report only (no refetch): python app.py --report
  Reset the paper portfolio: python app.py --reset

Important simulation assumptions (for honest interpretation of results)
-------------------------------------------------------------------------
  - This is a SIMPLIFIED perpetual-futures-style simulator: positions are
    modeled at implicit 1x leverage. No funding rates, no liquidation engine,
    and no maintenance-margin mechanics are modeled. A SHORT's PnL is settled
    linearly against its margin, exactly as if 1 unit of margin controlled
    1 unit of notional exposure.
  - Realized PnL on close is floored at zero equity (a position can lose at
    most the margin allocated to it) since there is no liquidation/auto-margin-
    call mechanism to enforce that boundary earlier, as a real exchange would.
  - No trading fees, funding payments, or slippage are modeled.
  - Each position is sized at a fixed `allocation_per_trade` (default $250)
    drawn from the shared cash pool; closing returns 100% of that margin plus/
    minus realized PnL. Cash is shared and finite across all symbols.
  - A symbol can hold at most ONE open position (LONG or SHORT) at a time —
    hedge mode (simultaneous long+short on the same symbol) is not supported.
  - Stop-Loss / Take-Profit are monitored against the latest polled price (not
    true tick-by-tick data), so fills are approximate, not exact.
  - Sentiment is a lightweight, zero-cost HEURISTIC (Fear & Greed Index +
    keyword-scored headlines) — a soft filter on entries, not a validated
    NLP/financial-sentiment model. It only ever blocks would-be entries; it
    never forces an exit or overrides Stop-Loss / Take-Profit.
  - This is a PAPER TRADING simulator. No real orders are ever placed.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sys
import time
from datetime import datetime, timezone
from typing import Optional

from trade_tool.config import (
    DEFAULT_LIMIT,
    DEFAULT_TIMEFRAME,
    STORAGE_PATH,
    SUPPORTED_TIMEFRAMES,
    VALID_SIDES,
    WATCHLIST,
    StrategyConfig,
    sentiment_label,
)
from trade_tool.indicators import TechnicalIndicators
from trade_tool.models import Portfolio, PositionRecord, TradeRecord
from trade_tool.display import print_eod_report_to_console, print_radar_summary
from trade_tool.execution import TradeExecutor
from trade_tool.market_data import DataFetcher
from trade_tool.reporting import (
    _pair_trades_by_position,
    _postmortem_for_position,
    eod_report_to_csv,
    eod_report_to_markdown,
    generate_eod_report,
)
from trade_tool.sentiment import SentimentAnalyzer, gather_sentiment
from trade_tool.signals import SignalGenerator, get_confirmed_row, get_live_row

import numpy as np
import pandas as pd

try:
    import ccxt
except ImportError:
    print("Missing dependency 'ccxt'. Install with: pip install ccxt")
    sys.exit(1)

try:
    import requests
except ImportError:
    requests = None  # Sentiment features degrade gracefully; core trading still works without it.


# ---------------------------------------------------------------------------
# Data layer — imported from trade_tool.market_data
# ---------------------------------------------------------------------------

# (DataFetcher is imported from trade_tool.market_data)


# ---------------------------------------------------------------------------
# Sentiment layer — imported from trade_tool.sentiment
# ---------------------------------------------------------------------------

# (SentimentAnalyzer and gather_sentiment are imported from trade_tool.sentiment)


# ---------------------------------------------------------------------------
# Signal generation — imported from trade_tool.signals
# ---------------------------------------------------------------------------

# (SignalGenerator, get_confirmed_row, and get_live_row are imported from trade_tool.signals)


# TradeExecutor is imported from trade_tool.execution


# ---------------------------------------------------------------------------
# End-of-Day Analyst Report — imported from trade_tool.reporting
# ---------------------------------------------------------------------------

# (_pair_trades_by_position, _postmortem_for_position, generate_eod_report,
#  eod_report_to_markdown, and eod_report_to_csv are imported from trade_tool.reporting)


# ---------------------------------------------------------------------------
# Terminal output helpers — imported from trade_tool.display
# ---------------------------------------------------------------------------

# (print_radar_summary and print_eod_report_to_console are imported from trade_tool.display)


# ---------------------------------------------------------------------------
# Core pipeline (shared by both terminal and web modes)
# ---------------------------------------------------------------------------

def compute_signals(raw_df: pd.DataFrame, cfg: StrategyConfig) -> pd.DataFrame:
    """Indicators + signal columns for a single symbol's OHLCV dataframe."""
    with_indicators = TechnicalIndicators.apply_all(raw_df, cfg)
    return SignalGenerator(cfg).generate(with_indicators)


def run_scan(symbols: list[str], timeframe: str, limit: int, cfg: StrategyConfig
             ) -> tuple[dict[str, pd.DataFrame], dict[str, str]]:
    """Fetch + compute indicators/signals for every symbol in the watchlist."""
    fetcher = DataFetcher("binance")
    raw_data, errors = fetcher.fetch_all(symbols, timeframe, limit)
    data = {sym: compute_signals(df, cfg) for sym, df in raw_data.items()}
    return data, errors


def evaluate_and_trade_symbol(df: pd.DataFrame, executor: TradeExecutor, symbol: str,
                               sentiment_score: Optional[float] = None) -> Optional[TradeRecord]:
    """Single decision step for ONE symbol, called once per polling cycle. No-repaint safe.

    1. Stop-Loss / Take-Profit are checked first, against the live price
       (sentiment is never consulted here — see `check_stop_loss_take_profit`).
    2. If no SL/TP fired, evaluate the strategy signal (entry or exit,
       whichever is contextually relevant given the current position side —
       or lack thereof) on the last CLOSED candle, applying the sentiment
       veto to NEW entries only, and act at most once per distinct closed
       candle for THIS symbol.
    """
    live_row = get_live_row(df)
    current_price = float(live_row["close"])

    sl_tp_trade = executor.check_stop_loss_take_profit(symbol, current_price, live_row)
    if sl_tp_trade is not None:
        return sl_tp_trade

    confirmed_row = get_confirmed_row(df)
    confirmed_ts = confirmed_row.name.isoformat() if hasattr(confirmed_row.name, "isoformat") else str(confirmed_row.name)

    if confirmed_ts == executor.last_processed_ts.get(symbol):
        return None  # already acted on this closed candle for this symbol

    current_side = executor.portfolio.side_of(symbol)
    status = SignalGenerator.evaluate(
        confirmed_row, current_side,
        sentiment_score=sentiment_score,
        sentiment_reject_threshold=executor.cfg.sentiment_reject_threshold,
        enable_sentiment_filter=executor.cfg.enable_sentiment_filter,
    )

    executed = None
    close_price = float(confirmed_row["close"])
    if status["action"] == "OPEN_LONG":
        executed = executor.open_position(symbol, "LONG", close_price, confirmed_row,
                                           note="Strategy signal (closed candle)", sentiment_score=sentiment_score)
    elif status["action"] == "OPEN_SHORT":
        executed = executor.open_position(symbol, "SHORT", close_price, confirmed_row,
                                           note="Strategy signal (closed candle)", sentiment_score=sentiment_score)
    elif status["action"] in ("CLOSE_LONG", "CLOSE_SHORT"):
        executed = executor.close_position(symbol, close_price, confirmed_row,
                                            note="Strategy signal (closed candle)", reason="SIGNAL",
                                            sentiment_score=sentiment_score)

    executor.last_processed_ts[symbol] = confirmed_ts
    executor._save()
    return executed


def evaluate_and_trade_all(data: dict[str, pd.DataFrame], executor: TradeExecutor,
                            sentiment_data: Optional[dict[str, dict]] = None) -> list[TradeRecord]:
    """Run the per-symbol decision step across the whole watchlist."""
    executed = []
    for symbol, df in data.items():
        sent = (sentiment_data or {}).get(symbol, {})
        trade = evaluate_and_trade_symbol(df, executor, symbol, sentiment_score=sent.get("sentiment_score"))
        if trade is not None:
            executed.append(trade)
    return executed


# ---------------------------------------------------------------------------
# Terminal / CLI mode
# ---------------------------------------------------------------------------

def run_cli() -> None:
    parser = argparse.ArgumentParser(description="Trade Tool — multi-asset long/short terminal mode")
    parser.add_argument("--symbols", nargs="+", default=WATCHLIST, help="Symbols to scan")
    parser.add_argument("--timeframe", default=DEFAULT_TIMEFRAME, choices=SUPPORTED_TIMEFRAMES)
    parser.add_argument("--limit", type=int, default=DEFAULT_LIMIT)
    parser.add_argument("--loop", action="store_true", help="Keep polling every 60s (run unattended)")
    parser.add_argument("--report", action="store_true", help="Print the End-of-Day report from trades.json and exit")
    parser.add_argument("--reset", action="store_true", help="Reset the simulated portfolio and exit")
    parser.add_argument("--no-sentiment", action="store_true", help="Disable the sentiment entry filter for this run")
    args = parser.parse_args()

    cfg = StrategyConfig()
    if args.no_sentiment:
        cfg.enable_sentiment_filter = False
    executor = TradeExecutor(cfg, storage_path=STORAGE_PATH, live=False)
    analyzer = SentimentAnalyzer(cfg)

    if args.reset:
        executor.reset()
        print("Portfolio reset to initial state.")
        return

    if args.report:
        try:
            data, errors = run_scan(args.symbols, args.timeframe, args.limit, cfg)
            for sym, err in errors.items():
                print(f"WARNING: could not refresh {sym} for lookahead analysis: {err}")
        except RuntimeError as e:
            print(f"Could not refresh price data for lookahead analysis ({e}); "
                  f"generating report without post-exit price context.")
            data = {}
        print_eod_report_to_console(executor, data, cfg)
        return

    while True:
        try:
            data, errors = run_scan(args.symbols, args.timeframe, args.limit, cfg)
            sentiment_data, fng = gather_sentiment(list(data.keys()), analyzer)
            evaluate_and_trade_all(data, executor, sentiment_data)
            print_radar_summary(data, errors, executor, sentiment_data, fng)
        except Exception as e:  # noqa: BLE001 - keep the unattended loop alive
            print(f"ERROR during scan cycle: {e}")

        if not args.loop:
            break
        time.sleep(60)


# ---------------------------------------------------------------------------
# Streamlit web mode
# ---------------------------------------------------------------------------

def run_streamlit_app() -> None:
    import streamlit as st
    import plotly.graph_objects as go

    st.set_page_config(page_title="Trade Tool — Long/Short Radar", layout="wide", page_icon="📡")

    cfg = StrategyConfig()

    # --- Sidebar -----------------------------------------------------------
    st.sidebar.title("⚙️ Settings")
    timeframe = st.sidebar.selectbox("Timeframe (applies to all symbols)", options=SUPPORTED_TIMEFRAMES,
                                      index=SUPPORTED_TIMEFRAMES.index("1h"))
    chart_symbol = st.sidebar.selectbox("📈 Select Chart to View", options=WATCHLIST, index=0)
    candles_to_show = st.sidebar.slider("Candles on chart", min_value=50, max_value=100, value=75, step=5)
    auto_refresh = st.sidebar.checkbox("Auto-refresh every 60s", value=False)

    st.sidebar.markdown("---")
    st.sidebar.subheader("Risk & Allocation")
    cfg.stop_loss_pct = st.sidebar.number_input("Stop-Loss %", min_value=0.1, max_value=50.0,
                                                 value=cfg.stop_loss_pct, step=0.1)
    cfg.take_profit_pct = st.sidebar.number_input("Take-Profit %", min_value=0.1, max_value=100.0,
                                                   value=cfg.take_profit_pct, step=0.1)
    cfg.max_concurrent_positions = st.sidebar.number_input("Max Concurrent Positions", min_value=1, max_value=len(WATCHLIST),
                                                             value=cfg.max_concurrent_positions, step=1)
    cfg.allocation_per_trade = st.sidebar.number_input("Margin per Trade ($)", min_value=10.0, max_value=cfg.initial_cash,
                                                         value=cfg.allocation_per_trade, step=10.0)

    st.sidebar.markdown("---")
    st.sidebar.subheader("Sentiment Filter")
    cfg.enable_sentiment_filter = st.sidebar.checkbox("Enable sentiment veto on entries", value=cfg.enable_sentiment_filter)
    cfg.sentiment_reject_threshold = st.sidebar.slider("Sentiment reject threshold (|score|)", min_value=0.0, max_value=1.0,
                                                         value=cfg.sentiment_reject_threshold, step=0.05)

    st.sidebar.markdown("---")
    st.sidebar.caption(
        "LONG: price > SMA200, RSI oversold & turning up, MACD crosses up — blocked if sentiment < "
        "-threshold. Exit on RSI overbought or MACD cross down.\n\n"
        "SHORT: price < SMA200, RSI overbought & turning down, MACD crosses down — blocked if sentiment > "
        "+threshold. Exit on RSI oversold or MACD cross up.\n\n"
        "Sentiment never blocks an exit or a Stop-Loss/Take-Profit. All decisions use the last CLOSED "
        "candle only, per symbol. One position (either direction) per symbol max. Simplified 1x margin "
        "simulation — no funding/liquidation modeled. Paper trading only."
    )

    if st.sidebar.button("🗑️ Reset Simulated Portfolio", width="stretch"):
        reset_executor = TradeExecutor(cfg, storage_path=STORAGE_PATH, live=False)
        reset_executor.reset()
        st.session_state.pop("executor", None)
        st.sidebar.success("Portfolio reset. Reloading...")
        st.rerun()

    st.title("📡 Trade Tool — Multi-Asset Long/Short Radar & Portfolio Manager")
    st.caption(f"Data source: Binance (public API via ccxt) · scanning {len(WATCHLIST)} symbols · {timeframe} · "
               f"decisions confirmed on closed candles only · long & short enabled · sentiment-filtered entries")

    # --- Persistent executor & sentiment analyzer (loaded once per session) --
    if "executor" not in st.session_state:
        st.session_state.executor = TradeExecutor(cfg, storage_path=STORAGE_PATH, live=False)
    executor: TradeExecutor = st.session_state.executor
    executor.cfg.stop_loss_pct = cfg.stop_loss_pct
    executor.cfg.take_profit_pct = cfg.take_profit_pct
    executor.cfg.max_concurrent_positions = cfg.max_concurrent_positions
    executor.cfg.allocation_per_trade = cfg.allocation_per_trade
    executor.cfg.enable_sentiment_filter = cfg.enable_sentiment_filter
    executor.cfg.sentiment_reject_threshold = cfg.sentiment_reject_threshold

    if "sentiment_analyzer" not in st.session_state:
        st.session_state.sentiment_analyzer = SentimentAnalyzer(cfg)
    analyzer: SentimentAnalyzer = st.session_state.sentiment_analyzer
    analyzer.cfg = cfg  # keep weights/thresholds in sync with the sidebar

    # --- Cached multi-symbol scan --------------------------------------------
    @st.cache_data(ttl=55, show_spinner=f"Scanning {len(WATCHLIST)} symbols...")
    def _scan(symbols: tuple, timeframe: str, limit: int, _cfg: StrategyConfig):
        return run_scan(list(symbols), timeframe, limit, _cfg)

    data, errors = _scan(tuple(WATCHLIST), timeframe, DEFAULT_LIMIT, cfg)

    if not data:
        st.error("Could not load market data for any symbol. Check your network connection and try again.")
        for sym, err in errors.items():
            st.caption(f"{sym}: {err}")
        st.stop()

    if errors:
        with st.expander(f"⚠️ {len(errors)} symbol(s) failed to fetch this cycle"):
            for sym, err in errors.items():
                st.caption(f"**{sym}**: {err}")

    # Sentiment has its own internal TTL cache (independent of the 55s price cache), so this is cheap.
    sentiment_data, fng = gather_sentiment(list(data.keys()), analyzer)

    # Evaluate SL/TP + confirmed-candle signal exactly once per data refresh, for every symbol.
    evaluate_and_trade_all(data, executor, sentiment_data)
    print_radar_summary(data, errors, executor, sentiment_data, fng)  # also log to terminal

    live_prices = {sym: float(get_live_row(df)["close"]) for sym, df in data.items()}

    # --- Sentiment banner -----------------------------------------------------
    scol1, scol2, scol3 = st.columns(3)
    if fng.get("value") is not None:
        scol1.metric("Fear & Greed Index", f"{fng['value']} — {fng['classification']}")
    else:
        scol1.metric("Fear & Greed Index", "Unavailable")
        scol1.caption(f"⚠️ {fng.get('error', 'unknown error')}")
    scol2.metric("Sentiment Filter", "Enabled" if cfg.enable_sentiment_filter else "Disabled")
    scol3.metric("Reject Threshold", f"±{cfg.sentiment_reject_threshold:.2f}")

    # --- Metrics bar ---------------------------------------------------------
    total_value = executor.portfolio.total_value(live_prices)
    net_pnl_pct = ((total_value - cfg.initial_cash) / cfg.initial_cash) * 100.0

    mcol1, mcol2, mcol3, mcol4 = st.columns(4)
    mcol1.metric("Total Portfolio Value", f"${total_value:,.2f}", delta=f"{net_pnl_pct:+.2f}%")
    mcol2.metric("Net P/L vs $1,000", f"{net_pnl_pct:+.2f}%")
    mcol3.metric("Remaining Cash", f"${executor.portfolio.cash:,.2f}")
    mcol4.metric("Active Positions", f"{len(executor.portfolio.active_positions)} / {cfg.max_concurrent_positions}")

    # --- Live Radar Scanner Table --------------------------------------------
    st.subheader("📡 Live Radar Scanner")
    radar_rows = []
    for symbol in WATCHLIST:
        if symbol not in data:
            radar_rows.append({
                "Symbol": symbol, "Price": None, "RSI(14)": None, "MACD": "Error",
                "Position": "—", "Sentiment": "—", "Signal": "FETCH ERROR",
            })
            continue
        df = data[symbol]
        live_row = get_live_row(df)
        confirmed_row = get_confirmed_row(df)
        current_side = executor.portfolio.side_of(symbol)
        sent = sentiment_data.get(symbol, {})
        sent_score = sent.get("sentiment_score")
        status = SignalGenerator.evaluate(
            confirmed_row, current_side,
            sentiment_score=sent_score,
            sentiment_reject_threshold=cfg.sentiment_reject_threshold,
            enable_sentiment_filter=cfg.enable_sentiment_filter,
        )
        macd_state = "Bullish" if live_row["macd"] > live_row["macd_signal"] else "Bearish"
        sent_display = (f"{sent_score:+.2f} ({sentiment_label(sent_score, cfg.sentiment_reject_threshold)})"
                         if sent_score is not None else "n/a")
        radar_rows.append({
            "Symbol": symbol,
            "Price": round(float(live_row["close"]), 2),
            "RSI(14)": round(float(live_row["rsi"]), 1),
            "MACD": macd_state,
            "Position": current_side if current_side else "Flat",
            "Sentiment": sent_display,
            "Signal": status["label"],
        })
    radar_df = pd.DataFrame(radar_rows)
    st.dataframe(radar_df, width="stretch", hide_index=True)

    # --- Active Positions Table ----------------------------------------------
    st.subheader("💼 Active Positions")
    if executor.portfolio.active_positions:
        pos_rows = []
        for symbol, pos in executor.portfolio.active_positions.items():
            current_price = live_prices.get(symbol, pos.entry_price)
            unrealized_pct = TradeExecutor._position_pnl_pct(pos.position_side, pos.entry_price, current_price)
            pos_rows.append({
                "Symbol": symbol,
                "Side": pos.position_side,
                "Amount": round(pos.amount, 6),
                "Margin ($)": round(pos.margin, 2),
                "Entry Price": round(pos.entry_price, 2),
                "Current Price": round(current_price, 2),
                "Unrealized P/L %": round(unrealized_pct, 2),
                "Entry Sentiment": (f"{pos.entry_sentiment_score:+.2f}" if pos.entry_sentiment_score is not None else "n/a"),
                "Entry Time": pos.entry_time,
            })
        pos_df = pd.DataFrame(pos_rows)
        st.dataframe(pos_df, width="stretch", hide_index=True)
    else:
        st.caption("No active positions — fully in cash.")

    # --- Chart for the selected symbol only -----------------------------------
    st.subheader(f"📈 Chart: {chart_symbol}")
    if chart_symbol not in data:
        st.warning(f"No data available for {chart_symbol} this cycle "
                    f"({errors.get(chart_symbol, 'unknown error')}).")
    else:
        chart_df = data[chart_symbol].tail(candles_to_show)

        fig = go.Figure()
        fig.add_trace(go.Candlestick(
            x=chart_df.index,
            open=chart_df["open"], high=chart_df["high"],
            low=chart_df["low"], close=chart_df["close"],
            name=chart_symbol,
        ))
        fig.add_trace(go.Scatter(
            x=chart_df.index, y=chart_df["sma200"],
            mode="lines", name="SMA 200",
            line=dict(color="#3366ff", width=1.5),
        ))

        long_entries = chart_df[chart_df["long_entry"]]
        long_exits = chart_df[chart_df["long_exit"]]
        short_entries = chart_df[chart_df["short_entry"]]
        short_exits = chart_df[chart_df["short_exit"]]

        fig.add_trace(go.Scatter(
            x=long_entries.index, y=long_entries["low"] * 0.998,
            mode="markers", name="LONG ENTRY",
            marker=dict(symbol="triangle-up", size=14, color="#00cc44", line=dict(width=1, color="black")),
        ))
        fig.add_trace(go.Scatter(
            x=long_exits.index, y=long_exits["high"] * 1.002,
            mode="markers", name="LONG EXIT",
            marker=dict(symbol="triangle-down", size=12, color="#ffaa00", line=dict(width=1, color="black")),
        ))
        fig.add_trace(go.Scatter(
            x=short_entries.index, y=short_entries["high"] * 1.002,
            mode="markers", name="SHORT ENTRY",
            marker=dict(symbol="triangle-down", size=14, color="#ff3333", line=dict(width=1, color="black")),
        ))
        fig.add_trace(go.Scatter(
            x=short_exits.index, y=short_exits["low"] * 0.998,
            mode="markers", name="SHORT EXIT",
            marker=dict(symbol="triangle-up", size=12, color="#00bfff", line=dict(width=1, color="black")),
        ))

        fig.update_layout(
            height=550,
            xaxis_rangeslider_visible=False,
            template="plotly_dark",
            legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="right", x=1),
            margin=dict(l=10, r=10, t=30, b=10),
        )
        st.plotly_chart(fig, width="stretch")

        with st.expander("Show RSI & MACD sub-charts"):
            sub1, sub2 = st.columns(2)

            rsi_fig = go.Figure()
            rsi_fig.add_trace(go.Scatter(x=chart_df.index, y=chart_df["rsi"], name="RSI", line=dict(color="#ffaa00")))
            rsi_fig.add_hline(y=70, line_dash="dash", line_color="red")
            rsi_fig.add_hline(y=35, line_dash="dash", line_color="green")
            rsi_fig.update_layout(height=300, template="plotly_dark", title="RSI (14)",
                                   margin=dict(l=10, r=10, t=40, b=10))
            sub1.plotly_chart(rsi_fig, width="stretch")

            macd_fig = go.Figure()
            macd_fig.add_trace(go.Scatter(x=chart_df.index, y=chart_df["macd"], name="MACD", line=dict(color="#00bfff")))
            macd_fig.add_trace(go.Scatter(x=chart_df.index, y=chart_df["macd_signal"], name="Signal", line=dict(color="#ff66cc")))
            macd_fig.add_trace(go.Bar(x=chart_df.index, y=chart_df["macd_hist"], name="Histogram", marker_color="gray"))
            macd_fig.update_layout(height=300, template="plotly_dark", title="MACD (12, 26, 9)",
                                    margin=dict(l=10, r=10, t=40, b=10))
            sub2.plotly_chart(macd_fig, width="stretch")

        confirmed_row = get_confirmed_row(data[chart_symbol])
        current_side = executor.portfolio.side_of(chart_symbol)
        chart_sent = sentiment_data.get(chart_symbol, {})
        confirmed_status = SignalGenerator.evaluate(
            confirmed_row, current_side,
            sentiment_score=chart_sent.get("sentiment_score"),
            sentiment_reject_threshold=cfg.sentiment_reject_threshold,
            enable_sentiment_filter=cfg.enable_sentiment_filter,
        )
        banner_colors = {
            "green": ("#0d3b1f", "#00ff66"),
            "red": ("#3b0d0d", "#ff5555"),
            "orange": ("#3b2a0d", "#ffaa00"),
            "blue": ("#0d1f3b", "#3399ff"),
            "purple": ("#2a0d3b", "#bb66ff"),
            "gray": ("#2b2b2b", "#bbbbbb"),
        }
        bg, fg = banner_colors[confirmed_status["color"]]
        sent_score_val = chart_sent.get("sentiment_score")
        sent_line = (f"Asset sentiment: {sent_score_val:+.2f} "
                     f"({sentiment_label(sent_score_val, cfg.sentiment_reject_threshold)}) — "
                     f"F&G {fng.get('value', 'n/a')}, news source: {chart_sent.get('news_source', 'n/a')} "
                     f"({chart_sent.get('news_headline_count', 0)} headlines)" if sent_score_val is not None
                     else "Asset sentiment: unavailable this cycle")
        st.markdown(
            f"""
            <div style="
                background-color:{bg};
                border: 2px solid {fg};
                border-radius: 12px;
                padding: 24px;
                text-align: center;
                margin-top: 20px;
            ">
                <div style="font-size: 32px; font-weight: 800; color:{fg};">{chart_symbol} — {confirmed_status['label']}</div>
                <div style="font-size: 15px; color:{fg}; opacity:0.85; margin-top:6px;">{confirmed_status['reason']}</div>
                <div style="font-size: 12px; color:{fg}; opacity:0.7; margin-top:6px;">{sent_line}</div>
                <div style="font-size: 12px; color:{fg}; opacity:0.6; margin-top:4px;">Based on last closed candle: {confirmed_row.name}</div>
            </div>
            """,
            unsafe_allow_html=True,
        )

    # --- Raw trade log -----------------------------------------------------
    with st.expander("📒 Raw trade log (persisted in trades.json)"):
        if executor.trade_log:
            log_df = pd.DataFrame([t.to_dict() for t in executor.trade_log])
            st.dataframe(log_df, width="stretch", hide_index=True)
        else:
            st.caption("No simulated trades yet.")

    # --- End-of-Day Analyst Report ------------------------------------------
    st.markdown("---")
    st.header("📊 End-of-Day Analyst Report")
    st.caption("A rule-based, direction-aware post-mortem for every closed position this session, across every "
               "symbol — what worked, what didn't, and why.")

    report = generate_eod_report(executor.trade_log, data, cfg)

    if not report:
        st.info("No trades have been executed yet. The report will populate once a position is opened and closed.")
    else:
        for r in report:
            is_open = r["reason"] == "OPEN"
            pnl_txt = f"{r['pnl_pct']:+.2f}%" if r["pnl_pct"] is not None else "OPEN"
            icon = "🟡" if is_open else ("🟢" if r["pnl_pct"] >= 0 else "🔴")
            side_icon = "⬆️" if r["side"] == "LONG" else "⬇️"
            with st.container(border=True):
                st.markdown(f"**{icon} Position #{r['position_id']} — {side_icon} {r['side']} {r['symbol']} — "
                            f"{pnl_txt} ({r['reason']})**")
                st.caption(f"Entry: {r['entry_time']} @ ${r['entry_price']:,.2f}"
                           + (f"  →  Exit: {r['exit_time']} @ ${r['exit_price']:,.2f}" if not is_open else ""))
                st.write(r["analysis"])

        st.subheader("Export")
        md_report = eod_report_to_markdown(report, executor.portfolio, live_prices, cfg)
        csv_report = eod_report_to_csv(report)

        ecol1, ecol2 = st.columns(2)
        ecol1.download_button(
            "⬇️ Export Report (Markdown)",
            data=md_report,
            file_name=f"eod_report_{datetime.now().strftime('%Y%m%d_%H%M')}.md",
            mime="text/markdown",
            width="stretch",
        )
        ecol2.download_button(
            "⬇️ Export Report (CSV)",
            data=csv_report,
            file_name=f"eod_report_{datetime.now().strftime('%Y%m%d_%H%M')}.csv",
            mime="text/csv",
            width="stretch",
        )

    if auto_refresh:
        time.sleep(60)
        st.rerun()


# ---------------------------------------------------------------------------
# Entry point — detect whether we're running under `streamlit run` or `python`
# ---------------------------------------------------------------------------

def _running_under_streamlit() -> bool:
    try:
        from streamlit.runtime.scriptrunner import get_script_run_ctx
        return get_script_run_ctx() is not None
    except Exception:  # noqa: BLE001
        return False


if _running_under_streamlit():
    run_streamlit_app()
elif __name__ == "__main__":
    run_cli()
