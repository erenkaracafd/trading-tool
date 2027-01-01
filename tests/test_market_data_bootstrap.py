"""Tests for Phase 2A8B — deterministic application market-data composition.

``build_application_market_data_service`` is the single application
composition boundary for market-data providers and routing: Binance crypto
always registered (no paid key), Twelve Data daily equities only when a
non-blank key is supplied, with an explicit fail-closed route policy.

Offline and deterministic: every fetch/search goes through injected fakes;
zero network calls are made.
"""

from __future__ import annotations

from unittest.mock import MagicMock
from uuid import uuid4

import pandas as pd
import pytest
import requests

from trade_tool.instruments import (
    AssetClass,
    Instrument,
    MarketType,
    Timeframe,
)
from trade_tool.market_data.bootstrap import (
    build_application_market_data_service,
)
from trade_tool.market_data.provider import (
    AuthenticationError,
    InstrumentNotFoundError,
)
from trade_tool.market_data.providers.ccxt_crypto import (
    CcxtCryptoProvider,
    DataFetcher,
)
from trade_tool.market_data.providers.twelve_data import TwelveDataProvider
from trade_tool.market_data.service import RouteRule

# ===================================================================
# Helpers
# ===================================================================

API_KEY = "test-key-12345"


def _crypto(symbol="BTC", venue="BINANCE"):
    return Instrument.crypto(
        venue=venue, symbol=symbol,
        base_currency=symbol, quote_currency="USDT",
        market_type=MarketType.SPOT,
    )


def _equity(venue="XNAS", symbol="AAPL"):
    return Instrument.equity(venue=venue, symbol=symbol)


def _ohlcv_df(n=10, freq="1h"):
    """Valid UTC-indexed OHLCV DataFrame."""
    idx = pd.date_range("2024-01-01", periods=n, freq=freq, tz="UTC")
    return pd.DataFrame(
        {"open": [100.0] * n, "high": [101.0] * n,
         "low": [99.0] * n, "close": [100.5] * n,
         "volume": [5000.0] * n},
        index=idx,
    )


def _fake_fetcher():
    """MagicMock ``DataFetcher`` returning a valid hourly OHLCV frame."""
    fetcher = MagicMock(spec=DataFetcher)
    fetcher.fetch_ohlcv.return_value = _ohlcv_df()
    return fetcher


def _time_series_payload():
    """A valid daily ``time_series`` response body."""
    return {
        "status": "ok",
        "meta": {"symbol": "THYAO"},
        "values": [
            {"datetime": "2024-01-02", "open": "100", "high": "101",
             "low": "99", "close": "100.5", "volume": "5000"},
            {"datetime": "2024-01-03", "open": "100.5", "high": "102",
             "low": "100", "close": "101", "volume": "6000"},
            {"datetime": "2024-01-04", "open": "101", "high": "103",
             "low": "100.5", "close": "102.5", "volume": "7000"},
        ],
    }


def _search_payload(symbol="AAPL", mic="XNAS", name="Apple Inc."):
    """A valid ``symbol_search`` response body with one common-stock row."""
    return {
        "status": "ok",
        "data": [
            {
                "symbol": symbol,
                "instrument_type": "Common Stock",
                "mic_code": mic,
                "exchange": "NASDAQ",
                "instrument_name": name,
            },
        ],
    }


class FakeResponse:
    """Minimal requests-like response with canned status and JSON body."""

    def __init__(self, status_code=200, json_dict=None):
        self.status_code = status_code
        self._json_dict = json_dict

    def json(self):
        return self._json_dict

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.exceptions.HTTPError(
                f"HTTP {self.status_code} error", response=self
            )


class FakeSession:
    """Fake HTTP session: records every request, returns canned responses."""

    def __init__(self, responses=None):
        self._responses = list(responses or [])
        self.calls: list[dict] = []

    def get(self, url, params=None, timeout=None, headers=None):
        if timeout is None:
            raise AssertionError("FakeSession.get requires timeout")
        self.calls.append(
            {
                "url": url,
                "params": dict(params or {}),
                "timeout": timeout,
                "headers": dict(headers or {}),
            }
        )
        return self._responses.pop(0)


