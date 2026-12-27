"""Characterization tests for Streamlit app — imports, entrypoint, session state,
configuration sync, UI rendering paths, and export.

All streamlit, plotly, pipeline, and execution dependencies are fully mocked.
No live server, network, or exchange calls.
"""

from __future__ import annotations

import os
import re
import sys
from datetime import date, datetime, timedelta, timezone
from unittest.mock import MagicMock, patch

import pandas as pd
import pytest

from trade_tool.config import TREND_BREAKOUT
from trade_tool.reporting import ReportScope, utc_day_window


# ---------------------------------------------------------------------------
# Import and entrypoint
# ---------------------------------------------------------------------------

class TestStreamlitAppImports:
    """Verify the module and its entrypoint are importable."""

    def test_run_streamlit_app_is_callable(self):
        from trade_tool.streamlit_app import run_streamlit_app
        assert callable(run_streamlit_app)

    def test_app_reexport_works(self):
        from app import run_streamlit_app
        assert callable(run_streamlit_app)

    def test_imports_are_identical(self):
        from app import run_streamlit_app as app_fn
        from trade_tool.streamlit_app import run_streamlit_app as direct_fn
        assert app_fn is direct_fn

    def test_module_does_not_import_streamlit_at_load_time(self):
        """streamlit and plotly are lazy imports inside the function body."""
        import trade_tool.streamlit_app as sa
        assert not hasattr(sa, "st")
        assert not hasattr(sa, "go")


# ---------------------------------------------------------------------------
# Mock helpers
# ---------------------------------------------------------------------------

class _MockSessionState(dict):
    """A dict that also supports attribute access (like st.session_state)."""
    def __getattr__(self, key):
        try:
            return self[key]
        except KeyError:
            raise AttributeError(key)

    def __setattr__(self, key, value):
        self[key] = value

    def __delattr__(self, key):
        try:
            del self[key]
        except KeyError:
            raise AttributeError(key)


# Real primitive values for every StrategyConfig field the app reads.  The
# seven signal-affecting fields (Phase 2B3, issue #44) are validated by
# ScanConfigKey.from_config, so a bare MagicMock attribute (a MagicMock, not
# an int/float) would raise ValueError.
_DEFAULT_CFG_VALUES = {
    "stop_loss_pct": 2.0,
    "take_profit_pct": 5.0,
    "max_concurrent_positions": 4,
    "allocation_per_trade": 250.0,
    "enable_sentiment_filter": True,
    "sentiment_reject_threshold": 0.2,
    "initial_cash": 1000.0,
    "rsi_period": 14,
    "rsi_oversold": 35.0,
    "rsi_overbought": 70.0,
    "macd_fast": 12,
    "macd_slow": 26,
    "macd_signal": 9,
    "sma_period": 200,
}

# The seven signal-affecting fields only (Phase 2B3, issue #44).
_SIGNAL_FIELDS = {name: _DEFAULT_CFG_VALUES[name] for name in (
    "rsi_period", "rsi_oversold", "rsi_overbought",
    "macd_fast", "macd_slow", "macd_signal", "sma_period",
)}


def _make_mock_streamlit_module():
    """Build a mock streamlit module.

    ``st.columns`` results are recorded in ``st._columns_results`` as
    ``(n, (col0, col1, …))`` tuples so export tests can locate specific
    column objects.
    """
    st = MagicMock()
    st.session_state = _MockSessionState()
    st.sidebar.selectbox.side_effect = ["1h", "BTC/USDT"]
    st.sidebar.slider.return_value = 75
    st.sidebar.checkbox.return_value = False
    st.sidebar.number_input.side_effect = lambda *_a, **kw: kw.get("value", 0)
    st.sidebar.button.return_value = False

    # Main-panel equity-section controls default to inert so no action
    # (search, add, remove, analysis) fires during unrelated tests.
    st.button.return_value = False
    st.form_submit_button.return_value = False
    st.text_input.return_value = ""
    st.selectbox.return_value = None
    st.checkbox.side_effect = lambda *a, **kw: bool(kw.get("value", False))
    st.multiselect.side_effect = lambda *a, **kw: list(kw.get("default", []))

    _columns_results = []
    def _columns_fn(n, **kw):
        cols = tuple(MagicMock() for _ in range(n))
        _columns_results.append((n, cols))
        return cols
    _columns_results.clear()
    st.columns = _columns_fn
    st._columns_results = _columns_results

    _cache_data_spy = MagicMock()
    _cache_data_spy.side_effect = lambda *a, **kw: lambda fn: fn
    st.cache_data = _cache_data_spy
    st._cache_data_spy = _cache_data_spy

    return st


def _make_mock_plotly_module():
    """Build a mock plotly.graph_objects module.

    Each ``go.Figure()`` returns a distinct MagicMock so individual
    figures (primary, ADX) can be interrogated separately.
    """
    go = MagicMock()
    _figures = []
    def _figure_factory():
        fig = MagicMock()
        _figures.append(fig)
        return fig
    go.Figure.side_effect = _figure_factory
    go._figures = _figures
    return go


def _mock_df(n=20):
    """Minimal OHLCV+signals DataFrame for radar/chart tests."""
    import numpy as np
    import pandas as pd
    rng = pd.date_range("2024-01-01", periods=n, freq="1h", tz="UTC")
    close = 100.0 * (1.001 ** np.arange(n))
    return pd.DataFrame(
        {
            "open": close * 0.999, "high": close * 1.005,
            "low": close * 0.995, "close": close, "volume": 5000.0,
            "rsi": np.full(n, 50.0), "macd": np.full(n, 0.5),
            "macd_signal": np.full(n, 0.3), "macd_hist": np.full(n, 0.2),
            "sma200": np.full(n, 98.0),
            "ema_trend": np.full(n, 97.0), "adx": np.full(n, 25.0),
            "breakout_high": close * 1.01, "breakout_low": close * 0.99,
            "btc_regime": "BULL",
            "long_entry": np.full(n, False), "long_exit": np.full(n, False),
            "short_entry": np.full(n, False), "short_exit": np.full(n, False),
        },
        index=rng,
    )


def _run_with_mocks(st, go, **overrides):
    """Run run_streamlit_app and return (st, go, mocks_dict).

    Injects *st* and *go* into ``sys.modules`` so that ``import streamlit
    as st`` / ``import plotly.graph_objects as go`` resolve to the mocks.
    """
    from trade_tool.streamlit_app import run_streamlit_app

    mock_plotly = MagicMock()
    mock_plotly.graph_objects = go

    modules_patch = {
        "streamlit": st,
        "plotly": mock_plotly,
        "plotly.graph_objects": go,
    }

    saved = {}
    for name, mock_val in modules_patch.items():
        saved[name] = sys.modules.get(name)
        sys.modules[name] = mock_val

    mocks = {}

    # The equity panel reads TWELVE_DATA_API_KEY from the environment at the
    # UI composition boundary.  Default it to blank so legacy tests are
    # deterministic regardless of the developer's real environment.
    env = {"TWELVE_DATA_API_KEY": ""}
    env.update(overrides.get("env", {}))

    try:
        with patch.dict(os.environ, env, clear=False), \
             patch("trade_tool.streamlit_app.TradeExecutor") as mock_te, \
             patch("trade_tool.streamlit_app.SentimentAnalyzer") as mock_sa, \
             patch("trade_tool.streamlit_app.StrategyConfig") as mock_sc, \
             patch("trade_tool.streamlit_app.run_scan",
                   return_value=overrides.get("run_scan", ({}, {}))) as mock_rs, \
             patch("trade_tool.streamlit_app.gather_sentiment",
                   return_value=overrides.get(
                       "gather_sentiment",
                       ({}, {"value": 50, "classification": "Neutral"}),
                   )) as mock_gs, \
             patch("trade_tool.streamlit_app.evaluate_and_trade_all") as mock_eta, \
             patch("trade_tool.streamlit_app.print_radar_summary") as mock_prs, \
             patch("trade_tool.streamlit_app.generate_report",
                   return_value=overrides.get("report", [])) as mock_gr, \
             patch("trade_tool.streamlit_app.eod_report_to_markdown",
                   return_value="# report") as mock_md, \
             patch("trade_tool.streamlit_app.eod_report_to_csv",
                   return_value="csv") as mock_csv, \
             patch("trade_tool.streamlit_app.time.sleep") as mock_sleep, \
             patch("trade_tool.streamlit_app.build_application_market_data_service",
                   return_value=overrides.get("equity_service", MagicMock())) as mock_builder, \
             patch("trade_tool.streamlit_app.run_instrument_scan",
                   return_value=overrides.get("run_instrument_scan", ({}, {}))) as mock_ris:

            # Each StrategyConfig() call yields a fresh instance with real
            # primitive values.  The session cfg (first instance) is
            # ``mocks["cfg"]``; ScanConfigKey.to_config() inside the cached
            # scan constructs its own instance, mirroring production where
            # the scan config is derived from the immutable cache key.
            cfg_values = dict(_DEFAULT_CFG_VALUES)
            cfg_values.update(overrides.get("cfg_overrides", {}))
            cfg_instances = []

            def _new_cfg():
                fresh = MagicMock()
                for name, value in cfg_values.items():
                    setattr(fresh, name, value)
                cfg_instances.append(fresh)
                return fresh

            mock_sc.side_effect = _new_cfg

            main_executor = MagicMock()
            main_executor.portfolio.active_positions = {}
            main_executor.portfolio.cash = 1000.0
            main_executor.portfolio.total_value.return_value = 1000.0
            main_executor.trade_log = []
            main_executor.portfolio.side_of.return_value = None
            mock_te.return_value = main_executor

            run_streamlit_app()

            mocks["TradeExecutor"] = mock_te
            mocks["SentimentAnalyzer"] = mock_sa
            mocks["StrategyConfig"] = mock_sc
            mocks["run_scan"] = mock_rs
            mocks["gather_sentiment"] = mock_gs
            mocks["evaluate_and_trade_all"] = mock_eta
            mocks["print_radar_summary"] = mock_prs
            mocks["generate_report"] = mock_gr
            mocks["eod_report_to_markdown"] = mock_md
            mocks["eod_report_to_csv"] = mock_csv
            mocks["sleep"] = mock_sleep
            mocks["cfg"] = cfg_instances[0]
            mocks["main_executor"] = main_executor
            mocks["build_application_market_data_service"] = mock_builder
            mocks["run_instrument_scan"] = mock_ris

    finally:
        for name in modules_patch:
            if saved[name] is not None:
                sys.modules[name] = saved[name]
            else:
                sys.modules.pop(name, None)

    return st, go, mocks


# ---------------------------------------------------------------------------
# Session state and configuration
# ---------------------------------------------------------------------------

