"""
Trade Tool — Multi-Asset Long/Short Trading Radar & Portfolio Manager
=======================================================================

A modular technical-analysis and paper-trading tool that:
  - Scans a fixed crypto watchlist on Binance via ccxt (public endpoints, no
    API key needed) for the signals of the Phase 1 strategy: a closed 1H candle
    beyond the previous 20-candle high (LONG) or low (SHORT), on the right side
    of EMA(200), with ADX(14) above 20. Only completed candles are evaluated,
    to prevent repainting
  - Finds LONG entry signals only in a BULL and SHORT entry signals only in a
    BEAR BTC regime (EMA100/EMA400); any other state gives none
  - Opens no new crypto positions: the strategy was retired after its test
    (DEC-1, docs/CRYPTO_STRATEGY_ROUNDS.md). Signals are shown and recorded,
    and open positions are managed until their stop
  - Runs a simulated $1,000 shared-cash account across up to
    `max_concurrent_positions` positions, sized by a deterministic risk engine
    (equity at risk, ATR stop distance, exposure caps, daily realized-loss
    stop) — no hedge mode, at most one open position (either direction) per
    symbol at any time
  - Exits positions through their own 2x ATR(14) stop and a 2.5x ATR(14)
    trailing stop, with no fixed take-profit by default
  - Records a zero-cost SENTIMENT score (the public Crypto Fear & Greed Index +
    lightweight keyword-scored news headlines) next to entries; it blocks
    entries only when the veto is turned on
  - Analyses daily equities (XIST, XNAS, XNYS) with RSI(14), MACD(12,26,9) and
    SMA(200) when a Twelve Data API key is set; that part never trades
  - Persists all portfolio & trade state to `trades.json`, tolerant of legacy
    (long-only, pre-sentiment) files from earlier versions of this tool
  - Produces an End-of-Day Analyst Report with a rule-based, direction-aware
    "post-mortem" for every closed position across every symbol, exportable to
    CSV / Markdown, and a pass/fail scorecard for the Phase 1 strategy

Run modes
---------
  Web dashboard          :  streamlit run app.py
  Terminal (one-shot scan):  python app.py
  Terminal (unattended)   :  python app.py --loop          (poll every 60s)
  End-of-day report only (no refetch): python app.py --report
  Reset the paper portfolio: python app.py --reset

Important simulation assumptions (for honest interpretation of results)
-------------------------------------------------------------------------
  - This is a SIMPLIFIED perpetual-futures-style simulator: crypto entries
    sized by the risk engine use 1.5x isolated margin and every other position
    is modeled at 1x. No funding rates, no liquidation engine, and no
    maintenance-margin mechanics are modeled. PnL is settled linearly on the
    notional exposure, for a SHORT as for a LONG.
  - Realized PnL on close is floored at zero equity (a position can lose at
    most the margin allocated to it) since there is no liquidation/auto-margin-
    call mechanism to enforce that boundary earlier, as a real exchange would.
  - Paper fills carry no trading fees, funding payments, or slippage; the
    Phase 1 scorecard subtracts a modeled taker cost of 0.08% per fill.
  - Margin is drawn from the shared cash pool; closing returns 100% of that
    margin plus/minus realized PnL. Cash is shared and finite across all
    symbols. The fixed `allocation_per_trade` (default $250) applies only when
    a position is opened without the risk engine.
  - A symbol can hold at most ONE open position (LONG or SHORT) at a time —
    hedge mode (simultaneous long+short on the same symbol) is not supported.
  - Stop-Loss / Take-Profit are monitored against the latest polled price (not
    true tick-by-tick data), so fills are approximate, not exact.
  - Sentiment is a lightweight, zero-cost HEURISTIC (Fear & Greed Index +
    keyword-scored headlines), not a validated NLP/financial-sentiment model.
    With the veto turned on it only ever blocks would-be entries; it never
    forces an exit or overrides a stop.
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