# ===================================================================
# Crypto-only construction (missing / blank key)
# ===================================================================


class TestCryptoOnlyService:
    """A missing or blank key must yield a valid crypto-only service."""

    def _build(self, key, **kwargs):
        return build_application_market_data_service(
            twelve_data_api_key=key, **kwargs
        )

    def test_registry_contains_only_ccxt_binance(self):
        service = self._build(None, ccxt_fetcher=_fake_fetcher())
        assert set(service._providers) == {"CCXT_BINANCE"}
        assert isinstance(
            service._providers["CCXT_BINANCE"], CcxtCryptoProvider
        )

    def test_default_fetcher_preserved_when_not_injected(self):
        """No injected fetcher → the normal production DataFetcher('binance')."""
        service = self._build(None)
        provider = service._providers["CCXT_BINANCE"]
        assert isinstance(provider._fetcher, DataFetcher)
        assert provider._fetcher.exchange.id == "binance"

    def test_crypto_binance_route(self):
        service = self._build(None, ccxt_fetcher=_fake_fetcher())
        pi = service.resolve_provider_instrument(_crypto())
        assert pi.provider == "CCXT_BINANCE"

    def test_crypto_fetch_delegates_to_injected_fetcher(self):
        fetcher = _fake_fetcher()
        service = self._build(None, ccxt_fetcher=fetcher)
        result = service.fetch_ohlcv(_crypto(), Timeframe("1h"))
        assert result.source == "CCXT_BINANCE"
        fetcher.fetch_ohlcv.assert_called_once_with("BTC/USDT", "1h", 300)

    def test_equity_route_fails_closed_without_provider_call(self):
        fetcher = _fake_fetcher()
        service = self._build(None, ccxt_fetcher=fetcher)
        inst = _equity(venue="XNAS", symbol="AAPL")
        with pytest.raises(InstrumentNotFoundError):
            service.resolve_provider_instrument(inst)
        with pytest.raises(InstrumentNotFoundError):
            service.fetch_ohlcv(inst, Timeframe("1d"))
        fetcher.fetch_ohlcv.assert_not_called()

    def test_equity_search_returns_empty_without_fallthrough(self):
        """Equity search with no Twelve Data → no provider-backed results."""
        fetcher = _fake_fetcher()
        service = self._build(None, ccxt_fetcher=fetcher)
        assert service.search_instruments("AAPL") == []
        assert service.search_instruments(
            "AAPL", asset_class=AssetClass.EQUITY) == []
        fetcher.fetch_ohlcv.assert_not_called()

    @pytest.mark.parametrize("key", [None, "", "   ", "\t\n", 12345])
    def test_blank_keys_behave_identically(self, key):
        fetcher = _fake_fetcher()
        service = self._build(key, ccxt_fetcher=fetcher)
        assert set(service._providers) == {"CCXT_BINANCE"}
        with pytest.raises(InstrumentNotFoundError):
            service.resolve_provider_instrument(_equity())
        assert service.search_instruments("AAPL") == []

    def test_no_default_route(self):
        service = self._build(None, ccxt_fetcher=_fake_fetcher())
        for inst in [
            Instrument.etf(venue="ARCX", symbol="SPY"),
            Instrument.index(venue="XIST", symbol="XU100"),
            _crypto(venue="COINBASE"),
        ]:
            with pytest.raises(InstrumentNotFoundError):
                service.resolve_provider_instrument(inst)

    def test_route_policy_is_crypto_only(self):
        service = self._build(None, ccxt_fetcher=_fake_fetcher())
        policy = service._route_policy
        assert policy.default_provider is None
        assert set(policy.rules) == {
            RouteRule(provider="CCXT_BINANCE",
                      asset_class=AssetClass.CRYPTO, venue="BINANCE"),
        }


# ===================================================================
# Twelve Data enabled (non-blank key)
# ===================================================================


