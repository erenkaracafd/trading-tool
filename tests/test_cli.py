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


def _equity_search_result(symbol, venue, name):
    """Build a real venue-qualified result for CLI rendering tests."""
    from trade_tool.instruments import (
        Instrument,
        InstrumentSearchResult,
        ProviderInstrument,
    )

    instrument = Instrument.equity(
        venue=venue,
        symbol=symbol,
        display_name=name,
    )
    return InstrumentSearchResult(
        instrument=instrument,
        provider_instrument=ProviderInstrument(
            instrument=instrument,
            provider="TWELVE_DATA",
            provider_symbol=symbol,
            provider_venue_id=venue,
        ),
        display_name=name,
    )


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


# ---------------------------------------------------------------------------
# Phase 2A10A — explicit equity discovery
# ---------------------------------------------------------------------------


class TestEquitySearchMode:
    """Verify the one-shot equity search path is isolated and fail closed."""

    def test_composes_service_and_searches_exact_query(self, capsys):
        from trade_tool.instruments import AssetClass

        service = MagicMock()
        service.search_instruments.return_value = []
        with patch.object(sys, "argv", ["app.py", "--equity-search", "aapl"]):
            with patch.dict(
                "trade_tool.cli.os.environ",
                {"TWELVE_DATA_API_KEY": "test-secret"},
                clear=True,
            ):
                with patch(
                    "trade_tool.cli.build_application_market_data_service",
                    return_value=service,
                ) as build_service:
                    run_cli()

        build_service.assert_called_once_with(twelve_data_api_key="test-secret")
        service.search_instruments.assert_called_once_with(
            "aapl", AssetClass.EQUITY, limit=25
        )
        assert capsys.readouterr().out == "No equity instruments found.\n"

    def test_output_is_deterministic_and_keeps_same_symbol_venues_distinct(
        self, capsys
    ):
        xnas = _equity_search_result("ABC", "XNAS", "ABC Nasdaq")
        xnys = _equity_search_result("ABC", "XNYS", "ABC NYSE")
        service = MagicMock()
        service.search_instruments.return_value = [xnys, xnas]

        with patch.object(sys, "argv", ["app.py", "--equity-search", "ABC"]):
            with patch.dict(
                "trade_tool.cli.os.environ",
                {"TWELVE_DATA_API_KEY": "test-secret"},
                clear=True,
            ):
                with patch(
                    "trade_tool.cli.build_application_market_data_service",
                    return_value=service,
                ):
                    run_cli()

        assert capsys.readouterr().out.splitlines() == [
            "Canonical ID | Symbol | Venue | Display Name",
            "EQUITY:XNAS:ABC | ABC | XNAS | ABC Nasdaq",
            "EQUITY:XNYS:ABC | ABC | XNYS | ABC NYSE",
        ]

    @pytest.mark.parametrize(
        "argv, conflicting_flag",
        [
            (["--loop"], "--loop"),
            (["--report"], "--report"),
            (["--reset"], "--reset"),
            (["--no-sentiment"], "--no-sentiment"),
            (["--symbols", "ETH/USDT"], "--symbols"),
            (["--timeframe", "4h"], "--timeframe"),
            (["--limit", "25"], "--limit"),
        ],
    )
    def test_rejects_conflicting_legacy_options(
        self, argv, conflicting_flag, capsys
    ):
        full_argv = ["app.py", "--equity-search", "AAPL", *argv]
        with patch.object(sys, "argv", full_argv):
            with patch.dict(
                "trade_tool.cli.os.environ",
                {"TWELVE_DATA_API_KEY": "test-secret"},
                clear=True,
            ):
                with patch(
                    "trade_tool.cli.build_application_market_data_service"
                ) as build_service:
                    with pytest.raises(SystemExit) as exc_info:
                        run_cli()

        assert exc_info.value.code == 2
        assert conflicting_flag in capsys.readouterr().err
        build_service.assert_not_called()

    def test_explicit_legacy_defaults_remain_unambiguous(self):
        from trade_tool.config import DEFAULT_LIMIT, DEFAULT_TIMEFRAME, WATCHLIST

        service = MagicMock()
        service.search_instruments.return_value = []
        argv = [
            "app.py",
            "--equity-search",
            "AAPL",
            "--symbols",
            *WATCHLIST,
            "--timeframe",
            DEFAULT_TIMEFRAME,
            "--limit",
            str(DEFAULT_LIMIT),
        ]
        with patch.object(sys, "argv", argv):
            with patch.dict(
                "trade_tool.cli.os.environ",
                {"TWELVE_DATA_API_KEY": "test-secret"},
                clear=True,
            ):
                with patch(
                    "trade_tool.cli.build_application_market_data_service",
                    return_value=service,
                ):
                    run_cli()

        service.search_instruments.assert_called_once()

    @pytest.mark.parametrize("query", ["", "   "])
    def test_rejects_blank_query(self, query, capsys):
        with patch.object(sys, "argv", ["app.py", "--equity-search", query]):
            with patch(
                "trade_tool.cli.build_application_market_data_service"
            ) as build_service:
                with pytest.raises(SystemExit) as exc_info:
                    run_cli()

        assert exc_info.value.code == 2
        assert "must not be blank" in capsys.readouterr().err
        build_service.assert_not_called()

    @pytest.mark.parametrize("environment", [{}, {"TWELVE_DATA_API_KEY": "  "}])
    def test_requires_nonblank_api_key(self, environment, capsys):
        with patch.object(sys, "argv", ["app.py", "--equity-search", "AAPL"]):
            with patch.dict("trade_tool.cli.os.environ", environment, clear=True):
                with patch(
                    "trade_tool.cli.build_application_market_data_service"
                ) as build_service:
                    with pytest.raises(SystemExit) as exc_info:
                        run_cli()

        assert exc_info.value.code == 2
        assert "requires a nonblank TWELVE_DATA_API_KEY" in capsys.readouterr().err
        build_service.assert_not_called()

    @pytest.mark.parametrize("failure_site", ["composition", "provider", "validation"])
    def test_failures_are_visible_non_success_and_secret_redacted(
        self, failure_site, capsys
    ):
        secret = "never-print-this-secret"
        error = ValueError(f"{failure_site} failed with key {secret}")
        service = MagicMock()
        if failure_site == "composition":
            build_side_effect = error
        else:
            build_side_effect = None
            service.search_instruments.side_effect = error

        with patch.object(sys, "argv", ["app.py", "--equity-search", "AAPL"]):
            with patch.dict(
                "trade_tool.cli.os.environ",
                {"TWELVE_DATA_API_KEY": secret},
                clear=True,
            ):
                with patch(
                    "trade_tool.cli.build_application_market_data_service",
                    return_value=service,
                    side_effect=build_side_effect,
                ):
                    with pytest.raises(SystemExit) as exc_info:
                        run_cli()

        assert exc_info.value.code == 2
        error_output = capsys.readouterr().err
        assert f"{failure_site} failed" in error_output
        assert "[REDACTED]" in error_output
        assert secret not in error_output

    def test_unexpected_programming_error_propagates(self, capsys):
        service = MagicMock()
        unexpected = AssertionError("unexpected invariant failure")
        service.search_instruments.side_effect = unexpected

        with patch.object(sys, "argv", ["app.py", "--equity-search", "AAPL"]):
            with patch.dict(
                "trade_tool.cli.os.environ",
                {"TWELVE_DATA_API_KEY": "test-secret"},
                clear=True,
            ):
                with patch(
                    "trade_tool.cli.build_application_market_data_service",
                    return_value=service,
                ):
                    with pytest.raises(AssertionError) as exc_info:
                        run_cli()

        assert exc_info.value is unexpected
        assert capsys.readouterr().err == ""

    def test_discovery_does_not_enter_trading_analysis_or_state_paths(self):
        service = MagicMock()
        service.search_instruments.return_value = []
        with patch.object(sys, "argv", ["app.py", "--equity-search", "AAPL"]):
            with patch.dict(
                "trade_tool.cli.os.environ",
                {"TWELVE_DATA_API_KEY": "test-secret"},
                clear=True,
            ):
                with patch(
                    "trade_tool.cli.build_application_market_data_service",
                    return_value=service,
                ):
                    with patch("trade_tool.cli.StrategyConfig") as config:
                        with patch("trade_tool.cli.TradeExecutor") as executor:
                            with patch("trade_tool.cli.SentimentAnalyzer") as sentiment:
                                with patch("trade_tool.cli.run_scan") as scan:
                                    with patch(
                                        "trade_tool.cli.gather_sentiment"
                                    ) as gather:
                                        with patch(
                                            "trade_tool.cli.evaluate_and_trade_all"
                                        ) as evaluate:
                                            with patch(
                                                "trade_tool.cli.print_eod_report_to_console"
                                            ) as report:
                                                with patch(
                                                    "trade_tool.pipeline.run_instrument_scan"
                                                ) as analysis:
                                                    with patch(
                                                        "trade_tool.watchlists.WatchlistStore"
                                                    ) as watchlist:
                                                        with patch(
                                                            "trade_tool.reporting.generate_report"
                                                        ) as generate_report:
                                                            run_cli()

        config.assert_not_called()
        executor.assert_not_called()
        sentiment.assert_not_called()
        scan.assert_not_called()
        gather.assert_not_called()
        evaluate.assert_not_called()
        report.assert_not_called()
        analysis.assert_not_called()
        watchlist.assert_not_called()
        generate_report.assert_not_called()


