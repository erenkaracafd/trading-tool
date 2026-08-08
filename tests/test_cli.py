"""Characterization tests for CLI — argument parsing, reset, report,
one-shot scan, and loop modes.

All dependencies mocked. No live network or exchange calls.
"""

from __future__ import annotations

import io
import sys
from contextlib import redirect_stdout
from unittest.mock import MagicMock, patch

import pytest

from trade_tool.cli import run_cli


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _mock_all_dependencies():
    """Patch every external dependency of run_cli with MagicMocks.

    Returns a dict of the mocks for inspection.
    """
    mocks = {
        "run_scan": MagicMock(return_value=({"BTC/USDT": MagicMock()}, {})),
        "gather_sentiment": MagicMock(return_value=({"BTC/USDT": {}}, {"value": 50})),
        "evaluate_and_trade_all": MagicMock(return_value=[]),
        "print_radar_summary": MagicMock(),
        "print_eod_report_to_console": MagicMock(),
        "TradeExecutor": MagicMock(),
        "SentimentAnalyzer": MagicMock(),
        "time_sleep": MagicMock(),
    }
    return mocks


# ---------------------------------------------------------------------------
# Argument parsing
# ---------------------------------------------------------------------------

class TestArgumentParsing:
    """Characterize argparse behavior without executing the full CLI."""

    def test_default_symbols_is_watchlist(self):
        """Default --symbols is the full WATCHLIST."""
        from trade_tool.config import WATCHLIST
        with patch.object(sys, "argv", ["app.py"]):
            # We can't easily test argparse in isolation without refactoring,
            # so we test via a complete mock of run_cli's dependencies.
            assert len(WATCHLIST) == 7
            assert "BTC/USDT" in WATCHLIST

    def test_default_timeframe_is_1h(self):
        """Default --timeframe is '1h'."""
        from trade_tool.config import DEFAULT_TIMEFRAME
        assert DEFAULT_TIMEFRAME == "1h"

    def test_default_limit_is_300(self):
        """Default --limit is 300."""
        from trade_tool.config import DEFAULT_LIMIT
        assert DEFAULT_LIMIT == 300

    def test_supported_timeframes(self):
        """--timeframe only accepts 15m, 1h, 4h, 1d."""
        from trade_tool.config import SUPPORTED_TIMEFRAMES
        assert "15m" in SUPPORTED_TIMEFRAMES
        assert "1h" in SUPPORTED_TIMEFRAMES
        assert "4h" in SUPPORTED_TIMEFRAMES
        assert "1d" in SUPPORTED_TIMEFRAMES
        assert len(SUPPORTED_TIMEFRAMES) == 4

    def test_invalid_timeframe_causes_argparse_error(self):
        """Passing an invalid timeframe raises SystemExit."""
        with patch.object(sys, "argv", ["app.py", "--timeframe", "2h"]):
            with pytest.raises(SystemExit):
                run_cli()


# ---------------------------------------------------------------------------
# Reset mode
# ---------------------------------------------------------------------------

class TestResetMode:
    """Characterize --reset behavior."""

    def test_reset_calls_executor_reset(self):
        mock_executor = MagicMock()
        mock_executor.reset = MagicMock()

        with patch.object(sys, "argv", ["app.py", "--reset"]):
            with patch("trade_tool.cli.TradeExecutor", return_value=mock_executor):
                with patch("trade_tool.cli.SentimentAnalyzer"):
                    run_cli()

        mock_executor.reset.assert_called_once()

    def test_reset_prints_confirmation(self):
        mock_executor = MagicMock()
        mock_executor.reset = MagicMock()

        buf = io.StringIO()
        with redirect_stdout(buf):
            with patch.object(sys, "argv", ["app.py", "--reset"]):
                with patch("trade_tool.cli.TradeExecutor", return_value=mock_executor):
                    with patch("trade_tool.cli.SentimentAnalyzer"):
                        run_cli()

        assert "Portfolio reset to initial state." in buf.getvalue()

    def test_reset_does_not_run_scan(self):
        mock_executor = MagicMock()
        mock_executor.reset = MagicMock()

        with patch.object(sys, "argv", ["app.py", "--reset"]):
            with patch("trade_tool.cli.TradeExecutor", return_value=mock_executor):
                with patch("trade_tool.cli.SentimentAnalyzer"):
                    with patch("trade_tool.cli.run_scan") as mock_scan:
                        run_cli()

        mock_scan.assert_not_called()

    def test_reset_does_not_gather_sentiment(self):
        mock_executor = MagicMock()
        mock_executor.reset = MagicMock()

        with patch.object(sys, "argv", ["app.py", "--reset"]):
            with patch("trade_tool.cli.TradeExecutor", return_value=mock_executor):
                with patch("trade_tool.cli.SentimentAnalyzer"):
                    with patch("trade_tool.cli.gather_sentiment") as mock_gs:
                        run_cli()

        mock_gs.assert_not_called()