class TestTwelveDataEnabledService:
    """A non-blank key registers TWELVE_DATA with fail-closed equity routes."""

    def _build(self, **kwargs):
        return build_application_market_data_service(
            twelve_data_api_key=API_KEY, **kwargs
        )

    def test_registry_contains_both_providers(self):
        service = self._build(ccxt_fetcher=_fake_fetcher(),
                              twelve_data_session=FakeSession())
        assert set(service._providers) == {"CCXT_BINANCE", "TWELVE_DATA"}
        assert isinstance(
            service._providers["TWELVE_DATA"], TwelveDataProvider
        )

    def test_injected_session_wired_to_twelve_data(self):
        transport = FakeSession()
        service = self._build(twelve_data_session=transport)
        assert service._providers["TWELVE_DATA"]._session is transport

    def test_injected_fetcher_wired_to_ccxt(self):
        fetcher = _fake_fetcher()
        service = self._build(ccxt_fetcher=fetcher)
        assert service._providers["CCXT_BINANCE"]._fetcher is fetcher

    def test_construction_makes_no_http_requests(self):
        transport = FakeSession()
        fetcher = _fake_fetcher()
        self._build(ccxt_fetcher=fetcher, twelve_data_session=transport)
        assert transport.calls == []
        fetcher.fetch_ohlcv.assert_not_called()

    def test_route_policy_exact_rules(self):
        service = self._build(ccxt_fetcher=_fake_fetcher(),
                              twelve_data_session=FakeSession())
        policy = service._route_policy
        assert policy.default_provider is None
        assert set(policy.rules) == {
            RouteRule(provider="CCXT_BINANCE",
                      asset_class=AssetClass.CRYPTO, venue="BINANCE"),
            RouteRule(provider="TWELVE_DATA",
                      asset_class=AssetClass.EQUITY, venue="XIST"),
            RouteRule(provider="TWELVE_DATA",
                      asset_class=AssetClass.EQUITY, venue="XNAS"),
            RouteRule(provider="TWELVE_DATA",
                      asset_class=AssetClass.EQUITY, venue="XNYS"),
        }

    @pytest.mark.parametrize(
        "venue, symbol",
        [("XIST", "THYAO"), ("XNAS", "AAPL"), ("XNYS", "IBM")],
    )
    def test_equity_routes_to_twelve_data(self, venue, symbol):
        service = self._build(ccxt_fetcher=_fake_fetcher(),
                              twelve_data_session=FakeSession())
        pi = service.resolve_provider_instrument(
            _equity(venue=venue, symbol=symbol)
        )
        assert pi.provider == "TWELVE_DATA"

    @pytest.mark.parametrize(
        "venue, symbol, exchange_param",
        [("XIST", "THYAO", "BIST"),
         ("XNAS", "AAPL", "NASDAQ"),
         ("XNYS", "IBM", "NYSE")],
    )
    def test_equity_fetch_end_to_end(self, venue, symbol, exchange_param):
        """Daily equity fetch succeeds end-to-end through the fake session."""
        transport = FakeSession(
            responses=[FakeResponse(json_dict=_time_series_payload())]
        )
        service = self._build(ccxt_fetcher=_fake_fetcher(),
                              twelve_data_session=transport)
        result = service.fetch_ohlcv(
            _equity(venue=venue, symbol=symbol), Timeframe("1d")
        )
        assert result.source == "TWELVE_DATA"
        assert len(result.candles) == 3
        assert len(transport.calls) == 1
        call = transport.calls[0]
        assert call["url"].endswith("/time_series")
        assert call["params"]["symbol"] == symbol
        assert call["params"]["exchange"] == exchange_param
        assert call["params"]["interval"] == "1day"
        assert call["headers"]["Authorization"] == f"apikey {API_KEY}"

    def test_equity_search_returns_provider_backed_results(self):
        transport = FakeSession(
            responses=[FakeResponse(json_dict=_search_payload())]
        )
        service = self._build(ccxt_fetcher=_fake_fetcher(),
                              twelve_data_session=transport)
        results = service.search_instruments(
            "AAPL", asset_class=AssetClass.EQUITY
        )
        assert len(results) == 1
        assert results[0].instrument.canonical_id == "EQUITY:XNAS:AAPL"
        assert results[0].provider_instrument.provider == "TWELVE_DATA"
        assert len(transport.calls) == 1
        assert transport.calls[0]["url"].endswith("/symbol_search")

    def test_crypto_routing_unchanged(self):
        fetcher = _fake_fetcher()
        service = self._build(ccxt_fetcher=fetcher,
                              twelve_data_session=FakeSession())
        result = service.fetch_ohlcv(_crypto(), Timeframe("1h"))
        assert result.source == "CCXT_BINANCE"
        fetcher.fetch_ohlcv.assert_called_once_with("BTC/USDT", "1h", 300)

    def test_unsupported_equity_venue_fails_closed(self):
        """EQUITY on a venue outside XIST/XNAS/XNYS has no route, no calls."""
        transport = FakeSession()
        fetcher = _fake_fetcher()
        service = self._build(ccxt_fetcher=fetcher,
                              twelve_data_session=transport)
        with pytest.raises(InstrumentNotFoundError):
            service.resolve_provider_instrument(
                _equity(venue="XETR", symbol="SAP")
            )
        assert transport.calls == []
        fetcher.fetch_ohlcv.assert_not_called()

    def test_no_default_or_cross_market_fallback(self):
        """No provider is a catch-all even when both are configured."""
        transport = FakeSession()
        service = self._build(ccxt_fetcher=_fake_fetcher(),
                              twelve_data_session=transport)
        for inst in [
            Instrument.etf(venue="ARCX", symbol="SPY"),
            Instrument.index(venue="XIST", symbol="XU100"),
            _crypto(venue="COINBASE"),
        ]:
            with pytest.raises(InstrumentNotFoundError):
                service.resolve_provider_instrument(inst)
        assert transport.calls == []