class TestSessionStateAndConfigSync:
    """Characterize session_state initialization and config sync."""

    def test_executor_initialized_on_first_run(self):
        """TradeExecutor called once with cfg, storage_path, live=False."""
        st = _make_mock_streamlit_module()
        go = _make_mock_plotly_module()

        st, go, mocks = _run_with_mocks(st, go)

        mocks["TradeExecutor"].assert_called_once()
        pos_args = mocks["TradeExecutor"].call_args[0]
        assert pos_args[0] is mocks["cfg"]
        kw_args = mocks["TradeExecutor"].call_args[1]
        assert kw_args["live"] is False
        from trade_tool.config import STORAGE_PATH
        assert kw_args["storage_path"] == STORAGE_PATH
        assert "executor" in st.session_state
        assert st.session_state["executor"] is mocks["main_executor"]

    def test_executor_reused_from_session_state(self):
        """Existing executor → TradeExecutor NOT called."""
        existing_executor = MagicMock()
        existing_executor.portfolio.active_positions = {}
        existing_executor.portfolio.cash = 1000.0
        existing_executor.portfolio.total_value.return_value = 1000.0
        existing_executor.trade_log = []
        existing_executor.portfolio.side_of.return_value = None
        existing_executor.cfg = MagicMock()
        existing_analyzer = MagicMock()

        st = _make_mock_streamlit_module()
        st.session_state["executor"] = existing_executor
        st.session_state["sentiment_analyzer"] = existing_analyzer
        go = _make_mock_plotly_module()

        st, go, mocks = _run_with_mocks(st, go)
        mocks["TradeExecutor"].assert_not_called()
        assert st.session_state["executor"] is existing_executor

    def test_analyzer_initialized_on_first_run(self):
        """SentimentAnalyzer called once with exact cfg; stored in session_state."""
        st = _make_mock_streamlit_module()
        go = _make_mock_plotly_module()

        st, go, mocks = _run_with_mocks(st, go)

        mocks["SentimentAnalyzer"].assert_called_once()
        assert mocks["SentimentAnalyzer"].call_args[0][0] is mocks["cfg"]
        assert "sentiment_analyzer" in st.session_state
        assert st.session_state["sentiment_analyzer"] is mocks["SentimentAnalyzer"].return_value

    def test_analyzer_reused_and_cfg_synced(self):
        """Existing analyzer reused; analyzer.cfg synced to current cfg."""
        existing_executor = MagicMock()
        existing_executor.portfolio.active_positions = {}
        existing_executor.portfolio.cash = 1000.0
        existing_executor.portfolio.total_value.return_value = 1000.0
        existing_executor.trade_log = []
        existing_executor.portfolio.side_of.return_value = None
        existing_executor.cfg = MagicMock()
        existing_analyzer = MagicMock()

        st = _make_mock_streamlit_module()
        st.session_state["executor"] = existing_executor
        st.session_state["sentiment_analyzer"] = existing_analyzer
        go = _make_mock_plotly_module()

        st, go, mocks = _run_with_mocks(st, go)

        mocks["SentimentAnalyzer"].assert_not_called()
        assert st.session_state["sentiment_analyzer"] is existing_analyzer
        assert existing_analyzer.cfg is mocks["cfg"]

    def test_cfg_values_synced_to_executor(self):
        """All 6 sidebar→executor.cfg values are copied."""
        existing_executor = MagicMock()
        existing_executor.portfolio.active_positions = {}
        existing_executor.portfolio.cash = 1000.0
        existing_executor.portfolio.total_value.return_value = 1000.0
        existing_executor.trade_log = []
        existing_executor.portfolio.side_of.return_value = None
        existing_executor.cfg = MagicMock()
        existing_analyzer = MagicMock()

        st = _make_mock_streamlit_module()
        st.sidebar.number_input.side_effect = [2.5, 6.0, 3, 300.0, 1.0, 2.0, 2.0, 3.0, 6.0, 100.0, 100.0]
        st.sidebar.slider.return_value = 0.35
        st.sidebar.checkbox.side_effect = [False, True]
        st.session_state["executor"] = existing_executor
        st.session_state["sentiment_analyzer"] = existing_analyzer
        go = _make_mock_plotly_module()

        st, go, mocks = _run_with_mocks(st, go)

        ecfg = existing_executor.cfg
        assert ecfg.stop_loss_pct == 2.5
        assert ecfg.take_profit_pct == 6.0
        assert ecfg.max_concurrent_positions == 3
        assert ecfg.allocation_per_trade == 300.0
        assert ecfg.enable_sentiment_filter is True
        assert ecfg.sentiment_reject_threshold == 0.35

    def test_reset_button_triggers_reset(self):
        """Reset branch: pre-seeded executor, st.rerun→SystemExit,
        one TradeExecutor call, executor popped, success text."""
        from trade_tool.streamlit_app import run_streamlit_app

        st = _make_mock_streamlit_module()
        st.sidebar.button.return_value = True
        st.rerun = MagicMock(side_effect=SystemExit(0))

        # Pre-seed executor so the normal init is skipped
        sentinel = MagicMock()
        st.session_state["executor"] = sentinel

        go = _make_mock_plotly_module()

        reset_ex = MagicMock()
        reset_ex.reset = MagicMock()

        mock_plotly = MagicMock()
        mock_plotly.graph_objects = go

        old = {k: sys.modules.get(k)
               for k in ("streamlit", "plotly", "plotly.graph_objects")}
        sys.modules["streamlit"] = st
        sys.modules["plotly"] = mock_plotly
        sys.modules["plotly.graph_objects"] = go

        try:
            with patch("trade_tool.streamlit_app.TradeExecutor",
                       return_value=reset_ex) as mock_te, \
                 patch("trade_tool.streamlit_app.SentimentAnalyzer"), \
                 patch("trade_tool.streamlit_app.StrategyConfig"), \
                 patch("trade_tool.streamlit_app.run_scan", return_value=({}, {})), \
                 patch("trade_tool.streamlit_app.gather_sentiment",
                       return_value=({}, {"value": 50, "classification": "Neutral"})), \
                 patch("trade_tool.streamlit_app.evaluate_and_trade_all"), \
                 patch("trade_tool.streamlit_app.print_radar_summary"), \
                 patch("trade_tool.streamlit_app.generate_report", return_value=[]), \
                 patch("trade_tool.streamlit_app.eod_report_to_markdown", return_value="# r"), \
                 patch("trade_tool.streamlit_app.eod_report_to_csv", return_value="csv"), \
                 patch("trade_tool.streamlit_app.time.sleep"):
                with pytest.raises(SystemExit):
                    run_streamlit_app()
        finally:
            for k, v in old.items():
                if v is not None:
                    sys.modules[k] = v
                else:
                    sys.modules.pop(k, None)

        from trade_tool.config import STORAGE_PATH

        # Exactly one TradeExecutor call — inside the reset branch
        mock_te.assert_called_once()
        assert mock_te.call_args[0][0] is not None            # cfg positional
        assert mock_te.call_args[1]["live"] is False
        assert mock_te.call_args[1]["storage_path"] == STORAGE_PATH

        reset_ex.reset.assert_called_once()
        assert "executor" not in st.session_state
        st.sidebar.success.assert_called_once_with(
            "Portfolio reset. Reloading...")
        st.rerun.assert_called_once()


# ---------------------------------------------------------------------------
# Pipeline orchestration
# ---------------------------------------------------------------------------

class TestPipelineCalls:
    """Characterize that the Streamlit app drives the pipeline correctly."""

    def test_cached_scan_delegates_to_run_scan(self):
        st = _make_mock_streamlit_module()
        go = _make_mock_plotly_module()
        df = _mock_df()

        st, go, mocks = _run_with_mocks(
            st, go, run_scan=({"BTC/USDT": df}, {}))

        cd_spy = st._cache_data_spy
        cd_spy.assert_called_once()
        assert cd_spy.call_args[1]["ttl"] == 55
        from trade_tool.config import WATCHLIST
        assert cd_spy.call_args[1]["show_spinner"] == (
            f"Scanning {len(WATCHLIST)} symbols...")

        mock_rs = mocks["run_scan"]
        mock_rs.assert_called_once()
        args = mock_rs.call_args[0]
        assert args[0] == list(WATCHLIST)
        assert args[1] == "1h"
        from trade_tool.config import CRYPTO_DEFAULT_LIMIT
        assert args[2] == CRYPTO_DEFAULT_LIMIT  # 1H strategy needs 800+ closed BTC candles
        # The config passed to run_scan is derived from the hashed immutable
        # key (Phase 2B3, issue #44): a fresh instance carrying exactly the
        # seven signal-affecting fields of the sidebar cfg — never the live
        # mutable cfg itself.
        scan_cfg = args[3]
        assert scan_cfg is not mocks["cfg"]
        cfg = mocks["cfg"]
        assert scan_cfg.rsi_period == cfg.rsi_period
        assert scan_cfg.rsi_oversold == cfg.rsi_oversold
        assert scan_cfg.rsi_overbought == cfg.rsi_overbought
        assert scan_cfg.macd_fast == cfg.macd_fast
        assert scan_cfg.macd_slow == cfg.macd_slow
        assert scan_cfg.macd_signal == cfg.macd_signal
        assert scan_cfg.sma_period == cfg.sma_period

    def test_gather_sentiment_receives_data_keys_and_analyzer(self):
        st = _make_mock_streamlit_module()
        go = _make_mock_plotly_module()
        df = _mock_df()

        st, go, mocks = _run_with_mocks(
            st, go, run_scan=({"BTC/USDT": df}, {}))

        mocks["gather_sentiment"].assert_called_once()
        args = mocks["gather_sentiment"].call_args[0]
        assert args[0] == ["BTC/USDT"]
        assert args[1] is st.session_state["sentiment_analyzer"]

    def test_evaluate_and_trade_all_receives_data_executor_sentiment(self):
        st = _make_mock_streamlit_module()
        go = _make_mock_plotly_module()
        df = _mock_df()

        st, go, mocks = _run_with_mocks(
            st, go,
            run_scan=({"BTC/USDT": df}, {}),
            gather_sentiment=(
                {"BTC/USDT": {"sentiment_score": 0.3}},
                {"value": 50, "classification": "Neutral"},
            ),
        )

        mocks["evaluate_and_trade_all"].assert_called_once()
        args = mocks["evaluate_and_trade_all"].call_args[0]
        assert "BTC/USDT" in args[0]
        assert args[1] is st.session_state["executor"]
        assert args[2] == {"BTC/USDT": {"sentiment_score": 0.3}}

    def test_print_radar_summary_receives_all_args(self):
        st = _make_mock_streamlit_module()
        go = _make_mock_plotly_module()
        df = _mock_df()

        st, go, mocks = _run_with_mocks(
            st, go,
            run_scan=({"BTC/USDT": df}, {"ETH/USDT": "timeout"}),
            gather_sentiment=(
                {"BTC/USDT": {}},
                {"value": 25, "classification": "Fear"},
            ),
        )

        mocks["print_radar_summary"].assert_called_once()
        args = mocks["print_radar_summary"].call_args[0]
        assert "BTC/USDT" in args[0]
        assert args[1] == {"ETH/USDT": "timeout"}
        assert args[2] is st.session_state["executor"]
        assert args[3] == {"BTC/USDT": {}}
        assert args[4] == {"value": 25, "classification": "Fear"}


# ---------------------------------------------------------------------------
# Error and empty-data paths
# ---------------------------------------------------------------------------

class TestStreamlitErrorPaths:
    """Characterize behavior when data is missing or errors occur."""

    def test_no_data_exact_error_and_captions_and_stop(self):
        st = _make_mock_streamlit_module()
        st.stop = MagicMock(side_effect=SystemExit(0))
        go = _make_mock_plotly_module()

        error_symbols = {"ETH/USDT": "network timeout",
                         "SOL/USDT": "bad symbol"}

        with pytest.raises(SystemExit):
            _run_with_mocks(st, go, run_scan=({}, error_symbols))

        st.error.assert_called_once()
        assert st.error.call_args[0][0] == (
            "Could not load market data for any symbol. "
            "Check your network connection and try again."
        )

        caption_texts = [c[0][0] for c in st.caption.call_args_list]
        assert "ETH/USDT: network timeout" in caption_texts
        assert "SOL/USDT: bad symbol" in caption_texts
        assert st.caption.call_count >= len(error_symbols)

        st.stop.assert_called_once()

    def test_errors_show_in_expander(self):
        st = _make_mock_streamlit_module()
        go = _make_mock_plotly_module()
        df = _mock_df()

        _run_with_mocks(
            st, go,
            run_scan=({"BTC/USDT": df}, {"ETH/USDT": "network timeout"}))
        st.expander.assert_called()

    def test_chart_symbol_not_in_data_shows_warning(self):
        st = _make_mock_streamlit_module()
        st.sidebar.selectbox.side_effect = ["1h", "ETH/USDT"]
        go = _make_mock_plotly_module()
        df = _mock_df()

        _run_with_mocks(st, go, run_scan=({"BTC/USDT": df}, {}))
        st.warning.assert_called()


# ---------------------------------------------------------------------------
# Plotly rendering (chart paths)
# ---------------------------------------------------------------------------

class TestPlotlyRendering:
    """Characterize Plotly chart creation when data is available."""

    def _run_chart(self):
        st = _make_mock_streamlit_module()
        go = _make_mock_plotly_module()
        df = _mock_df()
        return _run_with_mocks(
            st, go,
            run_scan=({"BTC/USDT": df}, {}),
            gather_sentiment=({"BTC/USDT": {}},
                              {"value": 50, "classification": "Neutral"}),
        )

    def test_price_and_adx_figures_rendered(self):
        st, go, mocks = self._run_chart()
        assert go.Figure.call_count == 2
        assert [call.args[0] for call in st.plotly_chart.call_args_list] == go._figures

    def test_primary_figure_draws_the_phase1_entry_levels(self):
        st, go, mocks = self._run_chart()
        go.Candlestick.assert_called()
        names = [call.kwargs["name"] for call in go.Scatter.call_args_list]
        assert names == ["EMA 200", "20-candle high", "20-candle low",
                         "LONG ENTRY", "LONG EXIT", "SHORT ENTRY", "SHORT EXIT", "ADX"]

    def test_adx_figure_marks_the_entry_threshold(self):
        st, go, mocks = self._run_chart()
        go._figures[1].add_hline.assert_called_once()
        assert go._figures[1].add_hline.call_args.kwargs["y"] == TREND_BREAKOUT.adx_threshold

    @pytest.mark.parametrize("regime,hint", [
        ("BULL", "only LONG breakouts can open"),
        ("BEAR", "only SHORT breakouts can open"),
        ("NEUTRAL", "no new positions"),
    ])
    def test_radar_shows_what_the_strategy_looks_at(self, regime, hint):
        st = _make_mock_streamlit_module()
        df = _mock_df().assign(close=0.32123, breakout_high=0.33456, breakout_low=0.31234, btc_regime=regime)
        _run_with_mocks(st, _make_mock_plotly_module(), run_scan=({"BTC/USDT": df}, {"ETH/USDT": "timeout"}))

        radar = st.dataframe.call_args_list[0].args[0].set_index("Symbol")
        assert not {"RSI(14)", "MACD"} & set(radar.columns)
        shown = radar.loc["BTC/USDT", ["Price", "ADX(14)", "20-Candle High", "20-Candle Low"]]
        assert shown.tolist() == [0.3212, 25.0, 0.3346, 0.3123]   # sub-dollar coins keep 4 decimals
        assert radar.loc["ETH/USDT", "Signal"] == "FETCH ERROR"
        assert any(f"{regime} — {hint}" in str(call.args[0]) for call in st.markdown.call_args_list)

    def test_auto_refresh_triggers_sleep_and_rerun(self):
        st = _make_mock_streamlit_module()
        st.sidebar.checkbox.side_effect = [True, True]
        go = _make_mock_plotly_module()
        df = _mock_df()

        st, go, mocks = _run_with_mocks(
            st, go,
            run_scan=({"BTC/USDT": df}, {}),
            gather_sentiment=({"BTC/USDT": {}},
                              {"value": 50, "classification": "Neutral"}),
        )

        mocks["sleep"].assert_called_once_with(60)
        st.rerun.assert_called_once()


# ---------------------------------------------------------------------------
# Report rendering paths
# ---------------------------------------------------------------------------

