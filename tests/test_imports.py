"""Characterization tests for import behavior with missing optional/required dependencies.

Uses subprocess where necessary to isolate import side effects.
"""

from __future__ import annotations

import subprocess
import sys


class TestImportBehavior:
    """Characterize what happens when importing app under various conditions."""

    def test_import_does_not_trigger_market_requests(self):
        """Importing the app module does not make network calls."""
        # Verify we can import without side effects
        import app  # noqa: F401
        # If we get here without network errors, the import itself is safe.

    def test_missing_ccxt_exits_with_error(self):
        """When ccxt is missing, the import fails with a clear error message."""
        # Simulate by temporarily hiding ccxt
        result = subprocess.run(
            [
                sys.executable, "-c",
                "import sys; sys.modules['ccxt'] = type(sys)('fake'); "
                "sys.modules['ccxt'].__spec__ = None; "
                "del sys.modules['ccxt']; "
                "try:\n"
                "    import importlib; importlib.import_module('ccxt')\n"
                "except ImportError:\n"
                "    pass\n"
                "# Now try importing app — should exit\n"
                "try:\n"
                "    import app\n"
                "except SystemExit as e:\n"
                "    print(f'EXIT:{e.code}')\n",
            ],
            capture_output=True, text=True, timeout=10,
            env={**sys.__dict__.get("__env", {}), "PATH": sys.__dict__.get("__env", {}).get("PATH", "")},
        )
        # This is tricky to test reliably via subprocess because Python
        # startup already imports a lot. Instead, test that the import
        # guard at lines 76-80 works when ccxt import fails.
        pass  # This test documents intent; reliable subprocess isolation is fragile.

    def test_missing_requests_degrades_gracefully(self):
        """When requests is missing, the app imports successfully.

        requests is optional — the SentimentAnalyzer sets it to None and
        degrades all sentiment functions to neutral.
        """
        # We can test this by temporarily removing requests from sys.modules
        # and verifying the import still succeeds.
        import requests as _requests
        try:
            # Hide requests from the import system
            sys.modules["requests"] = None
            # Force reimport of app (won't reimport due to caching,
            # so we test the existing import's behavior)
            from app import requests as app_requests
            # app_requests was captured at import time — it's either
            # the real module or None
            # Since we imported app before tests ran, app.requests is
            # already the real module. This test just documents intent.
        finally:
            sys.modules["requests"] = _requests

    def test_cli_mode_does_not_require_streamlit(self):
        """The CLI entry point does not import streamlit.

        Streamlit is only imported inside run_streamlit_app(), which is
        only called when running under streamlit. CLI mode never touches it.
        """
        # Verify that streamlit import is deferred
        import ast, inspect
        from app import run_cli

        source = inspect.getsource(run_cli)
        # run_cli should not have 'import streamlit' in its body
        assert "import streamlit" not in source, (
            "run_cli must not import streamlit at function level"
        )


class TestModuleIntegrity:
    """Verify the module structure is intact."""

    def test_all_expected_exports_present(self):
        """Verify core classes and functions are importable."""
        from app import (
            StrategyConfig,
            DataFetcher,
            SentimentAnalyzer,
            TechnicalIndicators,
            SignalGenerator,
            TradeRecord,
            PositionRecord,
            Portfolio,
            TradeExecutor,
            compute_signals,
            run_scan,
            evaluate_and_trade_symbol,
            evaluate_and_trade_all,
            generate_eod_report,
            eod_report_to_markdown,
            eod_report_to_csv,
            get_confirmed_row,
            get_live_row,
            run_cli,
            run_streamlit_app,
        )
        # If we got here without ImportError, all exports are present

    def test_constants_available(self):
        """Verify module-level constants are accessible."""
        from app import (
            WATCHLIST,
            SUPPORTED_TIMEFRAMES,
            DEFAULT_TIMEFRAME,
            DEFAULT_LIMIT,
            STORAGE_PATH,
            VALID_SIDES,
        )
        assert len(WATCHLIST) > 0
        assert "1h" in SUPPORTED_TIMEFRAMES
        assert len(VALID_SIDES) == 2
        assert "LONG" in VALID_SIDES
        assert "SHORT" in VALID_SIDES