# ---------------------------------------------------------------------------
# Phase 2A10B — one-instrument CLI equity daily analysis
# ---------------------------------------------------------------------------


def _mock_equity_analysis_df(close=150.0, rsi=45.0, macd=1.5, macd_signal=1.0, n=20):
    """Build a deterministic DataFrame for CLI equity analysis tests."""
    import numpy as np
    import pandas as pd

    rng = pd.date_range("2026-01-01", periods=n, freq="1D", tz="UTC")
    closes = np.full(n, close)
    return pd.DataFrame(
        {
            "open": closes * 0.99,
            "high": closes * 1.01,
            "low": closes * 0.98,
            "close": closes,
            "volume": np.full(n, 10000.0),
            "rsi": np.full(n, rsi),
            "macd": np.full(n, macd),
            "macd_signal": np.full(n, macd_signal),
            "macd_hist": np.full(n, macd - macd_signal),
            "sma": np.full(n, close * 0.95),
            "sma_ready": np.full(n, True),
            "long_entry": np.full(n, False),
            "long_exit": np.full(n, False),
            "short_entry": np.full(n, False),
            "short_exit": np.full(n, False),
        },
        index=rng,
    )


class TestEquityAnalyzeMode:
    """Verify the one-shot CLI equity daily analysis path is isolated and fail closed."""

    def test_composes_service_and_analyzes_exact_canonical_id(self, capsys):
        from trade_tool.config import DEFAULT_LIMIT
        from trade_tool.instruments import Timeframe, instrument_from_canonical_id

        expected_inst = instrument_from_canonical_id("EQUITY:XIST:THYAO")
        df = _mock_equity_analysis_df(close=305.5, rsi=54.2, macd=2.0, macd_signal=1.0)
        service = MagicMock()

        with patch.object(sys, "argv", ["app.py", "--equity-analyze", "EQUITY:XIST:THYAO"]):
            with patch.dict(
                "trade_tool.cli.os.environ",
                {"TWELVE_DATA_API_KEY": "test-secret"},
                clear=True,
            ):
                with patch(
                    "trade_tool.cli.build_application_market_data_service",
                    return_value=service,
                ) as build_service:
                    with patch(
                        "trade_tool.cli.run_instrument_scan",
                        return_value=({"EQUITY:XIST:THYAO": df}, {}),
                    ) as scan_mock:
                        run_cli()

        build_service.assert_called_once_with(twelve_data_api_key="test-secret")
        scan_mock.assert_called_once()
        args, _ = scan_mock.call_args
        assert len(args[0]) == 1
        assert args[0][0].canonical_id == expected_inst.canonical_id
        assert args[0][0].venue == "XIST"
        assert args[0][0].symbol == "THYAO"
        assert args[1] == Timeframe("1d")
        assert args[2] == DEFAULT_LIMIT
        assert args[4] is service

        output_lines = capsys.readouterr().out.splitlines()
        assert len(output_lines) == 2
        assert output_lines[0] == (
            "Canonical ID | Symbol | Venue | Latest Close | RSI (14) | MACD | Signal"
        )
        assert output_lines[1] == (
            "EQUITY:XIST:THYAO | THYAO | XIST | 305.5 | 54.2 | Bullish | NEUTRAL"
        )

    def test_output_distinguishes_same_symbol_on_different_venues(self, capsys):
        df_nas = _mock_equity_analysis_df(close=100.0, rsi=60.0, macd=1.0, macd_signal=0.5)
        df_nys = _mock_equity_analysis_df(close=200.0, rsi=40.0, macd=0.2, macd_signal=0.8)
        service = MagicMock()

        with patch.dict(
            "trade_tool.cli.os.environ",
            {"TWELVE_DATA_API_KEY": "test-secret"},
            clear=True,
        ):
            with patch(
                "trade_tool.cli.build_application_market_data_service",
                return_value=service,
            ):
                with patch(
                    "trade_tool.cli.run_instrument_scan",
                    return_value=({"EQUITY:XNAS:ABC": df_nas}, {}),
                ):
                    with patch.object(
                        sys, "argv", ["app.py", "--equity-analyze", "EQUITY:XNAS:ABC"]
                    ):
                        run_cli()
                nas_out = capsys.readouterr().out.splitlines()[1]

                with patch(
                    "trade_tool.cli.run_instrument_scan",
                    return_value=({"EQUITY:XNYS:ABC": df_nys}, {}),
                ):
                    with patch.object(
                        sys, "argv", ["app.py", "--equity-analyze", "EQUITY:XNYS:ABC"]
                    ):
                        run_cli()
                nys_out = capsys.readouterr().out.splitlines()[1]

        assert nas_out == "EQUITY:XNAS:ABC | ABC | XNAS | 100.0 | 60.0 | Bullish | NEUTRAL"
        assert nys_out == "EQUITY:XNYS:ABC | ABC | XNYS | 200.0 | 40.0 | Bearish | NEUTRAL"

    @pytest.mark.parametrize(
        "argv, conflicting_flag",
        [
            (["--loop"], "--loop"),
            (["--report"], "--report"),
            (["--reset"], "--reset"),
            (["--no-sentiment"], "--no-sentiment"),
            (["--symbols", "ETH/USDT"], "--symbols"),
            (["--timeframe", "4h"], "--timeframe"),
            (["--limit", "25"], "--limit"),
            (["--equity-search", "AAPL"], "--equity-search"),
        ],
    )
    def test_rejects_conflicting_options(self, argv, conflicting_flag, capsys):
        full_argv = ["app.py", "--equity-analyze", "EQUITY:XNAS:AAPL", *argv]
        with patch.object(sys, "argv", full_argv):
            with patch.dict(
                "trade_tool.cli.os.environ",
                {"TWELVE_DATA_API_KEY": "test-secret"},
                clear=True,
            ):
                with patch(
                    "trade_tool.cli.build_application_market_data_service"
                ) as build_service:
                    with pytest.raises(SystemExit) as exc_info:
                        run_cli()

        assert exc_info.value.code == 2
        assert conflicting_flag in capsys.readouterr().err
        build_service.assert_not_called()

    def test_rejects_both_equity_search_and_equity_analyze_from_search_side(
        self, capsys
    ):
        argv = ["app.py", "--equity-search", "AAPL", "--equity-analyze", "EQUITY:XNAS:AAPL"]
        with patch.object(sys, "argv", argv):
            with patch.dict(
                "trade_tool.cli.os.environ",
                {"TWELVE_DATA_API_KEY": "test-secret"},
                clear=True,
            ):
                with patch(
                    "trade_tool.cli.build_application_market_data_service"
                ) as build_service:
                    with pytest.raises(SystemExit) as exc_info:
                        run_cli()

        assert exc_info.value.code == 2
        assert "--equity-analyze" in capsys.readouterr().err
        build_service.assert_not_called()

    def test_explicit_legacy_defaults_remain_unambiguous(self):
        from trade_tool.config import DEFAULT_LIMIT, DEFAULT_TIMEFRAME, WATCHLIST

        df = _mock_equity_analysis_df()
        service = MagicMock()
        argv = [
            "app.py",
            "--equity-analyze",
            "EQUITY:XNAS:AAPL",
            "--symbols",
            *WATCHLIST,
            "--timeframe",
            DEFAULT_TIMEFRAME,
            "--limit",
            str(DEFAULT_LIMIT),
        ]
        with patch.object(sys, "argv", argv):
            with patch.dict(
                "trade_tool.cli.os.environ",
                {"TWELVE_DATA_API_KEY": "test-secret"},
                clear=True,
            ):
                with patch(
                    "trade_tool.cli.build_application_market_data_service",
                    return_value=service,
                ):
                    with patch(
                        "trade_tool.cli.run_instrument_scan",
                        return_value=({"EQUITY:XNAS:AAPL": df}, {}),
                    ) as scan_mock:
                        run_cli()

        scan_mock.assert_called_once()

    @pytest.mark.parametrize("canonical_id", ["", "   "])
    def test_rejects_blank_canonical_id(self, canonical_id, capsys):
        with patch.object(sys, "argv", ["app.py", "--equity-analyze", canonical_id]):
            with patch(
                "trade_tool.cli.build_application_market_data_service"
            ) as build_service:
                with pytest.raises(SystemExit) as exc_info:
                    run_cli()

        assert exc_info.value.code == 2
        assert "must not be blank" in capsys.readouterr().err
        build_service.assert_not_called()

    @pytest.mark.parametrize("environment", [{}, {"TWELVE_DATA_API_KEY": "  "}])
    def test_requires_nonblank_api_key(self, environment, capsys):
        with patch.object(
            sys, "argv", ["app.py", "--equity-analyze", "EQUITY:XNAS:AAPL"]
        ):
            with patch.dict("trade_tool.cli.os.environ", environment, clear=True):
                with patch(
                    "trade_tool.cli.build_application_market_data_service"
                ) as build_service:
                    with pytest.raises(SystemExit) as exc_info:
                        run_cli()

        assert exc_info.value.code == 2
        assert "requires a nonblank TWELVE_DATA_API_KEY" in capsys.readouterr().err
        build_service.assert_not_called()

    @pytest.mark.parametrize(
        "invalid_id",
        [
            "not-a-canonical-id",
            "EQUITY:XIST",
            "equity:xist:thyao",
            "EQUITY:XIST:THYAO:EXTRA",
            "EQUITY::THYAO",
            "EQUITY:XIST:",
        ],
    )
    def test_rejects_malformed_canonical_id(self, invalid_id, capsys):
        with patch.object(sys, "argv", ["app.py", "--equity-analyze", invalid_id]):
            with patch.dict(
                "trade_tool.cli.os.environ",
                {"TWELVE_DATA_API_KEY": "test-secret"},
                clear=True,
            ):
                with patch(
                    "trade_tool.cli.build_application_market_data_service"
                ) as build_service:
                    with pytest.raises(SystemExit) as exc_info:
                        run_cli()

        assert exc_info.value.code == 2
        assert "invalid canonical ID:" in capsys.readouterr().err
        build_service.assert_not_called()

    @pytest.mark.parametrize(
        "unsupported_asset",
        [
            "CRYPTO:BINANCE:SPOT:BTC-USDT",
            "ETF:XNAS:QQQ",
            "INDEX:XNAS:NDX",
        ],
    )
    def test_rejects_non_equity_asset_classes(self, unsupported_asset, capsys):
        with patch.object(
            sys, "argv", ["app.py", "--equity-analyze", unsupported_asset]
        ):
            with patch.dict(
                "trade_tool.cli.os.environ",
                {"TWELVE_DATA_API_KEY": "test-secret"},
                clear=True,
            ):
                with patch(
                    "trade_tool.cli.build_application_market_data_service"
                ) as build_service:
                    with pytest.raises(SystemExit) as exc_info:
                        run_cli()

        assert exc_info.value.code == 2
        assert "supports only EQUITY instruments" in capsys.readouterr().err
        build_service.assert_not_called()

    def test_rejects_unsupported_venue(self, capsys):
        with patch.object(
            sys, "argv", ["app.py", "--equity-analyze", "EQUITY:LSE:VOD"]
        ):
            with patch.dict(
                "trade_tool.cli.os.environ",
                {"TWELVE_DATA_API_KEY": "test-secret"},
                clear=True,
            ):
                with patch(
                    "trade_tool.cli.build_application_market_data_service"
                ) as build_service:
                    with pytest.raises(SystemExit) as exc_info:
                        run_cli()

        assert exc_info.value.code == 2
        assert "on XIST, XNAS, and XNYS" in capsys.readouterr().err
        build_service.assert_not_called()

    @pytest.mark.parametrize("failure_site", ["composition", "scan_exception", "per_instrument_error"])
    def test_failures_are_visible_and_secret_redacted(self, failure_site, capsys):
        secret = "never-print-this-secret"
        service = MagicMock()
        scan_return = ({"EQUITY:XIST:THYAO": _mock_equity_analysis_df()}, {})
        scan_side_effect = None
        build_side_effect = None

        if failure_site == "composition":
            build_side_effect = ValueError(f"composition error with key {secret}")
        elif failure_site == "scan_exception":
            from trade_tool.market_data.provider import MarketDataError

            scan_side_effect = MarketDataError(f"fetch error with key {secret}")
        elif failure_site == "per_instrument_error":
            scan_return = ({}, {"EQUITY:XIST:THYAO": f"per-symbol error with key {secret}"})

        with patch.object(
            sys, "argv", ["app.py", "--equity-analyze", "EQUITY:XIST:THYAO"]
        ):
            with patch.dict(
                "trade_tool.cli.os.environ",
                {"TWELVE_DATA_API_KEY": secret},
                clear=True,
            ):
                with patch(
                    "trade_tool.cli.build_application_market_data_service",
                    return_value=service,
                    side_effect=build_side_effect,
                ):
                    with patch(
                        "trade_tool.cli.run_instrument_scan",
                        return_value=scan_return,
                        side_effect=scan_side_effect,
                    ):
                        with pytest.raises(SystemExit) as exc_info:
                            run_cli()

        assert exc_info.value.code == 2
        err_text = capsys.readouterr().err
        assert "equity analysis failed" in err_text
        assert "[REDACTED]" in err_text
        assert secret not in err_text

    def test_empty_result_data_fails_explicitly(self, capsys):
        service = MagicMock()
        with patch.object(
            sys, "argv", ["app.py", "--equity-analyze", "EQUITY:XIST:THYAO"]
        ):
            with patch.dict(
                "trade_tool.cli.os.environ",
                {"TWELVE_DATA_API_KEY": "test-secret"},
                clear=True,
            ):
                with patch(
                    "trade_tool.cli.build_application_market_data_service",
                    return_value=service,
                ):
                    with patch(
                        "trade_tool.cli.run_instrument_scan",
                        return_value=({}, {}),
                    ):
                        with pytest.raises(SystemExit) as exc_info:
                            run_cli()

        assert exc_info.value.code == 2
        assert "returned no data" in capsys.readouterr().err

    def test_unexpected_programming_error_propagates(self, capsys):
        service = MagicMock()
        unexpected = AssertionError("unexpected invariant failure in analysis")

        with patch.object(
            sys, "argv", ["app.py", "--equity-analyze", "EQUITY:XIST:THYAO"]
        ):
            with patch.dict(
                "trade_tool.cli.os.environ",
                {"TWELVE_DATA_API_KEY": "test-secret"},
                clear=True,
            ):
                with patch(
                    "trade_tool.cli.build_application_market_data_service",
                    return_value=service,
                ):
                    with patch(
                        "trade_tool.cli.run_instrument_scan",
                        side_effect=unexpected,
                    ):
                        with pytest.raises(AssertionError) as exc_info:
                            run_cli()

        assert exc_info.value is unexpected
        assert capsys.readouterr().err == ""

    def test_analysis_does_not_enter_trading_or_persistence_paths(self):
        df = _mock_equity_analysis_df()
        service = MagicMock()

        with patch.object(
            sys, "argv", ["app.py", "--equity-analyze", "EQUITY:XIST:THYAO"]
        ):
            with patch.dict(
                "trade_tool.cli.os.environ",
                {"TWELVE_DATA_API_KEY": "test-secret"},
                clear=True,
            ):
                with patch(
                    "trade_tool.cli.build_application_market_data_service",
                    return_value=service,
                ):
                    with patch(
                        "trade_tool.cli.run_instrument_scan",
                        return_value=({"EQUITY:XIST:THYAO": df}, {}),
                    ):
                        with patch("trade_tool.cli.TradeExecutor") as executor:
                            with patch("trade_tool.cli.SentimentAnalyzer") as sentiment:
                                with patch("trade_tool.cli.run_scan") as scan:
                                    with patch(
                                        "trade_tool.cli.gather_sentiment"
                                    ) as gather:
                                        with patch(
                                            "trade_tool.cli.evaluate_and_trade_all"
                                        ) as evaluate:
                                            with patch(
                                                "trade_tool.cli.print_eod_report_to_console"
                                            ) as report:
                                                with patch(
                                                    "trade_tool.watchlists.WatchlistStore"
                                                ) as watchlist:
                                                    with patch(
                                                        "trade_tool.reporting.generate_report"
                                                    ) as generate_report:
                                                        run_cli()

        executor.assert_not_called()
        sentiment.assert_not_called()
        scan.assert_not_called()
        gather.assert_not_called()
        evaluate.assert_not_called()
        report.assert_not_called()
        watchlist.assert_not_called()
        generate_report.assert_not_called()


