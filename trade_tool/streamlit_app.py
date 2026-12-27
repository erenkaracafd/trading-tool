"""Streamlit web dashboard — interactive radar, charts, portfolio, and reports."""

from __future__ import annotations

import math
import os
import time
from dataclasses import dataclass
from datetime import datetime, time as dt_time, timedelta, timezone
from enum import Enum
from typing import Callable

import pandas as pd

from trade_tool.config import (
    CRYPTO_DEFAULT_LIMIT,
    CRYPTO_ENTRIES_DISABLED_NOTICE,
    CRYPTO_ENTRIES_ENABLED,
    DEFAULT_LIMIT,
    MIN_PLANNED_RISK_SHARE,
    STORAGE_PATH,
    SUPPORTED_TIMEFRAMES,
    WATCHLIST,
    StrategyConfig,
    TREND_BREAKOUT,
    sentiment_label,
    state_dir_error,
)
from trade_tool.display import decision_plan_to_dataframe, print_radar_summary
from trade_tool.execution import TradeExecutor
from trade_tool.instruments import AssetClass, Timeframe, instrument_from_canonical_id
from trade_tool.market_data.bootstrap import build_application_market_data_service
from trade_tool.market_data.provider import MarketDataError
from trade_tool.market_data.providers.ccxt_crypto import CcxtCryptoProvider
from trade_tool.market_data.service import DEFAULT_ROUTE_POLICY, MarketDataService
from trade_tool.pipeline import evaluate_and_trade_all, run_instrument_scan, run_scan
from trade_tool.reporting import (
    ReportScope,
    compute_phase1_scorecard,
    eod_report_to_csv,
    eod_report_to_markdown,
    generate_report,
    phase1_scorecard_to_markdown,
    utc_day_window,
)
from trade_tool.sentiment import SentimentAnalyzer, gather_sentiment
from trade_tool.signals import (
    REGIME_BEAR,
    REGIME_BULL,
    REGIME_TIMEFRAME_OFF,
    SignalGenerator,
    get_confirmed_row,
    get_live_row,
)
from trade_tool.watchlists import WatchlistStore, WatchlistStoreError


# ---------------------------------------------------------------------------
# Immutable scan-config cache key (Phase 2B3, issue #44)
# ---------------------------------------------------------------------------
# ``run_scan`` derives the cached signal DataFrames from exactly seven
# ``StrategyConfig`` fields: ``TechnicalIndicators.apply_all`` reads the
# indicator periods and ``SignalGenerator.generate`` reads the two RSI
# thresholds.  ``ScanConfigKey`` is the immutable, hashable subset of those
# fields that the cached ``_scan`` receives as a normally hashed cache
# argument, so a signal-affecting configuration change invalidates the 55s
# cache immediately while risk/execution-only or sentiment-only sidebar
# changes never trigger a refetch.  It contains primitive values only —
# never API keys, service objects, secrets, or anything mutable.
# ---------------------------------------------------------------------------


def _require_int_period(name: str, value) -> int:
    """Validate a signal-affecting period field (usable in pandas ewm/rolling)."""
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} must be an int, got {type(value).__name__}")
    return value


def _require_float_threshold(name: str, value) -> float:
    """Validate a signal-affecting RSI threshold field (finite float)."""
    if isinstance(value, bool) or not isinstance(value, float):
        raise ValueError(f"{name} must be a float, got {type(value).__name__}")
    if not math.isfinite(value):
        raise ValueError(f"{name} must be finite, got {value!r}")
    return value


@dataclass(frozen=True)
class ScanConfigKey:
    """Immutable cache key for the legacy scan's signal-affecting config.

    Contains exactly the ``StrategyConfig`` fields that change the signal
    DataFrames produced by ``run_scan``:

    * ``TechnicalIndicators.apply_all``: ``rsi_period``, ``macd_fast``,
      ``macd_slow``, ``macd_signal``, ``sma_period`` (indicator columns,
      including the ``sma_ready`` entry gating).
    * ``SignalGenerator.generate``: ``rsi_oversold``, ``rsi_overbought``
      (entry/exit thresholds).

    Risk/execution fields (``stop_loss_pct``, ``take_profit_pct``,
    ``initial_cash``, ``max_concurrent_positions``, ``allocation_per_trade``)
    and sentiment fields (``enable_sentiment_filter``,
    ``sentiment_reject_threshold``, ``sentiment_fng_weight``,
    ``sentiment_news_weight``) are applied only after the scan and must
    never be part of this key.
    """

    rsi_period: int
    rsi_oversold: float
    rsi_overbought: float
    macd_fast: int
    macd_slow: int
    macd_signal: int
    sma_period: int

    @classmethod
    def from_config(cls, cfg: StrategyConfig) -> "ScanConfigKey":
        """Build the immutable key from a live (mutable) ``StrategyConfig``.

        Raises ``ValueError`` for malformed signal fields (wrong types,
        bools, non-finite floats) instead of silently hashing them.
        """
        return cls(
            rsi_period=_require_int_period("rsi_period", cfg.rsi_period),
            rsi_oversold=_require_float_threshold("rsi_oversold", cfg.rsi_oversold),
            rsi_overbought=_require_float_threshold("rsi_overbought", cfg.rsi_overbought),
            macd_fast=_require_int_period("macd_fast", cfg.macd_fast),
            macd_slow=_require_int_period("macd_slow", cfg.macd_slow),
            macd_signal=_require_int_period("macd_signal", cfg.macd_signal),
            sma_period=_require_int_period("sma_period", cfg.sma_period),
        )

    def to_config(self) -> StrategyConfig:
        """A fresh ``StrategyConfig`` carrying exactly the keyed signal fields.

        All other fields stay at their defaults: they do not affect the
        computed signal DataFrames, so they must never be smuggled into the
        cached scan through this key.
        """
        cfg = StrategyConfig()
        cfg.rsi_period = self.rsi_period
        cfg.rsi_oversold = self.rsi_oversold
        cfg.rsi_overbought = self.rsi_overbought
        cfg.macd_fast = self.macd_fast
        cfg.macd_slow = self.macd_slow
        cfg.macd_signal = self.macd_signal
        cfg.sma_period = self.sma_period
        return cfg


@dataclass(frozen=True)
class ScanResult:
    """Cached legacy scan payload and its cache-production timestamp."""

    data: dict
    errors: dict
    fetched_at: datetime


from trade_tool.market_data.freshness import (
    CandleFreshness,
    FreshnessState,
    _aware_utc,
    _format_age,
    _format_utc,
    classify_crypto_freshness,
)


def _cache_age(fetched_at, *, now: datetime) -> timedelta | None:
    fetched_utc = _aware_utc(fetched_at)
    now_utc = _aware_utc(now)
    if fetched_utc is None or now_utc is None:
        return None
    try:
        age = now_utc - fetched_utc
    except (OverflowError, TypeError):
        return None
    return age if age >= timedelta(0) else None


def _regime_line(data: dict, entries_enabled: bool = True) -> str | None:
    """BTC regime of the last closed candle and which entries it allows."""
    regimes = sorted({str(get_confirmed_row(df)["btc_regime"]) for df in data.values()})
    if not regimes:
        return None
    allowed = {
        REGIME_BULL: "only LONG breakouts can open",
        REGIME_BEAR: "only SHORT breakouts can open",
        REGIME_TIMEFRAME_OFF: f"no new positions, the strategy trades {TREND_BREAKOUT.timeframe} candles only",
    }
    line = "**BTC regime (last closed candle):** " + "; ".join(
        f"{regime} — {allowed.get(regime, 'no new positions')}" for regime in regimes
    )
    if not entries_enabled:
        line += ". But the strategy is retired: no new position opens in any regime."
    return line


