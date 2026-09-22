"""Offline representative-universe Yahoo smoke checks."""
import importlib
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import Mock

import pandas as pd
import pytest

from trade_tool.market_data.provider import (
    AuthenticationError, InsufficientDataError, InstrumentNotFoundError,
    InvalidResponseError, NetworkError, ProviderUnavailableError, RateLimitError,
    UnsupportedTimeframeError,
)


NOW = datetime(2026, 9, 22, 19, tzinfo=timezone.utc)


def module():
    return importlib.import_module("trade_tool.market_data.smoke_test_yahoo_finance")


def raw_frame(n=300, end="2026-09-22"):
    return pd.DataFrame({"Open": [10.] * n, "High": [12.] * n, "Low": [9.] * n,
                         "Close": [11.] * n, "Volume": [100.] * n},
                        index=pd.date_range(end=end, periods=n, freq="B", tz="Europe/Istanbul"))


def test_all_pass_direct_canonical_three_symbols():
    factory = Mock(return_value=SimpleNamespace(history=Mock(return_value=raw_frame())))
    passed, reports = module().run_yahoo_finance_smoke_test(ticker_factory=factory, now_utc=NOW)
    assert passed
    assert [r["canonical_id"] for r in reports] == ["EQUITY:XIST:THYAO", "EQUITY:XIST:ASELS", "EQUITY:XIST:TUPRS"]
    assert [c.args[0] for c in factory.call_args_list] == ["THYAO.IS", "ASELS.IS", "TUPRS.IS"]
    assert all(r["passed"] and r["candle_count"] == 300 for r in reports)
    assert all(r["daily_data_status"] == "VALID" and r["freshness_assessment"] == "CURRENT" for r in reports)
    assert all(r["adjustment"] == "SPLIT_ADJUSTED" for r in reports)
    output = module().format_smoke_test_report(reports, passed)
    assert "OVERALL: PASS" in output
    assert "Gate A NOT CLEARED" in output
    for symbol in ("THYAO", "ASELS", "TUPRS"):
        assert symbol in output


@pytest.mark.parametrize("error", [AuthenticationError, InsufficientDataError, InstrumentNotFoundError,
    InvalidResponseError, NetworkError, ProviderUnavailableError, RateLimitError, UnsupportedTimeframeError])
def test_each_classified_failure_reported_for_every_symbol(error):
    passed, reports = module().run_yahoo_finance_smoke_test(ticker_factory=Mock(side_effect=error("failure")), now_utc=NOW)
    assert not passed and len(reports) == 3
    assert all(not r["passed"] and r["error_category"] == error.__name__ for r in reports)
    assert error.__name__ in module().format_smoke_test_report(reports, passed)


@pytest.mark.parametrize("kind, category", [("empty", "InstrumentNotFoundError"),
    ("short", "InsufficientDataError"), ("malformed", "InvalidResponseError"),
    ("stale", "FreshnessError")])
def test_actual_adapter_failure_paths(kind, category):
    raw = raw_frame()
    if kind == "empty": raw = raw.iloc[:0]
    elif kind == "short": raw = raw.iloc[:299]
    elif kind == "malformed": raw["Close"] = float("inf")
    elif kind == "stale": raw = raw_frame(end="2026-01-01")
    passed, reports = module().run_yahoo_finance_smoke_test(
        ticker_factory=lambda symbol: SimpleNamespace(history=lambda **kw: raw), now_utc=NOW)
    assert not passed and len(reports) == 3
    assert all(r["error_category"] == category for r in reports)


def test_one_failure_does_not_skip_remaining_symbols():
    factory = Mock(side_effect=[NetworkError("failure"),
        SimpleNamespace(history=lambda **kw: raw_frame()), SimpleNamespace(history=lambda **kw: raw_frame())])
    passed, reports = module().run_yahoo_finance_smoke_test(ticker_factory=factory, now_utc=NOW)
    assert not passed
    assert [r["passed"] for r in reports] == [False, True, True]


@pytest.mark.parametrize("limit", [0, 1, 299, 301, 5001, True, "300", 300.0])
def test_smoke_requires_exact_300_before_calls(limit):
    factory = Mock()
    with pytest.raises(ValueError):
        module().run_yahoo_finance_smoke_test(ticker_factory=factory, limit=limit)
    factory.assert_not_called()


def test_unknown_programming_error_propagates():
    with pytest.raises(RuntimeError, match="bug"):
        module().run_yahoo_finance_smoke_test(ticker_factory=Mock(side_effect=RuntimeError("bug")))


@pytest.mark.parametrize("passed, status", [(True, 0), (False, 1)])
def test_cli_status(monkeypatch, capsys, passed, status):
    smoke = module()
    runner = Mock(return_value=(passed, []))
    monkeypatch.setattr(smoke, "run_yahoo_finance_smoke_test", runner)
    assert smoke.main(["--limit", "300"]) == status
    runner.assert_called_once_with(limit=300)
    assert "Gate A NOT CLEARED" in capsys.readouterr().out


def test_cli_rejects_reduced_limit_before_runner(monkeypatch):
    smoke = module()
    runner = Mock()
    monkeypatch.setattr(smoke, "run_yahoo_finance_smoke_test", runner)
    with pytest.raises(SystemExit) as error:
        smoke.main(["--limit", "30"])
    assert error.value.code == 2
    runner.assert_not_called()


def test_missing_optional_dependency_reported_for_all_symbols(monkeypatch):
    import sys
    monkeypatch.setitem(sys.modules, "yfinance", None)
    passed, reports = module().run_yahoo_finance_smoke_test(now_utc=NOW)
    assert not passed
    assert len(reports) == 3
    assert all(r["error_category"] == "ProviderUnavailableError" for r in reports)