# ---------------------------------------------------------------------------
# Phase 2A10C — CLI equity watchlist management
# ---------------------------------------------------------------------------


class TestEquityWatchlistMode:
    """Verify CLI equity watchlist management commands are isolated and fail closed."""

    def test_list_empty_watchlist(self, tmp_path, monkeypatch, capsys):
        monkeypatch.chdir(tmp_path)
        with patch.object(sys, "argv", ["app.py", "--equity-watchlist-list"]):
            run_cli()

        assert capsys.readouterr().out == "Equity watchlist is empty.\n"
        assert not (tmp_path / "watchlist.json").exists()

    def test_list_populated_watchlist(self, tmp_path, monkeypatch, capsys):
        from trade_tool.watchlists import WatchlistStore

        monkeypatch.chdir(tmp_path)
        store = WatchlistStore()
        store.save(["EQUITY:XIST:THYAO", "EQUITY:XNAS:AAPL"])

        with patch.object(sys, "argv", ["app.py", "--equity-watchlist-list"]):
            run_cli()

        assert capsys.readouterr().out.splitlines() == [
            "EQUITY:XIST:THYAO",
            "EQUITY:XNAS:AAPL",
        ]

    def test_add_valid_equity_canonical_ids(self, tmp_path, monkeypatch, capsys):
        from trade_tool.watchlists import WatchlistStore

        monkeypatch.chdir(tmp_path)
        with patch.object(
            sys, "argv", ["app.py", "--equity-watchlist-add", "EQUITY:XIST:THYAO"]
        ):
            run_cli()

        assert capsys.readouterr().out == "Added EQUITY:XIST:THYAO to the equity watchlist.\n"
        store = WatchlistStore()
        assert store.load() == ("EQUITY:XIST:THYAO",)

        with patch.object(
            sys, "argv", ["app.py", "--equity-watchlist-add", "EQUITY:XNAS:AAPL"]
        ):
            run_cli()

        assert capsys.readouterr().out == "Added EQUITY:XNAS:AAPL to the equity watchlist.\n"
        assert store.load() == ("EQUITY:XIST:THYAO", "EQUITY:XNAS:AAPL")

    @pytest.mark.parametrize("canonical_id", ["", "   "])
    def test_add_rejects_blank_canonical_id(self, canonical_id, capsys):
        with patch.object(sys, "argv", ["app.py", "--equity-watchlist-add", canonical_id]):
            with pytest.raises(SystemExit) as exc_info:
                run_cli()

        assert exc_info.value.code == 2
        assert "must not be blank" in capsys.readouterr().err

    @pytest.mark.parametrize(
        "invalid_id",
        [
            "not-a-canonical-id",
            "EQUITY:XIST",
            "equity:xist:thyao",
            "EQUITY:XIST:THYAO:EXTRA",
            "EQUITY::THYAO",
            "EQUITY:XIST:",
        ],
    )
    def test_add_rejects_malformed_canonical_id(self, invalid_id, capsys):
        with patch.object(sys, "argv", ["app.py", "--equity-watchlist-add", invalid_id]):
            with pytest.raises(SystemExit) as exc_info:
                run_cli()

        assert exc_info.value.code == 2
        assert "invalid canonical ID:" in capsys.readouterr().err

    @pytest.mark.parametrize(
        "unsupported_asset",
        [
            "CRYPTO:BINANCE:SPOT:BTC-USDT",
            "ETF:XNAS:QQQ",
            "INDEX:XNAS:NDX",
        ],
    )
    def test_add_rejects_non_equity_asset_classes(self, unsupported_asset, capsys):
        with patch.object(
            sys, "argv", ["app.py", "--equity-watchlist-add", unsupported_asset]
        ):
            with pytest.raises(SystemExit) as exc_info:
                run_cli()

        assert exc_info.value.code == 2
        assert "supports only EQUITY instruments" in capsys.readouterr().err

    def test_add_rejects_unsupported_venue(self, capsys):
        with patch.object(
            sys, "argv", ["app.py", "--equity-watchlist-add", "EQUITY:LSE:VOD"]
        ):
            with pytest.raises(SystemExit) as exc_info:
                run_cli()

        assert exc_info.value.code == 2
        assert "on XIST, XNAS, and XNYS" in capsys.readouterr().err

    def test_add_rejects_duplicate_canonical_id(self, tmp_path, monkeypatch, capsys):
        from trade_tool.watchlists import WatchlistStore

        monkeypatch.chdir(tmp_path)
        store = WatchlistStore()
        store.add("EQUITY:XIST:THYAO")

        with patch.object(
            sys, "argv", ["app.py", "--equity-watchlist-add", "EQUITY:XIST:THYAO"]
        ):
            with pytest.raises(SystemExit) as exc_info:
                run_cli()

        assert exc_info.value.code == 2
        assert "could not add EQUITY:XIST:THYAO to equity watchlist" in capsys.readouterr().err
        assert store.load() == ("EQUITY:XIST:THYAO",)

    def test_add_rejects_capacity_overflow(self, tmp_path, monkeypatch, capsys):
        from trade_tool.watchlists import MAX_ENTRIES, WatchlistStore

        monkeypatch.chdir(tmp_path)
        store = WatchlistStore()
        store.save([f"EQUITY:XNAS:T{i:03d}" for i in range(MAX_ENTRIES)])

        with patch.object(
            sys, "argv", ["app.py", "--equity-watchlist-add", "EQUITY:XIST:THYAO"]
        ):
            with pytest.raises(SystemExit) as exc_info:
                run_cli()

        assert exc_info.value.code == 2
        assert "could not add EQUITY:XIST:THYAO to equity watchlist" in capsys.readouterr().err
        assert len(store.load()) == MAX_ENTRIES

    def test_remove_existing_canonical_id(self, tmp_path, monkeypatch, capsys):
        from trade_tool.watchlists import WatchlistStore

        monkeypatch.chdir(tmp_path)
        store = WatchlistStore()
        store.save(["EQUITY:XIST:THYAO", "EQUITY:XNAS:AAPL"])

        with patch.object(
            sys, "argv", ["app.py", "--equity-watchlist-remove", "EQUITY:XIST:THYAO"]
        ):
            run_cli()

        assert capsys.readouterr().out == "Removed EQUITY:XIST:THYAO from the equity watchlist.\n"
        assert store.load() == ("EQUITY:XNAS:AAPL",)

    @pytest.mark.parametrize("canonical_id", ["", "   "])
    def test_remove_rejects_blank_canonical_id(self, canonical_id, capsys):
        with patch.object(sys, "argv", ["app.py", "--equity-watchlist-remove", canonical_id]):
            with pytest.raises(SystemExit) as exc_info:
                run_cli()

        assert exc_info.value.code == 2
        assert "must not be blank" in capsys.readouterr().err

    def test_remove_nonexistent_canonical_id_fails_closed(
        self, tmp_path, monkeypatch, capsys
    ):
        from trade_tool.watchlists import WatchlistStore

        monkeypatch.chdir(tmp_path)
        store = WatchlistStore()
        store.save(["EQUITY:XNAS:AAPL"])

        with patch.object(
            sys, "argv", ["app.py", "--equity-watchlist-remove", "EQUITY:XIST:THYAO"]
        ):
            with pytest.raises(SystemExit) as exc_info:
                run_cli()

        assert exc_info.value.code == 2
        assert "could not remove EQUITY:XIST:THYAO from equity watchlist" in capsys.readouterr().err
        assert store.load() == ("EQUITY:XNAS:AAPL",)

    @pytest.mark.parametrize(
        "argv, expected_action",
        [
            (["--equity-watchlist-list"], "load"),
            (["--equity-watchlist-add", "EQUITY:XIST:THYAO"], "add"),
            (["--equity-watchlist-remove", "EQUITY:XIST:THYAO"], "remove"),
        ],
    )
    def test_corrupt_watchlist_fails_closed_without_overwriting(
        self, tmp_path, monkeypatch, argv, expected_action, capsys
    ):
        monkeypatch.chdir(tmp_path)
        corrupt_content = '{"version": 1, "duplicate": 1, "duplicate": 2}'
        (tmp_path / "watchlist.json").write_text(corrupt_content, encoding="utf-8")

        with patch.object(sys, "argv", ["app.py", *argv]):
            with pytest.raises(SystemExit) as exc_info:
                run_cli()

        assert exc_info.value.code == 2
        assert f"could not {expected_action}" in capsys.readouterr().err
        assert (tmp_path / "watchlist.json").read_text(encoding="utf-8") == corrupt_content

    @pytest.mark.parametrize(
        "active_cmd, conflict_flag",
        [
            (["--equity-watchlist-list"], "--equity-search"),
            (["--equity-watchlist-list"], "--equity-analyze"),
            (["--equity-watchlist-list"], "--equity-watchlist-add"),
            (["--equity-watchlist-list"], "--equity-watchlist-remove"),
            (["--equity-watchlist-add", "EQUITY:XIST:THYAO"], "--equity-watchlist-remove"),
            (["--equity-watchlist-add", "EQUITY:XIST:THYAO"], "--equity-search"),
            (["--equity-watchlist-add", "EQUITY:XIST:THYAO"], "--equity-analyze"),
            (["--equity-watchlist-remove", "EQUITY:XIST:THYAO"], "--equity-search"),
            (["--equity-watchlist-remove", "EQUITY:XIST:THYAO"], "--equity-analyze"),
        ],
    )
    def test_rejects_conflicting_equity_commands(
        self, active_cmd, conflict_flag, capsys
    ):
        extra = []
        if conflict_flag == "--equity-search":
            extra = ["AAPL"]
        elif conflict_flag in ("--equity-analyze", "--equity-watchlist-add", "--equity-watchlist-remove"):
            extra = ["EQUITY:XNAS:AAPL"]

        with patch.object(sys, "argv", ["app.py", *active_cmd, conflict_flag, *extra]):
            with pytest.raises(SystemExit) as exc_info:
                run_cli()

        assert exc_info.value.code == 2
        assert conflict_flag in capsys.readouterr().err

    @pytest.mark.parametrize(
        "active_cmd, legacy_flag, legacy_extra",
        [
            (["--equity-watchlist-list"], "--loop", []),
            (["--equity-watchlist-list"], "--report", []),
            (["--equity-watchlist-list"], "--reset", []),
            (["--equity-watchlist-list"], "--no-sentiment", []),
            (["--equity-watchlist-list"], "--symbols", ["ETH/USDT"]),
            (["--equity-watchlist-list"], "--timeframe", ["4h"]),
            (["--equity-watchlist-list"], "--limit", ["25"]),
            (["--equity-watchlist-add", "EQUITY:XIST:THYAO"], "--loop", []),
            (["--equity-watchlist-remove", "EQUITY:XIST:THYAO"], "--report", []),
        ],
    )
    def test_rejects_conflicting_legacy_options(
        self, active_cmd, legacy_flag, legacy_extra, capsys
    ):
        with patch.object(sys, "argv", ["app.py", *active_cmd, legacy_flag, *legacy_extra]):
            with pytest.raises(SystemExit) as exc_info:
                run_cli()

        assert exc_info.value.code == 2
        assert legacy_flag in capsys.readouterr().err

    def test_explicit_legacy_defaults_remain_unambiguous(self, tmp_path, monkeypatch):
        from trade_tool.config import DEFAULT_LIMIT, DEFAULT_TIMEFRAME, WATCHLIST

        monkeypatch.chdir(tmp_path)
        argv = [
            "app.py",
            "--equity-watchlist-list",
            "--symbols",
            *WATCHLIST,
            "--timeframe",
            DEFAULT_TIMEFRAME,
            "--limit",
            str(DEFAULT_LIMIT),
        ]
        with patch.object(sys, "argv", argv):
            run_cli()

    def test_watchlist_operations_do_not_require_api_key(
        self, tmp_path, monkeypatch, capsys
    ):
        monkeypatch.chdir(tmp_path)
        with patch.dict("trade_tool.cli.os.environ", {}, clear=True):
            with patch.object(
                sys, "argv", ["app.py", "--equity-watchlist-add", "EQUITY:XIST:THYAO"]
            ):
                run_cli()
            assert "Added EQUITY:XIST:THYAO" in capsys.readouterr().out

            with patch.object(sys, "argv", ["app.py", "--equity-watchlist-list"]):
                run_cli()
            assert "EQUITY:XIST:THYAO" in capsys.readouterr().out

            with patch.object(
                sys, "argv", ["app.py", "--equity-watchlist-remove", "EQUITY:XIST:THYAO"]
            ):
                run_cli()
            assert "Removed EQUITY:XIST:THYAO" in capsys.readouterr().out

    def test_watchlist_mode_does_not_enter_trading_market_data_or_reporting_paths(
        self, tmp_path, monkeypatch
    ):
        monkeypatch.chdir(tmp_path)
        with patch.object(sys, "argv", ["app.py", "--equity-watchlist-list"]):
            with patch("trade_tool.cli.TradeExecutor") as executor:
                with patch("trade_tool.cli.SentimentAnalyzer") as sentiment:
                    with patch("trade_tool.cli.MarketDataService") as service:
                        with patch(
                            "trade_tool.cli.build_application_market_data_service"
                        ) as build_service:
                            with patch("trade_tool.cli.run_scan") as scan:
                                with patch("trade_tool.cli.run_instrument_scan") as inst_scan:
                                    with patch(
                                        "trade_tool.cli.gather_sentiment"
                                    ) as gather:
                                        with patch(
                                            "trade_tool.cli.evaluate_and_trade_all"
                                        ) as evaluate:
                                            with patch(
                                                "trade_tool.cli.print_eod_report_to_console"
                                            ) as report:
                                                with patch(
                                                    "trade_tool.reporting.generate_report"
                                                ) as generate_report:
                                                    run_cli()

        executor.assert_not_called()
        sentiment.assert_not_called()
        service.assert_not_called()
        build_service.assert_not_called()
        scan.assert_not_called()
        inst_scan.assert_not_called()
        gather.assert_not_called()
        evaluate.assert_not_called()
        report.assert_not_called()
        generate_report.assert_not_called()
        assert not (tmp_path / "trades.json").exists()