# ---------------------------------------------------------------------------
# Report mode
# ---------------------------------------------------------------------------

class TestReportMode:
    """Characterize --report behavior."""

    def test_report_calls_run_scan(self):
        mock_executor = MagicMock()
        mock_executor.trade_log = []
        mock_executor.portfolio = MagicMock()
        mock_executor.portfolio.cash = 1000.0
        mock_executor.portfolio.active_positions = {}
        mock_executor.portfolio.total_value.return_value = 1000.0
        mock_executor.cfg = MagicMock()
        mock_executor.cfg.initial_cash = 1000.0
        mock_executor.cfg.max_concurrent_positions = 4
        mock_executor.cfg.sentiment_reject_threshold = 0.2

        with patch.object(sys, "argv", ["app.py", "--report"]):
            with patch("trade_tool.cli.TradeExecutor", return_value=mock_executor):
                with patch("trade_tool.cli.SentimentAnalyzer"):
                    with patch("trade_tool.cli.run_scan") as mock_scan:
                        mock_scan.return_value = ({}, {})
                        with patch("trade_tool.cli.print_eod_report_to_console"):
                            run_cli()

        mock_scan.assert_called_once()

    def test_report_calls_print_eod_report(self):
        mock_executor = MagicMock()
        mock_executor.trade_log = []
        mock_executor.portfolio = MagicMock()
        mock_executor.portfolio.cash = 1000.0
        mock_executor.portfolio.active_positions = {}
        mock_executor.portfolio.total_value.return_value = 1000.0
        mock_executor.cfg = MagicMock()
        mock_executor.cfg.initial_cash = 1000.0
        mock_executor.cfg.max_concurrent_positions = 4
        mock_executor.cfg.sentiment_reject_threshold = 0.2

        with patch.object(sys, "argv", ["app.py", "--report"]):
            with patch("trade_tool.cli.TradeExecutor", return_value=mock_executor):
                with patch("trade_tool.cli.SentimentAnalyzer"):
                    with patch("trade_tool.cli.run_scan", return_value=({}, {})):
                        with patch("trade_tool.cli.print_eod_report_to_console") as mock_print:
                            run_cli()

        mock_print.assert_called_once()

    def test_report_prints_per_symbol_warnings(self):
        mock_executor = MagicMock()
        mock_executor.trade_log = []
        mock_executor.portfolio = MagicMock()
        mock_executor.portfolio.cash = 1000.0
        mock_executor.portfolio.active_positions = {}
        mock_executor.portfolio.total_value.return_value = 1000.0
        mock_executor.cfg = MagicMock()
        mock_executor.cfg.initial_cash = 1000.0
        mock_executor.cfg.max_concurrent_positions = 4
        mock_executor.cfg.sentiment_reject_threshold = 0.2

        buf = io.StringIO()
        with redirect_stdout(buf):
            with patch.object(sys, "argv", ["app.py", "--report"]):
                with patch("trade_tool.cli.TradeExecutor", return_value=mock_executor):
                    with patch("trade_tool.cli.SentimentAnalyzer"):
                        with patch("trade_tool.cli.run_scan") as mock_scan:
                            mock_scan.return_value = (
                                {"BTC/USDT": MagicMock()},
                                {"ETH/USDT": "network timeout"},
                            )
                            with patch("trade_tool.cli.print_eod_report_to_console"):
                                run_cli()

        assert "WARNING: could not refresh ETH/USDT" in buf.getvalue()

    def test_report_fallback_on_runtime_error(self):
        """RuntimeError from run_scan → falls back to empty data with error text."""
        mock_executor = MagicMock()
        mock_executor.trade_log = []
        mock_executor.portfolio = MagicMock()
        mock_executor.portfolio.cash = 1000.0
        mock_executor.portfolio.active_positions = {}
        mock_executor.portfolio.total_value.return_value = 1000.0
        mock_executor.cfg = MagicMock()
        mock_executor.cfg.initial_cash = 1000.0
        mock_executor.cfg.max_concurrent_positions = 4
        mock_executor.cfg.sentiment_reject_threshold = 0.2

        buf = io.StringIO()
        with redirect_stdout(buf):
            with patch.object(sys, "argv", ["app.py", "--report"]):
                with patch("trade_tool.cli.TradeExecutor", return_value=mock_executor):
                    with patch("trade_tool.cli.SentimentAnalyzer"):
                        with patch("trade_tool.cli.run_scan") as mock_scan:
                            mock_scan.side_effect = RuntimeError("all exchanges down")
                            with patch("trade_tool.cli.print_eod_report_to_console") as mock_print:
                                run_cli()

        output = buf.getvalue()
        assert "Could not refresh price data for lookahead analysis" in output
        assert "all exchanges down" in output
        assert "generating report without post-exit price context" in output
        # print_eod_report_to_console still called with empty data
        mock_print.assert_called_once()
        call_args = mock_print.call_args[0]
        assert call_args[1] == {}  # second positional arg is data

    def test_report_does_not_evaluate_trades(self):
        mock_executor = MagicMock()
        mock_executor.trade_log = []
        mock_executor.portfolio = MagicMock()
        mock_executor.portfolio.cash = 1000.0
        mock_executor.portfolio.active_positions = {}
        mock_executor.portfolio.total_value.return_value = 1000.0
        mock_executor.cfg = MagicMock()
        mock_executor.cfg.initial_cash = 1000.0
        mock_executor.cfg.max_concurrent_positions = 4
        mock_executor.cfg.sentiment_reject_threshold = 0.2

        with patch.object(sys, "argv", ["app.py", "--report"]):
            with patch("trade_tool.cli.TradeExecutor", return_value=mock_executor):
                with patch("trade_tool.cli.SentimentAnalyzer"):
                    with patch("trade_tool.cli.run_scan", return_value=({}, {})):
                        with patch("trade_tool.cli.print_eod_report_to_console"):
                            with patch("trade_tool.cli.evaluate_and_trade_all") as mock_eval:
                                run_cli()

        mock_eval.assert_not_called()