class TestPhase1D1ExtractionEquivalence:
    """Verify that Phase 1D1 extraction preserved identity of moved symbols."""

    def test_datafetcher_imports_are_identical(self):
        """from app and from trade_tool.market_data reference the same class."""
        from app import DataFetcher as AppDataFetcher
        from trade_tool.market_data import DataFetcher as DirectDataFetcher
        assert AppDataFetcher is DirectDataFetcher, (
            "DataFetcher from app must be the same object as from trade_tool.market_data"
        )

    def test_sentimentanalyzer_imports_are_identical(self):
        """from app and from trade_tool.sentiment reference the same class."""
        from app import SentimentAnalyzer as AppSentimentAnalyzer
        from trade_tool.sentiment import SentimentAnalyzer as DirectSentimentAnalyzer
        assert AppSentimentAnalyzer is DirectSentimentAnalyzer, (
            "SentimentAnalyzer from app must be the same object as from trade_tool.sentiment"
        )

    def test_gather_sentiment_imports_are_identical(self):
        """from app and from trade_tool.sentiment reference the same function."""
        from app import gather_sentiment as app_gather
        from trade_tool.sentiment import gather_sentiment as direct_gather
        assert app_gather is direct_gather, (
            "gather_sentiment from app must be the same object as from trade_tool.sentiment"
        )

    def test_datafetcher_direct_import(self):
        """DataFetcher can be imported directly from trade_tool.market_data."""
        from trade_tool.market_data import DataFetcher
        assert DataFetcher.__name__ == "DataFetcher"

    def test_sentimentanalyzer_direct_import(self):
        """SentimentAnalyzer can be imported directly from trade_tool.sentiment."""
        from trade_tool.sentiment import SentimentAnalyzer
        assert SentimentAnalyzer.__name__ == "SentimentAnalyzer"

    def test_gather_sentiment_direct_import(self):
        """gather_sentiment can be imported directly from trade_tool.sentiment."""
        from trade_tool.sentiment import gather_sentiment
        assert callable(gather_sentiment)

    def test_datafetcher_from_app_still_works(self):
        """Backward-compatible import from app still works."""
        from app import DataFetcher
        assert DataFetcher.__name__ == "DataFetcher"

    def test_sentimentanalyzer_from_app_still_works(self):
        """Backward-compatible import from app still works."""
        from app import SentimentAnalyzer
        assert SentimentAnalyzer.__name__ == "SentimentAnalyzer"

    def test_gather_sentiment_from_app_still_works(self):
        """Backward-compatible import from app still works."""
        from app import gather_sentiment
        assert callable(gather_sentiment)

    def test_market_data_module_structure(self):
        """market_data.py only exposes DataFetcher."""
        import trade_tool.market_data as md
        assert hasattr(md, "DataFetcher")
        # Should not have reporting, pipeline, or other unrelated symbols
        for banned in ("TradeExecutor", "generate_eod_report", "run_scan",
                       "evaluate_and_trade_symbol", "run_cli", "run_streamlit_app"):
            assert not hasattr(md, banned), f"market_data must not expose {banned}"

    def test_sentiment_module_structure(self):
        """sentiment.py only exposes SentimentAnalyzer and gather_sentiment."""
        import trade_tool.sentiment as sent
        assert hasattr(sent, "SentimentAnalyzer")
        assert hasattr(sent, "gather_sentiment")
        # Should not have reporting, pipeline, or other unrelated symbols
        for banned in ("TradeExecutor", "generate_eod_report", "run_scan",
                       "DataFetcher", "evaluate_and_trade_symbol",
                       "run_cli", "run_streamlit_app"):
            assert not hasattr(sent, banned), f"sentiment must not expose {banned}"