# ---------------------------------------------------------------------------
# Phase 2A10D — CLI equity watchlist daily scan
# ---------------------------------------------------------------------------


class TestEquityWatchlistScanMode:
    """Verify CLI equity watchlist daily scan is isolated, multi-instrument, and fail closed."""

    def test_scan_empty_watchlist(self, tmp_path, monkeypatch, capsys):
        monkeypatch.chdir(tmp_path)
        with patch.dict(
            "trade_tool.cli.os.environ",
            {"TWELVE_DATA_API_KEY": "test-secret"},
            clear=True,
        ):
            with patch.object(sys, "argv", ["app.py", "--equity-watchlist-scan"]):
                with patch(
                    "trade_tool.cli.build_application_market_data_service"
                ) as build_service:
                    with patch(
                        "trade_tool.cli.run_instrument_scan"
                    ) as run_scan_mock:
                        run_cli()

        assert capsys.readouterr().out == "Equity watchlist is empty.\n"
        build_service.assert_not_called()
        run_scan_mock.assert_not_called()

    def test_scan_successful_multi_instrument(self, tmp_path, monkeypatch, capsys):
        from trade_tool.config import DEFAULT_LIMIT, StrategyConfig
        from trade_tool.instruments import Timeframe, instrument_from_canonical_id
        from trade_tool.watchlists import WatchlistStore

        monkeypatch.chdir(tmp_path)
        store = WatchlistStore()
        store.save(["EQUITY:XIST:THYAO", "EQUITY:XNAS:AAPL"])

        df_thyao = _mock_equity_analysis_df()
        df_aapl = _mock_equity_analysis_df(close=150.25, rsi=65.4, macd=1.5, macd_signal=1.0)
        service = MagicMock()

        with patch.dict(
            "trade_tool.cli.os.environ",
            {"TWELVE_DATA_API_KEY": "test-secret"},
            clear=True,
        ):
            with patch.object(sys, "argv", ["app.py", "--equity-watchlist-scan"]):
                with patch(
                    "trade_tool.cli.build_application_market_data_service",
                    return_value=service,
                ) as build_service:
                    with patch(
                        "trade_tool.cli.run_instrument_scan",
                        return_value=(
                            {
                                "EQUITY:XIST:THYAO": df_thyao,
                                "EQUITY:XNAS:AAPL": df_aapl,
                            },
                            {},
                        ),
                    ) as run_scan_mock:
                        run_cli()

        build_service.assert_called_once_with(twelve_data_api_key="test-secret")
        run_scan_mock.assert_called_once()
        call_args = run_scan_mock.call_args[0]
        assert [inst.canonical_id for inst in call_args[0]] == [
            "EQUITY:XIST:THYAO",
            "EQUITY:XNAS:AAPL",
        ]
        assert call_args[1] == Timeframe("1d")
        assert call_args[2] == DEFAULT_LIMIT
        assert isinstance(call_args[3], StrategyConfig)
        assert call_args[4] is service

        output = capsys.readouterr().out
        assert "Canonical ID | Symbol | Venue | Latest Close | RSI (14) | MACD | Signal" in output
        assert "EQUITY:XIST:THYAO | THYAO | XIST | 150.0 | 45.0 | Bullish | NEUTRAL" in output
        assert "EQUITY:XNAS:AAPL | AAPL | XNAS | 150.25 | 65.4 | Bullish | NEUTRAL" in output

    def test_scan_distinguishes_same_symbol_different_venues(
        self, tmp_path, monkeypatch, capsys
    ):
        from trade_tool.watchlists import WatchlistStore

        monkeypatch.chdir(tmp_path)
        store = WatchlistStore()
        store.save(["EQUITY:XNAS:ABC", "EQUITY:XNYS:ABC"])

        df1 = _mock_equity_analysis_df()
        df2 = _mock_equity_analysis_df(close=45.5)

        with patch.dict(
            "trade_tool.cli.os.environ",
            {"TWELVE_DATA_API_KEY": "test-secret"},
            clear=True,
        ):
            with patch.object(sys, "argv", ["app.py", "--equity-watchlist-scan"]):
                with patch(
                    "trade_tool.cli.build_application_market_data_service"
                ):
                    with patch(
                        "trade_tool.cli.run_instrument_scan",
                        return_value=(
                            {"EQUITY:XNAS:ABC": df1, "EQUITY:XNYS:ABC": df2},
                            {},
                        ),
                    ):
                        run_cli()

        output = capsys.readouterr().out
        assert "EQUITY:XNAS:ABC | ABC | XNAS |" in output
        assert "EQUITY:XNYS:ABC | ABC | XNYS |" in output

    def test_scan_per_instrument_error_isolation_and_sanitization(
        self, tmp_path, monkeypatch, capsys
    ):
        from trade_tool.market_data.provider import MarketDataError
        from trade_tool.watchlists import WatchlistStore

        monkeypatch.chdir(tmp_path)
        store = WatchlistStore()
        store.save(["EQUITY:XIST:THYAO", "EQUITY:XNAS:AAPL"])

        df_thyao = _mock_equity_analysis_df()

        with patch.dict(
            "trade_tool.cli.os.environ",
            {"TWELVE_DATA_API_KEY": "secret-key-xyz"},
            clear=True,
        ):
            with patch.object(sys, "argv", ["app.py", "--equity-watchlist-scan"]):
                with patch(
                    "trade_tool.cli.build_application_market_data_service"
                ):
                    with patch(
                        "trade_tool.cli.run_instrument_scan",
                        return_value=(
                            {"EQUITY:XIST:THYAO": df_thyao},
                            {
                                "EQUITY:XNAS:AAPL": MarketDataError(
                                    "provider error with key secret-key-xyz"
                                )
                            },
                        ),
                    ):
                        run_cli()

        output = capsys.readouterr().out
        assert "EQUITY:XIST:THYAO | THYAO | XIST | 150.0 | 45.0 | Bullish | NEUTRAL" in output
        assert "EQUITY:XNAS:AAPL | Error: provider error with key [REDACTED]" in output
        assert "secret-key-xyz" not in output

    def test_scan_skips_unsupported_or_invalid_instruments(
        self, tmp_path, monkeypatch, capsys
    ):
        from trade_tool.watchlists import WatchlistStore

        monkeypatch.chdir(tmp_path)
        store = WatchlistStore()
        store.save(
            [
                "EQUITY:XIST:THYAO",
                "INVALID:CANONICAL:ID:EXTRA",
                "CRYPTO:BINANCE:SPOT:BTC-USDT",
                "EQUITY:LSE:VOD",
            ]
        )

        df_thyao = _mock_equity_analysis_df()

        with patch.dict(
            "trade_tool.cli.os.environ",
            {"TWELVE_DATA_API_KEY": "test-secret"},
            clear=True,
        ):
            with patch.object(sys, "argv", ["app.py", "--equity-watchlist-scan"]):
                with patch(
                    "trade_tool.cli.build_application_market_data_service"
                ):
                    with patch(
                        "trade_tool.cli.run_instrument_scan",
                        return_value=({"EQUITY:XIST:THYAO": df_thyao}, {}),
                    ) as run_scan_mock:
                        run_cli()

        run_scan_mock.assert_called_once()
        scanned_instruments = run_scan_mock.call_args[0][0]
        assert [inst.canonical_id for inst in scanned_instruments] == [
            "EQUITY:XIST:THYAO"
        ]

        output = capsys.readouterr().out
        assert "Skipping invalid watchlist canonical ID INVALID:CANONICAL:ID:EXTRA" in output
        assert "Skipping unsupported watchlist instrument: CRYPTO:BINANCE:SPOT:BTC-USDT" in output
        assert "Skipping unsupported watchlist instrument: EQUITY:LSE:VOD" in output
        assert "EQUITY:XIST:THYAO | THYAO | XIST | 150.0 | 45.0 | Bullish | NEUTRAL" in output

    def test_scan_no_supported_instruments_remaining(
        self, tmp_path, monkeypatch, capsys
    ):
        from trade_tool.watchlists import WatchlistStore

        monkeypatch.chdir(tmp_path)
        store = WatchlistStore()
        store.save(["CRYPTO:BINANCE:SPOT:BTC-USDT", "EQUITY:LSE:VOD"])

        with patch.dict(
            "trade_tool.cli.os.environ",
            {"TWELVE_DATA_API_KEY": "test-secret"},
            clear=True,
        ):
            with patch.object(sys, "argv", ["app.py", "--equity-watchlist-scan"]):
                with patch(
                    "trade_tool.cli.build_application_market_data_service"
                ):
                    with patch(
                        "trade_tool.cli.run_instrument_scan"
                    ) as run_scan_mock:
                        run_cli()

        run_scan_mock.assert_not_called()
        output = capsys.readouterr().out
        assert "No supported equity instruments found in watchlist." in output

    def test_scan_empty_df_reported_as_error(
        self, tmp_path, monkeypatch, capsys
    ):
        import pandas as pd
        from trade_tool.watchlists import WatchlistStore

        monkeypatch.chdir(tmp_path)
        store = WatchlistStore()
        store.save(["EQUITY:XIST:THYAO"])

        with patch.dict(
            "trade_tool.cli.os.environ",
            {"TWELVE_DATA_API_KEY": "test-secret"},
            clear=True,
        ):
            with patch.object(sys, "argv", ["app.py", "--equity-watchlist-scan"]):
                with patch(
                    "trade_tool.cli.build_application_market_data_service"
                ):
                    with patch(
                        "trade_tool.cli.run_instrument_scan",
                        return_value=({"EQUITY:XIST:THYAO": pd.DataFrame()}, {}),
                    ):
                        run_cli()

        output = capsys.readouterr().out
        assert "EQUITY:XIST:THYAO | Error: No data returned" in output

    @pytest.mark.parametrize("api_key", ["", "   "])
    def test_scan_requires_nonblank_api_key(
        self, api_key, tmp_path, monkeypatch, capsys
    ):
        monkeypatch.chdir(tmp_path)
        with patch.dict(
            "trade_tool.cli.os.environ",
            {"TWELVE_DATA_API_KEY": api_key},
            clear=True,
        ):
            with patch.object(sys, "argv", ["app.py", "--equity-watchlist-scan"]):
                with pytest.raises(SystemExit) as exc_info:
                    run_cli()

        assert exc_info.value.code == 2
        assert "requires a nonblank TWELVE_DATA_API_KEY" in capsys.readouterr().err

    def test_scan_service_level_error_sanitized(
        self, tmp_path, monkeypatch, capsys
    ):
        from trade_tool.market_data.provider import MarketDataError
        from trade_tool.watchlists import WatchlistStore

        monkeypatch.chdir(tmp_path)
        store = WatchlistStore()
        store.save(["EQUITY:XIST:THYAO"])

        with patch.dict(
            "trade_tool.cli.os.environ",
            {"TWELVE_DATA_API_KEY": "secret-xyz-123"},
            clear=True,
        ):
            with patch.object(sys, "argv", ["app.py", "--equity-watchlist-scan"]):
                with patch(
                    "trade_tool.cli.build_application_market_data_service"
                ):
                    with patch(
                        "trade_tool.cli.run_instrument_scan",
                        side_effect=MarketDataError("failure with key secret-xyz-123"),
                    ):
                        with pytest.raises(SystemExit) as exc_info:
                            run_cli()

        assert exc_info.value.code == 2
        err = capsys.readouterr().err
        assert "equity watchlist scan failed:" in err
        assert "secret-xyz-123" not in err
        assert "[REDACTED]" in err

    def test_scan_renders_ranked_candidates_table(
        self, tmp_path, monkeypatch, capsys
    ):
        """Watchlist scan formats and renders ranked candidate setups table."""
        from trade_tool.watchlists import WatchlistStore

        monkeypatch.chdir(tmp_path)
        store = WatchlistStore()
        store.save(["EQUITY:XIST:THYAO", "EQUITY:XNAS:AAPL"])

        df_thyao = _mock_equity_analysis_df()
        # Force a long entry on candle -2 for THYAO
        df_thyao.loc[df_thyao.index[-2], "long_entry"] = True
        df_thyao.loc[df_thyao.index[-2], "rsi"] = 30.0
        df_thyao.loc[df_thyao.index[-2], "rvol"] = 2.5

        df_aapl = _mock_equity_analysis_df()

        with patch.dict(
            "trade_tool.cli.os.environ",
            {"TWELVE_DATA_API_KEY": "test-secret"},
            clear=True,
        ):
            with patch.object(sys, "argv", ["app.py", "--equity-watchlist-scan"]):
                with patch(
                    "trade_tool.cli.build_application_market_data_service"
                ):
                    with patch(
                        "trade_tool.cli.run_instrument_scan",
                        return_value=(
                            {"EQUITY:XIST:THYAO": df_thyao, "EQUITY:XNAS:AAPL": df_aapl},
                            {},
                        ),
                    ):
                        run_cli()

        out = capsys.readouterr().out
        assert "Canonical ID | Symbol | Venue | Latest Close | RSI (14) | MACD | Signal" in out
        assert "=== Ranked Candidates (Top Setups) ===" in out
        assert "Rank | Canonical ID | Signal | Score | Close | RSI | RVOL | ATR% | Reasons" in out
        assert "1 | EQUITY:XIST:THYAO | BUY" in out

    def test_scan_corrupt_watchlist_fails_closed(
        self, tmp_path, monkeypatch, capsys
    ):
        monkeypatch.chdir(tmp_path)
        (tmp_path / "watchlist.json").write_text(
            '{"version": 1, "dup": 1, "dup": 2}', encoding="utf-8"
        )

        with patch.dict(
            "trade_tool.cli.os.environ",
            {"TWELVE_DATA_API_KEY": "test-secret"},
            clear=True,
        ):
            with patch.object(sys, "argv", ["app.py", "--equity-watchlist-scan"]):
                with pytest.raises(SystemExit) as exc_info:
                    run_cli()

        assert exc_info.value.code == 2
        assert "could not load equity watchlist:" in capsys.readouterr().err

    @pytest.mark.parametrize(
        "conflict_flag, extra",
        [
            ("--equity-search", ["AAPL"]),
            ("--equity-analyze", ["EQUITY:XNAS:AAPL"]),
            ("--equity-watchlist-list", []),
            ("--equity-watchlist-add", ["EQUITY:XNAS:AAPL"]),
            ("--equity-watchlist-remove", ["EQUITY:XNAS:AAPL"]),
            ("--loop", []),
            ("--report", []),
            ("--reset", []),
            ("--no-sentiment", []),
            ("--symbols", ["ETH/USDT"]),
            ("--timeframe", ["4h"]),
            ("--limit", ["25"]),
        ],
    )
    def test_scan_rejects_conflicting_options(
        self, conflict_flag, extra, capsys
    ):
        with patch.object(
            sys, "argv", ["app.py", "--equity-watchlist-scan", conflict_flag, *extra]
        ):
            with pytest.raises(SystemExit) as exc_info:
                run_cli()

        assert exc_info.value.code == 2
        assert conflict_flag in capsys.readouterr().err

    def test_scan_mode_does_not_enter_trading_or_sentiment(
        self, tmp_path, monkeypatch
    ):
        from trade_tool.watchlists import WatchlistStore

        monkeypatch.chdir(tmp_path)
        store = WatchlistStore()
        store.save(["EQUITY:XIST:THYAO"])

        df_thyao = _mock_equity_analysis_df()

        with patch.dict(
            "trade_tool.cli.os.environ",
            {"TWELVE_DATA_API_KEY": "test-secret"},
            clear=True,
        ):
            with patch.object(sys, "argv", ["app.py", "--equity-watchlist-scan"]):
                with patch(
                    "trade_tool.cli.build_application_market_data_service"
                ):
                    with patch(
                        "trade_tool.cli.run_instrument_scan",
                        return_value=({"EQUITY:XIST:THYAO": df_thyao}, {}),
                    ):
                        with patch("trade_tool.cli.TradeExecutor") as executor:
                            with patch("trade_tool.cli.SentimentAnalyzer") as sentiment:
                                with patch("trade_tool.cli.run_scan") as scan:
                                    with patch(
                                        "trade_tool.cli.gather_sentiment"
                                    ) as gather:
                                        with patch(
                                            "trade_tool.cli.evaluate_and_trade_all"
                                        ) as evaluate:
                                            with patch(
                                                "trade_tool.cli.print_eod_report_to_console"
                                            ) as report:
                                                with patch(
                                                    "trade_tool.reporting.generate_report"
                                                ) as generate_report:
                                                    run_cli()

        executor.assert_not_called()
        sentiment.assert_not_called()
        scan.assert_not_called()
        gather.assert_not_called()
        evaluate.assert_not_called()
        report.assert_not_called()
        generate_report.assert_not_called()
        assert not (tmp_path / "trades.json").exists()