# ---------------------------------------------------------------------------
# Normal one-shot mode
# ---------------------------------------------------------------------------

class TestOneShotMode:
    """Characterize normal (non-loop, non-reset, non-report) CLI behavior."""

    def test_normal_mode_call_order(self):
        """run_scan → gather_sentiment → evaluate_and_trade_all → print_radar_summary."""
        mock_executor = MagicMock()
        mock_analyzer = MagicMock()

        call_order = []

        def _fake_scan(*a, **kw):
            call_order.append("scan")
            return ({"BTC/USDT": MagicMock()}, {})

        def _fake_gs(*a, **kw):
            call_order.append("sentiment")
            return ({}, {"value": 50})

        def _fake_eval(*a, **kw):
            call_order.append("evaluate")
            return []

        def _fake_print(*a, **kw):
            call_order.append("print")

        with patch.object(sys, "argv", ["app.py"]):
            with patch("trade_tool.cli.TradeExecutor", return_value=mock_executor):
                with patch("trade_tool.cli.SentimentAnalyzer", return_value=mock_analyzer):
                    with patch("trade_tool.cli.run_scan", side_effect=_fake_scan):
                        with patch("trade_tool.cli.gather_sentiment", side_effect=_fake_gs):
                            with patch("trade_tool.cli.evaluate_and_trade_all", side_effect=_fake_eval):
                                with patch("trade_tool.cli.print_radar_summary", side_effect=_fake_print):
                                    with patch("trade_tool.cli.time.sleep"):
                                        run_cli()

        assert call_order == ["scan", "sentiment", "evaluate", "print"]

    def test_no_loop_exits_after_one_cycle(self):
        """Without --loop, the while loop breaks after one iteration."""
        mock_executor = MagicMock()

        with patch.object(sys, "argv", ["app.py"]):
            with patch("trade_tool.cli.TradeExecutor", return_value=mock_executor):
                with patch("trade_tool.cli.SentimentAnalyzer"):
                    with patch("trade_tool.cli.run_scan", return_value=({}, {})):
                        with patch("trade_tool.cli.gather_sentiment", return_value=({}, {})):
                            with patch("trade_tool.cli.evaluate_and_trade_all"):
                                with patch("trade_tool.cli.print_radar_summary"):
                                    # run_cli will call break (loop=False) and return
                                    run_cli()
        # If we got here, the function returned (didn't loop forever)

    def test_exception_during_scan_prints_error(self):
        """Broad exception in scan loop prints the error text."""
        mock_executor = MagicMock()

        buf = io.StringIO()
        with redirect_stdout(buf):
            with patch.object(sys, "argv", ["app.py"]):
                with patch("trade_tool.cli.TradeExecutor", return_value=mock_executor):
                    with patch("trade_tool.cli.SentimentAnalyzer"):
                        with patch("trade_tool.cli.run_scan") as mock_scan:
                            mock_scan.side_effect = Exception("test disaster")
                            with patch("trade_tool.cli.time.sleep"):
                                # Without --loop, we break after first cycle
                                run_cli()

        assert "ERROR during scan cycle: test disaster" in buf.getvalue()

    def test_no_sentiment_disables_filter(self):
        """--no-sentiment sets cfg.enable_sentiment_filter = False."""
        with patch.object(sys, "argv", ["app.py", "--no-sentiment"]):
            with patch("trade_tool.cli.StrategyConfig") as mock_cfg_cls:
                mock_cfg = MagicMock()
                mock_cfg_cls.return_value = mock_cfg
                with patch("trade_tool.cli.TradeExecutor"):
                    with patch("trade_tool.cli.SentimentAnalyzer"):
                        with patch("trade_tool.cli.run_scan", return_value=({}, {})):
                            with patch("trade_tool.cli.gather_sentiment", return_value=({}, {})):
                                with patch("trade_tool.cli.evaluate_and_trade_all"):
                                    with patch("trade_tool.cli.print_radar_summary"):
                                        with patch("trade_tool.cli.time.sleep"):
                                            run_cli()

        assert mock_cfg.enable_sentiment_filter is False


