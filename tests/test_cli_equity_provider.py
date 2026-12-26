"""Stocks of Borsa Istanbul from the command line without a key (issue #195)."""

from __future__ import annotations

import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from tests.conftest import _make_ohlcv
from trade_tool import cli
from trade_tool.market_data.bootstrap import build_application_market_data_service
from trade_tool.watchlists import WatchlistStore

KEY = "secret-twelve-data-key"
YAHOO = ("--equity-provider", "yahoo")
XIST_ONLY = "Yahoo Finance serves Borsa Istanbul (XIST) stocks only"
ANALYZE = ("--equity-analyze", "EQUITY:XIST:THYAO")
SCAN = ("--equity-watchlist-scan",)
UNIFIED = ("--unified-daily-scan",)


@pytest.fixture
def app(monkeypatch, capsys, tmp_path):
    """The CLI with its own watchlist and stand-ins for Yahoo's ticker and the exchange."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("TWELVE_DATA_API_KEY", raising=False)
    # No equity command may open the ledger.
    monkeypatch.setattr(cli, "TradeExecutor", Mock(side_effect=AssertionError("ledger opened")))
    for canonical_id in ("EQUITY:XIST:THYAO", "EQUITY:XNAS:AAPL", "EQUITY:XIST:ASELS"):
        WatchlistStore().add(canonical_id)
    stand = SimpleNamespace(built=[], asked=[], yfinance=True)

    def candles(*_args, **_kwargs):
        return _make_ohlcv(320, freq="D")

    def ticker(symbol):
        stand.asked.append(symbol)
        return SimpleNamespace(history=lambda **kwargs: candles().rename(columns=str.title))

    def build(**kwargs):
        stand.built.append(kwargs)
        stand_ins = {"ccxt_fetcher": SimpleNamespace(fetch_ohlcv=candles)}
        if kwargs.get("xist_equity_provider") == "YAHOO_FINANCE" and stand.yfinance:
            stand_ins["yahoo_ticker_factory"] = ticker
        return build_application_market_data_service(**kwargs, **stand_ins)

    monkeypatch.setattr(cli, "build_application_market_data_service", build)

    def run(*argv):
        monkeypatch.setattr(sys, "argv", ["app.py", *argv])
        try:
            cli.run_cli()
            code = 0
        except SystemExit as stop:
            code = stop.code
        captured = capsys.readouterr()
        return code, captured.out, captured.err

    stand.run = run
    return stand


def test_analyze_needs_no_key_with_yahoo(app):
    code, out, _ = app.run(*ANALYZE, *YAHOO)

    assert code == 0
    assert out.splitlines()[1].startswith("EQUITY:XIST:THYAO | THYAO | XIST | ")
    assert app.asked == ["THYAO.IS"]


def test_the_watchlist_scan_gives_a_us_stock_an_error_of_its_own(app):
    code, out, _ = app.run(*SCAN, *YAHOO)

    lines = out.splitlines()
    assert code == 0
    assert lines[1].startswith("EQUITY:XIST:THYAO | THYAO | XIST | ")
    assert lines[2] == f"EQUITY:XNAS:AAPL | Error: {XIST_ONLY}"
    assert lines[3].startswith("EQUITY:XIST:ASELS | ASELS | XIST | ")
    assert app.asked == ["THYAO.IS", "ASELS.IS"]


def test_the_unified_scan_takes_its_stocks_from_yahoo(app):
    code, out, _ = app.run(*UNIFIED, *YAHOO)

    assert code == 0
    assert "NOTICE" not in out
    assert "| CRYPTO | BINANCE |" in out
    assert "EQUITY:XIST:THYAO | EQUITY | XIST | THYAO | " in out
    assert f"EQUITY:XNAS:AAPL | Error: {XIST_ONLY}" in out


@pytest.mark.parametrize("command", [ANALYZE, SCAN, UNIFIED], ids=["analyze", "scan", "unified"])
def test_a_key_in_the_environment_is_neither_used_nor_printed(app, monkeypatch, command):
    monkeypatch.setenv("TWELVE_DATA_API_KEY", KEY)

    code, out, err = app.run(*command, *YAHOO)

    assert code == 0
    assert app.built == [{"xist_equity_provider": "YAHOO_FINANCE"}]
    assert KEY not in out + err


def test_analyze_ends_with_a_clear_message_for_a_us_stock(app):
    code, _, err = app.run("--equity-analyze", "EQUITY:XNAS:AAPL", *YAHOO)

    assert code == 2
    assert f"equity analysis failed for EQUITY:XNAS:AAPL: {XIST_ONLY}" in err
    assert app.asked == []


def test_search_with_yahoo_is_refused(app):
    code, _, err = app.run("--equity-search", "thy", *YAHOO)

    assert code == 2
    assert "Yahoo Finance has no search" in err and "EQUITY:XIST:THYAO" in err
    assert app.built == []


@pytest.mark.parametrize("argv", [
    YAHOO,
    ("--loop", *YAHOO),
    ("--report", "--equity-provider", "twelve-data"),
    ("--reset", *YAHOO),
    ("--risk-status", *YAHOO),
    ("--equity-watchlist-list", *YAHOO),
    ("--equity-search", "thy", "--equity-provider", "twelve-data"),
])
def test_the_option_without_one_of_its_commands_is_refused(app, argv):
    code, _, err = app.run(*argv)

    assert code == 2
    assert "--equity-provider applies only to --equity-analyze" in err
    assert app.built == []


@pytest.mark.parametrize("option", [(), ("--equity-provider", "twelve-data")],
                         ids=["no-option", "twelve-data"])
@pytest.mark.parametrize("command", [ANALYZE, SCAN], ids=["analyze", "scan"])
def test_twelve_data_is_the_default_and_still_asks_for_its_key(app, command, option):
    code, _, err = app.run(*command, *option)

    assert code == 2
    assert "requires a nonblank TWELVE_DATA_API_KEY" in err
    assert app.built == []


def test_the_unified_scan_without_the_option_is_as_before(app):
    code, out, _ = app.run(*UNIFIED)

    assert code == 0
    assert "NOTICE: TWELVE_DATA_API_KEY is not configured." in out
    assert XIST_ONLY not in out
    assert app.built == [{"twelve_data_api_key": None}] and app.asked == []


def test_without_yfinance_the_message_names_the_requirements_file(app, monkeypatch):
    app.yfinance = False
    monkeypatch.setitem(sys.modules, "yfinance", None)  # its import fails

    code, _, err = app.run(*ANALYZE, *YAHOO)

    assert code == 2
    assert "requirements-yahoo.txt" in err
