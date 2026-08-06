"""Core pipeline — market-data scan, signal computation, and per-symbol
trade evaluation shared by both terminal and Streamlit modes.

All functions are deterministic for the same inputs. No side effects on
UI, reporting, or sentiment collection.
"""

from __future__ import annotations

from typing import Optional

from trade_tool.config import StrategyConfig
from trade_tool.execution import TradeExecutor
from trade_tool.indicators import TechnicalIndicators
from trade_tool.market_data import DataFetcher
from trade_tool.models import TradeRecord
from trade_tool.signals import SignalGenerator, get_confirmed_row, get_live_row


# ---------------------------------------------------------------------------
# Indicator + signal computation (one symbol)
# ---------------------------------------------------------------------------

def compute_signals(raw_df, cfg: StrategyConfig):
    """Indicators + signal columns for a single symbol's OHLCV dataframe."""
    with_indicators = TechnicalIndicators.apply_all(raw_df, cfg)
    return SignalGenerator(cfg).generate(with_indicators)


# ---------------------------------------------------------------------------
# Full watchlist scan
# ---------------------------------------------------------------------------

def run_scan(symbols: list[str], timeframe: str, limit: int, cfg: StrategyConfig
             ):
    """Fetch + compute indicators/signals for every symbol in the watchlist."""
    fetcher = DataFetcher("binance")
    raw_data, errors = fetcher.fetch_all(symbols, timeframe, limit)
    data = {sym: compute_signals(df, cfg) for sym, df in raw_data.items()}
    return data, errors


# ---------------------------------------------------------------------------
# Per-symbol evaluation (one confirmed candle, one symbol, at most one action)
# ---------------------------------------------------------------------------

def evaluate_and_trade_symbol(df, executor: TradeExecutor, symbol: str,
                               sentiment_score: Optional[float] = None):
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


# ---------------------------------------------------------------------------
# Full-watchlist evaluation
# ---------------------------------------------------------------------------

def evaluate_and_trade_all(data, executor: TradeExecutor,
                            sentiment_data: Optional[dict[str, dict]] = None):
    """Run the per-symbol decision step across the whole watchlist."""
    executed = []
    for symbol, df in data.items():
        sent = (sentiment_data or {}).get(symbol, {})
        trade = evaluate_and_trade_symbol(df, executor, symbol, sentiment_score=sent.get("sentiment_score"))
        if trade is not None:
            executed.append(trade)
    return executed