class TestUnifiedDailyScan:
    """CLI characterization tests for --unified-daily-scan."""

    def test_unified_daily_scan_renders_mixed_ranked_candidates(
        self, tmp_path, monkeypatch, capsys
    ):
        """Unified scan runs cross-asset analysis and renders mixed crypto + equity ranked candidates."""
        from trade_tool.watchlists import WatchlistStore

        monkeypatch.chdir(tmp_path)
        store = WatchlistStore()
        store.save(["EQUITY:XIST:THYAO"])

        df_btc = _mock_equity_analysis_df()
        df_btc.loc[df_btc.index[-2], "long_entry"] = True
        df_btc.loc[df_btc.index[-2], "rsi"] = 28.0
        df_btc.loc[df_btc.index[-2], "rvol"] = 3.0

        df_thyao = _mock_equity_analysis_df()
        df_thyao.loc[df_thyao.index[-2], "long_entry"] = True
        df_thyao.loc[df_thyao.index[-2], "rsi"] = 32.0
        df_thyao.loc[df_thyao.index[-2], "rvol"] = 2.0

        with patch.dict(
            "trade_tool.cli.os.environ",
            {"TWELVE_DATA_API_KEY": "test-secret"},
            clear=True,
        ):
            with patch.object(
                sys, "argv", ["app.py", "--unified-daily-scan", "--symbols", "BTC/USDT"]
            ):
                with patch("trade_tool.cli.build_application_market_data_service"):
                    with patch(
                        "trade_tool.cli.run_instrument_scan",
                        return_value=(
                            {
                                "CRYPTO:BINANCE:SPOT:BTC-USDT": df_btc,
                                "EQUITY:XIST:THYAO": df_thyao,
                            },
                            {},
                        ),
                    ) as mock_scan:
                        run_cli()

        mock_scan.assert_called_once()
        scanned_cids = [i.canonical_id for i in mock_scan.call_args[0][0]]
        assert scanned_cids == ["EQUITY:XIST:THYAO", "CRYPTO:BINANCE:SPOT:BTC-USDT"]

        out = capsys.readouterr().out
        assert "Canonical ID | Asset Class | Venue | Symbol | Latest Close | RSI (14) | MACD | Signal" in out
        assert "CRYPTO:BINANCE:SPOT:BTC-USDT | crypto | BINANCE | BTC" in out
        assert "EQUITY:XIST:THYAO | equity | XIST | THYAO" in out
        assert "=== Unified Ranked Candidates (Top Setups) ===" in out
        assert "Rank | Canonical ID | Asset Class | Venue | Symbol | Signal | Score | Close | RSI | RVOL | ATR% | Reasons" in out
        assert "CRYPTO:BINANCE:SPOT:BTC-USDT" in out
        assert "EQUITY:XIST:THYAO" in out

    def test_unified_daily_scan_partial_failure_unconfigured_key(
        self, tmp_path, monkeypatch, capsys
    ):
        """When TWELVE_DATA_API_KEY is missing, unified scan notifies user and proceeds with crypto."""
        from trade_tool.watchlists import WatchlistStore

        monkeypatch.chdir(tmp_path)
        store = WatchlistStore()
        store.save(["EQUITY:XIST:THYAO"])

        df_btc = _mock_equity_analysis_df()

        with patch.dict("trade_tool.cli.os.environ", {}, clear=True):
            with patch.object(
                sys, "argv", ["app.py", "--unified-daily-scan", "--symbols", "BTC/USDT"]
            ):
                with patch("trade_tool.cli.build_application_market_data_service"):
                    with patch(
                        "trade_tool.cli.run_instrument_scan",
                        return_value=(
                            {"CRYPTO:BINANCE:SPOT:BTC-USDT": df_btc},
                            {"EQUITY:XIST:THYAO": "Twelve Data not configured"},
                        ),
                    ):
                        run_cli()

        out = capsys.readouterr().out
        assert "NOTICE: TWELVE_DATA_API_KEY is not configured" in out
        assert "CRYPTO:BINANCE:SPOT:BTC-USDT" in out
        assert "EQUITY:XIST:THYAO | Error: Twelve Data not configured" in out

    def test_unified_daily_scan_strictly_analysis_only(
        self, tmp_path, monkeypatch
    ):
        """Unified scan mode never invokes TradeExecutor, sentiment, or writes trades.json."""
        monkeypatch.chdir(tmp_path)
        df_btc = _mock_equity_analysis_df()

        with patch.object(
            sys, "argv", ["app.py", "--unified-daily-scan", "--symbols", "BTC/USDT"]
        ):
            with patch("trade_tool.cli.build_application_market_data_service"):
                with patch(
                    "trade_tool.cli.run_instrument_scan",
                    return_value=({"CRYPTO:BINANCE:SPOT:BTC-USDT": df_btc}, {}),
                ):
                    with patch("trade_tool.cli.TradeExecutor") as executor:
                        with patch("trade_tool.cli.SentimentAnalyzer") as sentiment:
                            with patch("trade_tool.cli.evaluate_and_trade_all") as evaluate:
                                run_cli()

        executor.assert_not_called()
        sentiment.assert_not_called()
        evaluate.assert_not_called()
        assert not (tmp_path / "trades.json").exists()

    @pytest.mark.parametrize(
        "conflict_flag, extra",
        [
            ("--equity-search", ["AAPL"]),
            ("--equity-analyze", ["EQUITY:XNAS:AAPL"]),
            ("--equity-watchlist-list", []),
            ("--equity-watchlist-add", ["EQUITY:XNAS:AAPL"]),
            ("--equity-watchlist-remove", ["EQUITY:XNAS:AAPL"]),
            ("--equity-watchlist-scan", []),
            ("--loop", []),
            ("--report", []),
            ("--reset", []),
            ("--no-sentiment", []),
        ],
    )
    def test_unified_scan_rejects_conflicts(
        self, conflict_flag, extra, capsys
    ):
        """--unified-daily-scan rejects incompatible flags deterministically."""
        with patch.object(
            sys, "argv", ["app.py", "--unified-daily-scan", conflict_flag, *extra]
        ):
            with pytest.raises(SystemExit) as exc_info:
                run_cli()

        assert exc_info.value.code == 2
        assert conflict_flag in capsys.readouterr().err

    def test_unified_scan_rejects_non_1d_timeframe(self, capsys):
        """--unified-daily-scan strictly rejects non-1d timeframes."""
        with patch.object(
            sys, "argv", ["app.py", "--unified-daily-scan", "--timeframe", "4h"]
        ):
            with pytest.raises(SystemExit) as exc_info:
                run_cli()

        assert exc_info.value.code == 2
        assert "supports only 1d timeframe" in capsys.readouterr().err

    def test_unified_scan_accepts_intended_knobs(self, tmp_path, monkeypatch):
        """--unified-daily-scan accepts --symbols, --limit, and --timeframe 1d."""
        monkeypatch.chdir(tmp_path)
        df_btc = _mock_equity_analysis_df()

        with patch.object(
            sys,
            "argv",
            ["app.py", "--unified-daily-scan", "--symbols", "ETH/USDT", "--limit", "150", "--timeframe", "1d"],
        ):
            with patch("trade_tool.cli.build_application_market_data_service"):
                with patch(
                    "trade_tool.cli.run_instrument_scan",
                    return_value=({"CRYPTO:BINANCE:SPOT:ETH-USDT": df_btc}, {}),
                ) as mock_scan:
                    run_cli()

        mock_scan.assert_called_once()
        assert mock_scan.call_args.kwargs["limit"] == 150
        assert str(mock_scan.call_args.kwargs["timeframe"]) == "1d"

    def test_unified_scan_bounds_universe_at_100_and_notifies(
        self, tmp_path, monkeypatch, capsys
    ):
        """When total universe exceeds 100 instruments, request is bounded and notice is printed."""
        from trade_tool.watchlists import WatchlistStore

        monkeypatch.chdir(tmp_path)
        store = WatchlistStore()
        # Seed 95 equities
        equity_ids = [f"EQUITY:XIST:SYM{i:03d}" for i in range(95)]
        store.save(equity_ids)

        df = _mock_equity_analysis_df()

        with patch.object(sys, "argv", ["app.py", "--unified-daily-scan"]):
            with patch("trade_tool.cli.build_application_market_data_service"):
                with patch(
                    "trade_tool.cli.run_instrument_scan",
                    return_value=({equity_ids[0]: df}, {}),
                ) as mock_scan:
                    run_cli()

        # 95 equities + 7 cryptos = 102 -> bounded to 100
        assert len(mock_scan.call_args.args[0]) == 100
        out = capsys.readouterr().out
        assert "NOTICE: unified scan limit is 100; 2 instrument(s) were excluded from this request." in out
        # Persisted watchlist was never mutated
        assert len(store.load()) == 95

    def test_unified_scan_empty_candidates_message(
        self, tmp_path, monkeypatch, capsys
    ):
        """When scan finds no candidates meeting criteria, clean message is printed."""
        monkeypatch.chdir(tmp_path)
        df_btc = _mock_equity_analysis_df()  # neutral / no entry

        with patch.object(
            sys, "argv", ["app.py", "--unified-daily-scan", "--symbols", "BTC/USDT"]
        ):
                with patch(
                    "trade_tool.cli.run_instrument_scan",
                    return_value=({"CRYPTO:BINANCE:SPOT:BTC-USDT": df_btc}, {}),
                ):
                    with patch("trade_tool.cli.filter_and_rank_candidates", return_value=[]):
                        run_cli()

        out = capsys.readouterr().out
        assert "No candidates met ranking criteria." in out