class TestReportRendering:
    """Characterize the scope-aware report rendering in Streamlit (Phase 2B4,
    issue #49)."""

    REPORT_ENTRY = {
        "position_id": 1, "symbol": "BTC/USDT", "side": "LONG",
        "entry_time": "2024-01-01T00:00:00+00:00",
        "exit_time": "2024-01-02T00:00:00+00:00",
        "entry_price": 50000.0, "exit_price": 55000.0,
        "pnl_pct": 10.0, "reason": "TAKE_PROFIT",
        "analysis": "Take profit hit.",
    }

    def _run(self, st, go, **overrides):
        df = _mock_df()
        kwargs = {
            "run_scan": ({"BTC/USDT": df}, {}),
            "gather_sentiment": ({"BTC/USDT": {}},
                                 {"value": 50, "classification": "Neutral"}),
        }
        kwargs.update(overrides)
        return _run_with_mocks(st, go, **kwargs)

    def test_empty_report_shows_info(self):
        st = _make_mock_streamlit_module()
        go = _make_mock_plotly_module()

        st, go, mocks = self._run(st, go, report=[])
        st.info.assert_called()

    def test_export_buttons_exact_args(self):
        """Default scope (Today (UTC)) drives markdown/CSV and file names."""
        st = _make_mock_streamlit_module()
        go = _make_mock_plotly_module()

        st, go, mocks = self._run(st, go, report=[self.REPORT_ENTRY])

        # Export section reached
        st.subheader.assert_any_call("Export")

        # The default scope drives generate_report with UTC_DAY semantics.
        mocks["generate_report"].assert_called_once()
        gr_args = mocks["generate_report"].call_args[0]
        assert gr_args[0] is st.session_state["executor"].trade_log
        assert "BTC/USDT" in gr_args[1]
        assert gr_args[2] is not None
        gr_kw = mocks["generate_report"].call_args[1]
        assert gr_kw["scope"] is ReportScope.UTC_DAY

        # Underlying formatters called with the same scoped rows.
        mocks["eod_report_to_markdown"].assert_called_once()
        md_args = mocks["eod_report_to_markdown"].call_args[0]
        assert md_args[0] == [self.REPORT_ENTRY]
        assert md_args[1] is st.session_state["executor"].portfolio
        assert isinstance(md_args[2], dict)

        mocks["eod_report_to_csv"].assert_called_once()
        csv_args, csv_scope_kw = mocks["eod_report_to_csv"].call_args
        assert csv_args == ([self.REPORT_ENTRY],)
        assert csv_scope_kw["scope"] is ReportScope.UTC_DAY
        md_scope_kw = mocks["eod_report_to_markdown"].call_args[1]
        assert csv_scope_kw == md_scope_kw

        # Export is the LAST st.columns(2) call
        two_col_results = [cols for n, cols in st._columns_results if n == 2]
        md_col, csv_col = two_col_results[-1]

        md_col.download_button.assert_called_once()
        md_args, md_kw = md_col.download_button.call_args
        assert md_args[0] == "⬇️ Export Report (Markdown)"
        assert md_kw["data"] == "# report"
        assert md_kw["mime"] == "text/markdown"
        assert md_kw["width"] == "stretch"
        assert re.match(r"^report_utc_day_\d{8}_\d{4}\.md$", md_kw["file_name"])

        csv_col.download_button.assert_called_once()
        csv_args, csv_kw = csv_col.download_button.call_args
        assert csv_args[0] == "⬇️ Export Report (CSV)"
        assert csv_kw["data"] == "csv"
        assert csv_kw["mime"] == "text/csv"
        assert csv_kw["width"] == "stretch"
        assert re.match(r"^report_utc_day_\d{8}_\d{4}\.csv$", csv_kw["file_name"])


# ---------------------------------------------------------------------------
# Report-scope selector, session start, and date-range controls (Phase 2B4)
# ---------------------------------------------------------------------------

_FIXED_NOW = datetime(2024, 6, 15, 12, 30, tzinfo=timezone.utc)


class _FrozenClock:
    """Deterministic ``datetime.now`` for the report window/as-of math."""

    combine = staticmethod(datetime.combine)

    def __init__(self):
        self._n = 0

    def now(self, tz=None):
        self._n += 1
        return _FIXED_NOW + timedelta(seconds=self._n)


def _set_report_scope(st, label):
    """Make only the report-scope selectbox return *label*; equity
    selectboxes keep returning None."""
    st.selectbox.side_effect = lambda *a, **kw: (
        label if kw.get("key") == "report_scope" else None
    )


class TestReportScopeSelector:
    """Scope selector default, options, and per-scope generate_report calls."""

    def _run(self, st, go, **overrides):
        df = _mock_df()
        kwargs = {
            "run_scan": ({"BTC/USDT": df}, {}),
            "gather_sentiment": ({"BTC/USDT": {}},
                                 {"value": 50, "classification": "Neutral"}),
        }
        kwargs.update(overrides)
        with patch("trade_tool.streamlit_app.datetime", _FrozenClock()):
            return _run_with_mocks(st, go, **kwargs)

    def test_selector_options_and_default(self):
        """Options in issue order, 'Today (UTC)' default (index 1)."""
        st = _make_mock_streamlit_module()
        go = _make_mock_plotly_module()

        st, go, mocks = self._run(st, go)

        calls = [c for c in st.selectbox.call_args_list
                 if c[1].get("key") == "report_scope"]
        assert len(calls) == 1
        assert calls[0][1]["options"] == [
            "This session", "Today (UTC)", "Date range", "Full history"]
        assert calls[0][1]["index"] == 1

        # No user selection (mock returns None) → default "Today (UTC)".
        gr_kw = mocks["generate_report"].call_args[1]
        assert gr_kw["scope"] is ReportScope.UTC_DAY
        assert gr_kw["day"] == _FIXED_NOW.date()

    def test_today_utc_maps_to_utc_day_scope_with_window(self):
        st = _make_mock_streamlit_module()
        go = _make_mock_plotly_module()
        _set_report_scope(st, "Today (UTC)")

        st, go, mocks = self._run(st, go, report=[TestReportRendering.REPORT_ENTRY])

        gr_kw = mocks["generate_report"].call_args[1]
        assert gr_kw["scope"] is ReportScope.UTC_DAY
        assert gr_kw["day"] == _FIXED_NOW.date()

        md_kw = mocks["eod_report_to_markdown"].call_args[1]
        assert md_kw["scope"] is ReportScope.UTC_DAY
        exp_start, exp_end = utc_day_window(_FIXED_NOW.date())
        assert md_kw["start"] == exp_start
        assert md_kw["end"] == exp_end

        # On-screen caption states the scope and UTC window.
        captions = [c[0][0] for c in st.caption.call_args_list]
        assert any(
            f"[{exp_start.isoformat()}, {exp_end.isoformat()}) UTC (half-open)"
            in c for c in captions)

    def test_this_session_maps_to_session_scope(self):
        st = _make_mock_streamlit_module()
        go = _make_mock_plotly_module()
        _set_report_scope(st, "This session")

        st, go, mocks = self._run(st, go)

        gr_kw = mocks["generate_report"].call_args[1]
        assert gr_kw["scope"] is ReportScope.SESSION
        session_start = st.session_state["report_session_started_at"]
        assert gr_kw["start"] == session_start
        assert gr_kw["start"] > _FIXED_NOW
        assert gr_kw["end"] > gr_kw["start"]

    def test_full_history_maps_to_full_history_scope(self):
        st = _make_mock_streamlit_module()
        go = _make_mock_plotly_module()
        _set_report_scope(st, "Full history")

        st, go, mocks = self._run(st, go)

        gr_kw = mocks["generate_report"].call_args[1]
        assert gr_kw["scope"] is ReportScope.FULL_HISTORY
        assert "start" not in gr_kw and "end" not in gr_kw and "day" not in gr_kw

    def test_date_range_maps_to_date_range_scope(self):
        st = _make_mock_streamlit_module()
        go = _make_mock_plotly_module()
        _set_report_scope(st, "Date range")
        st.date_input.side_effect = lambda *a, **kw: {
            "report_range_start": date(2024, 6, 14),
            "report_range_end": date(2024, 6, 15),
        }[kw.get("key")]

        st, go, mocks = self._run(st, go)

        gr_kw = mocks["generate_report"].call_args[1]
        assert gr_kw["scope"] is ReportScope.DATE_RANGE
        assert gr_kw["start"] == datetime(2024, 6, 14, 0, 0, tzinfo=timezone.utc)
        assert gr_kw["end"] == datetime(2024, 6, 16, 0, 0, tzinfo=timezone.utc)

    def test_date_controls_render_only_for_range_scope(self):
        st = _make_mock_streamlit_module()
        go = _make_mock_plotly_module()
        _set_report_scope(st, "Today (UTC)")

        st, go, mocks = self._run(st, go)
        assert not st.date_input.called

    def test_inverted_range_shows_user_error_without_crashing(self):
        st = _make_mock_streamlit_module()
        go = _make_mock_plotly_module()
        _set_report_scope(st, "Date range")
        st.date_input.side_effect = lambda *a, **kw: {
            "report_range_start": date(2024, 6, 16),
            "report_range_end": date(2024, 6, 15),
        }[kw.get("key")]

        st, go, mocks = self._run(st, go)

        error_texts = [c[0][0] for c in st.error.call_args_list]
        assert any("Invalid date range" in t for t in error_texts)
        mocks["generate_report"].assert_not_called()

    def test_report_session_started_at_stable_across_reruns(self):
        """report_session_started_at is timezone-aware UTC and set exactly
        once per Streamlit session; normal reruns never reset it."""
        st = _make_mock_streamlit_module()
        go = _make_mock_plotly_module()

        with patch("trade_tool.streamlit_app.datetime", _FrozenClock()):
            _run_with_mocks(st, go,
                            run_scan=({"BTC/USDT": _mock_df()}, {}),
                            gather_sentiment=({"BTC/USDT": {}},
                                              {"value": 50, "classification": "Neutral"}))
            first = st.session_state["report_session_started_at"]
            assert first.tzinfo is not None and first.utcoffset() is not None

            # Fresh widget side effects for the rerun (the first run
            # consumed the sidebar selectbox list).
            st.sidebar.selectbox.side_effect = ["1h", "BTC/USDT"]
            _run_with_mocks(st, go,
                            run_scan=({"BTC/USDT": _mock_df()}, {}),
                            gather_sentiment=({"BTC/USDT": {}},
                                              {"value": 50, "classification": "Neutral"}))
            second = st.session_state["report_session_started_at"]
            assert second is first

    def test_on_screen_markdown_and_csv_share_the_same_scope(self):
        """The on-screen rows, Markdown, and CSV all come from the same
        scoped report list."""
        st = _make_mock_streamlit_module()
        go = _make_mock_plotly_module()
        _set_report_scope(st, "Today (UTC)")

        st, go, mocks = self._run(st, go, report=[TestReportRendering.REPORT_ENTRY])

        # On-screen rendering shows the same position row.
        body_marks = [c[0][0] for c in st.markdown.call_args_list
                      if isinstance(c[0][0], str)]
        assert any("Position #1" in t and "BTC/USDT" in t for t in body_marks)

        # Markdown and CSV receive the identical scoped rows.
        md_mock = mocks["eod_report_to_markdown"]
        md_mock.assert_called_once()
        md_args = md_mock.call_args[0]
        assert md_args[0] == [TestReportRendering.REPORT_ENTRY]
        assert md_args[1] is st.session_state["executor"].portfolio
        assert md_args[3] is mocks["cfg"]
        assert md_mock.call_args[1]["scope"] is ReportScope.UTC_DAY
        csv_mock = mocks["eod_report_to_csv"]
        csv_mock.assert_called_once()
        assert csv_mock.call_args[0] == ([TestReportRendering.REPORT_ENTRY],)
        assert csv_mock.call_args[1] == md_mock.call_args[1]


# ---------------------------------------------------------------------------
# Phase 2A3D — MarketDataService wiring
# ---------------------------------------------------------------------------


class TestStreamlitServiceWiring:
    """Verify Streamlit passes MarketDataService to run_scan."""

    def test_run_scan_receives_service_kwarg(self):
        st = _make_mock_streamlit_module()
        go = _make_mock_plotly_module()
        df = _mock_df()

        # Add cache_resource mock — returns a sentinel service
        sentinel_service = MagicMock()
        st.cache_resource = MagicMock(
            side_effect=lambda fn: lambda: sentinel_service,
        )

        st, go, mocks = _run_with_mocks(
            st, go, run_scan=({"BTC/USDT": df}, {}),
        )

        mock_rs = mocks["run_scan"]
        call_kwargs = mock_rs.call_args[1]
        assert "service" in call_kwargs
        assert call_kwargs["service"] is sentinel_service

    def test_service_passed_through_scan_to_run_scan(self):
        """run_scan receives the service returned by cache_resource."""
        st = _make_mock_streamlit_module()
        go = _make_mock_plotly_module()
        df = _mock_df()

        sentinel = object()
        st.cache_resource = MagicMock(
            side_effect=lambda fn: lambda: sentinel,
        )

        st, go, mocks = _run_with_mocks(
            st, go, run_scan=({"BTC/USDT": df}, {}),
        )

        assert mocks["run_scan"].call_args[1]["service"] is sentinel


# ---------------------------------------------------------------------------
# Phase 2B3 — signal-aware scan cache key (issue #44)
# ---------------------------------------------------------------------------

class _RecordingCacheData:
    """Minimal st.cache_data stand-in for scan-cache keying tests.

    Mirrors Streamlit's underscore-exclusion rule: only the non-underscore
    parameters of the wrapped function enter the cache key, and an exact key
    match returns the cached value without re-running the function body.
    Records every invocation (full args plus the hashed name/value pairs).
    """

    def __init__(self):
        self._results = {}
        self.calls = []

    def __call__(self, *dargs, **dkw):
        def decorator(fn):
            param_names = fn.__code__.co_varnames[:fn.__code__.co_argcount]

            def wrapper(*args, **kwargs):
                hashed = [
                    (name, value) for name, value in zip(param_names, args)
                    if not name.startswith("_")
                ]
                hashed += [
                    (name, kwargs[name]) for name in sorted(kwargs)
                    if not name.startswith("_")
                ]
                key = repr(hashed)
                entry = {"args": args, "kwargs": kwargs,
                         "hashed": hashed, "cache_hit": key in self._results}
                if not entry["cache_hit"]:
                    self._results[key] = fn(*args, **kwargs)
                entry["result"] = self._results[key]
                self.calls.append(entry)
                return self._results[key]

            return wrapper
        return decorator