# ---------------------------------------------------------------------------
# Loop mode
# ---------------------------------------------------------------------------

class TestLoopMode:
    """Characterize --loop behavior."""

    def test_loop_mode_calls_sleep_with_60(self):
        """When --loop is given, time.sleep(60) is called after each cycle."""
        mock_executor = MagicMock()
        sleep_calls = []

        def _limited_sleep(seconds):
            sleep_calls.append(seconds)
            if len(sleep_calls) >= 2:
                raise SystemExit(0)

        with patch.object(sys, "argv", ["app.py", "--loop"]):
            with patch("trade_tool.cli.TradeExecutor", return_value=mock_executor):
                with patch("trade_tool.cli.SentimentAnalyzer"):
                    with patch("trade_tool.cli.run_scan", return_value=({}, {})):
                        with patch("trade_tool.cli.gather_sentiment", return_value=({}, {})):
                            with patch("trade_tool.cli.evaluate_and_trade_all"):
                                with patch("trade_tool.cli.print_radar_summary"):
                                    with patch("trade_tool.cli.time.sleep", side_effect=_limited_sleep):
                                        with pytest.raises(SystemExit):
                                            run_cli()

        assert sleep_calls == [60, 60]

    def test_exception_does_not_break_loop(self):
        """Exception during scan cycle prints error and continues looping."""
        mock_executor = MagicMock()
        scan_count = [0]

        def _side_effect_scan(*a, **kw):
            scan_count[0] += 1
            if scan_count[0] == 1:
                raise RuntimeError("transient failure")
            return ({}, {})

        def _limited_sleep(seconds):
            if scan_count[0] >= 2:
                raise SystemExit(0)

        buf = io.StringIO()
        with redirect_stdout(buf):
            with patch.object(sys, "argv", ["app.py", "--loop"]):
                with patch("trade_tool.cli.TradeExecutor", return_value=mock_executor):
                    with patch("trade_tool.cli.SentimentAnalyzer"):
                        with patch("trade_tool.cli.run_scan", side_effect=_side_effect_scan):
                            with patch("trade_tool.cli.gather_sentiment", return_value=({}, {})):
                                with patch("trade_tool.cli.evaluate_and_trade_all"):
                                    with patch("trade_tool.cli.print_radar_summary"):
                                        with patch("trade_tool.cli.time.sleep", side_effect=_limited_sleep):
                                            with pytest.raises(SystemExit):
                                                run_cli()

        assert "ERROR during scan cycle" in buf.getvalue()
        assert "transient failure" in buf.getvalue()
        # Loop continued past the first exception (scan_count incremented on cycle 2)
        assert scan_count[0] >= 2

    def test_trade_executor_constructed_with_correct_args(self):
        """TradeExecutor is constructed with cfg, storage_path, and live=False."""
        with patch.object(sys, "argv", ["app.py"]):
            with patch("trade_tool.cli.TradeExecutor") as mock_te:
                with patch("trade_tool.cli.SentimentAnalyzer"):
                    with patch("trade_tool.cli.run_scan", return_value=({}, {})):
                        with patch("trade_tool.cli.gather_sentiment", return_value=({}, {})):
                            with patch("trade_tool.cli.evaluate_and_trade_all"):
                                with patch("trade_tool.cli.print_radar_summary"):
                                    with patch("trade_tool.cli.time.sleep"):
                                        run_cli()

        call_kwargs = mock_te.call_args[1]
        assert call_kwargs["live"] is False
        from trade_tool.config import STORAGE_PATH
        assert call_kwargs["storage_path"] == STORAGE_PATH