def _radar_price(value) -> float:
    """Price with enough decimals to compare low-priced coins with their breakout levels."""
    return round(float(value), 2 if abs(float(value)) >= 100 else 4)


# Report-scope selector options (Phase 2B4, issue #49). "Today (UTC)" is the
# default: the truthful single-UTC-day report. "This session" reports from
# the per-session start (``report_session_started_at``) to the current
# instant; "Date range" and "Full history" are self-explanatory.
_REPORT_SCOPE_LABELS = ("This session", "Today (UTC)", "Date range", "Full history")


def run_streamlit_app() -> None:
    import streamlit as st
    import plotly.graph_objects as go

    st.set_page_config(page_title="Trade Tool — Long/Short Radar", layout="wide", page_icon="📡")

    # Before the reset button, the executor or a scan can touch the ledger or the network.
    folder_error = state_dir_error()
    if folder_error:
        st.error(folder_error)
        st.stop()

    cfg = StrategyConfig()

    # Capture the session boundary before any scan or trading work on the
    # first run. Normal reruns reuse the exact same aware-UTC instant.
    if "report_session_started_at" not in st.session_state:
        st.session_state.report_session_started_at = datetime.now(timezone.utc)

    # --- Sidebar -----------------------------------------------------------
    st.sidebar.title("⚙️ Settings")
    timeframe = st.sidebar.selectbox("Timeframe (applies to all symbols)", options=SUPPORTED_TIMEFRAMES,
                                      index=SUPPORTED_TIMEFRAMES.index("1h"))
    chart_symbol = st.sidebar.selectbox("📈 Select Chart to View", options=WATCHLIST, index=0)
    candles_to_show = st.sidebar.slider("Candles on chart", min_value=50, max_value=100, value=75, step=5)
    auto_refresh = st.sidebar.checkbox("Auto-refresh every 60s", value=False)

    st.sidebar.markdown("---")
    st.sidebar.subheader("Risk & Allocation")
    old_positions_help = ("Applies only to positions saved without an ATR stop. Phase 1 positions exit by "
                          "their own ATR stop and trailing stop, with no fixed take-profit.")
    cfg.stop_loss_pct = st.sidebar.number_input("Stop-Loss % (old positions only)", min_value=0.1, max_value=50.0,
                                                 value=cfg.stop_loss_pct, step=0.1, help=old_positions_help)
    cfg.take_profit_pct = st.sidebar.number_input("Take-Profit % (old positions only)", min_value=0.1, max_value=100.0,
                                                   value=cfg.take_profit_pct, step=0.1, help=old_positions_help)
    cfg.max_concurrent_positions = st.sidebar.number_input("Max Concurrent Positions", min_value=1, max_value=len(WATCHLIST),
                                                             value=cfg.max_concurrent_positions, step=1)
    cfg.allocation_per_trade = st.sidebar.number_input("Margin per Trade ($, not used by Phase 1)", min_value=10.0, max_value=cfg.initial_cash,
                                                         value=cfg.allocation_per_trade, step=10.0,
                                                         help="Legacy fixed margin, used only without the risk engine. "
                                                              "Risk-engine entries are sized by risk per trade.")

    st.sidebar.markdown("---")
    st.sidebar.subheader("🛡️ Risk Engine")
    from trade_tool.risk.config import RiskConfig
    from trade_tool.risk.engine import RiskEngine
    from trade_tool.risk.models import OpenPositionRiskInput
    from trade_tool.risk.portfolio import evaluate_portfolio_risk_state

    default_risk_cfg = RiskConfig()

    risk_max_per_trade_pct = st.sidebar.number_input(
        "Max Risk per Trade (% Equity)", min_value=0.1, max_value=20.0, value=default_risk_cfg.max_risk_per_trade_pct, step=0.1
    )
    risk_atr_multiplier = st.sidebar.number_input(
        "ATR Stop Multiplier", min_value=0.5, max_value=10.0, value=default_risk_cfg.atr_stop_multiplier, step=0.1
    )
    risk_tp_multiplier = st.sidebar.number_input(
        "Take-Profit Multiplier (x Risk)", min_value=1.0, max_value=10.0, value=default_risk_cfg.take_profit_risk_multiplier, step=0.1,
        help="Leave empty for no fixed take-profit (Phase 1 default: exits by stop / trailing stop).",
    )
    risk_max_daily_loss_pct = st.sidebar.number_input(
        "Max Daily Loss (% Equity)", min_value=0.5, max_value=50.0, value=default_risk_cfg.max_daily_loss_pct, step=0.5
    )
    risk_max_portfolio_risk_pct = st.sidebar.number_input(
        "Max Open Stop Risk (% Equity)", min_value=1.0, max_value=50.0, value=default_risk_cfg.max_portfolio_risk_pct, step=0.5
    )
    risk_max_gross_exposure_pct = st.sidebar.number_input(
        "Max Gross Exposure (% Equity)", min_value=10.0, max_value=200.0, value=default_risk_cfg.max_gross_exposure_pct, step=10.0
    )
    risk_max_directional_exposure_pct = st.sidebar.number_input(
        "Max Directional Exposure (% Equity)", min_value=10.0, max_value=200.0, value=default_risk_cfg.max_directional_exposure_pct, step=5.0
    )

    # Phase 1: risk-engine entries are sized by risk per trade and bounded by
    # the gross / directional / open-risk caps, not by "Margin per Trade".
    # An entry that cash or a cap leaves too small is skipped.
    risk_cfg = RiskConfig(
        max_risk_per_trade_pct=risk_max_per_trade_pct,
        min_planned_risk_share=MIN_PLANNED_RISK_SHARE,
        atr_stop_multiplier=risk_atr_multiplier,
        take_profit_risk_multiplier=risk_tp_multiplier,
        max_daily_loss_pct=risk_max_daily_loss_pct,
        max_portfolio_risk_pct=risk_max_portfolio_risk_pct,
        max_gross_exposure_pct=risk_max_gross_exposure_pct,
        max_directional_exposure_pct=risk_max_directional_exposure_pct,
        max_allocation_per_trade=None,
    )
    risk_engine = RiskEngine(risk_cfg)

    st.sidebar.markdown("---")
    st.sidebar.subheader("Sentiment Filter")
    cfg.enable_sentiment_filter = st.sidebar.checkbox("Enable sentiment veto on entries", value=cfg.enable_sentiment_filter)
    cfg.sentiment_reject_threshold = st.sidebar.slider("Sentiment reject threshold (|score|)", min_value=0.0, max_value=1.0,
                                                         value=cfg.sentiment_reject_threshold, step=0.05)

    st.sidebar.markdown("---")
    strategy_text = (
        "Crypto 1H trend breakout. LONG: BTC regime BULL (BTC close > EMA400 and EMA100 > EMA400), "
        "close above the prior 20-candle high, close > EMA200, ADX14 > 20.\n\n"
        "SHORT: BTC regime BEAR (BTC close < EMA400 and EMA100 < EMA400), close below the prior "
        "20-candle low, close < EMA200, ADX14 > 20. Neutral regime: no new positions.\n\n"
        "Stop 2x ATR14 (0.5-8% of price), no fixed take-profit, 2.5x ATR14 trailing stop from the "
        "best price since entry. Sentiment veto is off by default (score is logged only).\n\n"
        "All decisions evaluate ONLY on confirmed closed candles to prevent repainting."
    )
    if not CRYPTO_ENTRIES_ENABLED:
        strategy_text = f"{CRYPTO_ENTRIES_DISABLED_NOTICE}\n\n{strategy_text}"
    st.sidebar.caption(strategy_text)

    if st.sidebar.button("🗑️ Reset Simulated Portfolio", width="stretch"):
        reset_executor = TradeExecutor(cfg, storage_path=STORAGE_PATH, live=False)
        try:
            reset_executor.reset()
        except OSError as exc:
            st.sidebar.error(f"Portfolio was not reset: {exc}")
        else:
            st.session_state.pop("executor", None)
            st.sidebar.success("Portfolio reset. Reloading...")
            st.rerun()


    st.title("📡 Trade Tool — Multi-Asset Long/Short Radar & Portfolio Manager")
    st.caption(f"Data source: Binance (public API via ccxt) · scanning {len(WATCHLIST)} symbols · {timeframe} · "
               f"decisions confirmed on closed candles only · "
               f"{'long & short enabled' if CRYPTO_ENTRIES_ENABLED else 'no new positions'} · "
               f"BTC trend regime filter")
    if not CRYPTO_ENTRIES_ENABLED:
        st.warning(CRYPTO_ENTRIES_DISABLED_NOTICE)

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

    # --- Market Data Service (shared singleton across Streamlit session) ------
    @st.cache_resource
    def _get_market_data_service():

        return MarketDataService(
            providers={"CCXT_BINANCE": CcxtCryptoProvider()},
            route_policy=DEFAULT_ROUTE_POLICY,
        )

    # --- Cached multi-symbol scan --------------------------------------------
    # ``scan_key`` is a normally hashed argument (immutable, signal-fields
    # only), so a signal-affecting config change invalidates the cache
    # immediately; the live mutable ``cfg`` keeps flowing to executor,
    # analyzer, and reporting exactly as before.
    @st.cache_data(ttl=55, show_spinner=f"Scanning {len(WATCHLIST)} symbols...")
    def _scan(symbols: tuple, timeframe: str, limit: int,
              scan_key: ScanConfigKey, _service=None):
        # Derive the scan config from the hashed key so the computed signals
        # can never diverge from what the cache key promises.
        data, errors = run_scan(list(symbols), timeframe, limit, scan_key.to_config(),
                                service=_service)
        return ScanResult(data, errors, datetime.now(timezone.utc))

    active_syms = [s for s in executor.portfolio.active_positions.keys() if s not in WATCHLIST]
    scan_symbols = tuple(dict.fromkeys(list(WATCHLIST) + active_syms))

    scan_result = _scan(
        scan_symbols, timeframe, CRYPTO_DEFAULT_LIMIT,
        ScanConfigKey.from_config(cfg),
        _get_market_data_service(),
    )
    data, errors = scan_result.data, scan_result.errors

    if not data:
        st.error("Could not load market data for any symbol. Check your network connection and try again.")
        for sym, err in errors.items():
            st.caption(f"{sym}: {err}")
        st.stop()

    if errors:
        with st.expander(f"⚠️ {len(errors)} symbol(s) failed to fetch this cycle"):
            for sym, err in errors.items():
                st.caption(f"**{sym}**: {err}")

    # Compute freshness BEFORE execution so trade evaluation and UI share identical timing state
    freshness_now = datetime.now(timezone.utc)
    fetched_at_utc = _aware_utc(scan_result.fetched_at)
    cache_age = _cache_age(scan_result.fetched_at, now=freshness_now)

    freshness_results = {
        symbol: classify_crypto_freshness(
            df, timeframe, now=lambda observed=freshness_now: observed
        )
        for symbol, df in data.items()
    }
    freshness_by_symbol = {
        symbol: result.state is FreshnessState.FRESH
        for symbol, result in freshness_results.items()
    }

    # Sentiment has its own internal TTL cache (independent of the 55s price cache), so this is cheap.
    sentiment_data, fng = gather_sentiment(list(data.keys()), analyzer)

    # Evaluate SL/TP + confirmed-candle signal exactly once per data refresh, for every symbol.
    evaluate_and_trade_all(
        data,
        executor,
        sentiment_data,
        risk_engine=risk_engine,
        timeframe=timeframe,
        freshness_by_symbol=freshness_by_symbol,
        trailing_stop=TREND_BREAKOUT,
        entries_enabled=CRYPTO_ENTRIES_ENABLED,
    )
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
    portfolio_valuation_complete = all(
        symbol in live_prices
        and isinstance(live_prices[symbol], (int, float))
        and not isinstance(live_prices[symbol], bool)
        and math.isfinite(live_prices[symbol])
        and live_prices[symbol] > 0
        for symbol in executor.portfolio.active_positions
    )
    if portfolio_valuation_complete:
        total_value = executor.portfolio.total_value(live_prices)
        net_pnl_pct = (
            (total_value - cfg.initial_cash) / cfg.initial_cash
        ) * 100.0
        total_value_display = f"${total_value:,.2f}"
        net_pnl_display = f"{net_pnl_pct:+.2f}%"
    else:
        total_value_display = "N/A"
        net_pnl_display = "N/A"

    mcol1, mcol2, mcol3, mcol4 = st.columns(4)
    mcol1.metric("Total Portfolio Value", total_value_display, delta=net_pnl_display)
    mcol2.metric("Net P/L vs $1,000", net_pnl_display)
    mcol3.metric("Remaining Cash", f"${executor.portfolio.cash:,.2f}")
    mcol4.metric("Active Positions", f"{len(executor.portfolio.active_positions)} / {cfg.max_concurrent_positions}")

    # --- Portfolio Risk State -------------------------------------------------
    missing_stops = any(
        pos.stop_loss_price is None for pos in executor.portfolio.active_positions.values()
    )
    if missing_stops:
        risk_inputs = None
    else:
        risk_inputs = {
            sym: OpenPositionRiskInput(
                symbol=pos.symbol,
                side=pos.position_side,
                stop_loss_price=pos.stop_loss_price,
            )
            for sym, pos in executor.portfolio.active_positions.items()
        }
    p_risk_state = evaluate_portfolio_risk_state(
        portfolio=executor.portfolio,
        current_prices=live_prices,
        open_positions_risk=risk_inputs,
        starting_day_equity=executor.risk_runtime.starting_day_equity,
        realized_pnl_today=float(executor.realized_pnl_today()),
    )
    with st.expander("🛡️ Portfolio Risk & Exposure State", expanded=True):
        rcol1, rcol2, rcol3, rcol4 = st.columns(4)
        total_equity_str = f"${p_risk_state.total_equity:,.2f}" if p_risk_state.valuation_complete else "N/A"
        rcol1.metric("Total Equity", total_equity_str)
        open_risk_str = f"${p_risk_state.open_risk_amount:,.2f}" if (p_risk_state.open_risk_complete and p_risk_state.open_risk_amount is not None) else "N/A"
        open_risk_delta = f"{p_risk_state.open_risk_pct:.2f}%" if (p_risk_state.open_risk_complete and p_risk_state.valuation_complete) else None
        rcol2.metric("Open Stop Risk", open_risk_str, delta=open_risk_delta)
        daily_pnl_delta = f"${p_risk_state.daily_pnl:+,.2f}" if (p_risk_state.valuation_complete and p_risk_state.daily_pnl is not None) else None
        daily_loss_str = f"{p_risk_state.daily_loss_pct:.2f}%" if (p_risk_state.valuation_complete and p_risk_state.daily_pnl is not None) else "N/A"
        rcol3.metric("Daily Loss", daily_loss_str, delta=daily_pnl_delta)
        gross_delta = f"Net ${p_risk_state.net_exposure:,.2f}" if p_risk_state.valuation_complete else None
        rcol4.metric("Gross Exposure", f"${p_risk_state.gross_exposure:,.2f}", delta=gross_delta)
        st.caption(
            f"Daily kill switch (realized losses only): {float(p_risk_state.daily_realized_loss_pct):.2f}% "
            f"of start-of-day equity, limit {risk_cfg.max_daily_loss_pct:.2f}%. "
            "Gross exposure is position notional (margin x leverage)."
        )


    # --- Live Radar Scanner Table --------------------------------------------
    st.subheader("📡 Live Radar Scanner")
    st.caption(
        f"Scan fetched (UTC): {_format_utc(fetched_at_utc)} | "
        f"cache age: {_format_age(cache_age)}"
    )
    affected_symbols = [
        symbol for symbol, result in freshness_results.items()
        if result.state is not FreshnessState.FRESH
    ]
    if affected_symbols:
        st.warning(
            "24/7 crypto timeframe freshness warning: "
            + ", ".join(affected_symbols)
            + ". This reflects observed candle timestamps, not exchange/API health."
        )
    elif data:
        st.success("24/7 crypto timeframe freshness: all successfully fetched symbols are fresh.")

    regime_line = _regime_line(data, entries_enabled=CRYPTO_ENTRIES_ENABLED)
    if regime_line:
        st.markdown(regime_line)

    radar_rows = []
    for symbol in WATCHLIST:
        if symbol not in data:
            radar_rows.append({
                "Symbol": symbol, "Price": None, "ADX(14)": None,
                "20-Candle High": None, "20-Candle Low": None,
                "Position": "—", "Sentiment": "—", "Signal": "FETCH ERROR",
                "Freshness": "ERROR", "Live UTC": "—", "Confirmed UTC": "—",
                "Live Age": "—",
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
        sent_display = (f"{sent_score:+.2f} ({sentiment_label(sent_score, cfg.sentiment_reject_threshold)})"
                         if sent_score is not None else "n/a")
        freshness = freshness_results[symbol]
        radar_rows.append({
            "Symbol": symbol,
            "Price": _radar_price(live_row["close"]),
            "ADX(14)": round(float(live_row["adx"]), 1),
            "20-Candle High": _radar_price(live_row["breakout_high"]),
            "20-Candle Low": _radar_price(live_row["breakout_low"]),
            "Position": current_side if current_side else "Flat",
            "Sentiment": sent_display,
            "Signal": status["label"],
            "Freshness": freshness.state.value,
            "Live UTC": _format_utc(freshness.live_at),
            "Confirmed UTC": _format_utc(freshness.confirmed_at),
            "Live Age": _format_age(freshness.age),
        })
    radar_df = pd.DataFrame(radar_rows)
    st.dataframe(radar_df, width="stretch", hide_index=True)

    # --- Active Positions Table ----------------------------------------------
    st.subheader("💼 Active Positions")
    if executor.portfolio.active_positions:
        pos_rows = []
        for symbol, pos in executor.portfolio.active_positions.items():
            current_price = live_prices.get(symbol)
            mark_available = (
                isinstance(current_price, (int, float))
                and not isinstance(current_price, bool)
                and math.isfinite(current_price)
                and current_price > 0
            )
            unrealized_pct = (
                TradeExecutor._position_pnl_pct(
                    pos.position_side, pos.entry_price, current_price
                )
                if mark_available
                else None
            )
            sl_str = f"${pos.stop_loss_price:,.2f}" if pos.stop_loss_price else "—"
            tp_str = f"${pos.take_profit_price:,.2f}" if pos.take_profit_price else "—"
            risk_str = f"{pos.risk_pct:.2f}%" if pos.risk_pct is not None else "—"
            pos_rows.append({
                "Symbol": symbol,
                "Side": pos.position_side,
                "Amount": round(pos.amount, 6),
                "Margin ($)": round(pos.margin, 2),
                "Notional ($)": round(pos.margin * float(getattr(pos, "leverage", 1.0)), 2),
                "Entry Price": round(pos.entry_price, 2),
                "Current Price": round(current_price, 2) if mark_available else "N/A",
                "Stop Loss": sl_str,
                "Take Profit": tp_str,
                "Risk %": risk_str,
                "Decision": pos.risk_decision or "ALLOW",
                "Unrealized P/L %": round(unrealized_pct, 2) if unrealized_pct is not None else "N/A",
                "Entry Sentiment": (f"{pos.entry_sentiment_score:+.2f}" if pos.entry_sentiment_score is not None else "n/a"),
                "Entry Time": pos.entry_time,
            })
        pos_df = pd.DataFrame(pos_rows)
        st.dataframe(pos_df, width="stretch", hide_index=True)
    else:
        st.caption("No active positions — fully in cash.")

    # --- Decision Engine Opportunity Plan ------------------------------------
    st.subheader("🎯 Decision Engine — Opportunity & Execution Plan")
    if getattr(executor, "last_decision_audit_error", None):
        st.warning(f"⚠️ {executor.last_decision_audit_error}")
    if getattr(executor, "last_decision_plan", None) is not None and getattr(executor.last_decision_plan, "decisions", None):
        plan_df = decision_plan_to_dataframe(executor.last_decision_plan)
        st.dataframe(plan_df, width="stretch", hide_index=True)
    else:
        st.caption("No opportunities or active decision plan evaluated this cycle.")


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
        # The levels the Phase 1 entries are decided on
        lookback = TREND_BREAKOUT.breakout_lookback
        fig.add_trace(go.Scatter(
            x=chart_df.index, y=chart_df["ema_trend"],
            mode="lines", name=f"EMA {TREND_BREAKOUT.trend_ema_period}",
            line=dict(color="#338ced", width=2),
        ))
        for column, name in (("breakout_high", f"{lookback}-candle high"),
                             ("breakout_low", f"{lookback}-candle low")):
            fig.add_trace(go.Scatter(
                x=chart_df.index, y=chart_df[column],
                mode="lines", name=name,
                line=dict(color="#d28e05", width=1.5, dash="dot"),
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

        with st.expander("Show ADX sub-chart (trend strength)"):
            adx_fig = go.Figure()
            adx_fig.add_trace(go.Scatter(x=chart_df.index, y=chart_df["adx"], mode="lines", name="ADX",
                                         line=dict(color="#00a888", width=2)))
            adx_fig.add_hline(y=TREND_BREAKOUT.adx_threshold, line_dash="dash", line_width=1.5, line_color="#bbbbbb",
                              annotation_text=f"Entries need ADX above {TREND_BREAKOUT.adx_threshold:g}",
                              annotation_position="top left")
            adx_fig.update_layout(height=300, template="plotly_dark", title=f"ADX ({TREND_BREAKOUT.adx_period})",
                                  yaxis_rangemode="tozero", margin=dict(l=10, r=10, t=40, b=10))
            st.plotly_chart(adx_fig, width="stretch")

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

    # --- Analyst Report (scope-aware; Phase 2B4, issue #49) ------------------
    st.markdown("---")
    st.header("📊 Analyst Report")
    st.caption("A rule-based, direction-aware post-mortem for every position in the selected scope — what worked, "
               "what didn't, and why. Bounded windows are half-open [start, end) in UTC; a position closing at or "
               "after the window end is shown OPEN at the boundary, never with future results.")

    # Phase 1 pass/fail criteria are defined on the whole paper run
    st.markdown(phase1_scorecard_to_markdown(compute_phase1_scorecard(executor.trade_log, cfg.initial_cash)))

    report_session_started_at = st.session_state.report_session_started_at

    report_scope_label = st.selectbox(
        "Report scope",
        options=list(_REPORT_SCOPE_LABELS),
        index=_REPORT_SCOPE_LABELS.index("Today (UTC)"),
        key="report_scope",
    )
    report_as_of = datetime.now(timezone.utc)

    report_error = None
    report = None
    window_start = window_end = None

    if report_scope_label == "This session":
        report_scope = ReportScope.SESSION
        window_start, window_end = report_session_started_at, report_as_of
        if window_end <= window_start:
            report_error = "Session report window is empty: the as-of instant must be after the session start."
    elif report_scope_label == "Date range":
        report_scope = ReportScope.DATE_RANGE
        range_start = st.date_input("From date (inclusive, UTC)", value=report_as_of.date(),
                                    key="report_range_start")
        range_end = st.date_input("To date (inclusive, UTC)", value=report_as_of.date(),
                                  key="report_range_end")
        if range_start is None or range_end is None:
            report_error = "Select both a start and an end date for the range."
        elif range_end < range_start:
            report_error = f"Invalid date range: start date {range_start} is after end date {range_end}."
        else:
            window_start = datetime.combine(range_start, dt_time.min, tzinfo=timezone.utc)
            window_end = datetime.combine(range_end, dt_time.min, tzinfo=timezone.utc) + timedelta(days=1)
    elif report_scope_label == "Full history":
        report_scope = ReportScope.FULL_HISTORY
    else:  # "Today (UTC)" — the default
        report_scope = ReportScope.UTC_DAY
        window_start, window_end = utc_day_window(report_as_of.date())

    if report_error is not None:
        st.error(report_error)
    else:
        if report_scope is ReportScope.SESSION:
            report = generate_report(executor.trade_log, data, cfg, scope=report_scope,
                                     start=window_start, end=window_end)
        elif report_scope is ReportScope.UTC_DAY:
            report = generate_report(executor.trade_log, data, cfg, scope=report_scope,
                                     day=window_start.date())
        elif report_scope is ReportScope.DATE_RANGE:
            report = generate_report(executor.trade_log, data, cfg, scope=report_scope,
                                     start=window_start, end=window_end)
        else:
            report = generate_report(executor.trade_log, data, cfg, scope=report_scope)

        if window_start is not None:
            st.caption(f"Scope: {report_scope_label} — window "
                       f"[{window_start.isoformat()}, {window_end.isoformat()}) UTC (half-open)")
        else:
            st.caption("Scope: Full history — all persisted trades (no window)")

    if report is None:
        pass  # a user-facing scope error was already shown above
    elif not report:
        st.info("No trades in the selected scope. The report will populate once a position is opened and closed.")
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
        md_report = eod_report_to_markdown(report, executor.portfolio, live_prices, cfg,
                                           scope=report_scope, start=window_start, end=window_end)
        csv_report = eod_report_to_csv(report, scope=report_scope,
                                       start=window_start, end=window_end)

        file_stamp = datetime.now().strftime("%Y%m%d_%H%M")
        ecol1, ecol2 = st.columns(2)
        ecol1.download_button(
            "⬇️ Export Report (Markdown)",
            data=md_report,
            file_name=f"report_{report_scope.value}_{file_stamp}.md",
            mime="text/markdown",
            width="stretch",
        )
        ecol2.download_button(
            "⬇️ Export Report (CSV)",
            data=csv_report,
            file_name=f"report_{report_scope.value}_{file_stamp}.csv",
            mime="text/csv",
            width="stretch",
        )

    # --- Multi-market daily analysis (analysis-only; no execution) -----------
    _render_multi_market_section(st, go, cfg)

    if auto_refresh:
        time.sleep(60)
        st.rerun()


# ---------------------------------------------------------------------------
# Multi-market daily analysis (Phase 2A8C) — equity search or a typed Borsa
# Istanbul code, canonical-ID watchlist, and explicit daily analysis.
# Analysis-only by construction: this section never calls ``gather_sentiment``,
# ``evaluate_and_trade_all``, or ``TradeExecutor``, and never writes
# ``trades.json``.
# ---------------------------------------------------------------------------

# Widget keys whose stale session state must be dropped when their options
# change (Streamlit selectboxes raise when the held value leaves the options).
_EQUITY_SELECT_WIDGET_KEYS = (
    "equity_add_select",
    "equity_direct_select",
    "equity_remove_select",
    "equity_chart_select",
)

_EQUITY_SCAN_UNIVERSE_WIDGET_KEY = "equity_scan_universe_select"
_EQUITY_SCAN_UNIVERSE_OPTIONS_KEY = "equity_scan_universe_options"
# The options the browser's selection belongs to; unlike the key above, no reset drops it.
_EQUITY_SCAN_UNIVERSE_SHOWN_KEY = "equity_scan_universe_shown"

# Where stock prices come from: the session chooses, nothing switches on its own.
_EQUITY_SOURCE_WIDGET_KEY = "equity_price_source"
_TWELVE_DATA_CHOICE = "Twelve Data (Borsa Istanbul and US, needs a key)"
_YAHOO_CHOICE = "Yahoo Finance (Borsa Istanbul only, no key)"
# The words of the command line for a stock that Yahoo does not serve.
_YAHOO_XIST_ONLY = "Yahoo Finance serves Borsa Istanbul (XIST) stocks only"
# The results held in the session, and the source they came from.
_EQUITY_RESULTS_SOURCE_KEY = "equity_results_source"
_EQUITY_RESULT_KEYS = (
    "equity_search_results",
    "equity_search_error",
    "equity_direct_analysis",
    "equity_analysis",
)


def _reset_equity_select_widgets(st) -> None:
    """Drop held selectbox state so the widgets re-initialize next rerun."""
    for key in _EQUITY_SELECT_WIDGET_KEYS:
        st.session_state.pop(key, None)


def _reset_equity_scan_universe(st) -> None:
    """Drop selector state after an explicit persisted-watchlist mutation."""
    st.session_state.pop(_EQUITY_SCAN_UNIVERSE_WIDGET_KEY, None)
    st.session_state.pop(_EQUITY_SCAN_UNIVERSE_OPTIONS_KEY, None)


def _equity_instrument_label(canonical_id: str, instrument) -> str:
    """Unambiguous label: symbol, venue, and the opaque canonical ID."""
    if instrument is None:
        return f"{canonical_id} (unresolvable)"
    return f"{instrument.symbol} ({instrument.venue}) — {canonical_id}"


def _sanitize_equity_message(message: object, api_key: str | None) -> str:
    """Keep the environment-only API key out of provider-facing UI text."""
    if not api_key or not api_key.strip():
        return str(message)
    return str(message).replace(api_key, "[redacted]")


def _add_to_watchlist(
    st, store: WatchlistStore, canonical_id: str, watchlist_ids: tuple[str, ...]
) -> tuple[str, ...]:
    """Persist one exact canonical ID and return the watchlist as it is afterwards."""
    try:
        watchlist_ids = store.add(canonical_id)
    except WatchlistStoreError as exc:
        st.error(f"Could not add {canonical_id} to the watchlist: {exc}")
        return watchlist_ids
    st.session_state.pop("equity_analysis", None)
    _reset_equity_scan_universe(st)
    _reset_equity_select_widgets(st)
    st.success(f"Added {canonical_id} to the watchlist.")
    return watchlist_ids


def _render_multi_market_section(st, go, cfg) -> None:
    """Render the equity search / watchlist / daily-analysis section.

    Scope is advertised truthfully: EQUITY only, daily (1d) end-of-day candles
    only.  Stock prices come from the source chosen in the session: Twelve Data
    (XIST/XNAS/XNYS, needs a key) or Yahoo Finance (XIST only, no key).  No
    execution, no sentiment, no trades.json writes.
    """
    st.markdown("---")
    st.header("🌍 Multi-market & unified daily analysis (no execution)")
    st.caption(
        "Daily analysis: saved equities (XIST/XNAS/XNYS) + optional bounded Binance crypto universe · "
        "daily (1d) confirmed candles only. Analysis only — no order execution, no simulated trades, "
        "no sentiment veto, no trades.json writes. Intraday bars, ETFs, indices, and IPO-calendar data "
        "are not available yet."
    )

    price_source = st.radio(
        "Stock prices from",
        (_TWELVE_DATA_CHOICE, _YAHOO_CHOICE),
        key=_EQUITY_SOURCE_WIDGET_KEY,
    )
    use_yahoo = price_source == _YAHOO_CHOICE
    stock_source = "Yahoo Finance" if use_yahoo else "Twelve Data"

    # A result of the other source must not appear under this one's name.
    if st.session_state.get(_EQUITY_RESULTS_SOURCE_KEY, stock_source) != stock_source:
        for key in _EQUITY_RESULT_KEYS:
            st.session_state.pop(key, None)
    st.session_state[_EQUITY_RESULTS_SOURCE_KEY] = stock_source

    # The API key is read from the environment only here, at the UI
    # composition boundary, and handed to the deterministic composition
    # factory when Twelve Data is chosen.  It is never displayed, logged,
    # persisted, or included in an exception.
    twelve_data_api_key = os.environ.get("TWELVE_DATA_API_KEY")
    has_twelve_data_key = (
        isinstance(twelve_data_api_key, str) and bool(twelve_data_api_key.strip())
    )
    equity_enabled = use_yahoo or has_twelve_data_key

    if not equity_enabled:
        st.info(
            "Twelve Data API key not configured — equity search and live equity data are "
            "disabled. Bounded Binance crypto daily analysis is available below. Set the "
            "TWELVE_DATA_API_KEY environment variable and restart the app to enable equities, "
            f'or choose "{_YAHOO_CHOICE}" above for Borsa Istanbul stocks without a key. '
            "The crypto radar above is unaffected."
        )

    # --- application market-data composition (deterministic factory, #33) ----
    # One cached service for each source, so neither answers for the other.
    @st.cache_resource
    def _get_application_market_data_service():
        return build_application_market_data_service(
            twelve_data_api_key=twelve_data_api_key if has_twelve_data_key else None,
        )

    @st.cache_resource
    def _get_yahoo_market_data_service():
        # No key is passed on: the factory refuses one beside Yahoo.
        return build_application_market_data_service(xist_equity_provider="YAHOO_FINANCE")

    service = (_get_yahoo_market_data_service() if use_yahoo
               else _get_application_market_data_service())

    # --- watchlist (existing store + safe default path; fails closed) --------
    store = WatchlistStore()
    watchlist_error = None
    watchlist_ids: tuple[str, ...] = ()
    try:
        watchlist_ids = store.load()
    except WatchlistStoreError as exc:
        # Fail closed: the corrupt file is reported and never reset,
        # repaired, rewritten, or deleted.
        watchlist_error = str(exc)

    if watchlist_error is not None:
        st.error(
            f"Watchlist could not be loaded and was left untouched: {watchlist_error}"
        )

    # --- a typed Borsa Istanbul code (Yahoo Finance, which has no search) -----
    if use_yahoo:
        with st.form("equity_code_form"):
            code = st.text_input(
                "Borsa Istanbul stock code, for example THYAO", key="equity_code_input"
            )
            code_analyze_submitted = st.form_submit_button(
                "Analyze (daily)", key="equity_code_analyze"
            )
            code_add_submitted = st.form_submit_button(
                "Add to watchlist", key="equity_code_add"
            )

        if code_analyze_submitted or code_add_submitted:
            if code_analyze_submitted:
                st.session_state.pop("equity_direct_analysis", None)
            # Spaces around the code are removed and it is written in capitals.
            # Nothing else is changed or guessed.
            symbol = code.strip().upper()
            code_instrument = None
            if not symbol:
                st.error("Enter a Borsa Istanbul stock code, for example THYAO.")
            else:
                canonical_id = f"EQUITY:XIST:{symbol}"
                try:
                    code_instrument = instrument_from_canonical_id(canonical_id)
                except ValueError as exc:
                    st.error(f"{canonical_id} is not a valid ID: {exc}")
            if code_instrument is not None and code_analyze_submitted:
                direct_data, direct_errors = run_instrument_scan(
                    [code_instrument], Timeframe("1d"), DEFAULT_LIMIT, cfg, service
                )
                st.session_state["equity_direct_analysis"] = {
                    "instrument": code_instrument,
                    "data": direct_data,
                    "errors": direct_errors,
                }
            if (code_instrument is not None and code_add_submitted
                    and watchlist_error is None):
                watchlist_ids = _add_to_watchlist(
                    st, store, code_instrument.canonical_id, watchlist_ids
                )

    # --- equity search & direct analysis (Twelve Data, when its key is set) ----
    elif has_twelve_data_key:
        with st.form("equity_search_form"):
            query = st.text_input(
                "Search equities (symbol or company name)", key="equity_search_query"
            )
            # Always enabled: a browser sends the typed text only with the form.
            search_submitted = st.form_submit_button("Search", key="equity_search_submit")

        if search_submitted:
            # Direct analysis belongs to the exact current search result set.
            # Every explicit search invalidates the prior result, including a
            # blank or failed search, without touching persisted watchlist state.
            st.session_state.pop("equity_direct_analysis", None)
            _reset_equity_select_widgets(st)
            if not query.strip():
                st.session_state.pop("equity_search_results", None)
                st.session_state["equity_search_error"] = (
                    "search query must not be blank"
                )
            else:
                try:
                    results = service.search_instruments(
                        query, AssetClass.EQUITY, limit=25
                    )
                    st.session_state["equity_search_results"] = results
                    st.session_state.pop("equity_search_error", None)
                except (MarketDataError, ValueError, TypeError) as exc:
                    # Sanitized: provider error messages never include the key.
                    st.session_state.pop("equity_search_results", None)
                    st.session_state["equity_search_error"] = _sanitize_equity_message(
                        exc, twelve_data_api_key
                    )

        search_error = st.session_state.get("equity_search_error")
        if search_error:
            st.error(f"Equity search failed: {search_error}")

        search_results = st.session_state.get("equity_search_results")
        if search_results:
            st.caption(
                f"{len(search_results)} search result(s) from {stock_source} — add one "
                "to the watchlist to keep its exact canonical ID."
            )
            st.dataframe(
                pd.DataFrame([
                    {
                        "Canonical ID": r.instrument.canonical_id,
                        "Symbol": r.instrument.symbol,
                        "Venue": r.instrument.venue,
                        "Display Name": r.display_name,
                    }
                    for r in search_results
                ]),
                width="stretch",
                hide_index=True,
            )

            # Options are the exact canonical IDs — nothing is ever rebuilt from
            # display text.
            add_options = [r.instrument.canonical_id for r in search_results]
            search_instruments_by_id = {
                r.instrument.canonical_id: r.instrument for r in search_results
            }
            with st.form("equity_direct_analysis_form"):
                direct_selection = st.selectbox(
                    "Search result to analyze",
                    options=add_options,
                    format_func=lambda cid: _equity_instrument_label(
                        cid, search_instruments_by_id.get(cid)
                    ),
                    key="equity_direct_select",
                )
                direct_submitted = st.form_submit_button(
                    "Analyze selected result (daily)",
                    key="equity_direct_analyze",
                )

            if direct_submitted and direct_selection:
                # Preserve the exact Instrument returned by search.  Identity is
                # never reconstructed from its ticker or display label, and this
                # analysis-only action performs no watchlist persistence.
                direct_instrument = search_instruments_by_id[direct_selection]
                direct_data, direct_errors = run_instrument_scan(
                    [direct_instrument], Timeframe("1d"), DEFAULT_LIMIT, cfg, service
                )
                st.session_state["equity_direct_analysis"] = {
                    "instrument": direct_instrument,
                    "data": direct_data,
                    "errors": direct_errors,
                }

            with st.form("equity_add_form"):
                add_selection = st.selectbox(
                    "Search result to add",
                    options=add_options,
                    format_func=lambda cid: _equity_instrument_label(
                        cid, search_instruments_by_id.get(cid)
                    ),
                    key="equity_add_select",
                )
                add_submitted = st.form_submit_button(
                    "Add to watchlist", key="equity_add_submit"
                )

            if add_submitted and add_selection and watchlist_error is None:
                watchlist_ids = _add_to_watchlist(st, store, add_selection, watchlist_ids)

    # --- direct result (session-cached; independent of watchlist state) -------
    if equity_enabled:
        direct_analysis = st.session_state.get("equity_direct_analysis")
        if direct_analysis is not None:
            direct_instrument = direct_analysis["instrument"]
            direct_canonical_id = direct_instrument.canonical_id
            direct_data = direct_analysis["data"]
            direct_errors = direct_analysis["errors"]

            direct_df = direct_data.get(direct_canonical_id)
            if direct_df is not None:
                live_row = get_live_row(direct_df)
                confirmed_row = get_confirmed_row(direct_df)
                status = SignalGenerator.evaluate(confirmed_row, None)
                chosen_by = "Entered code" if use_yahoo else "Selected search result"
                st.subheader(f"{chosen_by} · daily analysis · {stock_source}")
                st.dataframe(
                    pd.DataFrame([{
                        "Canonical ID": direct_canonical_id,
                        "Symbol": direct_instrument.symbol,
                        "Venue": direct_instrument.venue,
                        "Latest Close": round(float(live_row["close"]), 2),
                        "RSI (14)": round(float(live_row["rsi"]), 1),
                        "MACD": ("Bullish" if live_row["macd"] > live_row["macd_signal"]
                                 else "Bearish"),
                        "Signal": status["label"],
                    }]),
                    width="stretch",
                    hide_index=True,
                )
                direct_fig = go.Figure()
                direct_fig.add_trace(go.Scatter(
                    x=direct_df.index,
                    y=direct_df["close"],
                    mode="lines",
                    name="close",
                    line=dict(color="#00bfff", width=2),
                ))
                direct_fig.update_layout(
                    height=400,
                    template="plotly_dark",
                    title=(f"{direct_instrument.symbol} ({direct_instrument.venue}) — "
                           f"{direct_canonical_id} · daily close · {stock_source}"),
                    margin=dict(l=10, r=10, t=40, b=10),
                )
                st.plotly_chart(
                    direct_fig,
                    width="stretch",
                    key=f"equity_direct_chart:{direct_canonical_id}",
                )

            for canonical_id, msg in direct_errors.items():
                sanitized_msg = _sanitize_equity_message(msg, twelve_data_api_key)
                st.error(
                    f"Direct daily analysis failed for {canonical_id}: {sanitized_msg}"
                )

    # --- watchlist display (resolved through the #32 domain resolver) ---------
    st.subheader("📋 Equity watchlist")
    resolved_by_id: dict[str, object] = {}
    unresolvable: dict[str, str] = {}

    from trade_tool.pipeline import default_crypto_instruments

    crypto_instruments = default_crypto_instruments()
    for ci in crypto_instruments:
        resolved_by_id[ci.canonical_id] = ci

    for canonical_id in watchlist_ids:
        try:
            resolved_by_id[canonical_id] = instrument_from_canonical_id(canonical_id)
        except ValueError as exc:
            # Reported and skipped for analysis — never silently removed or
            # rewritten in storage.
            unresolvable[canonical_id] = str(exc)

    if watchlist_ids:
        st.dataframe(
            pd.DataFrame([
                {
                    "Canonical ID": canonical_id,
                    "Symbol": (resolved_by_id[canonical_id].symbol
                               if resolved_by_id.get(canonical_id) is not None else "—"),
                    "Venue": (resolved_by_id[canonical_id].venue
                              if resolved_by_id.get(canonical_id) is not None else "—"),
                    "Status": ("OK" if resolved_by_id.get(canonical_id) is not None
                               else "Unresolvable (kept in file, skipped by analysis)"),
                }
                for canonical_id in watchlist_ids
            ]),
            width="stretch",
            hide_index=True,
        )
        if unresolvable:
            st.warning(
                f"{len(unresolvable)} watchlist entr(ies) could not be resolved and will be "
                "skipped by analysis without being removed from storage: "
                + "; ".join(
                    f"{canonical_id} ({msg})"
                    for canonical_id, msg in unresolvable.items()
                )
            )
    elif use_yahoo:
        st.caption("Watchlist is empty — enter a code above and add it.")
    else:
        st.caption("Watchlist is empty — search and add an equity above.")

    # --- watchlist removal (explicit user action) ------------------------------
    if watchlist_ids and watchlist_error is None:
        with st.form("equity_remove_form"):
            remove_selection = st.selectbox(
                "Watchlist entry to remove",
                options=list(watchlist_ids),
                format_func=lambda cid: _equity_instrument_label(
                    cid, resolved_by_id.get(cid)
                ),
                key="equity_remove_select",
            )
            remove_submitted = st.form_submit_button(
                "Remove from watchlist", key="equity_remove_submit"
            )

        if remove_submitted and remove_selection:
            try:
                watchlist_ids = store.remove(remove_selection)
                st.session_state.pop("equity_analysis", None)
                _reset_equity_scan_universe(st)
                _reset_equity_select_widgets(st)
                st.success(f"Removed {remove_selection} from the watchlist.")
            except WatchlistStoreError as exc:
                st.error(
                    f"Could not remove {remove_selection} from the watchlist: {exc}"
                )

    # --- bounded session-local scan universe -----------------------------------
    include_crypto = st.checkbox(
        f"Include default Binance Crypto universe ({', '.join(s.split('/')[0] for s in WATCHLIST)})",
        value=False,
        key="equity_include_crypto",
        help="Include bounded liquid crypto pairs in daily cross-asset analysis.",
    )

    # The persisted watchlist answers "what I monitor".  This widget answers
    # only "what this request analyzes" and is never written to either state
    # file.  Options retain persisted watchlist order and exact canonical IDs.
    if equity_enabled:
        watchlist_stocks = tuple(
            canonical_id
            for canonical_id in watchlist_ids
            if (
                canonical_id in resolved_by_id
                and resolved_by_id[canonical_id].asset_class is AssetClass.EQUITY
            )
        )
        served_venues = {"XIST"} if use_yahoo else {"XIST", "XNAS", "XNYS"}
        scan_options = tuple(
            canonical_id
            for canonical_id in watchlist_stocks
            if resolved_by_id[canonical_id].venue in served_venues
        )
        if use_yahoo:
            unserved = [cid for cid in watchlist_stocks if cid not in scan_options]
            if unserved:
                st.info(f"Not scanned: {', '.join(unserved)}. {_YAHOO_XIST_ONLY}.")
        previous_scan_options = st.session_state.get(
            _EQUITY_SCAN_UNIVERSE_OPTIONS_KEY
        )
        if (previous_scan_options is not None
                and tuple(previous_scan_options) != scan_options):
            # A persisted watchlist change outside this widget can leave Streamlit
            # holding a value that is no longer a valid option.  Re-initialize to
            # the truthful default (all currently resolvable IDs).
            st.session_state.pop(_EQUITY_SCAN_UNIVERSE_WIDGET_KEY, None)
        st.session_state[_EQUITY_SCAN_UNIVERSE_OPTIONS_KEY] = scan_options

        # New options select all of them.  The browser keeps its old selection when
        # only the options change (a stock added since would stay unselected), so the
        # value is then set here, and no default is given beside it.
        shown = st.session_state.get(_EQUITY_SCAN_UNIVERSE_SHOWN_KEY, scan_options)
        st.session_state[_EQUITY_SCAN_UNIVERSE_SHOWN_KEY] = scan_options
        if shown == scan_options:
            initial_selection = {"default": list(scan_options)}
        else:
            st.session_state[_EQUITY_SCAN_UNIVERSE_WIDGET_KEY] = list(scan_options)
            initial_selection = {}

        selected_scan_ids = st.multiselect(
            "Scan universe (session only)",
            options=list(scan_options),
            **initial_selection,
            format_func=lambda cid: _equity_instrument_label(
                cid, resolved_by_id.get(cid)
            ),
            key=_EQUITY_SCAN_UNIVERSE_WIDGET_KEY,
            help=("Choose which resolvable watchlist equities the next explicit "
                  "daily analysis will scan. This selection is not persisted."),
        )
        selected_scan_id_set = set(selected_scan_ids)
        # Never trust widget return order: deterministically restore persisted
        # watchlist order and discard values outside the current exact-ID options.
        selected_scan_ids = tuple(
            canonical_id
            for canonical_id in scan_options
            if canonical_id in selected_scan_id_set
        )
    else:
        selected_scan_ids = ()

    # --- explicit daily analysis ------------------------------------------------
    has_scan_targets = bool(selected_scan_ids or include_crypto)
    run_clicked = st.button(
        "▶️ Run daily analysis",
        key="equity_run_analysis",
        disabled=(not has_scan_targets or (watchlist_error is not None and not include_crypto)),
    )

    if run_clicked and has_scan_targets:
        equity_insts = [resolved_by_id[cid] for cid in selected_scan_ids if cid in resolved_by_id]
        crypto_insts = list(crypto_instruments) if include_crypto else []
        from trade_tool.pipeline import bound_scan_universe
        instruments, excluded_count = bound_scan_universe(
            equity_insts, crypto_insts, max_instruments=100
        )
        if excluded_count > 0:
            st.warning(
                f"Scan universe is bounded at 100 instruments; {excluded_count} instrument(s) were excluded from this analysis."
            )
        data, scan_errors = run_instrument_scan(
            instruments, Timeframe("1d"), DEFAULT_LIMIT, cfg, service
        )
        st.session_state["equity_analysis"] = {
            "canonical_ids": tuple(i.canonical_id for i in instruments),
            "data": data,
            "errors": scan_errors,
            "resolve_errors": {},
            "excluded_count": excluded_count,
        }
        _reset_equity_select_widgets(st)

    # --- analysis results (cached in session state; no auto-fetch on rerun) -----
    analysis = st.session_state.get("equity_analysis")
    if analysis is not None:
        equity_insts = [resolved_by_id[cid] for cid in selected_scan_ids if cid in resolved_by_id]
        crypto_insts = list(crypto_instruments) if include_crypto else []
        from trade_tool.pipeline import bound_scan_universe
        current_instruments, _ = bound_scan_universe(
            equity_insts, crypto_insts, max_instruments=100
        )
        current_canonical_ids = tuple(i.canonical_id for i in current_instruments)
        if current_canonical_ids != analysis["canonical_ids"]:
            st.info(
                "Scan universe changed since the last daily analysis — prior "
                "results are stale; run it again for up-to-date results."
            )
        elif analysis["data"] or analysis["errors"] or analysis["resolve_errors"]:
            if analysis.get("excluded_count", 0) > 0:
                st.warning(
                    f"Scan universe is bounded at 100 instruments; {analysis['excluded_count']} instrument(s) were excluded from this analysis."
                )
            data = analysis["data"]
            sources = []
            if any(not cid.startswith("CRYPTO:") for cid in analysis["canonical_ids"]):
                sources.append(f"stock prices from {stock_source}")
            if any(cid.startswith("CRYPTO:") for cid in analysis["canonical_ids"]):
                sources.append("crypto prices from Binance")
            st.caption(f"Source of this analysis: {', '.join(sources)}.")
            rows = []
            for canonical_id, df in data.items():
                instrument = resolved_by_id.get(canonical_id)
                live_row = get_live_row(df)
                confirmed_row = get_confirmed_row(df)
                status = SignalGenerator.evaluate(confirmed_row, None)
                rows.append({
                    "Canonical ID": canonical_id,
                    "Asset Class": (instrument.asset_class.value if instrument is not None
                                   else canonical_id.split(":")[0]),
                    "Symbol": instrument.symbol if instrument is not None else "—",
                    "Venue": instrument.venue if instrument is not None else "—",
                    "Latest Close": round(float(live_row["close"]), 2),
                    "RSI (14)": round(float(live_row["rsi"]), 1),
                    "MACD": ("Bullish" if live_row["macd"] > live_row["macd_signal"]
                             else "Bearish"),
                    "Signal": status["label"],
                })
            if rows:
                st.dataframe(pd.DataFrame(rows), width="stretch", hide_index=True)

            from trade_tool.scanner import filter_and_rank_candidates

            candidates = filter_and_rank_candidates(data, top_n=10, use_confirmed=True)
            if candidates:
                st.subheader("🏆 Ranked Candidates (Top Setups)")
                cand_rows = []
                for idx, cand in enumerate(candidates, start=1):
                    instrument = resolved_by_id.get(cand.canonical_id)
                    parts = cand.canonical_id.split(":")
                    ac_val = instrument.asset_class.value if instrument is not None else (parts[0] if parts else "UNKNOWN")
                    venue_val = instrument.venue if instrument is not None else (parts[1] if len(parts) > 1 else "UNKNOWN")
                    reasons_str = ", ".join(cand.reasons) if cand.reasons else "—"
                    cand_rows.append({
                        "Rank": idx,
                        "Canonical ID": cand.canonical_id,
                        "Asset Class": ac_val,
                        "Symbol": cand.symbol,
                        "Venue": venue_val,
                        "Signal": cand.signal,
                        "Score": cand.composite_score,
                        "Close": round(cand.close, 2),
                        "RSI (14)": round(cand.rsi, 1),
                        "RVOL": f"{cand.rvol:.1f}x",
                        "ATR%": f"{cand.atr_pct:.1f}%",
                        "Reasons": reasons_str,
                    })
                st.dataframe(pd.DataFrame(cand_rows), width="stretch", hide_index=True)

            failures = {**analysis["resolve_errors"], **analysis["errors"]}
            if failures:
                with st.expander(
                    f"⚠️ {len(failures)} instrument(s) failed this analysis"
                ):
                    for canonical_id, msg in failures.items():
                        sanitized_msg = _sanitize_equity_message(
                            msg, twelve_data_api_key
                        )
                        st.caption(f"**{canonical_id}**: {sanitized_msg}")

            if data:
                # Chart selection is keyed by canonical ID, so duplicate
                # display symbols across venues stay unambiguous.
                chart_selection = st.selectbox(
                    "Chart (canonical ID)",
                    options=list(data.keys()),
                    format_func=lambda cid: _equity_instrument_label(
                        cid, resolved_by_id.get(cid)
                    ),
                    key="equity_chart_select",
                )
                if chart_selection:
                    chart_df = data[chart_selection]
                    chart_instrument = resolved_by_id.get(chart_selection)
                    title_symbol = (f"{chart_instrument.symbol} ({chart_instrument.venue})"
                                    if chart_instrument is not None else chart_selection)
                    fig = go.Figure()
                    fig.add_trace(go.Scatter(
                        x=chart_df.index,
                        y=chart_df["close"],
                        mode="lines",
                        name="close",
                        line=dict(color="#00bfff", width=2),
                    ))
                    fig.update_layout(
                        height=400,
                        template="plotly_dark",
                        title=(
                            f"{title_symbol} — {chart_selection} · daily close · "
                            + ("Binance" if chart_selection.startswith("CRYPTO:")
                               else stock_source)
                        ),
                        margin=dict(l=10, r=10, t=40, b=10),
                    )
                    st.plotly_chart(fig, width="stretch")