class TestScanConfigKey:
    """ScanConfigKey determinism, hashability, and validation."""

    @staticmethod
    def _cfg(**overrides):
        from trade_tool.config import StrategyConfig
        cfg = StrategyConfig()
        for name, value in overrides.items():
            setattr(cfg, name, value)
        return cfg

    def test_equal_values_produce_equal_hashable_keys(self):
        from trade_tool.config import StrategyConfig
        from trade_tool.streamlit_app import ScanConfigKey

        k1 = ScanConfigKey.from_config(StrategyConfig())
        k2 = ScanConfigKey.from_config(StrategyConfig())
        assert k1 == k2
        assert hash(k1) == hash(k2)
        assert {k1: "hit"}[k2] == "hit"
        # Direct construction matches the config-derived default key.
        assert k1 == ScanConfigKey(**_SIGNAL_FIELDS)

    @pytest.mark.parametrize(
        "field,value",
        [("rsi_period", 15), ("rsi_oversold", 36.0),
         ("rsi_overbought", 71.0), ("macd_fast", 13), ("macd_slow", 27),
         ("macd_signal", 10), ("sma_period", 199)],
    )
    def test_each_signal_field_changes_key(self, field, value):
        from trade_tool.streamlit_app import ScanConfigKey
        base = ScanConfigKey.from_config(self._cfg())
        changed = ScanConfigKey.from_config(self._cfg(**{field: value}))
        assert changed != base
        assert hash(changed) != hash(base)

    @pytest.mark.parametrize(
        "field,value",
        [("stop_loss_pct", 3.0), ("take_profit_pct", 6.0),
         ("initial_cash", 5000.0), ("max_concurrent_positions", 2),
         ("allocation_per_trade", 100.0), ("enable_sentiment_filter", False),
         ("sentiment_reject_threshold", 0.9), ("sentiment_fng_weight", 0.9),
         ("sentiment_news_weight", 0.9)],
    )
    def test_risk_and_sentiment_fields_do_not_change_key(self, field, value):
        from trade_tool.streamlit_app import ScanConfigKey
        base = ScanConfigKey.from_config(self._cfg())
        changed = ScanConfigKey.from_config(self._cfg(**{field: value}))
        assert changed == base
        assert hash(changed) == hash(base)

    @pytest.mark.parametrize(
        "overrides",
        [{"rsi_period": 14.5}, {"rsi_period": "14"}, {"rsi_period": True},
         {"rsi_period": None}, {"macd_fast": 12.0}, {"macd_signal": 9.5},
         {"sma_period": "200"}, {"macd_slow": False},
         {"rsi_oversold": 35}, {"rsi_oversold": "35"},
         {"rsi_oversold": True}, {"rsi_oversold": float("nan")},
         {"rsi_oversold": float("inf")}, {"rsi_overbought": float("nan")},
         {"rsi_overbought": float("-inf")}],
    )
    def test_malformed_values_raise_value_error(self, overrides):
        from trade_tool.streamlit_app import ScanConfigKey
        with pytest.raises(ValueError):
            ScanConfigKey.from_config(self._cfg(**overrides))

    def test_to_config_carries_exactly_the_signal_fields(self):
        from trade_tool.config import StrategyConfig
        from trade_tool.streamlit_app import ScanConfigKey

        key = ScanConfigKey(rsi_period=17, rsi_oversold=32.5,
                            rsi_overbought=74.0, macd_fast=11,
                            macd_slow=24, macd_signal=8, sma_period=150)
        cfg = key.to_config()
        assert isinstance(cfg, StrategyConfig)
        for name, value in vars(key).items():
            assert getattr(cfg, name) == value
        # Non-signal fields stay at defaults: the key carries no risk,
        # execution, or sentiment values into the cached scan.
        defaults = StrategyConfig()
        for name in ("stop_loss_pct", "take_profit_pct", "initial_cash",
                     "max_concurrent_positions", "allocation_per_trade",
                     "enable_sentiment_filter", "sentiment_reject_threshold",
                     "sentiment_fng_weight", "sentiment_news_weight"):
            assert getattr(cfg, name) == getattr(defaults, name)
        # A fresh config on every call.
        assert key.to_config() is not cfg

    def test_from_config_to_config_round_trip(self):
        from trade_tool.streamlit_app import ScanConfigKey
        cfg = self._cfg(rsi_period=16, rsi_oversold=30.0,
                        rsi_overbought=65.0, macd_fast=10, macd_slow=22,
                        macd_signal=7, sma_period=100)
        key = ScanConfigKey.from_config(cfg)
        assert ScanConfigKey.from_config(key.to_config()) == key


class TestScanCacheKeying:
    """The cached _scan is keyed by the immutable signal-config key."""

    def _run(self, fake, **overrides):
        overrides.setdefault("run_scan", ({"BTC/USDT": _mock_df()}, {}))
        st = _make_mock_streamlit_module()
        st.cache_data = fake
        go = _make_mock_plotly_module()
        return _run_with_mocks(st, go, **overrides)

    def test_hashed_key_in_cache_args_and_no_underscore_cfg(self):
        from trade_tool.config import CRYPTO_DEFAULT_LIMIT, WATCHLIST
        from trade_tool.streamlit_app import ScanConfigKey

        fake = _RecordingCacheData()
        st, go, mocks = self._run(fake)
        assert len(fake.calls) == 1
        hashed = fake.calls[0]["hashed"]
        # Exactly the non-underscore parameters are hashed: the immutable
        # scan key is included, the underscore-excluded _service is not,
        # and the old underscore _cfg parameter no longer exists.
        assert [name for name, _ in hashed] == [
            "symbols", "timeframe", "limit", "scan_key"]
        by_name = dict(hashed)
        assert by_name["symbols"] == tuple(WATCHLIST)
        assert by_name["timeframe"] == "1h"
        assert by_name["limit"] == CRYPTO_DEFAULT_LIMIT
        assert by_name["scan_key"] == ScanConfigKey.from_config(mocks["cfg"])

    def test_run_scan_receives_config_matching_the_hashed_key(self):
        fake = _RecordingCacheData()
        st, go, mocks = self._run(fake)
        key = dict(fake.calls[0]["hashed"])["scan_key"]
        scan_cfg = mocks["run_scan"].call_args[0][3]
        assert scan_cfg is not mocks["cfg"]
        for name, value in vars(key).items():
            assert getattr(scan_cfg, name) == value

    def test_identical_inputs_reuse_cached_result(self):
        fake = _RecordingCacheData()
        with patch("trade_tool.streamlit_app.datetime", _FrozenClock()):
            _, _, mocks1 = self._run(fake)
            st2, go2, mocks2 = self._run(fake)
        assert mocks1["run_scan"].call_count == 1
        assert mocks2["run_scan"].call_count == 0
        assert fake.calls[0]["cache_hit"] is False
        assert fake.calls[1]["cache_hit"] is True
        assert fake.calls[1]["result"].fetched_at == fake.calls[0]["result"].fetched_at
        cached = next(iter(fake._results.values()))
        assert cached.fetched_at.tzinfo is timezone.utc
        # The cached DataFrames still drive the downstream pipeline.
        mocks2["gather_sentiment"].assert_called_once()

    def test_signal_config_change_recomputes(self):
        fake = _RecordingCacheData()
        with patch("trade_tool.streamlit_app.datetime", _FrozenClock()):
            _, _, mocks1 = self._run(fake)
            _, _, mocks2 = self._run(fake, cfg_overrides={"rsi_period": 15})
        assert mocks1["run_scan"].call_count == 1
        assert mocks2["run_scan"].call_count == 1
        assert fake.calls[0]["cache_hit"] is False
        assert fake.calls[1]["cache_hit"] is False
        assert dict(fake.calls[1]["hashed"])["scan_key"].rsi_period == 15
        assert len(fake._results) == 2
        timestamps = [result.fetched_at for result in fake._results.values()]
        assert timestamps[1] > timestamps[0]

    def test_risk_and_sentiment_only_changes_do_not_recompute(self):
        fake = _RecordingCacheData()
        with patch("trade_tool.streamlit_app.datetime", _FrozenClock()):
            _, _, mocks1 = self._run(fake)
            st2, _, mocks2 = self._run(fake, cfg_overrides={
                "stop_loss_pct": 3.0,
                "take_profit_pct": 6.0,
                "max_concurrent_positions": 2,
                "allocation_per_trade": 100.0,
                "enable_sentiment_filter": False,
                "sentiment_reject_threshold": 0.9,
            })
        assert mocks1["run_scan"].call_count == 1
        assert mocks2["run_scan"].call_count == 0
        assert fake.calls[1]["cache_hit"] is True
        assert fake.calls[1]["result"].fetched_at == fake.calls[0]["result"].fetched_at
        assert len(fake._results) == 1
        # Risk/sentiment-only changes still synchronize the live executor
        # and analyzer exactly as before the keying change.
        assert mocks2["main_executor"].cfg.stop_loss_pct == 3.0
        assert st2.session_state["sentiment_analyzer"].cfg is mocks2["cfg"]

    def test_timeframe_watchlist_and_limit_remain_hashed(self):
        from trade_tool.config import CRYPTO_DEFAULT_LIMIT, WATCHLIST

        fake = _RecordingCacheData()
        with patch("trade_tool.streamlit_app.datetime", _FrozenClock()):
            self._run(fake)
            st2 = _make_mock_streamlit_module()
            st2.sidebar.selectbox.side_effect = ["4h", "BTC/USDT"]
            st2.cache_data = fake
            go2 = _make_mock_plotly_module()
            _, _, mocks2 = _run_with_mocks(
                st2, go2, run_scan=({"BTC/USDT": _mock_df()}, {}))
        assert mocks2["run_scan"].call_count == 1
        assert fake.calls[1]["cache_hit"] is False
        assert dict(fake.calls[1]["hashed"])["timeframe"] == "4h"
        timestamps = [result.fetched_at for result in fake._results.values()]
        assert timestamps[1] > timestamps[0]
        for call in fake.calls:
            by_name = dict(call["hashed"])
            assert by_name["symbols"] == tuple(WATCHLIST)
            assert by_name["limit"] == CRYPTO_DEFAULT_LIMIT

    def test_api_key_never_enters_the_scan_cache_key(self):
        fake = _RecordingCacheData()
        secret = "sekrit-xyz-999"
        st = _make_mock_streamlit_module()
        st.cache_data = fake
        go = _make_mock_plotly_module()
        _run_with_mocks(
            st, go,
            env={"TWELVE_DATA_API_KEY": secret},
            run_scan=({"BTC/USDT": _mock_df()}, {}),
        )
        assert fake.calls
        for call in fake.calls:
            for name, value in call["hashed"]:
                assert secret not in repr(value)


# ---------------------------------------------------------------------------
# Phase 2B5B — cache provenance and 24/7 crypto freshness (issue #50)
# ---------------------------------------------------------------------------

def _df_ending_at(end: datetime, *, periods=3, freq="1h"):
    df = _mock_df(periods)
    df.index = pd.date_range(end=end, periods=periods, freq=freq)
    return df


class TestCryptoFreshnessClassification:
    @pytest.mark.parametrize(
        "timeframe,duration",
        [("15m", timedelta(minutes=15)), ("1h", timedelta(hours=1)),
         ("4h", timedelta(hours=4)), ("1d", timedelta(days=1))],
    )
    def test_all_supported_durations_and_exact_boundary_are_fresh(
        self, timeframe, duration
    ):
        from trade_tool.streamlit_app import FreshnessState, classify_crypto_freshness

        now = datetime(2026, 8, 21, 12, tzinfo=timezone.utc)
        result = classify_crypto_freshness(
            _df_ending_at(now - 2 * duration), timeframe, now=lambda: now
        )
        assert result.state is FreshnessState.FRESH
        assert result.age == 2 * duration

    def test_just_over_boundary_is_stale(self):
        from trade_tool.streamlit_app import FreshnessState, classify_crypto_freshness

        now = datetime(2026, 8, 21, 12, tzinfo=timezone.utc)
        result = classify_crypto_freshness(
            _df_ending_at(now - timedelta(hours=2, microseconds=1)),
            "1h", now=lambda: now,
        )
        assert result.state is FreshnessState.STALE

    def test_more_than_sixty_seconds_ahead_is_future(self):
        from trade_tool.streamlit_app import FreshnessState, classify_crypto_freshness

        now = datetime(2026, 8, 21, 12, tzinfo=timezone.utc)
        result = classify_crypto_freshness(
            _df_ending_at(now + timedelta(seconds=61)), "1h", now=lambda: now
        )
        assert result.state is FreshnessState.FUTURE

    @pytest.mark.parametrize("case", ["empty", "malformed", "naive", "unsupported"])
    def test_unsafe_inputs_are_unknown(self, case):
        from trade_tool.streamlit_app import FreshnessState, classify_crypto_freshness

        now = datetime(2026, 8, 21, 12, tzinfo=timezone.utc)
        if case == "empty":
            df, timeframe = pd.DataFrame(), "1h"
        elif case == "malformed":
            df, timeframe = _mock_df(3), "1h"
            df.index = ["bad", "worse", "invalid"]
        elif case == "naive":
            df, timeframe = _df_ending_at(now.replace(tzinfo=None)), "1h"
        else:
            df, timeframe = _df_ending_at(now), "5m"
        result = classify_crypto_freshness(df, timeframe, now=lambda: now)
        assert result.state is FreshnessState.UNKNOWN

    def test_live_and_confirmed_timestamps_are_normalized_to_utc(self):
        from trade_tool.streamlit_app import FreshnessState, classify_crypto_freshness

        eastern = timezone(timedelta(hours=-4))
        now = datetime(2026, 8, 21, 12, tzinfo=timezone.utc)
        df = _df_ending_at(datetime(2026, 8, 21, 7, 30, tzinfo=eastern))
        result = classify_crypto_freshness(df, "1h", now=lambda: now)
        assert result.state is FreshnessState.FRESH
        assert result.live_at == datetime(2026, 8, 21, 11, 30, tzinfo=timezone.utc)
        assert result.confirmed_at == datetime(2026, 8, 21, 10, 30, tzinfo=timezone.utc)

    def test_cache_age_future_and_malformed_are_explicit_anomalies(self):
        from trade_tool.streamlit_app import _cache_age, _format_age

        now = datetime(2026, 8, 21, 12, tzinfo=timezone.utc)
        assert _format_age(_cache_age("bad", now=now)) == "Unknown/anomaly"
        assert _format_age(_cache_age(now + timedelta(seconds=1), now=now)) == "Unknown/anomaly"