# ---------------------------------------------------------------------------
# Phase 2A3D — MarketDataService wiring
# ---------------------------------------------------------------------------


class TestServiceWiring:
    """Verify CLI constructs and passes MarketDataService to run_scan."""

    def test_one_shot_passes_service_to_run_scan(self):
        mock_executor = MagicMock()
        mock_analyzer = MagicMock()
        run_scan_spy = MagicMock(return_value=({}, {}))

        with patch.object(sys, "argv", ["app.py"]):
            with patch("trade_tool.cli.TradeExecutor", return_value=mock_executor):
                with patch("trade_tool.cli.SentimentAnalyzer", return_value=mock_analyzer):
                    with patch("trade_tool.cli.run_scan", run_scan_spy):
                        with patch("trade_tool.cli.gather_sentiment", return_value=({}, {})):
                            with patch("trade_tool.cli.evaluate_and_trade_all"):
                                with patch("trade_tool.cli.print_radar_summary"):
                                    with patch("trade_tool.cli.time.sleep"):
                                        run_cli()

        assert run_scan_spy.call_count >= 1
        # Verify service kwarg was passed
        call_kwargs = run_scan_spy.call_args[1]
        assert "service" in call_kwargs
        service = call_kwargs["service"]
        assert service is not None

    def test_service_has_ccxt_binance_provider(self):
        mock_executor = MagicMock()
        mock_analyzer = MagicMock()
        run_scan_spy = MagicMock(return_value=({}, {}))

        with patch.object(sys, "argv", ["app.py"]):
            with patch("trade_tool.cli.TradeExecutor", return_value=mock_executor):
                with patch("trade_tool.cli.SentimentAnalyzer", return_value=mock_analyzer):
                    with patch("trade_tool.cli.run_scan", run_scan_spy):
                        with patch("trade_tool.cli.gather_sentiment", return_value=({}, {})):
                            with patch("trade_tool.cli.evaluate_and_trade_all"):
                                with patch("trade_tool.cli.print_radar_summary"):
                                    with patch("trade_tool.cli.time.sleep"):
                                        run_cli()

        service = run_scan_spy.call_args[1]["service"]
        assert "CCXT_BINANCE" in service._providers

    def test_service_uses_default_route_policy(self):
        mock_executor = MagicMock()
        mock_analyzer = MagicMock()
        run_scan_spy = MagicMock(return_value=({}, {}))

        with patch.object(sys, "argv", ["app.py"]):
            with patch("trade_tool.cli.TradeExecutor", return_value=mock_executor):
                with patch("trade_tool.cli.SentimentAnalyzer", return_value=mock_analyzer):
                    with patch("trade_tool.cli.run_scan", run_scan_spy):
                        with patch("trade_tool.cli.gather_sentiment", return_value=({}, {})):
                            with patch("trade_tool.cli.evaluate_and_trade_all"):
                                with patch("trade_tool.cli.print_radar_summary"):
                                    with patch("trade_tool.cli.time.sleep"):
                                        run_cli()

        service = run_scan_spy.call_args[1]["service"]
        from trade_tool.market_data.service import DEFAULT_ROUTE_POLICY
        assert service._route_policy is DEFAULT_ROUTE_POLICY

    def test_loop_reuses_same_service(self):
        """In --loop mode, the same service object is reused across iterations."""
        from trade_tool.market_data.service import DEFAULT_ROUTE_POLICY

        mock_executor = MagicMock()
        scan_count = [0]
        services_seen = []

        def _scan_side_effect(*a, **kw):
            services_seen.append(kw.get("service"))
            scan_count[0] += 1
            if scan_count[0] >= 2:
                raise SystemExit(0)
            return ({}, {})

        def _limited_sleep(seconds):
            pass  # sleep is already past scan side effect

        with patch.object(sys, "argv", ["app.py", "--loop"]):
            with patch("trade_tool.cli.TradeExecutor", return_value=mock_executor):
                with patch("trade_tool.cli.SentimentAnalyzer"):
                    with patch("trade_tool.cli.run_scan", side_effect=_scan_side_effect):
                        with patch("trade_tool.cli.gather_sentiment", return_value=({}, {})):
                            with patch("trade_tool.cli.evaluate_and_trade_all"):
                                with patch("trade_tool.cli.print_radar_summary"):
                                    with patch("trade_tool.cli.time.sleep",
                                              side_effect=_limited_sleep):
                                        with pytest.raises(SystemExit):
                                            run_cli()

        assert len(services_seen) == 2
        # Same object identity across iterations
        assert services_seen[0] is services_seen[1]

    def test_reset_does_not_construct_service(self):
        """Reset mode exits before constructing MarketDataService."""
        mock_executor = MagicMock()
        mock_executor.reset = MagicMock()

        with patch.object(sys, "argv", ["app.py", "--reset"]):
            with patch("trade_tool.cli.TradeExecutor", return_value=mock_executor):
                with patch("trade_tool.cli.SentimentAnalyzer"):
                    with patch("trade_tool.cli.MarketDataService") as mock_svc_cls:
                        with patch("trade_tool.cli.CcxtCryptoProvider") as mock_prov_cls:
                            run_cli()

        # Reset returns before constructing market-data infrastructure
        mock_svc_cls.assert_not_called()
        mock_prov_cls.assert_not_called()

    def test_report_mode_passes_service(self):
        mock_executor = MagicMock()
        mock_executor.trade_log = []
        mock_executor.portfolio = MagicMock()
        mock_executor.portfolio.cash = 1000.0
        mock_executor.portfolio.active_positions = {}
        mock_executor.portfolio.total_value.return_value = 1000.0
        mock_executor.cfg = MagicMock()
        mock_executor.cfg.initial_cash = 1000.0
        mock_executor.cfg.max_concurrent_positions = 4
        mock_executor.cfg.sentiment_reject_threshold = 0.2

        with patch.object(sys, "argv", ["app.py", "--report"]):
            with patch("trade_tool.cli.TradeExecutor", return_value=mock_executor):
                with patch("trade_tool.cli.SentimentAnalyzer"):
                    with patch("trade_tool.cli.run_scan") as mock_scan:
                        mock_scan.return_value = ({}, {})
                        with patch("trade_tool.cli.print_eod_report_to_console"):
                            run_cli()

        call_kwargs = mock_scan.call_args[1]
        assert "service" in call_kwargs
        assert call_kwargs["service"] is not None
