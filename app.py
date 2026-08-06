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
from trade_tool.cli import run_cli
from trade_tool.display import print_eod_report_to_console, print_radar_summary
from trade_tool.streamlit_app import run_streamlit_app
from trade_tool.execution import TradeExecutor
from trade_tool.market_data import DataFetcher
from trade_tool.pipeline import (
    compute_signals,
    evaluate_and_trade_all,
    evaluate_and_trade_symbol,
    run_scan,
)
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
# Core pipeline — imported from trade_tool.pipeline
# ---------------------------------------------------------------------------

# (compute_signals, run_scan, evaluate_and_trade_symbol, and
#  evaluate_and_trade_all are imported from trade_tool.pipeline)


# ---------------------------------------------------------------------------
# Terminal / CLI mode — imported from trade_tool.cli
# ---------------------------------------------------------------------------

# (run_cli is imported from trade_tool.cli)


# ---------------------------------------------------------------------------
# Streamlit web mode — imported from trade_tool.streamlit_app
# ---------------------------------------------------------------------------

# (run_streamlit_app is imported from trade_tool.streamlit_app)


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
