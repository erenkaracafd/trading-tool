"""Tests for Phase 2A6A — multi-market characterization (offline).

Drives the real ``MarketDataService`` with both real providers
(``CcxtCryptoProvider`` over a fake legacy fetcher, ``TwelveDataProvider``
over a fake HTTP session) to characterize the cross-provider routing
boundary: route selection, venue mapping, the supported-timeframe gate,
result normalization, conservative equity metadata, error propagation and
determinism.

Fully offline: zero network calls, no API keys, no production internals
monkeypatched, no filesystem writes, no sleeps.
"""

from __future__ import annotations

import pandas as pd
import pytest
import requests

from trade_tool.instruments import (
    AssetClass,
    Instrument,
    MarketType,
    Timeframe,
)
from trade_tool.market_data.provider import (
    DataFreshness,
    InstrumentNotFoundError,
    MarketDataProvider,
    NetworkError,
    UnsupportedTimeframeError,
)
from trade_tool.market_data.providers.ccxt_crypto import CcxtCryptoProvider
from trade_tool.market_data.providers.twelve_data import TwelveDataProvider
from trade_tool.market_data.service import MarketDataService, RoutePolicy, RouteRule

# ===================================================================
# Fixture fakes
# ===================================================================

API_KEY = "test-key-multimarket"
BASE_URL = "https://fake.example"

# Venue -> (symbol, provider venue id) for the three routed equity venues.
EQUITY_CASES = [
    ("XIST", "THYAO", "BIST"),
    ("XNAS", "AAPL", "NASDAQ"),
    ("XNYS", "MSFT", "NYSE"),
]


def _crypto_btc() -> Instrument:
    """Binance SPOT BTC/USDT — the reference crypto instrument."""
    return Instrument.crypto(
        venue="BINANCE",
        symbol="BTC",
        base_currency="BTC",
        quote_currency="USDT",
        market_type=MarketType.SPOT,
    )


def _equity(venue: str, symbol: str) -> Instrument:
    return Instrument.equity(venue=venue, symbol=symbol)


def _crypto_candles() -> pd.DataFrame:
    """Fixed deterministic 1h candles with a fixed UTC index."""
    return pd.DataFrame(
        {
            "open": [42000.0, 42100.0, 42050.0, 42200.0, 42300.0],
            "high": [42150.0, 42200.0, 42150.0, 42300.0, 42400.0],
            "low": [41900.0, 42000.0, 41950.0, 42100.0, 42200.0],
            "close": [42100.0, 42050.0, 42200.0, 42300.0, 42350.0],
            "volume": [1000.0, 1200.0, 1100.0, 1300.0, 1400.0],
        },
        index=pd.date_range("2024-01-01", periods=5, freq="1h", tz="UTC"),
    )


# Weekend gap (Fri 2024-01-05 -> Mon 2024-01-08) is deliberate: equity
# results must stay gap-free because gap detection is 24/7-only.
_DAILY_VALUES = [
    {"datetime": "2024-01-02", "open": 100.0, "high": 101.5,
     "low": 99.5, "close": 101.0, "volume": 5000.0},
    {"datetime": "2024-01-03", "open": 101.0, "high": 102.0,
     "low": 100.5, "close": 101.5, "volume": 5200.0},
    {"datetime": "2024-01-04", "open": 101.5, "high": 103.0,
     "low": 101.0, "close": 102.5, "volume": 5400.0},
    {"datetime": "2024-01-05", "open": 102.5, "high": 103.5,
     "low": 102.0, "close": 103.0, "volume": 5600.0},
    {"datetime": "2024-01-08", "open": 103.0, "high": 104.0,
     "low": 102.5, "close": 103.5, "volume": 5800.0},
]


def _daily_payload() -> dict:
    return {"status": "ok", "values": [dict(row) for row in _DAILY_VALUES]}


