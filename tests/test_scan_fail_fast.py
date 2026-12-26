"""A scan gives up quickly when the exchange cannot be reached (issue #186)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from tests.conftest import _make_ohlcv
from trade_tool.config import StrategyConfig
from trade_tool.market_data.provider import InsufficientDataError, NetworkError
from trade_tool.pipeline import run_scan

CANDLES = _make_ohlcv(60)
LIMIT = 1000  # enough history for the regime pair to be fetched on its own
DOWN = NetworkError("no answer")


class FakeService:
    """Stands in for ``MarketDataService``: fails the given pairs and records each call."""

    def __init__(self, failures):
        self.failures = failures
        self.asked: list[str] = []

    def fetch_ohlcv(self, instrument, timeframe, limit):
        pair = f"{instrument.base_currency}/{instrument.quote_currency}"
        self.asked.append(pair)
        if pair in self.failures:
            raise self.failures[pair]
        return SimpleNamespace(candles=CANDLES.copy())


def scan(service: FakeService, *pairs: str):
    return run_scan(list(pairs), "1h", LIMIT, StrategyConfig(), service=service)


def test_two_network_errors_in_a_row_stop_the_calls():
    service = FakeService({"ETH/USDT": DOWN, "SOL/USDT": DOWN})

    data, errors = scan(service, "BTC/USDT", "ETH/USDT", "SOL/USDT", "XRP/USDT", "ADA/USDT")

    assert service.asked == ["BTC/USDT", "ETH/USDT", "SOL/USDT"]
    assert list(data) == ["BTC/USDT"]
    assert set(errors) == {"ETH/USDT", "SOL/USDT", "XRP/USDT", "ADA/USDT"}
    assert "2 network errors in a row" in errors["XRP/USDT"]
    assert errors["XRP/USDT"] == errors["ADA/USDT"] != errors["SOL/USDT"] == "no answer"


def test_a_single_network_error_changes_nothing():
    service = FakeService({"ETH/USDT": DOWN, "ADA/USDT": DOWN})

    data, errors = scan(service, "SOL/USDT", "ETH/USDT", "XRP/USDT", "ADA/USDT")

    # BTC is not among the pairs, so it is fetched on its own for the regime.
    assert service.asked == ["SOL/USDT", "ETH/USDT", "XRP/USDT", "ADA/USDT", "BTC/USDT"]
    assert list(data) == ["SOL/USDT", "XRP/USDT"]
    assert errors == {"ETH/USDT": "no answer", "ADA/USDT": "no answer"}


@pytest.mark.parametrize("between", [None, InsufficientDataError("too few candles")],
                         ids=["success", "another-error"])
def test_an_answer_in_between_starts_the_count_again(between):
    failures = {"BTC/USDT": DOWN, "SOL/USDT": DOWN}
    if between is not None:
        failures["ETH/USDT"] = between
    service = FakeService(failures)

    scan(service, "BTC/USDT", "ETH/USDT", "SOL/USDT", "XRP/USDT")

    assert service.asked == ["BTC/USDT", "ETH/USDT", "SOL/USDT", "XRP/USDT"]


def test_after_giving_up_the_regime_pair_is_not_fetched_either():
    service = FakeService({"ETH/USDT": DOWN, "SOL/USDT": DOWN})

    _, errors = scan(service, "ETH/USDT", "SOL/USDT")

    assert service.asked == ["ETH/USDT", "SOL/USDT"]
    assert errors["BTC/USDT"].startswith("BTC regime source unavailable: Not fetched:")


def test_the_next_scan_starts_a_new_count():
    service = FakeService({"ETH/USDT": DOWN})
    scan(service, "BTC/USDT", "ETH/USDT")  # ends on one network error
    service.failures = {"BTC/USDT": DOWN}
    service.asked.clear()

    scan(service, "BTC/USDT", "ETH/USDT")

    assert service.asked == ["BTC/USDT", "ETH/USDT"]
