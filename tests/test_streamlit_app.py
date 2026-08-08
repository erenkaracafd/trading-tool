"""Characterization tests for Streamlit app — imports, entrypoint, session state,
configuration sync, UI rendering paths, and export.

All streamlit, plotly, pipeline, and execution dependencies are fully mocked.
No live server, network, or exchange calls.
"""

from __future__ import annotations

import re
import sys
from unittest.mock import MagicMock, patch

import pytest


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
    figures (primary, RSI, MACD) can be interrogated separately.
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

    try:
        with patch("trade_tool.streamlit_app.TradeExecutor") as mock_te, \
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
             patch("trade_tool.streamlit_app.generate_eod_report",
                   return_value=overrides.get("report", [])) as mock_ger, \
             patch("trade_tool.streamlit_app.eod_report_to_markdown",
                   return_value="# report") as mock_md, \
             patch("trade_tool.streamlit_app.eod_report_to_csv",
                   return_value="csv") as mock_csv, \
             patch("trade_tool.streamlit_app.time.sleep") as mock_sleep:

            mock_cfg = MagicMock()
            mock_cfg.stop_loss_pct = 2.0
            mock_cfg.take_profit_pct = 5.0
            mock_cfg.max_concurrent_positions = 4
            mock_cfg.allocation_per_trade = 250.0
            mock_cfg.enable_sentiment_filter = True
            mock_cfg.sentiment_reject_threshold = 0.2
            mock_cfg.initial_cash = 1000.0
            mock_sc.return_value = mock_cfg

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
            mocks["generate_eod_report"] = mock_ger
            mocks["eod_report_to_markdown"] = mock_md
            mocks["eod_report_to_csv"] = mock_csv
            mocks["sleep"] = mock_sleep
            mocks["cfg"] = mock_cfg
            mocks["main_executor"] = main_executor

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
        st.sidebar.number_input.side_effect = [2.5, 6.0, 3, 300.0]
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
                 patch("trade_tool.streamlit_app.generate_eod_report", return_value=[]), \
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
        from trade_tool.config import DEFAULT_LIMIT
        assert args[2] == DEFAULT_LIMIT
        assert args[3] is mocks["cfg"]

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

    def test_three_figures_created(self):
        st, go, mocks = self._run_chart()
        assert go.Figure.call_count == 3
        assert len(go._figures) == 3

    def test_primary_figure_traces(self):
        st, go, mocks = self._run_chart()
        go.Candlestick.assert_called()
        assert go.Scatter.call_count >= 5   # SMA + 4 markers + RSI/MACD

    def test_rsi_figure_has_two_hlines(self):
        st, go, mocks = self._run_chart()
        assert go._figures[1].add_hline.call_count == 2

    def test_macd_figure_traces(self):
        st, go, mocks = self._run_chart()
        assert go._figures[2].add_trace.call_count == 3

    def test_all_three_charts_rendered(self):
        st, go, mocks = self._run_chart()
        st.plotly_chart.assert_called()
        # Sub-charts rendered through the first st.columns(2) (RSI/MACD)
        two_col_results = [cols for n, cols in st._columns_results if n == 2]
        rsi_col, macd_col = two_col_results[0]
        assert rsi_col.plotly_chart.called or macd_col.plotly_chart.called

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
    """Characterize EOD report rendering in Streamlit."""

    def test_empty_report_shows_info(self):
        st = _make_mock_streamlit_module()
        go = _make_mock_plotly_module()
        df = _mock_df()

        _run_with_mocks(
            st, go,
            run_scan=({"BTC/USDT": df}, {}),
            gather_sentiment=({"BTC/USDT": {}},
                              {"value": 50, "classification": "Neutral"}),
            report=[],
        )
        st.info.assert_called()

    def test_export_buttons_exact_args(self):
        st = _make_mock_streamlit_module()
        go = _make_mock_plotly_module()
        df = _mock_df()

        report_entry = {
            "position_id": 1, "symbol": "BTC/USDT", "side": "LONG",
            "entry_time": "2024-01-01T00:00:00+00:00",
            "exit_time": "2024-01-02T00:00:00+00:00",
            "entry_price": 50000.0, "exit_price": 55000.0,
            "pnl_pct": 10.0, "reason": "TAKE_PROFIT",
            "analysis": "Take profit hit.",
        }

        st, go, mocks = _run_with_mocks(
            st, go,
            run_scan=({"BTC/USDT": df}, {}),
            gather_sentiment=({"BTC/USDT": {}},
                              {"value": 50, "classification": "Neutral"}),
            report=[report_entry],
        )

        # Export section reached
        st.subheader.assert_any_call("Export")

        # Underlying report functions called with correct args
        mocks["eod_report_to_markdown"].assert_called_once()
        md_args = mocks["eod_report_to_markdown"].call_args[0]
        assert md_args[0] == [report_entry]
        assert md_args[1] is st.session_state["executor"].portfolio
        assert isinstance(md_args[2], dict)

        mocks["eod_report_to_csv"].assert_called_once_with([report_entry])

        # Export is the LAST st.columns(2) call
        two_col_results = [cols for n, cols in st._columns_results if n == 2]
        md_col, csv_col = two_col_results[-1]

        md_col.download_button.assert_called_once()
        md_args, md_kw = md_col.download_button.call_args
        assert md_args[0] == "⬇️ Export Report (Markdown)"
        assert md_kw["data"] == "# report"
        assert md_kw["mime"] == "text/markdown"
        assert md_kw["width"] == "stretch"
        assert re.match(r"^eod_report_\d{8}_\d{4}\.md$", md_kw["file_name"])

        csv_col.download_button.assert_called_once()
        csv_args, csv_kw = csv_col.download_button.call_args
        assert csv_args[0] == "⬇️ Export Report (CSV)"
        assert csv_kw["data"] == "csv"
        assert csv_kw["mime"] == "text/csv"
        assert csv_kw["width"] == "stretch"
        assert re.match(r"^eod_report_\d{8}_\d{4}\.csv$", csv_kw["file_name"])

    def test_report_delegates_to_eod_generation(self):
        st = _make_mock_streamlit_module()
        go = _make_mock_plotly_module()
        df = _mock_df()

        st, go, mocks = _run_with_mocks(
            st, go,
            run_scan=({"BTC/USDT": df}, {}),
            gather_sentiment=({"BTC/USDT": {}},
                              {"value": 50, "classification": "Neutral"}),
            report=[],
        )

        mocks["generate_eod_report"].assert_called_once()
        args = mocks["generate_eod_report"].call_args[0]
        assert args[0] is st.session_state["executor"].trade_log
        assert "BTC/USDT" in args[1]
        assert args[2] is not None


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