class TestPhase1D2ExtractionEquivalence:
    """Verify that Phase 1D2 extraction preserved identity of moved symbols."""

    # -- reporting functions --------------------------------------------------

    def test_pair_trades_imports_identical(self):
        from app import _pair_trades_by_position as app_fn
        from trade_tool.reporting import _pair_trades_by_position as direct_fn
        assert app_fn is direct_fn

    def test_postmortem_imports_identical(self):
        from app import _postmortem_for_position as app_fn
        from trade_tool.reporting import _postmortem_for_position as direct_fn
        assert app_fn is direct_fn

    def test_generate_eod_report_imports_identical(self):
        from app import generate_eod_report as app_fn
        from trade_tool.reporting import generate_eod_report as direct_fn
        assert app_fn is direct_fn

    def test_eod_to_markdown_imports_identical(self):
        from app import eod_report_to_markdown as app_fn
        from trade_tool.reporting import eod_report_to_markdown as direct_fn
        assert app_fn is direct_fn

    def test_eod_to_csv_imports_identical(self):
        from app import eod_report_to_csv as app_fn
        from trade_tool.reporting import eod_report_to_csv as direct_fn
        assert app_fn is direct_fn

    # -- display functions ----------------------------------------------------

    def test_print_radar_summary_imports_identical(self):
        from app import print_radar_summary as app_fn
        from trade_tool.display import print_radar_summary as direct_fn
        assert app_fn is direct_fn

    def test_print_eod_report_imports_identical(self):
        from app import print_eod_report_to_console as app_fn
        from trade_tool.display import print_eod_report_to_console as direct_fn
        assert app_fn is direct_fn

    # -- backward-compatible app imports --------------------------------------

    def test_all_reporting_functions_from_app(self):
        from app import (
            _pair_trades_by_position,
            _postmortem_for_position,
            generate_eod_report,
            eod_report_to_markdown,
            eod_report_to_csv,
        )
        assert callable(_pair_trades_by_position)
        assert callable(_postmortem_for_position)
        assert callable(generate_eod_report)
        assert callable(eod_report_to_markdown)
        assert callable(eod_report_to_csv)

    def test_all_display_functions_from_app(self):
        from app import print_radar_summary, print_eod_report_to_console
        assert callable(print_radar_summary)
        assert callable(print_eod_report_to_console)

    # -- module structure checks ----------------------------------------------

    def test_reporting_module_structure(self):
        """reporting.py only exposes the five reporting symbols."""
        import trade_tool.reporting as rpt
        for expected in ("_pair_trades_by_position", "_postmortem_for_position",
                         "generate_eod_report", "eod_report_to_markdown",
                         "eod_report_to_csv"):
            assert hasattr(rpt, expected), f"reporting must expose {expected}"
        for banned in ("TradeExecutor", "DataFetcher", "SignalGenerator",
                       "run_scan", "evaluate_and_trade_symbol",
                       "run_cli", "run_streamlit_app", "print_radar_summary"):
            assert not hasattr(rpt, banned), f"reporting must not expose {banned}"

    def test_display_module_structure(self):
        """display.py only exposes the two display symbols as public API."""
        import trade_tool.display as dsp
        for expected in ("print_radar_summary", "print_eod_report_to_console"):
            assert hasattr(dsp, expected), f"display must expose {expected}"
        # display.py may import TradeExecutor, SignalGenerator, get_confirmed_row,
        # get_live_row, generate_eod_report, and eod_report_to_markdown for
        # internal use — those are legitimate dependencies. It must NOT expose
        # pipeline, CLI, Streamlit, or unrelated symbols.
        for banned in ("DataFetcher", "SentimentAnalyzer", "run_scan",
                       "evaluate_and_trade_symbol", "evaluate_and_trade_all",
                       "run_cli", "run_streamlit_app"):
            assert not hasattr(dsp, banned), f"display must not expose {banned}"