class TestCryptoFreshnessRendering:
    def _run(self, data, errors=None):
        st = _make_mock_streamlit_module()
        go = _make_mock_plotly_module()
        with patch("trade_tool.streamlit_app.datetime", _FrozenClock()):
            return _run_with_mocks(
                st, go,
                run_scan=(data, errors or {}),
                gather_sentiment=({symbol: {} for symbol in data},
                                  {"value": 50, "classification": "Neutral"}),
            )

    def test_mixed_warning_names_only_affected_successful_symbols(self):
        fresh = _df_ending_at(_FIXED_NOW)
        stale = _df_ending_at(_FIXED_NOW - timedelta(hours=3))
        st, _, mocks = self._run(
            {"BTC/USDT": fresh, "ETH/USDT": stale}, {"SOL/USDT": "provider failed"}
        )
        warnings = [call.args[0] for call in st.warning.call_args_list]
        freshness_warning = next(text for text in warnings if "freshness warning" in text)
        assert "ETH/USDT" in freshness_warning
        assert "BTC/USDT" not in freshness_warning
        assert "SOL/USDT" not in freshness_warning
        mocks["run_scan"].assert_called_once()
        mocks["evaluate_and_trade_all"].assert_called_once()

        radar = st.dataframe.call_args_list[0].args[0]
        by_symbol = radar.set_index("Symbol")
        assert by_symbol.loc["BTC/USDT", "Freshness"] == "FRESH"
        assert by_symbol.loc["ETH/USDT", "Freshness"] == "STALE"
        assert by_symbol.loc["SOL/USDT", "Freshness"] == "ERROR"

    def test_all_fresh_shows_healthy_status_and_fetch_provenance(self):
        st, _, mocks = self._run({"BTC/USDT": _df_ending_at(_FIXED_NOW)})
        successes = [call.args[0] for call in st.success.call_args_list]
        assert any("all successfully fetched symbols are fresh" in text for text in successes)
        captions = [call.args[0] for call in st.caption.call_args_list]
        assert any("Scan fetched (UTC):" in text and "cache age:" in text for text in captions)
        mocks["run_scan"].assert_called_once()
        mocks["evaluate_and_trade_all"].assert_called_once()


# ---------------------------------------------------------------------------
# Phase 2A8C — Multi-market daily analysis section (equity, no execution)
# ---------------------------------------------------------------------------

_EQUITY_ENV = {"TWELVE_DATA_API_KEY": "test-key-123"}

_VENUE_EXCHANGE_PARAM = {"XIST": "BIST", "XNAS": "NASDAQ", "XNYS": "NYSE"}


def _equity_search_result(symbol, venue, name=None):
    """A real InstrumentSearchResult for the TWELVE_DATA provider."""
    from trade_tool.instruments import (
        Instrument,
        InstrumentSearchResult,
        ProviderInstrument,
    )
    inst = Instrument.equity(
        venue=venue, symbol=symbol, display_name=name or f"{symbol} Company"
    )
    provider_instrument = ProviderInstrument(
        instrument=inst,
        provider="TWELVE_DATA",
        provider_symbol=symbol,
        provider_venue_id=_VENUE_EXCHANGE_PARAM[venue],
    )
    return InstrumentSearchResult(
        instrument=inst,
        provider_instrument=provider_instrument,
        display_name=name or f"{symbol} Company",
    )


def _make_fake_equity_service(search_results=None, search_error=None):
    """A MagicMock MarketDataService with a configured search_instruments."""
    service = MagicMock()
    if search_error is not None:
        service.search_instruments.side_effect = search_error
    else:
        service.search_instruments.return_value = search_results or []
    return service


def _enable_real_cached_composition(st):
    """Make st.cache_resource a pass-through so the cached composition
    functions run their real bodies (offline: lazy ccxt construction only)."""
    st.cache_resource = MagicMock(side_effect=lambda fn: fn)


def _seed_watchlist(tmp_path, canonical_ids):
    from trade_tool.watchlists import WatchlistStore
    return WatchlistStore().save(canonical_ids)


def _watchlist_file_text(tmp_path):
    return (tmp_path / "watchlist.json").read_text(encoding="utf-8")


    def test_missing_key_disables_equity_search_and_keeps_crypto(self):
        st = _make_mock_streamlit_module()
        go = _make_mock_plotly_module()
        df = _mock_df()

        st, go, mocks = _run_with_mocks(
            st, go, run_scan=({"BTC/USDT": df}, {})
        )

        # Legacy crypto panel keeps working unchanged.
        mocks["run_scan"].assert_called_once()
        mocks["gather_sentiment"].assert_called_once()
        mocks["evaluate_and_trade_all"].assert_called_once()

        # Equity search form is not rendered
        assert not st.form_submit_button.called

        info_texts = [c[0][0] for c in st.info.call_args_list]
        assert any("TWELVE_DATA_API_KEY" in t for t in info_texts)

    @pytest.mark.parametrize("blank_key", ["", "   "])
    def test_blank_key_disables_equity_search(self, blank_key):
        st = _make_mock_streamlit_module()
        go = _make_mock_plotly_module()

        st, go, mocks = _run_with_mocks(
            st, go,
            env={"TWELVE_DATA_API_KEY": blank_key},
            run_scan=({"BTC/USDT": _mock_df()}, {}),
        )

        assert not st.form_submit_button.called
        mocks["run_scan"].assert_called_once()

    def test_key_passed_to_factory_and_never_displayed(self):
        st = _make_mock_streamlit_module()
        _enable_real_cached_composition(st)
        go = _make_mock_plotly_module()
        secret = "sekret-abc-123"

        st, go, mocks = _run_with_mocks(
            st, go,
            env={"TWELVE_DATA_API_KEY": secret},
            run_scan=({"BTC/USDT": _mock_df()}, {}),
        )

        builder = mocks["build_application_market_data_service"]
        builder.assert_called_once()
        assert builder.call_args.kwargs["twelve_data_api_key"] == secret
        # The key never reaches any Streamlit call argument (display/log).
        for call in st.mock_calls:
            assert secret not in str(call)


class TestEquitySearchBehavior:
    """Search runs only on explicit submission, with EQUITY and limit 25."""

    def _equity_st(self, service):
        st = _make_mock_streamlit_module()
        _enable_real_cached_composition(st)
        return st

    def test_search_not_invoked_without_explicit_action(self):
        service = _make_fake_equity_service([_equity_search_result("AAPL", "XNAS")])
        st = self._equity_st(service)
        go = _make_mock_plotly_module()

        _run_with_mocks(st, go, env=_EQUITY_ENV, equity_service=service)

        service.search_instruments.assert_not_called()

    def test_search_uses_equity_and_limit_25(self):
        result = _equity_search_result("AAPL", "XNAS")
        service = _make_fake_equity_service([result])
        st = self._equity_st(service)
        st.text_input.return_value = "AAPL"
        st.form_submit_button.side_effect = (
            lambda *a, **kw: kw.get("key") == "equity_search_submit"
        )
        go = _make_mock_plotly_module()

        _run_with_mocks(st, go, env=_EQUITY_ENV, equity_service=service)

        from trade_tool.instruments import AssetClass
        service.search_instruments.assert_called_once_with(
            "AAPL", AssetClass.EQUITY, limit=25)
        assert st.session_state.get("equity_search_results") == [result]

    def test_blank_query_rejected_and_submit_disabled(self):
        service = _make_fake_equity_service([_equity_search_result("AAPL", "XNAS")])
        st = self._equity_st(service)
        st.text_input.return_value = "   "
        st.form_submit_button.side_effect = (
            lambda *a, **kw: kw.get("key") == "equity_search_submit"
        )
        go = _make_mock_plotly_module()

        _run_with_mocks(st, go, env=_EQUITY_ENV, equity_service=service)

        service.search_instruments.assert_not_called()
        submit_calls = [
            c for c in st.form_submit_button.call_args_list
            if c[1].get("key") == "equity_search_submit"
        ]
        assert submit_calls and not submit_calls[0][1].get("disabled", False)
        error_texts = [c[0][0] for c in st.error.call_args_list]
        assert any("must not be blank" in t for t in error_texts)

    def test_results_rendered_without_losing_canonical_id_identity(self):
        results = [
            _equity_search_result("AAPL", "XNAS", "Apple Inc."),
            _equity_search_result("AAPL", "XNYS", "Apple Inc."),
        ]
        service = _make_fake_equity_service(results)
        st = self._equity_st(service)
        st.text_input.return_value = "AAPL"
        st.form_submit_button.side_effect = (
            lambda *a, **kw: kw.get("key") == "equity_search_submit"
        )
        go = _make_mock_plotly_module()

        _run_with_mocks(st, go, env=_EQUITY_ENV, equity_service=service)

        rendered = None
        for c in st.dataframe.call_args_list:
            arg = c[0][0]
            if (isinstance(arg, pd.DataFrame)
                    and {"Canonical ID", "Display Name"} <= set(arg.columns)):
                rendered = arg
        assert rendered is not None
        assert list(rendered["Canonical ID"]) == [
            "EQUITY:XNAS:AAPL", "EQUITY:XNYS:AAPL"]
        assert list(rendered["Symbol"]) == ["AAPL", "AAPL"]
        assert list(rendered["Venue"]) == ["XNAS", "XNYS"]
        assert list(rendered["Display Name"]) == ["Apple Inc.", "Apple Inc."]

        # Add-form options carry the exact canonical IDs, never display text.
        add_calls = [
            c for c in st.selectbox.call_args_list
            if c[1].get("key") == "equity_add_select"
        ]
        assert add_calls and add_calls[0][1]["options"] == [
            "EQUITY:XNAS:AAPL", "EQUITY:XNYS:AAPL"]

    def test_provider_failure_is_sanitized_and_app_remains_usable(self):
        from trade_tool.market_data.provider import RateLimitError
        service = _make_fake_equity_service(
            search_error=RateLimitError("Twelve Data rate limit exceeded"))
        st = self._equity_st(service)
        st.text_input.return_value = "AAPL"
        st.form_submit_button.side_effect = (
            lambda *a, **kw: kw.get("key") == "equity_search_submit"
        )
        go = _make_mock_plotly_module()

        st, go, mocks = _run_with_mocks(
            st, go,
            env={"TWELVE_DATA_API_KEY": "sekrit-999"},
            equity_service=service,
            run_scan=({"BTC/USDT": _mock_df()}, {}),
        )

        error_texts = [c[0][0] for c in st.error.call_args_list]
        assert any("rate limit" in t for t in error_texts)
        assert all("sekrit-999" not in t for t in error_texts)
        mocks["run_scan"].assert_called_once()