class FakeCcxtFetcher:
    """Legacy fetcher stand-in: records calls, returns fixed candles."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str, int]] = []

    def fetch_ohlcv(self, symbol: str, timeframe: str,
                    limit: int) -> pd.DataFrame:
        self.calls.append((symbol, timeframe, limit))
        return _crypto_candles()


class FakeTwelveSession:
    """Requests-like session stand-in: records calls, canned payload,
    optional raise-on-demand."""

    def __init__(self, payload: dict | None = None,
                 raise_exc: BaseException | None = None) -> None:
        self.calls: list[dict] = []
        self._payload = payload if payload is not None else _daily_payload()
        self._raise_exc = raise_exc

    def get(self, url, params=None, headers=None, timeout=None):
        self.calls.append(
            {
                "url": url,
                "params": dict(params or {}),
                "headers": dict(headers or {}),
                "timeout": timeout,
            }
        )
        if self._raise_exc is not None:
            raise self._raise_exc
        return _FakeResponse(self._payload)


class _FakeResponse:
    """Minimal response-like object for the fake session."""

    def __init__(self, json_dict: dict) -> None:
        self.status_code = 200
        self._json_dict = json_dict

    def json(self) -> dict:
        return self._json_dict


# ===================================================================
# Service fixture
# ===================================================================


def _build_service(
    fetcher: FakeCcxtFetcher,
    session: FakeTwelveSession,
) -> MarketDataService:
    providers: dict[str, MarketDataProvider] = {
        "CCXT_BINANCE": CcxtCryptoProvider(fetcher=fetcher),
        "TWELVE_DATA": TwelveDataProvider(
            API_KEY, session=session, base_url=BASE_URL,
        ),
    }
    policy = RoutePolicy(
        rules=(
            RouteRule(
                provider="CCXT_BINANCE",
                asset_class=AssetClass.CRYPTO,
                venue="BINANCE",
            ),
            RouteRule(
                provider="TWELVE_DATA",
                asset_class=AssetClass.EQUITY,
                venue="XIST",
            ),
            RouteRule(
                provider="TWELVE_DATA",
                asset_class=AssetClass.EQUITY,
                venue="XNAS",
            ),
            RouteRule(
                provider="TWELVE_DATA",
                asset_class=AssetClass.EQUITY,
                venue="XNYS",
            ),
        ),
        default_provider=None,
    )
    return MarketDataService(providers=providers, route_policy=policy)


@pytest.fixture
def ccxt_fetcher() -> FakeCcxtFetcher:
    return FakeCcxtFetcher()


@pytest.fixture
def twelve_session() -> FakeTwelveSession:
    return FakeTwelveSession()


@pytest.fixture
def service(ccxt_fetcher, twelve_session) -> MarketDataService:
    return _build_service(ccxt_fetcher, twelve_session)


@pytest.fixture
def failing_twelve_session() -> FakeTwelveSession:
    return FakeTwelveSession(
        raise_exc=requests.exceptions.ConnectionError("connection refused")
    )


@pytest.fixture
def failing_service(ccxt_fetcher, failing_twelve_session) -> MarketDataService:
    return _build_service(ccxt_fetcher, failing_twelve_session)


# ===================================================================
# Binance crypto routing
# ===================================================================


class TestBinanceCryptoRouting:
    def test_resolves_only_through_ccxt_provider(self, service):
        pi = service.resolve_provider_instrument(_crypto_btc())
        assert pi.provider == "CCXT_BINANCE"
        assert pi.provider_symbol == "BTC/USDT"
        assert pi.provider_venue_id == "binance"

    def test_fetches_only_through_ccxt_provider(
        self, service, ccxt_fetcher, twelve_session
    ):
        result = service.fetch_ohlcv(_crypto_btc(), Timeframe("1h"))
        assert result.source == "CCXT_BINANCE"
        assert ccxt_fetcher.calls == [("BTC/USDT", "1h", 300)]
        assert twelve_session.calls == []


# ===================================================================
# Equity routing (XIST / XNAS / XNYS)
# ===================================================================


class TestEquityRouting:
    @pytest.mark.parametrize(
        "venue,symbol,provider_venue_id", EQUITY_CASES,
    )
    def test_resolves_to_twelve_data_with_provider_venue_id(
        self, service, venue, symbol, provider_venue_id
    ):
        pi = service.resolve_provider_instrument(_equity(venue, symbol))
        assert pi.provider == "TWELVE_DATA"
        assert pi.provider_symbol == symbol
        assert pi.provider_venue_id == provider_venue_id

    @pytest.mark.parametrize(
        "venue,symbol,provider_venue_id", EQUITY_CASES,
    )
    def test_fetches_daily_only_through_twelve_data(
        self, service, ccxt_fetcher, twelve_session,
        venue, symbol, provider_venue_id,
    ):
        result = service.fetch_ohlcv(_equity(venue, symbol), Timeframe("1d"))
        assert result.source == "TWELVE_DATA"
        assert len(twelve_session.calls) == 1
        call = twelve_session.calls[0]
        assert call["params"]["symbol"] == symbol
        assert call["params"]["exchange"] == provider_venue_id
        assert call["params"]["interval"] == "1day"
        assert ccxt_fetcher.calls == []


# ===================================================================
# Cross-provider isolation
# ===================================================================


class TestCrossProviderIsolation:
    def test_crypto_request_never_calls_equity_transport(
        self, service, twelve_session
    ):
        service.fetch_ohlcv(_crypto_btc(), Timeframe("1h"))
        assert twelve_session.calls == []

    def test_equity_request_never_calls_ccxt_fetcher(
        self, service, ccxt_fetcher
    ):
        service.fetch_ohlcv(_equity("XIST", "THYAO"), Timeframe("1d"))
        assert ccxt_fetcher.calls == []


# ===================================================================
# Supported-timeframe gates
# ===================================================================


class TestTimeframeGates:
    def test_equity_intraday_rejected_before_any_http_call(
        self, service, ccxt_fetcher, twelve_session
    ):
        with pytest.raises(UnsupportedTimeframeError):
            service.fetch_ohlcv(_equity("XIST", "THYAO"), Timeframe("1h"))
        assert twelve_session.calls == []
        assert ccxt_fetcher.calls == []

    def test_crypto_one_hour_remains_supported(
        self, service, ccxt_fetcher, twelve_session
    ):
        result = service.fetch_ohlcv(_crypto_btc(), Timeframe("1h"))
        assert result.source == "CCXT_BINANCE"
        assert len(result.candles) == 5
        assert isinstance(result.freshness, DataFreshness)
        assert ccxt_fetcher.calls == [("BTC/USDT", "1h", 300)]
        assert twelve_session.calls == []


# ===================================================================
# Result contracts
# ===================================================================


class TestResultContracts:
    @pytest.mark.parametrize(
        "instrument,timeframe,source",
        [
            (_crypto_btc(), Timeframe("1h"), "CCXT_BINANCE"),
            (_equity("XIST", "THYAO"), Timeframe("1d"), "TWELVE_DATA"),
            (_equity("XNAS", "AAPL"), Timeframe("1d"), "TWELVE_DATA"),
            (_equity("XNYS", "MSFT"), Timeframe("1d"), "TWELVE_DATA"),
        ],
    )
    def test_result_preserves_identity_and_normalized_shape(
        self, service, instrument, timeframe, source
    ):
        result = service.fetch_ohlcv(instrument, timeframe)
        assert result.instrument == instrument
        assert result.timeframe == timeframe
        assert result.source == source
        assert list(result.candles.columns) == [
            "open", "high", "low", "close", "volume",
        ]
        assert isinstance(result.candles.index, pd.DatetimeIndex)
        assert result.candles.index.tz is not None
        assert str(result.candles.index.tz) == "UTC"
        assert result.candles.index.is_monotonic_increasing


# ===================================================================
# Conservative equity metadata
# ===================================================================


class TestEquityConservativeMetadata:
    @pytest.mark.parametrize(
        "venue,symbol", [(v, s) for v, s, _ in EQUITY_CASES],
    )
    def test_daily_result_keeps_raw_defaults(self, service, venue, symbol):
        """Freshness UNKNOWN, no gap detection, no session/candle-completion
        inference: the service must not fabricate metadata from the weekday
        templates (the payload even contains a weekend gap)."""
        result = service.fetch_ohlcv(_equity(venue, symbol), Timeframe("1d"))
        assert result.freshness == DataFreshness.UNKNOWN
        assert result.has_gaps is False
        assert result.last_candle_complete is True


# ===================================================================
# Error propagation
# ===================================================================


class TestErrorPropagation:
    def test_selected_provider_network_error_propagates_unchanged(
        self, failing_service, ccxt_fetcher
    ):
        with pytest.raises(NetworkError):
            failing_service.fetch_ohlcv(
                _equity("XIST", "THYAO"), Timeframe("1d")
            )
        assert ccxt_fetcher.calls == []

    def test_unrouted_instrument_fails_without_calling_any_provider(
        self, service, ccxt_fetcher, twelve_session
    ):
        with pytest.raises(InstrumentNotFoundError):
            service.fetch_ohlcv(_equity("XLON", "VOD"), Timeframe("1d"))
        assert ccxt_fetcher.calls == []
        assert twelve_session.calls == []


# ===================================================================
# Determinism
# ===================================================================


class TestDeterminism:
    def test_repeated_identical_calls_are_deterministic(self, service):
        crypto = _crypto_btc()
        r1 = service.fetch_ohlcv(crypto, Timeframe("1h"))
        r2 = service.fetch_ohlcv(crypto, Timeframe("1h"))
        assert r1.candles.equals(r2.candles)
        assert r1.source == r2.source == "CCXT_BINANCE"
        assert r1.freshness == r2.freshness
        assert r1.has_gaps == r2.has_gaps

        equity = _equity("XIST", "THYAO")
        e1 = service.fetch_ohlcv(equity, Timeframe("1d"))
        e2 = service.fetch_ohlcv(equity, Timeframe("1d"))
        assert e1.candles.equals(e2.candles)
        assert e1.source == e2.source == "TWELVE_DATA"

        # Same resolved ProviderInstrument across repeated requests.
        assert (
            service.resolve_provider_instrument(crypto)
            == service.resolve_provider_instrument(crypto)
        )
        assert (
            service.resolve_provider_instrument(equity)
            == service.resolve_provider_instrument(equity)
        )