# ===================================================================
# Secret hygiene
# ===================================================================


class TestSecretNeverExposed:
    """The supplied key must never surface in repr, errors, or output."""

    def test_secret_absent_from_repr_exceptions_and_output(self, capsys):
        secret = f"fake-secret-{uuid4().hex}"

        service = build_application_market_data_service(
            twelve_data_api_key=secret,
        )
        leaked = repr(service)
        leaked += repr(service._providers)
        leaked += repr(service._route_policy)

        # Routing error: the message carries the canonical ID, never the key.
        with pytest.raises(InstrumentNotFoundError) as exc_info:
            service.resolve_provider_instrument(
                Instrument.index(venue="XIST", symbol="XU100")
            )
        leaked += str(exc_info.value)
        leaked += repr(exc_info.value)

        # Twelve Data failure path must not echo the key either.
        transport = FakeSession(
            responses=[FakeResponse(status_code=401,
                                    json_dict={"status": "error"})]
        )
        failing = build_application_market_data_service(
            twelve_data_api_key=secret,
            twelve_data_session=transport,
        )
        with pytest.raises(AuthenticationError) as exc_info2:
            failing.fetch_ohlcv(_equity(), Timeframe("1d"))
        leaked += str(exc_info2.value)

        out, err = capsys.readouterr()
        assert secret not in leaked
        assert secret not in out
        assert secret not in err


@pytest.mark.parametrize("selector", ["", "yahoo_finance", "OTHER", 3, []])
def test_invalid_explicit_equity_selector(selector):
    with pytest.raises(ValueError):
        build_application_market_data_service(xist_equity_provider=selector)


@pytest.mark.parametrize("selector", [None, "TWELVE_DATA"])
def test_yahoo_factory_rejected_outside_yahoo_mode(selector):
    with pytest.raises(ValueError):
        build_application_market_data_service(xist_equity_provider=selector,
                                             yahoo_ticker_factory=MagicMock())


@pytest.mark.parametrize("selector", [None, "TWELVE_DATA"])
def test_yahoo_short_history_rejected_outside_yahoo_mode(selector):
    with pytest.raises(ValueError):
        build_application_market_data_service(
            xist_equity_provider=selector, yahoo_short_history=True,
            twelve_data_api_key=API_KEY if selector else None,
        )