class TestDirectEquityAnalysisBehavior:
    """One searched equity can be analyzed without watchlist persistence."""

    def _direct_st(self, results, selected_id=None):
        st = _make_mock_streamlit_module()
        _enable_real_cached_composition(st)
        st.session_state["equity_search_results"] = results
        st.selectbox.side_effect = lambda *a, **kw: (
            selected_id if kw.get("key") == "equity_direct_select" else None
        )
        return st

    def test_no_direct_scan_without_explicit_action_or_on_ordinary_rerun(self):
        result = _equity_search_result("AAPL", "XNAS")
        st = self._direct_st([result], result.instrument.canonical_id)
        go = _make_mock_plotly_module()

        _, _, first = _run_with_mocks(st, go, env=_EQUITY_ENV)
        first["run_instrument_scan"].assert_not_called()

        st.sidebar.selectbox.side_effect = ["1h", "BTC/USDT"]
        _, _, second = _run_with_mocks(st, go, env=_EQUITY_ENV)
        second["run_instrument_scan"].assert_not_called()

    def test_explicit_action_uses_exact_selected_instrument_and_call_arguments(self):
        xnas = _equity_search_result("AAPL", "XNAS")
        xnys = _equity_search_result("AAPL", "XNYS")
        service = _make_fake_equity_service()
        st = self._direct_st([xnas, xnys], xnys.instrument.canonical_id)
        st.form_submit_button.side_effect = (
            lambda *a, **kw: kw.get("key") == "equity_direct_analyze"
        )
        go = _make_mock_plotly_module()

        _, _, mocks = _run_with_mocks(
            st, go, env=_EQUITY_ENV, equity_service=service
        )

        from trade_tool.config import DEFAULT_LIMIT
        from trade_tool.instruments import Timeframe
        mocks["run_instrument_scan"].assert_called_once()
        args = mocks["run_instrument_scan"].call_args.args
        assert args[0] == [xnys.instrument]
        assert args[0][0] is xnys.instrument
        assert args[1] == Timeframe("1d")
        assert args[2] == DEFAULT_LIMIT
        assert args[3] is mocks["cfg"]
        assert args[4] is service

    def test_duplicate_symbol_venues_are_unambiguous(self):
        results = [
            _equity_search_result("AAPL", "XNAS"),
            _equity_search_result("AAPL", "XNYS"),
        ]
        st = self._direct_st(results, "EQUITY:XNYS:AAPL")
        st.form_submit_button.side_effect = (
            lambda *a, **kw: kw.get("key") == "equity_direct_analyze"
        )
        go = _make_mock_plotly_module()

        _, _, mocks = _run_with_mocks(st, go, env=_EQUITY_ENV)

        direct_select = next(
            c for c in st.selectbox.call_args_list
            if c.kwargs.get("key") == "equity_direct_select"
        )
        assert direct_select.kwargs["options"] == [
            "EQUITY:XNAS:AAPL", "EQUITY:XNYS:AAPL",
        ]
        label = direct_select.kwargs["format_func"]("EQUITY:XNYS:AAPL")
        assert "AAPL" in label and "XNYS" in label and "EQUITY:XNYS:AAPL" in label
        instrument = mocks["run_instrument_scan"].call_args.args[0][0]
        assert instrument is results[1].instrument

    @pytest.mark.parametrize("watchlist_state", ["empty", "corrupt"])
    def test_direct_analysis_is_watchlist_independent_and_never_mutates_bytes(
            self, tmp_path, monkeypatch, watchlist_state):
        monkeypatch.chdir(tmp_path)
        watchlist_path = tmp_path / "watchlist.json"
        if watchlist_state == "corrupt":
            before = b"{not valid json\xff"
            watchlist_path.write_bytes(before)
        else:
            before = None

        result = _equity_search_result("THYAO", "XIST")
        st = self._direct_st([result], result.instrument.canonical_id)
        st.form_submit_button.side_effect = (
            lambda *a, **kw: kw.get("key") == "equity_direct_analyze"
        )
        go = _make_mock_plotly_module()

        _, _, mocks = _run_with_mocks(
            st, go, env=_EQUITY_ENV,
            run_instrument_scan=({result.instrument.canonical_id: _mock_df()}, {}),
        )

        mocks["run_instrument_scan"].assert_called_once()
        if before is None:
            assert not watchlist_path.exists()
        else:
            assert watchlist_path.read_bytes() == before
        assert not (tmp_path / "trades.json").exists()

    def test_new_explicit_search_invalidates_direct_result_and_stale_selection(self):
        old = _equity_search_result("AAPL", "XNAS")
        new = _equity_search_result("MSFT", "XNAS")
        service = _make_fake_equity_service([new])
        st = self._direct_st([old], old.instrument.canonical_id)
        st.session_state["equity_direct_analysis"] = {
            "instrument": old.instrument,
            "data": {old.instrument.canonical_id: _mock_df()},
            "errors": {},
        }
        st.session_state["equity_direct_select"] = old.instrument.canonical_id
        st.text_input.return_value = "MSFT"
        st.form_submit_button.side_effect = (
            lambda *a, **kw: kw.get("key") == "equity_search_submit"
        )
        go = _make_mock_plotly_module()

        _, _, mocks = _run_with_mocks(
            st, go, env=_EQUITY_ENV, equity_service=service
        )

        assert "equity_direct_analysis" not in st.session_state
        assert "equity_direct_select" not in st.session_state
        mocks["run_instrument_scan"].assert_not_called()

    def test_unrelated_rerun_reuses_cached_success_without_refetch(self):
        result = _equity_search_result("AAPL", "XNAS")
        df = _mock_df()
        st = self._direct_st([result], result.instrument.canonical_id)
        st.form_submit_button.side_effect = (
            lambda *a, **kw: kw.get("key") == "equity_direct_analyze"
        )
        go = _make_mock_plotly_module()

        _, _, first = _run_with_mocks(
            st, go, env=_EQUITY_ENV,
            run_instrument_scan=({result.instrument.canonical_id: df}, {}),
        )
        first["run_instrument_scan"].assert_called_once()

        st.sidebar.selectbox.side_effect = ["1h", "BTC/USDT"]
        st.form_submit_button.side_effect = None
        st.form_submit_button.return_value = False
        st.dataframe.reset_mock()
        st.plotly_chart.reset_mock()
        _, _, mocks = _run_with_mocks(st, go, env=_EQUITY_ENV)

        mocks["run_instrument_scan"].assert_not_called()
        summary = next(
            c.args[0] for c in st.dataframe.call_args_list
            if isinstance(c.args[0], pd.DataFrame)
            and "Latest Close" in c.args[0].columns
        )
        assert summary.loc[0, ["Canonical ID", "Symbol", "Venue"]].tolist() == [
            "EQUITY:XNAS:AAPL", "AAPL", "XNAS",
        ]
        st.plotly_chart.assert_called()
        layout = go._figures[-1].update_layout.call_args.kwargs
        assert "AAPL" in layout["title"]
        assert "XNAS" in layout["title"]
        assert "EQUITY:XNAS:AAPL" in layout["title"]
        assert st.plotly_chart.call_args.kwargs["key"] == (
            "equity_direct_chart:EQUITY:XNAS:AAPL"
        )

    def test_direct_market_data_error_is_visible_and_secret_is_redacted(self):
        result = _equity_search_result("AAPL", "XNAS")
        secret = "direct-secret-987"
        st = self._direct_st([result], result.instrument.canonical_id)
        st.form_submit_button.side_effect = (
            lambda *a, **kw: kw.get("key") == "equity_direct_analyze"
        )
        go = _make_mock_plotly_module()

        _run_with_mocks(
            st, go,
            env={"TWELVE_DATA_API_KEY": secret},
            run_instrument_scan=(
                {}, {result.instrument.canonical_id: f"rate limit; token={secret}"}
            ),
        )

        error_texts = [c.args[0] for c in st.error.call_args_list]
        assert any(
            result.instrument.canonical_id in text and "rate limit" in text
            for text in error_texts
        )
        assert all(secret not in str(call) for call in st.mock_calls)

    def test_direct_action_does_not_add_or_invoke_execution_paths(
            self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        result = _equity_search_result("AAPL", "XNAS")
        st = self._direct_st([result], result.instrument.canonical_id)
        st.form_submit_button.side_effect = (
            lambda *a, **kw: kw.get("key") == "equity_direct_analyze"
        )
        go = _make_mock_plotly_module()
        df = _mock_df()

        _, _, mocks = _run_with_mocks(
            st, go, env=_EQUITY_ENV,
            run_scan=({"BTC/USDT": df}, {}),
            run_instrument_scan=({result.instrument.canonical_id: df}, {}),
        )

        assert not (tmp_path / "watchlist.json").exists()
        assert not (tmp_path / "trades.json").exists()
        assert mocks["gather_sentiment"].call_count == 1
        assert mocks["gather_sentiment"].call_args.args[0] == ["BTC/USDT"]
        assert mocks["evaluate_and_trade_all"].call_count == 1
        assert mocks["evaluate_and_trade_all"].call_args.args[0] == {
            "BTC/USDT": df
        }


class TestEquityWatchlistBehavior:
    """Watchlist add/remove/corruption semantics through the real store."""

    def _equity_st(self):
        st = _make_mock_streamlit_module()
        _enable_real_cached_composition(st)
        st.session_state["equity_search_results"] = [
            _equity_search_result("AAPL", "XNAS")]
        st.selectbox.side_effect = (
            lambda *a, **kw: ("EQUITY:XNAS:AAPL"
                              if kw.get("key") == "equity_add_select" else None)
        )
        st.form_submit_button.side_effect = (
            lambda *a, **kw: kw.get("key") == "equity_add_submit"
        )
        return st

    def test_add_remove_round_trip_persists_through_watchlist_store(
            self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        from trade_tool.watchlists import WatchlistStore
        store = WatchlistStore()

        st = self._equity_st()
        go = _make_mock_plotly_module()
        _run_with_mocks(st, go, env=_EQUITY_ENV)

        assert store.load() == ("EQUITY:XNAS:AAPL",)
        assert (tmp_path / "watchlist.json").exists()
        assert "trades.json" not in os.listdir(tmp_path)
        success_texts = [c[0][0] for c in st.success.call_args_list]
        assert any("Added EQUITY:XNAS:AAPL" in t for t in success_texts)

        # Second session: remove the entry.
        st2 = _make_mock_streamlit_module()
        _enable_real_cached_composition(st2)
        st2.selectbox.side_effect = (
            lambda *a, **kw: ("EQUITY:XNAS:AAPL"
                              if kw.get("key") == "equity_remove_select" else None)
        )
        st2.form_submit_button.side_effect = (
            lambda *a, **kw: kw.get("key") == "equity_remove_submit"
        )
        go2 = _make_mock_plotly_module()
        _run_with_mocks(st2, go2, env=_EQUITY_ENV)

        assert store.load() == ()
        success_texts2 = [c[0][0] for c in st2.success.call_args_list]
        assert any("Removed EQUITY:XNAS:AAPL" in t for t in success_texts2)

    def test_duplicate_add_failure_is_visible_and_fails_closed(
            self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        from trade_tool.watchlists import WatchlistStore
        _seed_watchlist(tmp_path, ["EQUITY:XNAS:AAPL"])

        st = self._equity_st()
        go = _make_mock_plotly_module()
        _run_with_mocks(st, go, env=_EQUITY_ENV)

        assert WatchlistStore().load() == ("EQUITY:XNAS:AAPL",)
        error_texts = [c[0][0] for c in st.error.call_args_list]
        assert any("already in watchlist" in t for t in error_texts)

    def test_capacity_failure_is_visible_and_fails_closed(
            self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        from trade_tool.watchlists import MAX_ENTRIES, WatchlistStore
        ids = [f"EQUITY:XNAS:SYM{i:03d}" for i in range(MAX_ENTRIES)]
        _seed_watchlist(tmp_path, ids)

        st = self._equity_st()
        go = _make_mock_plotly_module()
        _run_with_mocks(st, go, env=_EQUITY_ENV)

        assert WatchlistStore().load() == tuple(ids)
        error_texts = [c[0][0] for c in st.error.call_args_list]
        assert any("full" in t for t in error_texts)

    def test_corrupt_watchlist_fails_closed_without_rewrite(
            self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        corrupt = "{not valid json"
        (tmp_path / "watchlist.json").write_text(corrupt, encoding="utf-8")

        st = _make_mock_streamlit_module()
        _enable_real_cached_composition(st)
        go = _make_mock_plotly_module()
        _run_with_mocks(st, go, env=_EQUITY_ENV)

        error_texts = [c[0][0] for c in st.error.call_args_list]
        assert any("not valid JSON" in t for t in error_texts)
        assert _watchlist_file_text(tmp_path) == corrupt
        run_calls = [
            c for c in st.button.call_args_list
            if c[1].get("key") == "equity_run_analysis"
        ]
        assert run_calls and run_calls[0][1]["disabled"] is True

    def test_unresolvable_id_reported_without_rewriting_storage(
            self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        from trade_tool.watchlists import WatchlistStore
        bad = "not a canonical id"
        _seed_watchlist(tmp_path, ["EQUITY:XNAS:AAPL", bad])

        st = _make_mock_streamlit_module()
        _enable_real_cached_composition(st)
        st.button.side_effect = (
            lambda *a, **kw: kw.get("key") == "equity_run_analysis"
        )
        go = _make_mock_plotly_module()

        st, go, mocks = _run_with_mocks(st, go, env=_EQUITY_ENV)

        mocks["run_instrument_scan"].assert_called_once()
        instruments = mocks["run_instrument_scan"].call_args[0][0]
        assert [i.canonical_id for i in instruments] == ["EQUITY:XNAS:AAPL"]

        # Storage untouched: the malformed ID stays exactly where it was.
        assert WatchlistStore().load() == ("EQUITY:XNAS:AAPL", bad)
        warning_texts = [c[0][0] for c in st.warning.call_args_list]
        assert any(bad in t for t in warning_texts)

    def test_watchlist_order_preserved_into_analysis(
            self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        ids = [
            "EQUITY:XIST:THYAO", "EQUITY:XNAS:MSFT", "EQUITY:XNYS:AAPL",
        ]
        _seed_watchlist(tmp_path, ids)

        st = _make_mock_streamlit_module()
        _enable_real_cached_composition(st)
        st.button.side_effect = (
            lambda *a, **kw: kw.get("key") == "equity_run_analysis"
        )
        go = _make_mock_plotly_module()

        st, go, mocks = _run_with_mocks(st, go, env=_EQUITY_ENV)

        instruments = mocks["run_instrument_scan"].call_args[0][0]
        assert [i.canonical_id for i in instruments] == ids

    def test_empty_watchlist_is_a_valid_state(self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)

        st = _make_mock_streamlit_module()
        _enable_real_cached_composition(st)
        go = _make_mock_plotly_module()
        _run_with_mocks(st, go, env=_EQUITY_ENV)

        caption_texts = [c[0][0] for c in st.caption.call_args_list]
        assert any("Watchlist is empty" in t for t in caption_texts)
        run_calls = [
            c for c in st.button.call_args_list
            if c[1].get("key") == "equity_run_analysis"
        ]
        assert run_calls and run_calls[0][1]["disabled"] is True

    def test_add_invalidates_cached_analysis(self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)

        st = self._equity_st()
        st.session_state["equity_analysis"] = {"sentinel": True}
        go = _make_mock_plotly_module()
        _run_with_mocks(st, go, env=_EQUITY_ENV)

        assert "equity_analysis" not in st.session_state


class TestEquityAnalysisBehavior:
    """Explicit daily analysis through run_instrument_scan."""

    def _analysis_st(self):
        st = _make_mock_streamlit_module()
        _enable_real_cached_composition(st)
        st.button.side_effect = (
            lambda *a, **kw: kw.get("key") == "equity_run_analysis"
        )
        return st

    def test_analysis_not_invoked_automatically(self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        _seed_watchlist(tmp_path, ["EQUITY:XNAS:AAPL"])

        st = _make_mock_streamlit_module()
        _enable_real_cached_composition(st)
        go = _make_mock_plotly_module()

        st, go, mocks = _run_with_mocks(st, go, env=_EQUITY_ENV)

        mocks["run_instrument_scan"].assert_not_called()

    def test_scan_universe_defaults_to_all_resolvable_exact_ids(
            self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        ids = ["EQUITY:XNAS:AAPL", "EQUITY:XNYS:AAPL", "EQUITY:XIST:THYAO"]
        _seed_watchlist(tmp_path, ids)

        st = self._analysis_st()
        go = _make_mock_plotly_module()
        _, _, mocks = _run_with_mocks(st, go, env=_EQUITY_ENV)

        selector = next(
            c for c in st.multiselect.call_args_list
            if c.kwargs.get("key") == "equity_scan_universe_select"
        )
        assert selector.kwargs["options"] == ids
        assert selector.kwargs["default"] == ids
        label = selector.kwargs["format_func"]("EQUITY:XNYS:AAPL")
        assert "AAPL" in label and "XNYS" in label
        assert "EQUITY:XNYS:AAPL" in label
        assert [i.canonical_id for i in
                mocks["run_instrument_scan"].call_args.args[0]] == ids

    def test_selected_subset_restores_persisted_order_and_exact_call_arguments(
            self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        ids = ["EQUITY:XIST:THYAO", "EQUITY:XNAS:MSFT", "EQUITY:XNYS:AAPL"]
        _seed_watchlist(tmp_path, ids)
        service = _make_fake_equity_service()
        st = self._analysis_st()
        st.multiselect.side_effect = lambda *a, **kw: [ids[2], ids[0]]
        go = _make_mock_plotly_module()

        _, _, mocks = _run_with_mocks(
            st, go, env=_EQUITY_ENV, equity_service=service
        )

        from trade_tool.config import DEFAULT_LIMIT
        from trade_tool.instruments import Timeframe
        args = mocks["run_instrument_scan"].call_args.args
        assert [i.canonical_id for i in args[0]] == [ids[0], ids[2]]
        assert args[1:] == (Timeframe("1d"), DEFAULT_LIMIT, mocks["cfg"], service)
        assert st.session_state["equity_analysis"]["canonical_ids"] == (
            ids[0], ids[2]
        )

    def test_empty_scan_universe_disables_and_noops_without_fetch(
            self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        _seed_watchlist(tmp_path, ["EQUITY:XNAS:AAPL"])
        st = self._analysis_st()
        st.multiselect.side_effect = lambda *a, **kw: []
        go = _make_mock_plotly_module()

        _, _, mocks = _run_with_mocks(st, go, env=_EQUITY_ENV)

        run_call = next(
            c for c in st.button.call_args_list
            if c.kwargs.get("key") == "equity_run_analysis"
        )
        assert run_call.kwargs["disabled"] is True
        mocks["run_instrument_scan"].assert_not_called()
        assert "equity_analysis" not in st.session_state

    def test_unresolvable_is_visible_but_not_selectable_or_rewritten(
            self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        bad = "not a canonical id"
        ids = ["EQUITY:XNAS:AAPL", bad, "EQUITY:XIST:THYAO"]
        _seed_watchlist(tmp_path, ids)
        before = _watchlist_file_text(tmp_path)
        st = _make_mock_streamlit_module()
        _enable_real_cached_composition(st)
        go = _make_mock_plotly_module()

        _, _, mocks = _run_with_mocks(st, go, env=_EQUITY_ENV)

        selector = next(
            c for c in st.multiselect.call_args_list
            if c.kwargs.get("key") == "equity_scan_universe_select"
        )
        assert selector.kwargs["options"] == [ids[0], ids[2]]
        assert bad not in selector.kwargs["options"]
        assert any(bad in c.args[0] for c in st.warning.call_args_list)
        assert _watchlist_file_text(tmp_path) == before
        mocks["run_instrument_scan"].assert_not_called()

    def test_resolvable_out_of_scope_ids_stay_visible_but_never_scan(
            self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        supported = "EQUITY:XNAS:AAPL"
        out_of_scope = [
            "CRYPTO:BINANCE:SPOT:BTC-USDT",
            "ETF:XNAS:SPY",
            "INDEX:XNAS:NDX",
            "EQUITY:XLON:VOD",
        ]
        ids = [out_of_scope[0], supported, *out_of_scope[1:]]
        _seed_watchlist(tmp_path, ids)
        before = _watchlist_file_text(tmp_path)
        st = self._analysis_st()
        go = _make_mock_plotly_module()

        _, _, mocks = _run_with_mocks(st, go, env=_EQUITY_ENV)

        selector = next(
            c for c in st.multiselect.call_args_list
            if c.kwargs.get("key") == "equity_scan_universe_select"
        )
        assert selector.kwargs["options"] == [supported]
        assert selector.kwargs["default"] == [supported]
        instruments = mocks["run_instrument_scan"].call_args.args[0]
        assert [instrument.canonical_id for instrument in instruments] == [supported]

        watchlist_table = next(
            c.args[0] for c in st.dataframe.call_args_list
            if isinstance(c.args[0], pd.DataFrame)
            and "Status" in c.args[0].columns
        )
        assert list(watchlist_table["Canonical ID"]) == ids
        assert list(watchlist_table["Status"]) == ["OK"] * len(ids)
        assert _watchlist_file_text(tmp_path) == before

    def test_selection_change_marks_prior_results_stale_without_refetch(
            self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        ids = ["EQUITY:XNAS:AAPL", "EQUITY:XIST:THYAO"]
        _seed_watchlist(tmp_path, ids)
        st = _make_mock_streamlit_module()
        _enable_real_cached_composition(st)
        st.multiselect.side_effect = lambda *a, **kw: [ids[0]]
        st.session_state["equity_analysis"] = {
            "canonical_ids": tuple(ids),
            "data": {ids[0]: _mock_df()},
            "errors": {},
            "resolve_errors": {},
        }
        go = _make_mock_plotly_module()

        _, _, mocks = _run_with_mocks(st, go, env=_EQUITY_ENV)

        mocks["run_instrument_scan"].assert_not_called()
        assert any(
            "prior results are stale" in c.args[0]
            for c in st.info.call_args_list
        )
        assert not any(
            isinstance(c.args[0], pd.DataFrame)
            and "Latest Close" in c.args[0].columns
            for c in st.dataframe.call_args_list
        )

    def test_watchlist_add_resets_selector_and_cached_analysis(
            self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        _seed_watchlist(tmp_path, ["EQUITY:XIST:THYAO"])
        result = _equity_search_result("AAPL", "XNAS")
        st = _make_mock_streamlit_module()
        _enable_real_cached_composition(st)
        st.session_state["equity_search_results"] = [result]
        st.session_state["equity_scan_universe_select"] = ["EQUITY:XIST:THYAO"]
        st.session_state["equity_scan_universe_options"] = (
            "EQUITY:XIST:THYAO",
        )
        st.session_state["equity_analysis"] = {"sentinel": True}
        st.selectbox.side_effect = lambda *a, **kw: (
            result.instrument.canonical_id
            if kw.get("key") == "equity_add_select" else None
        )
        st.form_submit_button.side_effect = lambda *a, **kw: (
            kw.get("key") == "equity_add_submit"
        )
        go = _make_mock_plotly_module()

        _run_with_mocks(st, go, env=_EQUITY_ENV)

        assert "equity_analysis" not in st.session_state
        assert st.session_state["equity_scan_universe_options"] == (
            "EQUITY:XIST:THYAO", "EQUITY:XNAS:AAPL",
        )
        selector = next(
            c for c in st.multiselect.call_args_list
            if c.kwargs.get("key") == "equity_scan_universe_select"
        )
        assert selector.kwargs["default"] == [
            "EQUITY:XIST:THYAO", "EQUITY:XNAS:AAPL",
        ]

    def test_ordinary_rerun_reuses_scan_results_without_refetch(
            self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        canonical_id = "EQUITY:XNAS:AAPL"
        _seed_watchlist(tmp_path, [canonical_id])
        st = self._analysis_st()
        go = _make_mock_plotly_module()
        _, _, first = _run_with_mocks(
            st, go, env=_EQUITY_ENV,
            run_instrument_scan=({canonical_id: _mock_df()}, {}),
        )
        first["run_instrument_scan"].assert_called_once()

        st.sidebar.selectbox.side_effect = ["1h", "BTC/USDT"]
        st.button.side_effect = None
        st.button.return_value = False
        _, _, second = _run_with_mocks(st, go, env=_EQUITY_ENV)

        second["run_instrument_scan"].assert_not_called()
        assert st.session_state["equity_analysis"]["canonical_ids"] == (
            canonical_id,
        )

    def test_scan_selection_is_session_only_and_provider_error_redacts_key(
            self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        canonical_id = "EQUITY:XNAS:AAPL"
        _seed_watchlist(tmp_path, [canonical_id])
        before = _watchlist_file_text(tmp_path)
        secret = "scan-secret-456"
        st = self._analysis_st()
        go = _make_mock_plotly_module()

        _, _, mocks = _run_with_mocks(
            st, go,
            env={"TWELVE_DATA_API_KEY": secret},
            run_instrument_scan=({}, {canonical_id: f"token={secret}"}),
        )

        mocks["run_instrument_scan"].assert_called_once()
        assert _watchlist_file_text(tmp_path) == before
        assert not (tmp_path / "trades.json").exists()
        assert all(secret not in str(call) for call in st.mock_calls)

    def test_analysis_uses_timeframe_1d_default_limit_and_composed_service(
            self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        _seed_watchlist(tmp_path, ["EQUITY:XNAS:AAPL"])

        service = _make_fake_equity_service()
        st = self._analysis_st()
        go = _make_mock_plotly_module()

        st, go, mocks = _run_with_mocks(
            st, go, env=_EQUITY_ENV, equity_service=service)

        from trade_tool.config import DEFAULT_LIMIT
        from trade_tool.instruments import Timeframe
        mocks["run_instrument_scan"].assert_called_once()
        args = mocks["run_instrument_scan"].call_args[0]
        assert [i.canonical_id for i in args[0]] == ["EQUITY:XNAS:AAPL"]
        assert args[1] == Timeframe("1d")
        assert args[2] == DEFAULT_LIMIT
        assert args[3] is mocks["cfg"]
        assert args[4] is service

    def test_mixed_success_and_error_rendering(
            self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        _seed_watchlist(tmp_path, [
            "EQUITY:XNAS:AAPL", "EQUITY:XNYS:AAPL", "EQUITY:XIST:THYAO"])

        df = _mock_df()
        st = self._analysis_st()
        go = _make_mock_plotly_module()

        st, go, mocks = _run_with_mocks(
            st, go,
            env=_EQUITY_ENV,
            run_instrument_scan=(
                {"EQUITY:XNAS:AAPL": df, "EQUITY:XNYS:AAPL": df},
                {"EQUITY:XIST:THYAO": "Twelve Data rate limit exceeded"},
            ),
        )

        rendered = None
        for c in st.dataframe.call_args_list:
            arg = c[0][0]
            if isinstance(arg, pd.DataFrame) and "Latest Close" in arg.columns:
                rendered = arg
        assert rendered is not None
        assert list(rendered["Canonical ID"]) == [
            "EQUITY:XNAS:AAPL", "EQUITY:XNYS:AAPL"]
        assert list(rendered["Symbol"]) == ["AAPL", "AAPL"]
        assert list(rendered["Venue"]) == ["XNAS", "XNYS"]
        assert {"Latest Close", "RSI (14)", "MACD", "Signal"} <= set(rendered.columns)

        caption_texts = [c[0][0] for c in st.caption.call_args_list]
        assert any(
            "EQUITY:XIST:THYAO" in t and "rate limit" in t
            for t in caption_texts)

    def test_same_symbol_different_venue_chart_selection_is_unambiguous(
            self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        _seed_watchlist(tmp_path, ["EQUITY:XNAS:AAPL", "EQUITY:XNYS:AAPL"])

        df = _mock_df()
        st = self._analysis_st()
        go = _make_mock_plotly_module()

        _run_with_mocks(
            st, go,
            env=_EQUITY_ENV,
            run_instrument_scan=(
                {"EQUITY:XNAS:AAPL": df, "EQUITY:XNYS:AAPL": df}, {}),
        )

        chart_calls = [
            c for c in st.selectbox.call_args_list
            if c[1].get("key") == "equity_chart_select"
        ]
        assert chart_calls and chart_calls[0][1]["options"] == [
            "EQUITY:XNAS:AAPL", "EQUITY:XNYS:AAPL"]

    def test_chart_selection_renders_close_chart(
            self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        _seed_watchlist(tmp_path, ["EQUITY:XNAS:AAPL"])

        df = _mock_df()
        st = self._analysis_st()
        st.selectbox.side_effect = (
            lambda *a, **kw: ("EQUITY:XNAS:AAPL"
                              if kw.get("key") == "equity_chart_select" else None)
        )
        go = _make_mock_plotly_module()

        _run_with_mocks(
            st, go,
            env=_EQUITY_ENV,
            run_instrument_scan=({"EQUITY:XNAS:AAPL": df}, {}),
        )

        st.plotly_chart.assert_called()
        equity_trace = [
            c for c in go.Scatter.call_args_list
            if c[1].get("name") == "close" and c[1].get("mode") == "lines"
        ]
        assert equity_trace

    def test_new_panel_never_invokes_legacy_trading_paths(
            self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        _seed_watchlist(tmp_path, ["EQUITY:XNAS:AAPL"])

        st = _make_mock_streamlit_module()
        _enable_real_cached_composition(st)
        st.text_input.return_value = "AAPL"
        st.form_submit_button.side_effect = (
            lambda *a, **kw: kw.get("key") == "equity_search_submit"
        )
        st.button.side_effect = (
            lambda *a, **kw: kw.get("key") == "equity_run_analysis"
        )
        go = _make_mock_plotly_module()
        df = _mock_df()

        service = _make_fake_equity_service([_equity_search_result("AAPL", "XNAS")])
        st, go, mocks = _run_with_mocks(
            st, go,
            env=_EQUITY_ENV,
            equity_service=service,
            run_scan=({"BTC/USDT": df}, {}),
            run_instrument_scan=({"EQUITY:XNAS:AAPL": df}, {}),
        )

        # Sentiment and paper execution run once, for the legacy panel only,
        # and never receive equity results.
        assert mocks["gather_sentiment"].call_count == 1
        assert mocks["gather_sentiment"].call_args[0][0] == ["BTC/USDT"]
        assert mocks["evaluate_and_trade_all"].call_count == 1
        assert mocks["evaluate_and_trade_all"].call_args[0][0] == {"BTC/USDT": df}
        assert mocks["TradeExecutor"].call_count == 1
        # No trades.json was created by the equity panel.
        assert not (tmp_path / "trades.json").exists()

    def test_watchlist_mutation_marks_cached_analysis_stale(
            self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        _seed_watchlist(tmp_path, ["EQUITY:XNAS:AAPL", "EQUITY:XIST:THYAO"])

        st = _make_mock_streamlit_module()
        _enable_real_cached_composition(st)
        st.session_state["equity_analysis"] = {
            "canonical_ids": ("EQUITY:XNAS:AAPL",),
            "data": {"EQUITY:XNAS:AAPL": _mock_df()},
            "errors": {},
            "resolve_errors": {},
        }
        go = _make_mock_plotly_module()

        _run_with_mocks(st, go, env=_EQUITY_ENV)

        info_texts = [c[0][0] for c in st.info.call_args_list]
        assert any(
            "Scan universe changed since the last daily analysis" in t
            for t in info_texts)
        for c in st.dataframe.call_args_list:
            arg = c[0][0]
            if isinstance(arg, pd.DataFrame):
                assert "Latest Close" not in arg.columns

    def test_daily_analysis_renders_ranked_candidates_table(
            self, tmp_path, monkeypatch):
        """Daily analysis formats and renders ranked candidate setups table with metrics and reasons."""
        monkeypatch.chdir(tmp_path)
        _seed_watchlist(tmp_path, ["EQUITY:XNAS:AAPL"])

        df = _mock_df()
        # Set long entry on confirmed candle
        df.loc[df.index[-2], "long_entry"] = True
        df.loc[df.index[-2], "rsi"] = 30.0
        df.loc[df.index[-2], "rvol"] = 2.5

        st = self._analysis_st()
        go = _make_mock_plotly_module()

        _run_with_mocks(
            st, go,
            env=_EQUITY_ENV,
            run_instrument_scan=({"EQUITY:XNAS:AAPL": df}, {}),
        )

        subheader_texts = [c[0][0] for c in st.subheader.call_args_list]
        assert "🏆 Ranked Candidates (Top Setups)" in subheader_texts

        dfs_rendered = [c[0][0] for c in st.dataframe.call_args_list if isinstance(c[0][0], pd.DataFrame)]
        cand_df = next((df for df in dfs_rendered if "Score" in df.columns), None)
        assert cand_df is not None
        assert "Rank" in cand_df.columns
        assert "Score" in cand_df.columns
        assert "Reasons" in cand_df.columns
        assert "Venue" in cand_df.columns
        assert cand_df.iloc[0]["Canonical ID"] == "EQUITY:XNAS:AAPL"
        assert cand_df.iloc[0]["Signal"] == "BUY"
        assert cand_df.iloc[0]["Score"] >= 30.0


class TestStreamlitUnifiedDailyAnalysis:
    """Streamlit tests for unified cross-asset (crypto + equity) daily analysis."""

    def test_unified_daily_analysis_includes_crypto_and_equity(
        self, tmp_path, monkeypatch
    ):
        """When include_crypto is enabled, both crypto and equity instruments are scanned and ranked together."""
        monkeypatch.chdir(tmp_path)
        _seed_watchlist(tmp_path, ["EQUITY:XNAS:AAPL"])

        df_btc = _mock_df()
        df_btc.loc[df_btc.index[-2], "long_entry"] = True
        df_btc.loc[df_btc.index[-2], "rsi"] = 28.0

        df_aapl = _mock_df()
        df_aapl.loc[df_aapl.index[-2], "long_entry"] = True
        df_aapl.loc[df_aapl.index[-2], "rsi"] = 32.0

        st = _make_mock_streamlit_module()
        _enable_real_cached_composition(st)
        st.checkbox.side_effect = (
            lambda *a, **kw: True if kw.get("key") == "equity_include_crypto" else False
        )
        st.button.side_effect = (
            lambda *a, **kw: True if kw.get("key") == "equity_run_analysis" else False
        )
        go = _make_mock_plotly_module()

        _, _, mocks = _run_with_mocks(
            st, go,
            env=_EQUITY_ENV,
            run_instrument_scan=(
                {
                    "CRYPTO:BINANCE:SPOT:BTC-USDT": df_btc,
                    "EQUITY:XNAS:AAPL": df_aapl,
                },
                {},
            ),
        )

        # Verify run_instrument_scan received both crypto and equity instruments
        instruments_scanned = mocks["run_instrument_scan"].call_args.args[0]
        cids_scanned = [i.canonical_id for i in instruments_scanned]
        assert "CRYPTO:BINANCE:SPOT:BTC-USDT" in cids_scanned
        assert "EQUITY:XNAS:AAPL" in cids_scanned

        # Verify ranked candidates table has mixed asset classes
        dfs_rendered = [c[0][0] for c in st.dataframe.call_args_list if isinstance(c[0][0], pd.DataFrame)]
        cand_df = next((df for df in dfs_rendered if "Score" in df.columns), None)
        assert cand_df is not None
        assert "Asset Class" in cand_df.columns
        assert set(cand_df["Canonical ID"]) == {"CRYPTO:BINANCE:SPOT:BTC-USDT", "EQUITY:XNAS:AAPL"}
        assert set(cand_df["Asset Class"]) == {"crypto", "equity"}

    def test_unified_daily_analysis_partial_failure_isolation(
        self, tmp_path, monkeypatch
    ):
        """When equity provider fails, crypto candidates still render in ranked setups table."""
        monkeypatch.chdir(tmp_path)
        _seed_watchlist(tmp_path, ["EQUITY:XNAS:AAPL"])

        df_btc = _mock_df()
        df_btc.loc[df_btc.index[-2], "long_entry"] = True

        st = _make_mock_streamlit_module()
        _enable_real_cached_composition(st)
        st.checkbox.side_effect = (
            lambda *a, **kw: True if kw.get("key") == "equity_include_crypto" else False
        )
        st.button.side_effect = (
            lambda *a, **kw: True if kw.get("key") == "equity_run_analysis" else False
        )
        go = _make_mock_plotly_module()

        _run_with_mocks(
            st, go,
            env=_EQUITY_ENV,
            run_instrument_scan=(
                {"CRYPTO:BINANCE:SPOT:BTC-USDT": df_btc},
                {"EQUITY:XNAS:AAPL": "Twelve Data rate limit reached"},
            ),
        )

        dfs_rendered = [c[0][0] for c in st.dataframe.call_args_list if isinstance(c[0][0], pd.DataFrame)]
        cand_df = next((df for df in dfs_rendered if "Score" in df.columns), None)
        assert cand_df is not None
        assert list(cand_df["Canonical ID"]) == ["CRYPTO:BINANCE:SPOT:BTC-USDT"]

        captions = [c[0][0] for c in st.caption.call_args_list]
        assert any("Twelve Data rate limit reached" in cap for cap in captions)

    def test_crypto_only_daily_scan_succeeds_without_twelve_data_key(
        self, tmp_path, monkeypatch
    ):
        """When TWELVE_DATA_API_KEY is not set, crypto-only daily analysis still executes and ranks."""
        monkeypatch.chdir(tmp_path)
        df_btc = _mock_df()
        df_btc.loc[df_btc.index[-2], "long_entry"] = True

        st = _make_mock_streamlit_module()
        _enable_real_cached_composition(st)
        st.checkbox.side_effect = (
            lambda *a, **kw: True if kw.get("key") == "equity_include_crypto" else False
        )
        st.button.side_effect = (
            lambda *a, **kw: True if kw.get("key") == "equity_run_analysis" else False
        )
        go = _make_mock_plotly_module()

        _, _, mocks = _run_with_mocks(
            st, go,
            env={"TWELVE_DATA_API_KEY": ""},
            run_instrument_scan=(
                {"CRYPTO:BINANCE:SPOT:BTC-USDT": df_btc},
                {},
            ),
        )

        mocks["run_instrument_scan"].assert_called_once()
        dfs_rendered = [c[0][0] for c in st.dataframe.call_args_list if isinstance(c[0][0], pd.DataFrame)]
        cand_df = next((df for df in dfs_rendered if "Score" in df.columns), None)
        assert cand_df is not None
        assert list(cand_df["Canonical ID"]) == ["CRYPTO:BINANCE:SPOT:BTC-USDT"]

    def test_streamlit_bounds_scan_universe_at_100_and_warns(
        self, tmp_path, monkeypatch
    ):
        """Streamlit caps scan universe at 100 instruments and warns the user without rewriting storage."""
        from trade_tool.watchlists import WatchlistStore

        monkeypatch.chdir(tmp_path)
        store = WatchlistStore()
        equity_ids = [f"EQUITY:XIST:SYM{i:03d}" for i in range(95)]
        store.save(equity_ids)

        df = _mock_df()

        st = _make_mock_streamlit_module()
        _enable_real_cached_composition(st)
        st.checkbox.side_effect = (
            lambda *a, **kw: True if kw.get("key") == "equity_include_crypto" else False
        )
        st.button.side_effect = (
            lambda *a, **kw: True if kw.get("key") == "equity_run_analysis" else False
        )
        go = _make_mock_plotly_module()

        _, _, mocks = _run_with_mocks(
            st, go,
            env=_EQUITY_ENV,
            run_instrument_scan=({equity_ids[0]: df}, {}),
        )

        scanned = mocks["run_instrument_scan"].call_args.args[0]
        assert len(scanned) == 100
        warning_texts = [c[0][0] for c in st.warning.call_args_list]
        assert any("Scan universe is bounded at 100 instruments; 3 instrument(s) were excluded" in t for t in warning_texts)
        assert len(store.load()) == 95


class TestStreamlitRiskManagementUI:
    """Unit tests for Streamlit Risk Management UI controls and dashboard metrics (Phase 2D5)."""

    def test_risk_controls_and_state_dashboard_rendered(self):
        st = _make_mock_streamlit_module()
        go = _make_mock_plotly_module()

        st, go, mocks = _run_with_mocks(st, go)

        # Check sidebar header
        sidebar_subheaders = [c[0][0] for c in st.sidebar.subheader.call_args_list]
        assert any("Risk Engine" in s for s in sidebar_subheaders)

        # Check evaluate_and_trade_all received risk_engine
        eval_call = mocks["evaluate_and_trade_all"]
        assert eval_call.called
        assert eval_call.call_args.kwargs.get("risk_engine") is not None

    def test_risk_control_defaults_match_risk_config(self):
        from trade_tool.risk.config import RiskConfig

        st = _make_mock_streamlit_module()
        go = _make_mock_plotly_module()
        st, _, _ = _run_with_mocks(st, go)

        values_by_label = {
            call.args[0]: call.kwargs["value"]
            for call in st.sidebar.number_input.call_args_list
            if call.args and "value" in call.kwargs
        }
        expected = RiskConfig()
        assert values_by_label["Max Risk per Trade (% Equity)"] == expected.max_risk_per_trade_pct
        assert values_by_label["ATR Stop Multiplier"] == expected.atr_stop_multiplier
        assert values_by_label["Take-Profit Multiplier (x Risk)"] == expected.take_profit_risk_multiplier
        assert values_by_label["Max Daily Loss (% Equity)"] == expected.max_daily_loss_pct
        assert values_by_label["Max Open Stop Risk (% Equity)"] == expected.max_portfolio_risk_pct
        assert values_by_label["Max Gross Exposure (% Equity)"] == expected.max_gross_exposure_pct
        assert values_by_label["Max Directional Exposure (% Equity)"] == expected.max_directional_exposure_pct

    def test_execution_receives_boolean_freshness_map(self):
        st = _make_mock_streamlit_module()
        go = _make_mock_plotly_module()
        _, _, mocks = _run_with_mocks(
            st,
            go,
            run_scan=({"BTC/USDT": _mock_df()}, {}),
        )

        freshness_map = mocks["evaluate_and_trade_all"].call_args.kwargs[
            "freshness_by_symbol"
        ]
        assert freshness_map == {"BTC/USDT": False}
        assert all(isinstance(value, bool) for value in freshness_map.values())

    def test_incomplete_valuation_renders_equity_and_daily_loss_as_na(self):
        st = _make_mock_streamlit_module()
        go = _make_mock_plotly_module()
        position = MagicMock(
            symbol="OUTSIDE/USDT",
            position_side="LONG",
            amount=1.0,
            margin=100.0,
            entry_price=100.0,
            stop_loss_price=90.0,
            take_profit_price=120.0,
            risk_pct=1.0,
            risk_decision="ALLOW",
            entry_sentiment_score=None,
            entry_time="2026-08-30T00:00:00+00:00",
        )
        executor = MagicMock()
        executor.portfolio.active_positions = {"OUTSIDE/USDT": position}
        executor.portfolio.cash = 900.0
        executor.portfolio.side_of.return_value = None
        executor.trade_log = []
        executor.cfg = MagicMock()
        analyzer = MagicMock()
        st.session_state["executor"] = executor
        st.session_state["sentiment_analyzer"] = analyzer
        state = MagicMock(
            valuation_complete=False,
            total_equity=5000.0,
            open_risk_complete=True,
            open_risk_amount=100.0,
            open_risk_pct=2.0,
            daily_pnl=-50.0,
            daily_loss_pct=1.0,
            gross_exposure=1000.0,
            net_exposure=1000.0,
        )

        with patch(
            "trade_tool.risk.portfolio.evaluate_portfolio_risk_state",
            return_value=state,
        ):
            _run_with_mocks(st, go)

        metrics = {}
        for _, columns in st._columns_results:
            for column in columns:
                for call in column.metric.call_args_list:
                    metrics[call.args[0]] = call.args[1]
        assert metrics["Total Equity"] == "N/A"
        assert metrics["Daily Loss"] == "N/A"
        assert metrics["Total Portfolio Value"] == "N/A"
        assert metrics["Net P/L vs $1,000"] == "N/A"
        executor.portfolio.total_value.assert_not_called()

        position_tables = [
            call.args[0]
            for call in st.dataframe.call_args_list
            if call.args
            and isinstance(call.args[0], pd.DataFrame)
            and "Current Price" in call.args[0].columns
        ]
        assert len(position_tables) == 1
        assert position_tables[0].iloc[0]["Current Price"] == "N/A"
        assert position_tables[0].iloc[0]["Unrealized P/L %"] == "N/A"
