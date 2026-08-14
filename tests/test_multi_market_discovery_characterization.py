"""Phase 2A6B — multi-market discovery characterization (offline).

Characterizes the multi-market *discovery* boundary of Phase 2A6B:
Twelve Data ``symbol_search`` canonicalization (venue identity, MIC
precedence, skip-don't-guess), dedup/ordering/limits, the
canonical-to-provider mapping contract exercised through an explicitly
routed ``MarketDataService``, cross-provider raw-symbol non-collision,
adjustment parameter mapping and pre-request rejection, and secret
non-leakage.

Scope: the multi-market boundary only.  Provider-internal unit suites
live in ``test_twelve_data_provider.py`` / ``test_ccxt_crypto_provider.py``
and are not duplicated here.

Fully offline and deterministic: real public classes with constructor
injection only (fake requests-like session, fake legacy fetcher), zero
network calls, no real credentials, no monkeypatching, no sleeps, no
filesystem writes, no subprocesses, no clock assertions.
"""

from __future__ import annotations

import pandas as pd
import pytest
import requests

from trade_tool.instruments import (
    AdjustmentPolicy,
    AssetClass,
    Instrument,
    MarketType,
    Timeframe,
)
from trade_tool.market_data.provider import (
    AuthenticationError,
    MarketDataProvider,
    NetworkError,
)
from trade_tool.market_data.providers.ccxt_crypto import CcxtCryptoProvider
from trade_tool.market_data.providers.twelve_data import TwelveDataProvider
from trade_tool.market_data.service import MarketDataService, RoutePolicy, RouteRule

# ===================================================================
# Fixture fakes
# ===================================================================

# A distinctive fake credential: must never leak into URLs, params,
# logs, or exception messages (point 12).
SECRET_KEY = "sk-test-2a6b-8f3d9c1e"
BASE_URL = "https://fake-twelve.example"


def _search_row(
    symbol: str,
    mic: str | None = None,
    exchange: str | None = None,
    instrument_type: str = "Common Stock",
    instrument_name: str | None = None,
) -> dict:
    """Build one Twelve Data ``symbol_search`` row."""
    row: dict = {"symbol": symbol, "instrument_type": instrument_type}
    if mic is not None:
        row["mic_code"] = mic
    if exchange is not None:
        row["exchange"] = exchange
    if instrument_name is not None:
        row["instrument_name"] = instrument_name
    return row


def _search_payload(rows: list) -> dict:
    return {"status": "ok", "data": list(rows)}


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


def _crypto_candles() -> pd.DataFrame:
    """Fixed deterministic hourly candles with a fixed UTC index."""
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