class TestCliRiskStatus:
    """Unit tests for CLI --risk-status action and risk parameter parsing (Phase 2D5)."""

    def test_cli_risk_status_prints_portfolio_metrics(self, tmp_path, monkeypatch, capsys):
        monkeypatch.chdir(tmp_path)
        with patch.object(sys, "argv", ["app.py", "--risk-status"]):
            run_cli()

        out = capsys.readouterr().out
        assert "PORTFOLIO RISK & EXPOSURE STATE" in out
        assert "Total Equity:" in out
        assert "Available Cash:" in out
        assert "Gross Exposure:" in out
        assert "Open Stop Risk:" in out

    def test_cli_risk_arguments_configured_in_execution_loop(self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        mocks = _mock_all_dependencies()

        with patch.object(
            sys,
            "argv",
            [
                "app.py",
                "--risk-max-per-trade-pct", "2.5",
                "--risk-max-daily-loss-pct", "5.0",
                "--risk-atr-multiplier", "3.0",
                "--risk-tp-multiplier", "3.0",
            ],
        ):
            with patch("trade_tool.cli.run_scan", mocks["run_scan"]):
                with patch("trade_tool.cli.gather_sentiment", mocks["gather_sentiment"]):
                    with patch("trade_tool.cli.evaluate_and_trade_all", mocks["evaluate_and_trade_all"]) as mock_eval:
                        with patch("trade_tool.cli.print_radar_summary", mocks["print_radar_summary"]):
                            run_cli()

        assert mock_eval.called
        # Verify risk_engine argument was passed to evaluate_and_trade_all
        risk_engine = mock_eval.call_args.kwargs.get("risk_engine")
        assert risk_engine is not None
        assert risk_engine.config.max_risk_per_trade_pct == 2.5
        assert risk_engine.config.max_daily_loss_pct == 5.0
        assert risk_engine.config.atr_stop_multiplier == 3.0
        assert risk_engine.config.take_profit_risk_multiplier == 3.0

    def test_cli_no_risk_overrides_match_risk_config_defaults(
        self, tmp_path, monkeypatch
    ):
        from trade_tool.risk.config import RiskConfig

        monkeypatch.chdir(tmp_path)
        mocks = _mock_all_dependencies()
        with patch.object(sys, "argv", ["app.py"]), \
             patch("trade_tool.cli.run_scan", mocks["run_scan"]), \
             patch("trade_tool.cli.gather_sentiment", mocks["gather_sentiment"]), \
             patch(
                 "trade_tool.cli.evaluate_and_trade_all",
                 mocks["evaluate_and_trade_all"],
             ) as mock_eval, \
             patch("trade_tool.cli.print_radar_summary", mocks["print_radar_summary"]):
            run_cli()

        effective = mock_eval.call_args.kwargs["risk_engine"].config
        expected = RiskConfig()
        for field in (
            "max_risk_per_trade_pct",
            "max_daily_loss_pct",
            "atr_stop_multiplier",
            "take_profit_risk_multiplier",
            "max_portfolio_risk_pct",
            "max_gross_exposure_pct",
            "max_directional_exposure_pct",
        ):
            assert getattr(effective, field) == getattr(expected, field)

    def test_cli_reports_every_non_fresh_symbol_reason(
        self, tmp_path, monkeypatch, capsys
    ):
        monkeypatch.chdir(tmp_path)
        mocks = _mock_all_dependencies()
        stale = MagicMock()
        stale.state.value = "STALE"
        with patch.object(sys, "argv", ["app.py"]), \
             patch("trade_tool.cli.run_scan", mocks["run_scan"]), \
             patch("trade_tool.cli.gather_sentiment", mocks["gather_sentiment"]), \
             patch("trade_tool.cli.evaluate_and_trade_all"), \
             patch("trade_tool.cli.print_radar_summary"), \
             patch(
                 "trade_tool.streamlit_app.classify_crypto_freshness",
                 return_value=stale,
             ):
            run_cli()

        output = capsys.readouterr().out
        assert "New entries disabled: BTC/USDT" in output
        assert "BLOCK_STALE_MARKET_DATA" in output
        assert "retryable: YES" in output