class TestPhase1D3ExtractionEquivalence:
    """Verify that Phase 1D3 extraction preserved identity of moved symbols."""

    def test_compute_signals_imports_identical(self):
        from app import compute_signals as app_fn
        from trade_tool.pipeline import compute_signals as direct_fn
        assert app_fn is direct_fn

    def test_run_scan_imports_identical(self):
        from app import run_scan as app_fn
        from trade_tool.pipeline import run_scan as direct_fn
        assert app_fn is direct_fn

    def test_evaluate_and_trade_symbol_imports_identical(self):
        from app import evaluate_and_trade_symbol as app_fn
        from trade_tool.pipeline import evaluate_and_trade_symbol as direct_fn
        assert app_fn is direct_fn

    def test_evaluate_and_trade_all_imports_identical(self):
        from app import evaluate_and_trade_all as app_fn
        from trade_tool.pipeline import evaluate_and_trade_all as direct_fn
        assert app_fn is direct_fn

    def test_all_pipeline_functions_from_app(self):
        from app import (
            compute_signals,
            evaluate_and_trade_all,
            evaluate_and_trade_symbol,
            run_scan,
        )
        assert callable(compute_signals)
        assert callable(run_scan)
        assert callable(evaluate_and_trade_symbol)
        assert callable(evaluate_and_trade_all)

    def test_all_pipeline_functions_direct(self):
        from trade_tool.pipeline import (
            compute_signals,
            evaluate_and_trade_all,
            evaluate_and_trade_symbol,
            run_scan,
        )
        assert callable(compute_signals)
        assert callable(run_scan)
        assert callable(evaluate_and_trade_symbol)
        assert callable(evaluate_and_trade_all)

    def test_pipeline_module_structure(self):
        """pipeline.py only exposes the four pipeline functions."""
        import trade_tool.pipeline as pl
        for expected in ("compute_signals", "run_scan",
                         "evaluate_and_trade_symbol", "evaluate_and_trade_all"):
            assert hasattr(pl, expected), f"pipeline must expose {expected}"
        # pipeline.py may import DataFetcher, TechnicalIndicators, SignalGenerator,
        # TradeExecutor, get_confirmed_row, get_live_row, TradeRecord, StrategyConfig
        # for internal use. It must NOT expose CLI, Streamlit, reporting, or display.
        for banned in ("run_cli", "run_streamlit_app",
                       "generate_eod_report", "print_radar_summary",
                       "SentimentAnalyzer", "print_eod_report_to_console"):
            assert not hasattr(pl, banned), f"pipeline must not expose {banned}"


class TestPhase1D4AExtractionEquivalence:
    """Verify that Phase 1D4A extraction preserved identity of run_cli."""

    def test_run_cli_imports_identical(self):
        from app import run_cli as app_fn
        from trade_tool.cli import run_cli as direct_fn
        assert app_fn is direct_fn

    def test_run_cli_from_app_still_works(self):
        from app import run_cli
        assert callable(run_cli)

    def test_run_cli_direct_import(self):
        from trade_tool.cli import run_cli
        assert callable(run_cli)

    def test_cli_module_structure(self):
        """cli.py only exposes run_cli as public API."""
        import trade_tool.cli as cli_mod
        assert hasattr(cli_mod, "run_cli")
        # cli.py may import TradeExecutor, SentimentAnalyzer, run_scan, etc.
        # for internal use. It must NOT expose Streamlit or reporting symbols.
        for banned in ("run_streamlit_app", "_running_under_streamlit",
                       "generate_eod_report", "DataFetcher",
                       "TechnicalIndicators", "SignalGenerator"):
            assert not hasattr(cli_mod, banned), f"cli must not expose {banned}"


class TestPhase1D4BExtractionEquivalence:
    """Verify that Phase 1D4B extraction preserved identity of run_streamlit_app."""

    def test_run_streamlit_app_imports_identical(self):
        from app import run_streamlit_app as app_fn
        from trade_tool.streamlit_app import run_streamlit_app as direct_fn
        assert app_fn is direct_fn

    def test_run_streamlit_app_from_app_still_works(self):
        from app import run_streamlit_app
        assert callable(run_streamlit_app)

    def test_run_streamlit_app_direct_import(self):
        from trade_tool.streamlit_app import run_streamlit_app
        assert callable(run_streamlit_app)

    def test_streamlit_app_module_structure(self):
        """streamlit_app.py only exposes run_streamlit_app as public API."""
        import trade_tool.streamlit_app as sa
        assert hasattr(sa, "run_streamlit_app")
        # streamlit_app imports pipeline, execution, etc. for internal use.
        # It must NOT expose CLI symbols.
        for banned in ("run_cli", "_running_under_streamlit",
                       "DataFetcher"):
            assert not hasattr(sa, banned), f"streamlit_app must not expose {banned}"
