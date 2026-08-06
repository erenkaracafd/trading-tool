"""Characterization tests for terminal display functions — radar summary
and EOD report console rendering.

All output captured via capsys/stdout redirection. All exchange/portfolio/signal
behavior is mocked. No live requests.
"""

from __future__ import annotations

import io
from contextlib import redirect_stdout
from unittest.mock import MagicMock, patch

import pandas as pd
import pytest

from app import (
    StrategyConfig,
    TradeExecutor,
    print_eod_report_to_console,
    print_radar_summary,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _mock_executor(cfg=None):
    """Build a TradeExecutor-like mock with enough surface for display functions."""
    if cfg is None:
        cfg = StrategyConfig()
    mock = MagicMock(spec=TradeExecutor)
    mock.cfg = cfg
    mock.portfolio = MagicMock()
    mock.portfolio.cash = 750.0
    mock.portfolio.active_positions = {}
    mock.portfolio.total_value.return_value = 950.0
    mock.portfolio.side_of.return_value = None
    mock.trade_log = []
    return mock


def _signal_df(n=20):
    """Build a minimal DataFrame with the columns display functions expect."""
    import numpy as np
    rng = pd.date_range("2024-01-01", periods=n, freq="1h", tz="UTC")
    close = 100.0 * (1.001 ** np.arange(n))
    return pd.DataFrame(
        {
            "open": close * 0.999,
            "high": close * 1.005,
            "low": close * 0.995,
            "close": close,
            "volume": 5000.0,
            "rsi": np.full(n, 50.0),
            "macd": np.full(n, 0.5),
            "macd_signal": np.full(n, 0.3),
            "macd_hist": np.full(n, 0.2),
            "sma200": np.full(n, 98.0),
            "long_entry": np.full(n, False),
            "long_exit": np.full(n, False),
            "short_entry": np.full(n, False),
            "short_exit": np.full(n, False),
        },
        index=rng,
    )


# ---------------------------------------------------------------------------
# print_radar_summary
# ---------------------------------------------------------------------------

class TestPrintRadarSummary:
    """Characterize print_radar_summary terminal output."""

    def test_title_unchanged(self):
        """Radar title line is exactly as expected."""
        executor = _mock_executor()
        df = _signal_df()
        buf = io.StringIO()
        with redirect_stdout(buf):
            print_radar_summary({"BTC/USDT": df}, {}, executor)
        output = buf.getvalue()
        assert "Trade Tool — Multi-Asset Long/Short Radar" in output

    def test_header_line_unchanged(self):
        """Header with column names is exactly as expected."""
        executor = _mock_executor()
        df = _signal_df()
        buf = io.StringIO()
        with redirect_stdout(buf):
            print_radar_summary({"BTC/USDT": df}, {}, executor)
        output = buf.getvalue()
        assert "Symbol" in output
        assert "Price" in output
        assert "RSI" in output
        assert "MACD" in output
        assert "Position" in output
        assert "Sentiment" in output
        assert "Signal" in output

    def test_fng_available_formatting(self):
        """When fng is provided with value, it shows the value and classification."""
        executor = _mock_executor()
        df = _signal_df()
        buf = io.StringIO()
        with redirect_stdout(buf):
            print_radar_summary(
                {"BTC/USDT": df}, {}, executor,
                fng={"value": 25, "classification": "Fear"},
            )
        output = buf.getvalue()
        assert "Global Fear & Greed Index:" in output
        assert "25 (Fear)" in output

    def test_fng_unavailable_formatting(self):
        """When fng has None value, it shows 'unavailable' with the error."""
        executor = _mock_executor()
        df = _signal_df()
        buf = io.StringIO()
        with redirect_stdout(buf):
            print_radar_summary(
                {"BTC/USDT": df}, {}, executor,
                fng={"value": None, "error": "timeout"},
            )
        output = buf.getvalue()
        assert "unavailable (timeout)" in output

    def test_fng_none_omitted(self):
        """When fng is None (default), no FNG line is printed."""
        executor = _mock_executor()
        df = _signal_df()
        buf = io.StringIO()
        with redirect_stdout(buf):
            print_radar_summary({"BTC/USDT": df}, {}, executor, fng=None)
        output = buf.getvalue()
        assert "Fear & Greed" not in output

    def test_symbol_error_formatting(self):
        """Failed symbols appear with ERROR prefix."""
        executor = _mock_executor()
        df = _signal_df()
        buf = io.StringIO()
        with redirect_stdout(buf):
            print_radar_summary(
                {"BTC/USDT": df},
                {"ETH/USDT": "Network error while contacting binance: timeout"},
                executor,
            )
        output = buf.getvalue()
        assert "ETH/USDT" in output
        assert "ERROR:" in output
        assert "Network error" in output

    def test_position_flat_formatting(self):
        """When no position is held, position column shows 'flat'."""
        executor = _mock_executor()
        executor.portfolio.side_of.return_value = None
        df = _signal_df()
        buf = io.StringIO()
        with redirect_stdout(buf):
            print_radar_summary({"BTC/USDT": df}, {}, executor)
        output = buf.getvalue()
        # After the symbol name, there should be the price, then RSI, MACD, then 'flat'
        assert "flat" in output

    def test_sentiment_formatting(self):
        """Sentiment score appears formatted as +0.XX or -0.XX."""
        executor = _mock_executor()
        df = _signal_df()
        buf = io.StringIO()
        with redirect_stdout(buf):
            print_radar_summary(
                {"BTC/USDT": df}, {}, executor,
                sentiment_data={"BTC/USDT": {"sentiment_score": 0.35}},
            )
        output = buf.getvalue()
        assert "+0.35" in output

    def test_sentiment_unavailable_formatting(self):
        """When sentiment score is None, 'n/a' is displayed."""
        executor = _mock_executor()
        df = _signal_df()
        buf = io.StringIO()
        with redirect_stdout(buf):
            print_radar_summary(
                {"BTC/USDT": df}, {}, executor,
                sentiment_data={"BTC/USDT": {"sentiment_score": None}},
            )
        output = buf.getvalue()
        assert "n/a" in output

    def test_cash_line_formatting(self):
        """The portfolio summary line includes cash, active positions, total, net P/L."""
        executor = _mock_executor()
        executor.portfolio.cash = 750.0
        df = _signal_df()
        buf = io.StringIO()
        with redirect_stdout(buf):
            print_radar_summary({"BTC/USDT": df}, {}, executor)
        output = buf.getvalue()
        assert "Cash:" in output
        assert "Active positions:" in output
        assert "Total value:" in output
        assert "Net P/L:" in output

    def test_separator_width_is_112(self):
        """The separator lines are exactly 112 characters wide."""
        executor = _mock_executor()
        df = _signal_df()
        buf = io.StringIO()
        with redirect_stdout(buf):
            print_radar_summary({"BTC/USDT": df}, {}, executor)
        output = buf.getvalue()
        assert "=" * 112 in output
        assert "-" * 112 in output

    def test_empty_data_still_prints_header(self):
        """Even with empty data dict, the title and header print."""
        executor = _mock_executor()
        buf = io.StringIO()
        with redirect_stdout(buf):
            print_radar_summary({}, {}, executor)
        output = buf.getvalue()
        assert "Trade Tool — Multi-Asset Long/Short Radar" in output
        assert "Symbol" in output


# ---------------------------------------------------------------------------
# print_eod_report_to_console
# ---------------------------------------------------------------------------

class TestPrintEodReportToConsole:
    """Characterize print_eod_report_to_console behavior."""

    def test_delegates_to_report_generation(self):
        """Output contains the markdown report (proves delegation to generate + markdown)."""
        cfg = StrategyConfig()
        executor = _mock_executor(cfg)
        executor.portfolio.cash = 1000.0
        executor.portfolio.total_value.return_value = 1000.0
        df = _signal_df()
        buf = io.StringIO()
        with redirect_stdout(buf):
            print_eod_report_to_console(executor, {"BTC/USDT": df}, cfg)
        output = buf.getvalue()
        assert "# End-of-Day Analyst Report" in output

    def test_empty_data_handled(self):
        """When data is empty dict, function does not crash."""
        cfg = StrategyConfig()
        executor = _mock_executor(cfg)
        buf = io.StringIO()
        with redirect_stdout(buf):
            print_eod_report_to_console(executor, {}, cfg)
        output = buf.getvalue()
        # Should still produce a report header
        assert "# End-of-Day Analyst Report" in output