class FakeCcxtFetcher:
    """Legacy fetcher stand-in: records calls, returns fixed candles."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str, int]] = []

    def fetch_ohlcv(self, symbol: str, timeframe: str,
                    limit: int) -> pd.DataFrame:
        self.calls.append((symbol, timeframe, limit))
        return _crypto_candles()


class _FakeResponse:
    """Minimal requests-like response with canned status and JSON body."""

    def __init__(self, json_dict: dict, status_code: int = 200) -> None:
        self.status_code = status_code
        self._json_dict = json_dict

    def json(self) -> dict:
        return self._json_dict


class FakeTwelveSession:
    """Requests-like session stand-in: records calls, serves a canned
    payload (replaceable between phases), optionally raises on demand."""

    def __init__(self, payload: dict | None = None,
                 status_code: int = 200,
                 raise_exc: BaseException | None = None) -> None:
        self.calls: list[dict] = []
        self.payload = payload if payload is not None else _daily_payload()
        self.status_code = status_code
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
        return _FakeResponse(self.payload, self.status_code)


# ===================================================================
# Shared helpers
# ===================================================================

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


def _twelve(session: FakeTwelveSession) -> TwelveDataProvider:
    return TwelveDataProvider(SECRET_KEY, session=session, base_url=BASE_URL)


def _build_service(
    fetcher: FakeCcxtFetcher,
    session: FakeTwelveSession,
) -> MarketDataService:
    providers: dict[str, MarketDataProvider] = {
        "CCXT_BINANCE": CcxtCryptoProvider(fetcher=fetcher),
        "TWELVE_DATA": _twelve(session),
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
def fetcher() -> FakeCcxtFetcher:
    return FakeCcxtFetcher()


@pytest.fixture
def session() -> FakeTwelveSession:
    return FakeTwelveSession()


@pytest.fixture
def service(fetcher, session) -> MarketDataService:
    return _build_service(fetcher, session)


# ===================================================================
# 1. Venue identity preserved — same ticker, two venues
# ===================================================================


class TestVenueIdentityPreservation:
    def test_same_ticker_on_two_venues_yields_distinct_canonical_instruments(
        self, session
    ):
        """XNAS:T and XNYS:T must survive as two canonical instruments —
        never collapsed by raw ticker."""
        session.payload = _search_payload([
            _search_row("T", mic="XNAS", exchange="NASDAQ",
                        instrument_name="AT&T Inc."),
            _search_row("T", mic="XNYS", exchange="NYSE",
                        instrument_name="AT&T Inc."),
        ])
        results = _twelve(session).search_instruments("T")

        assert len(results) == 2
        by_id = {r.instrument.canonical_id: r for r in results}
        assert set(by_id) == {"EQUITY:XNAS:T", "EQUITY:XNYS:T"}
        assert by_id["EQUITY:XNAS:T"].instrument.venue == "XNAS"
        assert by_id["EQUITY:XNYS:T"].instrument.venue == "XNYS"
        # Venue identity carries through to the provider mapping.
        assert by_id["EQUITY:XNAS:T"].provider_instrument.provider_venue_id == "NASDAQ"
        assert by_id["EQUITY:XNYS:T"].provider_instrument.provider_venue_id == "NYSE"
        assert (
            by_id["EQUITY:XNAS:T"].provider_instrument.provider_symbol == "T"
        )


# ===================================================================
# 2. MIC authority over display exchange
# ===================================================================


class TestMicAuthority:
    def test_mic_code_wins_over_conflicting_exchange_name(self, session):
        session.payload = _search_payload([
            _search_row("AAPL", mic="XNAS", exchange="NYSE",
                        instrument_name="Apple Inc."),
        ])
        results = _twelve(session).search_instruments("AAPL")

        assert len(results) == 1
        result = results[0]
        assert result.instrument.canonical_id == "EQUITY:XNAS:AAPL"
        assert result.provider_instrument.provider_venue_id == "NASDAQ"

    def test_display_exchange_used_only_when_mic_absent_or_malformed(
        self, session
    ):
        session.payload = _search_payload([
            # No mic_code at all — display name is the only signal.
            _search_row("THYAO", exchange="BIST",
                        instrument_name="Turkish Airlines"),
            # Malformed (empty) mic_code — falls back to display name.
            _search_row("MSFT", mic="", exchange="NASDAQ",
                        instrument_name="Microsoft Corp"),
        ])
        results = _twelve(session).search_instruments("MSFT")

        assert {r.instrument.canonical_id for r in results} == {
            "EQUITY:XIST:THYAO",
            "EQUITY:XNAS:MSFT",
        }
        assert {r.provider_instrument.provider_venue_id for r in results} == {
            "BIST",
            "NASDAQ",
        }

    def test_unknown_mic_is_skipped_never_guessed(self, session):
        """An unrecognized mic_code must be skipped outright — the
        conflicting display name is not consulted."""
        session.payload = _search_payload([
            _search_row("VOD", mic="XXET", exchange="NASDAQ",
                        instrument_name="Vodafone"),
        ])
        assert _twelve(session).search_instruments("VOD") == []


# ===================================================================
# 3. Skip, never guess or reinterpret
# ===================================================================


class TestSkipNotGuess:
    def test_unsupported_venues_skipped(self, session):
        session.payload = _search_payload([
            _search_row("VOD", mic="XLON", exchange="LSE",
                        instrument_name="Vodafone"),
            _search_row("SAP", mic="XETR", exchange="XETRA",
                        instrument_name="SAP SE"),
        ])
        assert _twelve(session).search_instruments("VOD") == []

    def test_non_common_stock_rows_skipped(self, session):
        session.payload = _search_payload([
            _search_row("SPY", mic="XNAS", exchange="NASDAQ",
                        instrument_type="ETF"),
            _search_row("AAPL", mic="XNAS", exchange="NASDAQ",
                        instrument_type="Depositary Receipt"),
        ])
        assert _twelve(session).search_instruments("SPY") == []

    def test_malformed_symbols_skipped(self, session):
        """Symbols that cannot be represented in the canonical identity
        are skipped, never reinterpreted."""
        session.payload = _search_payload([
            _search_row("BRK.B", mic="XNYS", exchange="NYSE"),   # dotted
            _search_row(" AAPL", mic="XNAS", exchange="NASDAQ"),  # whitespace
            _search_row("AAPL/", mic="XNAS", exchange="NASDAQ"),  # slash
        ])
        assert _twelve(session).search_instruments("AAPL") == []

    def test_lowercase_symbol_case_normalized_not_guessed(self, session):
        """Lowercase input is case-normalized into the canonical identity
        by the domain factory (a defined rule, not a guess); the raw
        provider symbol is preserved verbatim."""
        session.payload = _search_payload([
            _search_row("aapl", mic="XNAS", exchange="NASDAQ",
                        instrument_name="Apple Inc."),
        ])
        result = _twelve(session).search_instruments("AAPL")[0]
        assert result.instrument.canonical_id == "EQUITY:XNAS:AAPL"
        assert result.instrument.symbol == "AAPL"
        assert result.provider_instrument.provider_symbol == "aapl"

    def test_malformed_rows_skipped(self, session):
        session.payload = _search_payload([
            "not-a-dict",
            42,
            {"symbol": "AAPL", "exchange": "NASDAQ"},  # no instrument_type
            {"instrument_type": "Common Stock", "exchange": "NASDAQ"},  # no symbol
            {"symbol": None, "instrument_type": "Common Stock",
             "exchange": "NASDAQ"},
            {"symbol": "AAPL", "instrument_type": "Common Stock",
             "exchange": "NASDAQ", "instrument_name": "   "},  # blank name
        ])
        assert _twelve(session).search_instruments("AAPL") == []


# ===================================================================
# 4. Dedup, deterministic ordering, explicit limit
# ===================================================================


class TestDedupOrderLimit:
    def test_duplicates_deduplicated_and_ordered_by_canonical_id(
        self, session
    ):
        session.payload = _search_payload([
            _search_row("MSFT", mic="XNYS", exchange="NYSE",
                        instrument_name="Microsoft Corp"),
            _search_row("AAPL", mic="XNAS", exchange="NASDAQ",
                        instrument_name="Apple Inc."),
            # Duplicate canonical instrument (different display name).
            _search_row("AAPL", mic="XNAS", exchange="NASDAQ",
                        instrument_name="Apple Inc. (duplicate row)"),
            _search_row("THYAO", mic="XIST", exchange="BIST",
                        instrument_name="Turkish Airlines"),
        ])
        results = _twelve(session).search_instruments("AAPL")

        assert [r.instrument.canonical_id for r in results] == [
            "EQUITY:XIST:THYAO",
            "EQUITY:XNAS:AAPL",
            "EQUITY:XNYS:MSFT",
        ]

    def test_explicit_limit_honored(self, session):
        session.payload = _search_payload([
            _search_row("MSFT", mic="XNYS", exchange="NYSE"),
            _search_row("AAPL", mic="XNAS", exchange="NASDAQ"),
            _search_row("THYAO", mic="XIST", exchange="BIST"),
        ])
        results = _twelve(session).search_instruments("AAPL", limit=2)

        assert [r.instrument.canonical_id for r in results] == [
            "EQUITY:XIST:THYAO",
            "EQUITY:XNAS:AAPL",
        ]
        # The limit is also what gets requested from the API.
        assert session.calls[0]["params"]["outputsize"] == 2


# ===================================================================
# 5. Mapping contract on every accepted result
# ===================================================================


class TestMappingContract:
    def test_every_result_carries_matching_twelve_data_mapping(self, session):
        session.payload = _search_payload([
            _search_row("AAPL", mic="XNAS", exchange="NASDAQ",
                        instrument_name="Apple Inc."),
            _search_row("MSFT", mic="XNYS", exchange="NYSE",
                        instrument_name="Microsoft Corp"),
            _search_row("THYAO", mic="XIST", exchange="BIST",
                        instrument_name="Turkish Airlines"),
        ])
        expected = {
            "EQUITY:XNAS:AAPL": "NASDAQ",
            "EQUITY:XNYS:MSFT": "NYSE",
            "EQUITY:XIST:THYAO": "BIST",
        }
        results = _twelve(session).search_instruments("AAPL")

        assert len(results) == 3
        for result in results:
            pi = result.provider_instrument
            assert pi.provider == "TWELVE_DATA"
            assert pi.instrument == result.instrument
            assert pi.provider_venue_id == expected[result.instrument.canonical_id]
            assert pi.provider_symbol == result.instrument.symbol
            assert result.display_name


# ===================================================================
# 6. Service resolution reproduces the search mapping (cached)
# ===================================================================


class TestServiceResolution:
    def test_search_mapping_matches_explicit_service_resolution(
        self, service, session
    ):
        session.payload = _search_payload([
            _search_row("AAPL", mic="XNAS", exchange="NASDAQ",
                        instrument_name="Apple Inc."),
            _search_row("MSFT", mic="XNYS", exchange="NYSE",
                        instrument_name="Microsoft Corp"),
            _search_row("THYAO", mic="XIST", exchange="BIST",
                        instrument_name="Turkish Airlines"),
        ])
        results = _twelve(session).search_instruments("AAPL")

        assert len(results) == 3
        for result in results:
            assert result.provider_instrument.provider == "TWELVE_DATA"
            resolved = service.resolve_provider_instrument(result.instrument)
            assert resolved == result.provider_instrument
            # Repeated (cached) resolution yields the identical mapping.
            assert service.resolve_provider_instrument(result.instrument) == resolved


# ===================================================================
# 7. Identical raw symbol text never collides across providers
# ===================================================================


class TestSymbolCollision:
    def test_identical_raw_symbol_keeps_distinct_canonical_ids(
        self, service, session
    ):
        session.payload = _search_payload([
            _search_row("BNB", mic="XNAS", exchange="NASDAQ",
                        instrument_name="BNB Corp"),
        ])
        equity = _twelve(session).search_instruments("BNB")[0].instrument
        crypto = Instrument.crypto(
            venue="BINANCE",
            symbol="BNB",
            base_currency="BNB",
            quote_currency="USDT",
            market_type=MarketType.SPOT,
        )

        assert equity.symbol == crypto.symbol == "BNB"
        assert equity.canonical_id == "EQUITY:XNAS:BNB"
        assert crypto.canonical_id == "CRYPTO:BINANCE:SPOT:BNB-USDT"
        assert equity.canonical_id != crypto.canonical_id

        # Each routes only to its selected provider.
        equity_pi = service.resolve_provider_instrument(equity)
        crypto_pi = service.resolve_provider_instrument(crypto)
        assert equity_pi.provider == "TWELVE_DATA"
        assert equity_pi.provider_venue_id == "NASDAQ"
        assert equity_pi.provider_symbol == "BNB"
        assert crypto_pi.provider == "CCXT_BINANCE"
        assert crypto_pi.provider_venue_id == "binance"
        assert crypto_pi.provider_symbol == "BNB/USDT"

    def test_identical_raw_symbol_routes_only_to_selected_providers(self):
        # Equity side: fetch goes to Twelve Data only.
        equity_session = FakeTwelveSession(
            payload=_search_payload([
                _search_row("BNB", mic="XNAS", exchange="NASDAQ"),
            ])
        )
        equity_fetcher = FakeCcxtFetcher()
        equity_service = _build_service(equity_fetcher, equity_session)
        equity = _twelve(equity_session).search_instruments("BNB")[0].instrument
        equity_session.payload = _daily_payload()
        equity_service.fetch_ohlcv(equity, Timeframe("1d"))
        # One search call, then exactly one fetch call — no crypto traffic.
        assert len(equity_session.calls) == 2
        fetch_call = equity_session.calls[-1]
        assert fetch_call["url"].endswith("/time_series")
        assert fetch_call["params"]["symbol"] == "BNB"
        assert fetch_call["params"]["exchange"] == "NASDAQ"
        assert equity_fetcher.calls == []

        # Crypto side: fetch goes to the legacy fetcher only.
        crypto_session = FakeTwelveSession()
        crypto_fetcher = FakeCcxtFetcher()
        crypto_service = _build_service(crypto_fetcher, crypto_session)
        crypto = Instrument.crypto(
            venue="BINANCE",
            symbol="BNB",
            base_currency="BNB",
            quote_currency="USDT",
            market_type=MarketType.SPOT,
        )
        crypto_service.fetch_ohlcv(crypto, Timeframe("1h"))
        assert crypto_fetcher.calls == [("BNB/USDT", "1h", 300)]
        assert crypto_session.calls == []


# ===================================================================
# 8. Adjustment parameter mapping on equity fetch
# ===================================================================


class TestAdjustmentMapping:
    @pytest.mark.parametrize(
        "adjustment,expected_param",
        [
            (AdjustmentPolicy.RAW, "none"),
            (AdjustmentPolicy.SPLIT_ADJUSTED, "splits"),
        ],
    )
    def test_equity_adjustment_maps_to_adjust_param(
        self, service, session, adjustment, expected_param
    ):
        result = service.fetch_ohlcv(
            _equity("XNAS", "AAPL"), Timeframe("1d"), adjustment=adjustment
        )
        assert session.calls[-1]["params"]["adjust"] == expected_param
        assert result.adjustment == adjustment


# ===================================================================
# 9. Adjustment rejection happens before any request
# ===================================================================


class TestRejectionBeforeRequest:
    def test_equity_total_return_rejected_before_http(
        self, service, session, fetcher
    ):
        with pytest.raises(NotImplementedError):
            service.fetch_ohlcv(
                _equity("XNAS", "AAPL"), Timeframe("1d"),
                adjustment=AdjustmentPolicy.TOTAL_RETURN,
            )
        assert session.calls == []

    @pytest.mark.parametrize(
        "adjustment",
        [AdjustmentPolicy.SPLIT_ADJUSTED, AdjustmentPolicy.TOTAL_RETURN],
    )
    def test_crypto_rejections_before_legacy_fetcher(
        self, service, fetcher, adjustment
    ):
        with pytest.raises(NotImplementedError):
            service.fetch_ohlcv(
                _crypto_btc(), Timeframe("1h"), adjustment=adjustment
            )
        assert fetcher.calls == []


# ===================================================================
# 10. Rejection never triggers fallback or the other provider
# ===================================================================


class TestNoFallbackOnRejection:
    def test_equity_rejection_never_touches_crypto_provider(
        self, service, session, fetcher
    ):
        with pytest.raises(NotImplementedError):
            service.fetch_ohlcv(
                _equity("XNYS", "MSFT"), Timeframe("1d"),
                adjustment=AdjustmentPolicy.TOTAL_RETURN,
            )
        assert session.calls == []
        assert fetcher.calls == []

    def test_crypto_rejection_never_touches_equity_provider(
        self, service, session, fetcher
    ):
        with pytest.raises(NotImplementedError):
            service.fetch_ohlcv(
                _crypto_btc(), Timeframe("1h"),
                adjustment=AdjustmentPolicy.TOTAL_RETURN,
            )
        assert fetcher.calls == []
        assert session.calls == []


# ===================================================================
# 11. Determinism
# ===================================================================


class TestDeterminism:
    def test_repeated_search_is_deterministic(self, session):
        session.payload = _search_payload([
            _search_row("AAPL", mic="XNAS", exchange="NASDAQ",
                        instrument_name="Apple Inc."),
            _search_row("MSFT", mic="XNYS", exchange="NYSE",
                        instrument_name="Microsoft Corp"),
        ])
        provider = _twelve(session)
        first = provider.search_instruments("AAPL")
        second = provider.search_instruments("AAPL")
        assert first == second
        assert [r.instrument.canonical_id for r in first] == [
            "EQUITY:XNAS:AAPL",
            "EQUITY:XNYS:MSFT",
        ]

    def test_repeated_resolution_and_adjustment_fetch_are_deterministic(
        self, service, session
    ):
        equity = _equity("XNAS", "AAPL")

        resolved_first = service.resolve_provider_instrument(equity)
        resolved_second = service.resolve_provider_instrument(equity)
        assert resolved_first == resolved_second

        first = service.fetch_ohlcv(
            equity, Timeframe("1d"),
            adjustment=AdjustmentPolicy.SPLIT_ADJUSTED,
        )
        second = service.fetch_ohlcv(
            equity, Timeframe("1d"),
            adjustment=AdjustmentPolicy.SPLIT_ADJUSTED,
        )
        assert first.candles.equals(second.candles)
        assert first.adjustment == second.adjustment == AdjustmentPolicy.SPLIT_ADJUSTED
        assert first.instrument == second.instrument
        # Both requests went out with identical parameters.
        assert session.calls[0]["params"] == session.calls[1]["params"]


# ===================================================================
# 12. No secret in URLs, params, or exception text
# ===================================================================


class TestSecretNonLeakage:
    def test_secret_absent_from_recorded_urls_and_params(self):
        search_session = FakeTwelveSession(
            payload=_search_payload([
                _search_row("AAPL", mic="XNAS", exchange="NASDAQ"),
            ])
        )
        provider = _twelve(search_session)
        result = provider.search_instruments("AAPL", limit=5)[0]

        fetch_session = FakeTwelveSession(payload=_daily_payload())
        fetch_provider = _twelve(fetch_session)
        fetch_provider.fetch_ohlcv(
            result.provider_instrument, Timeframe("1d"), limit=10
        )

        all_calls = search_session.calls + fetch_session.calls
        assert all_calls
        for call in all_calls:
            # The key travels only via the sanctioned Authorization header.
            assert call["headers"]["Authorization"] == f"apikey {SECRET_KEY}"
            assert SECRET_KEY not in call["url"]
            assert "apikey" not in call["params"]
            assert SECRET_KEY not in repr(call["params"])
            assert SECRET_KEY not in str(call["params"])

    def test_secret_absent_from_exception_text(self):
        # Authentication failure: classified message, no key, no echo of
        # the API body message.
        auth_session = FakeTwelveSession(
            payload={"status": "error", "code": 401, "message": "invalid key"},
            status_code=401,
        )
        with pytest.raises(AuthenticationError) as exc_info:
            _twelve(auth_session).search_instruments("AAPL")
        assert SECRET_KEY not in str(exc_info.value)
        assert "invalid key" not in str(exc_info.value)

        # Transport failure: classified message, no key.
        net_session = FakeTwelveSession(
            raise_exc=requests.exceptions.ConnectionError("connection refused")
        )
        with pytest.raises(NetworkError) as exc_info:
            _twelve(net_session).search_instruments("AAPL")
        assert SECRET_KEY not in str(exc_info.value)