@pytest.mark.parametrize("short_history, candles", [(False, None), (True, 2)])
def test_yahoo_short_history_reaches_the_adapter(short_history, candles):
    import pandas as pd
    from trade_tool.instruments import AdjustmentPolicy
    from trade_tool.market_data.provider import InsufficientDataError
    raw = pd.DataFrame(
        dict.fromkeys(["Open", "High", "Low", "Close", "Volume"], [10.0, 10.0]),
        index=pd.date_range("2026-09-15", periods=2, tz="Europe/Istanbul"))
    factory = MagicMock()
    factory.return_value.history.return_value = raw
    service = build_application_market_data_service(
        xist_equity_provider="YAHOO_FINANCE", yahoo_ticker_factory=factory,
        yahoo_short_history=short_history, ccxt_fetcher=_fake_fetcher())

    def fetch():
        return service.fetch_ohlcv(_equity("XIST", "THYAO"), Timeframe("1d"), limit=300,
                                   adjustment=AdjustmentPolicy.SPLIT_ADJUSTED)

    if candles is None:
        with pytest.raises(InsufficientDataError):
            fetch()
    else:
        assert len(fetch().candles) == candles


@pytest.mark.parametrize("key", [None, "", "  ", 123])
def test_explicit_twelve_data_requires_key(key):
    with pytest.raises(ValueError):
        build_application_market_data_service(xist_equity_provider="TWELVE_DATA",
                                             twelve_data_api_key=key)


def test_explicit_twelve_data_preserves_all_routes():
    service = build_application_market_data_service(xist_equity_provider="TWELVE_DATA",
        twelve_data_api_key=API_KEY, twelve_data_session=FakeSession(), ccxt_fetcher=_fake_fetcher())
    assert set(service._providers) == {"CCXT_BINANCE", "TWELVE_DATA"}
    for venue in ("XIST", "XNAS", "XNYS"):
        assert service.resolve_provider_instrument(_equity(venue)).provider == "TWELVE_DATA"
    assert service.fetch_ohlcv(_crypto(), Timeframe("1h")).source == "CCXT_BINANCE"


@pytest.mark.parametrize("kwargs", [{"twelve_data_api_key": "key"}, {"twelve_data_api_key": ""},
    {"twelve_data_api_key": " "}, {"twelve_data_api_key": 0}, {"twelve_data_session": FakeSession()}])
def test_yahoo_rejects_any_supplied_twelve_data_configuration(kwargs):
    with pytest.raises(ValueError):
        build_application_market_data_service(xist_equity_provider="YAHOO_FINANCE", **kwargs)


def test_yahoo_routes_only_xist_with_no_search_or_fallback():
    from trade_tool.instruments import AdjustmentPolicy
    from trade_tool.market_data.provider import NetworkError
    factory = MagicMock(side_effect=requests.ConnectionError())
    fetcher = _fake_fetcher()
    service = build_application_market_data_service(xist_equity_provider="YAHOO_FINANCE",
        yahoo_ticker_factory=factory, ccxt_fetcher=fetcher)
    assert set(service._providers) == {"CCXT_BINANCE", "YAHOO_FINANCE"}
    assert service._route_policy.default_provider is None
    assert service.resolve_provider_instrument(_equity("XIST", "THYAO")).provider_symbol == "THYAO.IS"
    for venue in ("XNAS", "XNYS", "XETR"):
        with pytest.raises(InstrumentNotFoundError):
            service.fetch_ohlcv(_equity(venue), Timeframe("1d"))
    assert service.search_instruments("THYAO", asset_class=AssetClass.EQUITY) == []
    factory.assert_not_called()
    with pytest.raises(NetworkError):
        service.fetch_ohlcv(_equity("XIST", "THYAO"), Timeframe("1d"),
                           adjustment=AdjustmentPolicy.SPLIT_ADJUSTED)
    factory.assert_called_once_with("THYAO.IS")
    fetcher.fetch_ohlcv.assert_not_called()
    assert service.fetch_ohlcv(_crypto(), Timeframe("1h")).source == "CCXT_BINANCE"
