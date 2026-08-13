"""Tests for Phase 2A5A — TwelveDataProvider.

Offline and deterministic: every HTTP interaction goes through a fake
transport; zero network calls are made.
"""

from __future__ import annotations

import math
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd
import pytest
import requests

from trade_tool.instruments import (
    AdjustmentPolicy,
    AssetClass,
    Instrument,
    InstrumentSearchResult,
    MarketType,
    ProviderInstrument,
    Timeframe,
)
from trade_tool.market_data.provider import (
    AuthenticationError,
    DataFreshness,
    InstrumentNotFoundError,
    InsufficientDataError,
    InvalidResponseError,
    MarketDataProvider,
    MarketDataResult,
    NetworkError,
    ProviderUnavailableError,
    RateLimitError,
    UnsupportedTimeframeError,
)
from trade_tool.market_data.providers.twelve_data import (
    TwelveDataProvider,
    _EXCHANGE_PARAMS,
    _MAX_OUTPUTSIZE,
    _MAX_SEARCH_OUTPUTSIZE,
)

# ===================================================================
# Helpers
# ===================================================================

UTC = timezone.utc
API_KEY = "test-key-12345"


class FakeResponse:
    """Minimal requests-like response with canned status and JSON body."""

    def __init__(self, status_code: int = 200, json_dict=None):
        self.status_code = status_code
        self._json_dict = json_dict

    def json(self):
        return self._json_dict

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.exceptions.HTTPError(
                f"HTTP {self.status_code} error", response=self
            )


class FakeTransport:
    """Fake session: records every request and returns canned responses."""

    def __init__(self, responses=None, side_effect=None):
        self._responses = list(responses or [])
        self._side_effect = side_effect
        self.calls: list[dict] = []

    def get(self, url, params=None, timeout=None, headers=None):
        if timeout is None:
            raise AssertionError("FakeTransport.get requires timeout")
        self.calls.append(
            {
                "url": url,
                "params": dict(params or {}),
                "timeout": timeout,
                "headers": dict(headers or {}),
            }
        )
        if self._side_effect is not None:
            raise self._side_effect
        return self._responses.pop(0)


def _ohlcv_values(rows):
    """Build a Twelve Data 'values' list from (datetime, o, h, l, c, v) tuples."""
    return [
        {
            "datetime": dt,
            "open": o,
            "high": h,
            "low": lo,
            "close": c,
            "volume": v,
        }
        for dt, o, h, lo, c, v in rows
    ]


def _ok_payload(rows=None):
    if rows is None:
        rows = [
            ("2024-01-02", "100", "101", "99", "100.5", "5000"),
            ("2024-01-03", "100.5", "102", "100", "101", "6000"),
            ("2024-01-04", "101", "103", "100.5", "102.5", "7000"),
        ]
    return {"status": "ok", "meta": {"symbol": "THYAO"}, "values": _ohlcv_values(rows)}


def _error_payload(code, message="error message"):
    return {"status": "error", "code": code, "message": message}


def _equity(venue="XIST", symbol="THYAO"):
    return Instrument.equity(venue=venue, symbol=symbol)


def _provider_instrument(venue="XIST", symbol="THYAO", provider="TWELVE_DATA"):
    return ProviderInstrument(
        instrument=_equity(venue, symbol),
        provider=provider,
        provider_symbol=symbol,
        provider_venue_id=_EXCHANGE_PARAMS.get(venue, "XIST"),
    )


def _provider(transport=None, **kwargs):
    return TwelveDataProvider(API_KEY, session=transport, **kwargs)


def _assert_redacted(exc: Exception) -> None:
    """The API key must never appear in any exception message."""
    assert API_KEY not in str(exc)


def _assert_authorized(call: dict) -> None:
    """The API key travels only in the Authorization header — never in the
    URL, the query params, or any of their string forms."""
    assert call["headers"]["Authorization"] == f"apikey {API_KEY}"
    assert "apikey" not in call["params"]
    assert API_KEY not in repr(call["params"])
    assert API_KEY not in call["url"]


# ===================================================================
# Construction
# ===================================================================


class TestConstruction:
    def test_empty_api_key_raises(self):
        with pytest.raises(ValueError, match="api_key"):
            TwelveDataProvider("")

    def test_whitespace_api_key_raises(self):
        with pytest.raises(ValueError, match="api_key"):
            TwelveDataProvider("   ")

    def test_non_string_api_key_raises(self):
        with pytest.raises(ValueError, match="api_key"):
            TwelveDataProvider(12345)  # type: ignore[arg-type]

    def test_api_key_error_does_not_contain_key_value(self):
        """The rejected key value must never appear in the message."""
        with pytest.raises(ValueError) as exc_info:
            TwelveDataProvider("   ")
        assert "   " not in str(exc_info.value)

    def test_injected_session_reused(self):
        transport = FakeTransport(responses=[FakeResponse(json_dict=_ok_payload())])
        provider = _provider(transport)
        assert provider._session is transport

    def test_default_constructor_creates_requests_session(self):
        provider = _provider()
        assert isinstance(provider._session, requests.Session)

    def test_timeout_validated(self):
        for bad in [0, -1, True, False, "5", float("inf"), float("nan")]:
            with pytest.raises(ValueError, match="timeout"):
                TwelveDataProvider(API_KEY, timeout=bad)  # type: ignore[arg-type]

    def test_valid_timeout_accepted(self):
        provider = TwelveDataProvider(API_KEY, timeout=30)
        assert provider._timeout == 30


# ===================================================================
# provider_id
# ===================================================================


class TestProviderId:
    def test_exact_value(self):
        assert _provider().provider_id == "TWELVE_DATA"


# ===================================================================
# capabilities
# ===================================================================


class TestCapabilities:
    @pytest.fixture
    def caps(self):
        return _provider().capabilities

    def test_provider(self, caps):
        assert caps.provider == "TWELVE_DATA"

    def test_equity_only(self, caps):
        assert caps.asset_classes == frozenset({AssetClass.EQUITY})

    def test_one_day_only(self, caps):
        assert caps.supported_timeframes == frozenset({Timeframe("1d")})

    def test_search_true(self, caps):
        assert caps.supports_search is True

    def test_intraday_false(self, caps):
        assert caps.supports_intraday is False

    def test_adjusted_true(self, caps):
        assert caps.supports_adjusted_ohlcv is True

    def test_streaming_false(self, caps):
        assert caps.supports_streaming is False

    def test_frozen(self, caps):
        with pytest.raises(Exception):
            caps.supports_search = False  # type: ignore[misc]

    def test_optional_fields_none(self, caps):
        """Nothing beyond the declared capabilities is set."""
        assert caps.max_lookback_candles is None
        assert caps.rate_limit_requests_per_second is None
        assert caps.max_instruments_per_request is None

    def test_shared_across_instances(self):
        """Capabilities is a module-level constant — same object."""
        caps1 = _provider().capabilities
        caps2 = _provider().capabilities
        assert caps1 is caps2


# ===================================================================
# Protocol check
# ===================================================================


class TestProtocol:
    def test_isinstance_market_data_provider(self):
        provider = _provider()
        assert isinstance(provider, MarketDataProvider)


# ===================================================================
# resolve_instrument
# ===================================================================


class TestResolveInstrument:
    @pytest.fixture
    def provider(self):
        return _provider()

    def test_xist_resolution(self, provider):
        """Twelve Data identifies the canonical XIST venue as 'BIST'."""
        result = provider.resolve_instrument(_equity("XIST", "THYAO"))
        assert result is not None
        assert result.provider_symbol == "THYAO"
        assert result.provider_venue_id == "BIST"

    def test_xnas_resolution(self, provider):
        result = provider.resolve_instrument(_equity("XNAS", "AAPL"))
        assert result is not None
        assert result.provider_symbol == "AAPL"
        assert result.provider_venue_id == "NASDAQ"

    def test_xnys_resolution(self, provider):
        result = provider.resolve_instrument(_equity("XNYS", "BRK"))
        assert result is not None
        assert result.provider_symbol == "BRK"
        assert result.provider_venue_id == "NYSE"

    def test_provider_matches_provider_id(self, provider):
        result = provider.resolve_instrument(_equity())
        assert result.provider == "TWELVE_DATA"

    def test_instrument_preserved(self, provider):
        inst = _equity()
        result = provider.resolve_instrument(inst)
        assert result.instrument == inst

    def test_is_delisted_default_false(self, provider):
        result = provider.resolve_instrument(_equity())
        assert result.is_delisted is False

    def test_crypto_returns_none(self, provider):
        inst = Instrument.crypto(
            venue="BINANCE", symbol="BTC",
            base_currency="BTC", quote_currency="USDT",
            market_type=MarketType.SPOT,
        )
        assert provider.resolve_instrument(inst) is None

    def test_etf_returns_none(self, provider):
        assert provider.resolve_instrument(
            Instrument.etf(venue="XNAS", symbol="SPY")) is None

    def test_index_returns_none(self, provider):
        assert provider.resolve_instrument(
            Instrument.index(venue="XIST", symbol="XU100")) is None

    def test_unsupported_venue_returns_none(self, provider):
        assert provider.resolve_instrument(
            _equity(venue="XBRU", symbol="ABI")) is None

    def test_stable_output(self, provider):
        inst = _equity()
        assert provider.resolve_instrument(inst) == provider.resolve_instrument(inst)


# ===================================================================
# supported_timeframes
# ===================================================================


class TestSupportedTimeframes:
    @pytest.fixture
    def provider(self):
        return _provider()

    def test_valid_pi_returns_one_day(self, provider):
        result = provider.supported_timeframes(_provider_instrument())
        assert isinstance(result, frozenset)
        assert result == frozenset({Timeframe("1d")})

    def test_foreign_provider_pi_rejected(self, provider):
        pi = _provider_instrument(provider="OTHER")
        with pytest.raises(InvalidResponseError, match="OTHER"):
            provider.supported_timeframes(pi)

    def test_crypto_instrument_rejected(self, provider):
        inst = Instrument.crypto(
            venue="BINANCE", symbol="BTC",
            base_currency="BTC", quote_currency="USDT",
            market_type=MarketType.SPOT,
        )
        pi = ProviderInstrument(
            instrument=inst, provider="TWELVE_DATA",
            provider_symbol="BTC", provider_venue_id="binance",
        )
        with pytest.raises(InvalidResponseError):
            provider.supported_timeframes(pi)

    def test_unsupported_venue_rejected(self, provider):
        pi = _provider_instrument(venue="XBRU")
        with pytest.raises(InvalidResponseError):
            provider.supported_timeframes(pi)


# ===================================================================
# fetch_ohlcv — input validation (no network call)
# ===================================================================


class TestFetchOhlcvValidation:
    def test_non_provider_instrument_rejected(self):
        transport = FakeTransport(responses=[FakeResponse(json_dict=_ok_payload())])
        provider = _provider(transport)
        with pytest.raises(TypeError, match="ProviderInstrument"):
            provider.fetch_ohlcv("not-a-pi", Timeframe("1d"))  # type: ignore[arg-type]
        assert transport.calls == []

    def test_foreign_provider_instrument_rejected(self):
        transport = FakeTransport(responses=[FakeResponse(json_dict=_ok_payload())])
        provider = _provider(transport)
        pi = _provider_instrument(provider="OTHER")
        with pytest.raises(InvalidResponseError, match="OTHER"):
            provider.fetch_ohlcv(pi, Timeframe("1d"))
        assert transport.calls == []

    def test_crypto_instrument_rejected(self):
        transport = FakeTransport(responses=[FakeResponse(json_dict=_ok_payload())])
        provider = _provider(transport)
        inst = Instrument.crypto(
            venue="BINANCE", symbol="BTC",
            base_currency="BTC", quote_currency="USDT",
            market_type=MarketType.SPOT,
        )
        pi = ProviderInstrument(
            instrument=inst, provider="TWELVE_DATA",
            provider_symbol="BTC", provider_venue_id="binance",
        )
        with pytest.raises(InvalidResponseError):
            provider.fetch_ohlcv(pi, Timeframe("1d"))
        assert transport.calls == []

    def test_etf_instrument_rejected(self):
        transport = FakeTransport(responses=[FakeResponse(json_dict=_ok_payload())])
        provider = _provider(transport)
        inst = Instrument.etf(venue="XNAS", symbol="SPY")
        pi = ProviderInstrument(
            instrument=inst, provider="TWELVE_DATA",
            provider_symbol="SPY", provider_venue_id="NASDAQ",
        )
        with pytest.raises(InvalidResponseError):
            provider.fetch_ohlcv(pi, Timeframe("1d"))
        assert transport.calls == []

    def test_unsupported_venue_rejected(self):
        transport = FakeTransport(responses=[FakeResponse(json_dict=_ok_payload())])
        provider = _provider(transport)
        pi = _provider_instrument(venue="XBRU", symbol="ABI")
        with pytest.raises(InvalidResponseError):
            provider.fetch_ohlcv(pi, Timeframe("1d"))
        assert transport.calls == []

    def test_non_timeframe_rejected(self):
        transport = FakeTransport(responses=[FakeResponse(json_dict=_ok_payload())])
        provider = _provider(transport)
        pi = _provider_instrument()
        with pytest.raises(TypeError, match="Timeframe"):
            provider.fetch_ohlcv(pi, "1d")  # type: ignore[arg-type]
        assert transport.calls == []

    def test_unsupported_timeframe_rejected(self):
        transport = FakeTransport(responses=[FakeResponse(json_dict=_ok_payload())])
        provider = _provider(transport)
        pi = _provider_instrument()
        with pytest.raises(UnsupportedTimeframeError, match="4h"):
            provider.fetch_ohlcv(pi, Timeframe("4h"))
        assert transport.calls == []

    def test_invalid_limit_rejected(self):
        transport = FakeTransport(responses=[FakeResponse(json_dict=_ok_payload())])
        provider = _provider(transport)
        pi = _provider_instrument()
        for bad in [0, -1, -5, 3.5, "10"]:
            with pytest.raises(ValueError, match="limit"):
                provider.fetch_ohlcv(pi, Timeframe("1d"), limit=bad)  # type: ignore[arg-type]
        assert transport.calls == []

    def test_bool_limit_rejected(self):
        transport = FakeTransport(responses=[FakeResponse(json_dict=_ok_payload())])
        provider = _provider(transport)
        pi = _provider_instrument()
        for bad in [True, False]:
            with pytest.raises(ValueError, match="limit"):
                provider.fetch_ohlcv(pi, Timeframe("1d"), limit=bad)  # type: ignore[arg-type]
        assert transport.calls == []

    def test_total_return_rejected(self):
        transport = FakeTransport(responses=[FakeResponse(json_dict=_ok_payload())])
        provider = _provider(transport)
        pi = _provider_instrument()
        with pytest.raises(NotImplementedError, match="TOTAL_RETURN"):
            provider.fetch_ohlcv(
                pi, Timeframe("1d"),
                adjustment=AdjustmentPolicy.TOTAL_RETURN,
            )
        assert transport.calls == []

    def test_non_adjustment_policy_rejected(self):
        transport = FakeTransport(responses=[FakeResponse(json_dict=_ok_payload())])
        provider = _provider(transport)
        pi = _provider_instrument()
        with pytest.raises(TypeError, match="AdjustmentPolicy"):
            provider.fetch_ohlcv(pi, Timeframe("1d"), adjustment="RAW")  # type: ignore[arg-type]
        assert transport.calls == []


# ===================================================================
# fetch_ohlcv — request construction
# ===================================================================


class TestFetchOhlcvRequest:
    def test_exact_request_params_raw(self):
        """The request carries no apikey param and no timezone param; the
        key travels only in the Authorization header."""
        transport = FakeTransport(responses=[FakeResponse(json_dict=_ok_payload())])
        provider = _provider(transport)
        pi = _provider_instrument()
        provider.fetch_ohlcv(pi, Timeframe("1d"), limit=10)
        call = transport.calls[0]
        _assert_authorized(call)
        assert call["params"] == {
            "symbol": "THYAO",
            "interval": "1day",
            "exchange": "BIST",
            "outputsize": 10,
            "order": "asc",
            "adjust": "none",
        }

    def test_exchange_param_for_xnas(self):
        transport = FakeTransport(responses=[FakeResponse(json_dict=_ok_payload())])
        provider = _provider(transport)
        pi = _provider_instrument(venue="XNAS", symbol="AAPL")
        provider.fetch_ohlcv(pi, Timeframe("1d"))
        _assert_authorized(transport.calls[0])
        assert transport.calls[0]["params"]["exchange"] == "NASDAQ"

    def test_split_adjusted_maps_to_splits(self):
        transport = FakeTransport(responses=[FakeResponse(json_dict=_ok_payload())])
        provider = _provider(transport)
        pi = _provider_instrument()
        provider.fetch_ohlcv(
            pi, Timeframe("1d"), adjustment=AdjustmentPolicy.SPLIT_ADJUSTED)
        assert transport.calls[0]["params"]["adjust"] == "splits"

    def test_raw_maps_to_none(self):
        transport = FakeTransport(responses=[FakeResponse(json_dict=_ok_payload())])
        provider = _provider(transport)
        pi = _provider_instrument()
        provider.fetch_ohlcv(pi, Timeframe("1d"), adjustment=AdjustmentPolicy.RAW)
        assert transport.calls[0]["params"]["adjust"] == "none"

    def test_limit_default_300(self):
        transport = FakeTransport(responses=[FakeResponse(json_dict=_ok_payload())])
        provider = _provider(transport)
        pi = _provider_instrument()
        provider.fetch_ohlcv(pi, Timeframe("1d"))
        assert transport.calls[0]["params"]["outputsize"] == 300

    def test_limit_clamped_above_5000(self):
        transport = FakeTransport(responses=[FakeResponse(json_dict=_ok_payload())])
        provider = _provider(transport)
        pi = _provider_instrument()
        provider.fetch_ohlcv(pi, Timeframe("1d"), limit=_MAX_OUTPUTSIZE + 1)
        assert transport.calls[0]["params"]["outputsize"] == _MAX_OUTPUTSIZE

    def test_limit_at_5000_not_clamped(self):
        transport = FakeTransport(responses=[FakeResponse(json_dict=_ok_payload())])
        provider = _provider(transport)
        pi = _provider_instrument()
        provider.fetch_ohlcv(pi, Timeframe("1d"), limit=_MAX_OUTPUTSIZE)
        assert transport.calls[0]["params"]["outputsize"] == _MAX_OUTPUTSIZE

    def test_url_is_time_series_endpoint(self):
        transport = FakeTransport(responses=[FakeResponse(json_dict=_ok_payload())])
        provider = _provider(transport)
        pi = _provider_instrument()
        provider.fetch_ohlcv(pi, Timeframe("1d"))
        _assert_authorized(transport.calls[0])
        assert transport.calls[0]["url"] == "https://api.twelvedata.com/time_series"

    def test_timeout_passed_through(self):
        transport = FakeTransport(responses=[FakeResponse(json_dict=_ok_payload())])
        provider = _provider(transport, timeout=7.5)
        pi = _provider_instrument()
        provider.fetch_ohlcv(pi, Timeframe("1d"))
        _assert_authorized(transport.calls[0])
        assert transport.calls[0]["timeout"] == 7.5


# ===================================================================
# fetch_ohlcv — normalization
# ===================================================================


class TestFetchOhlcvNormalization:
    def test_exact_columns_and_order(self):
        transport = FakeTransport(responses=[FakeResponse(json_dict=_ok_payload())])
        result = _provider(transport).fetch_ohlcv(
            _provider_instrument(), Timeframe("1d"))
        assert list(result.candles.columns) == [
            "open", "high", "low", "close", "volume",
        ]

    def test_index_utc_aware_ascending_unique(self):
        """UTC-aware, sorted, deduplicated index.

        Date-only daily values normalize to UTC midnight — a canonical
        trading-day label, not the exact exchange session-open timestamp.
        Both a BIST/XIST example and a US (NASDAQ) example must land on
        ``2024-08-09 00:00:00+00:00``.
        """
        expected = pd.Timestamp("2024-08-09", tz="UTC")
        for venue, symbol in [("XIST", "THYAO"), ("XNAS", "AAPL")]:
            payload = _ok_payload(rows=[
                ("2024-08-09", "100", "101", "99", "100.5", "5000"),
                ("2024-08-12", "100.5", "102", "100", "101", "6000"),
            ])
            transport = FakeTransport(responses=[FakeResponse(json_dict=payload)])
            result = _provider(transport).fetch_ohlcv(
                _provider_instrument(venue, symbol), Timeframe("1d"))
            idx = result.candles.index
            assert isinstance(idx, pd.DatetimeIndex)
            assert idx.tz is not None
            assert str(idx.tz) == "UTC"
            assert idx.is_monotonic_increasing
            assert not idx.duplicated().any()
            assert idx[0] == expected
            assert str(idx[0]) == "2024-08-09 00:00:00+00:00"

    def test_float64_dtypes(self):
        transport = FakeTransport(responses=[FakeResponse(json_dict=_ok_payload())])
        result = _provider(transport).fetch_ohlcv(
            _provider_instrument(), Timeframe("1d"))
        assert all(str(dt) == "float64" for dt in result.candles.dtypes)

    def test_numeric_values_parsed(self):
        transport = FakeTransport(responses=[FakeResponse(json_dict=_ok_payload())])
        result = _provider(transport).fetch_ohlcv(
            _provider_instrument(), Timeframe("1d"))
        assert result.candles.loc["2024-01-02", "close"] == 100.5
        assert result.candles.loc["2024-01-04", "volume"] == 7000.0

    def test_duplicate_timestamps_keep_last(self):
        payload = _ok_payload(rows=[
            ("2024-01-02", "100", "101", "99", "100.5", "5000"),
            ("2024-01-02", "110", "111", "109", "110.5", "6000"),
            ("2024-01-03", "111", "112", "110", "111.5", "7000"),
        ])
        transport = FakeTransport(responses=[FakeResponse(json_dict=payload)])
        result = _provider(transport).fetch_ohlcv(
            _provider_instrument(), Timeframe("1d"))
        assert len(result.candles) == 2
        assert result.candles.loc["2024-01-02", "open"] == 110.0

    def test_unsorted_input_becomes_ascending(self):
        payload = _ok_payload(rows=[
            ("2024-01-04", "101", "103", "100.5", "102.5", "7000"),
            ("2024-01-02", "100", "101", "99", "100.5", "5000"),
            ("2024-01-03", "100.5", "102", "100", "101", "6000"),
        ])
        transport = FakeTransport(responses=[FakeResponse(json_dict=payload)])
        result = _provider(transport).fetch_ohlcv(
            _provider_instrument(), Timeframe("1d"))
        assert result.candles.index.is_monotonic_increasing
        assert result.candles.index[0].strftime("%Y-%m-%d") == "2024-01-02"

    def test_non_numeric_value_rejected(self):
        payload = _ok_payload(rows=[
            ("2024-01-02", "abc", "101", "99", "100.5", "5000"),
            ("2024-01-03", "100.5", "102", "100", "101", "6000"),
        ])
        transport = FakeTransport(responses=[FakeResponse(json_dict=payload)])
        provider = _provider(transport)
        with pytest.raises(InvalidResponseError):
            provider.fetch_ohlcv(_provider_instrument(), Timeframe("1d"))

    def test_null_value_rejected(self):
        payload = _ok_payload(rows=[
            ("2024-01-02", "100", "101", "99", None, "5000"),
            ("2024-01-03", "100.5", "102", "100", "101", "6000"),
        ])
        transport = FakeTransport(responses=[FakeResponse(json_dict=payload)])
        provider = _provider(transport)
        with pytest.raises(InvalidResponseError):
            provider.fetch_ohlcv(_provider_instrument(), Timeframe("1d"))

    @pytest.mark.filterwarnings("ignore::UserWarning")
    def test_malformed_datetime_rejected(self):
        """Daily data accepts strict ``YYYY-MM-DD`` labels only.  Malformed
        text and any time-bearing value (intraday timestamps, ISO strings,
        offsets) are rejected, never silently assigned a timezone."""
        for bad in [
            "not-a-date",
            "2024-08-09 14:30:00",
            "2024-08-09T14:30:00Z",
            "2024-08-09+03:00",
            "2024/08/09",
        ]:
            payload = _ok_payload(rows=[
                (bad, "100", "101", "99", "100.5", "5000"),
                ("2024-01-03", "100.5", "102", "100", "101", "6000"),
            ])
            transport = FakeTransport(responses=[FakeResponse(json_dict=payload)])
            provider = _provider(transport)
            with pytest.raises(
                InvalidResponseError, match="malformed or unexpected intraday"
            ):
                provider.fetch_ohlcv(_provider_instrument(), Timeframe("1d"))

    def test_last_candle_time_matches_index(self):
        transport = FakeTransport(responses=[FakeResponse(json_dict=_ok_payload())])
        result = _provider(transport).fetch_ohlcv(
            _provider_instrument(), Timeframe("1d"))
        assert result.last_candle_time == result.candles.index[-1].to_pydatetime()
        assert result.last_candle_time.year == 2024
        assert result.last_candle_time.utcoffset() is not None

    def test_result_instrument_and_timeframe_preserved(self):
        transport = FakeTransport(responses=[FakeResponse(json_dict=_ok_payload())])
        inst = _equity()
        pi = _provider_instrument()
        result = _provider(transport).fetch_ohlcv(pi, Timeframe("1d"))
        assert result.instrument == inst
        assert result.timeframe == Timeframe("1d")

    def test_source_exact(self):
        transport = FakeTransport(responses=[FakeResponse(json_dict=_ok_payload())])
        result = _provider(transport).fetch_ohlcv(
            _provider_instrument(), Timeframe("1d"))
        assert result.source == "TWELVE_DATA"

    def test_adjustment_echoes_requested_policy(self):
        transport = FakeTransport(responses=[FakeResponse(json_dict=_ok_payload())])
        result = _provider(transport).fetch_ohlcv(
            _provider_instrument(), Timeframe("1d"),
            adjustment=AdjustmentPolicy.SPLIT_ADJUSTED,
        )
        assert result.adjustment == AdjustmentPolicy.SPLIT_ADJUSTED

    def test_has_gaps_raw_default(self):
        """``has_gaps`` is the raw dataclass default, not a provider guess.

        Gap detection is session-aware and owned by ``MarketDataService``;
        direct provider output must not be treated as session-aware metadata.
        """
        transport = FakeTransport(responses=[FakeResponse(json_dict=_ok_payload())])
        result = _provider(transport).fetch_ohlcv(
            _provider_instrument(), Timeframe("1d"))
        assert result.has_gaps is False

    def test_completion_and_freshness_raw_defaults(self):
        """Completion and freshness are raw dataclass defaults until
        ``MarketDataService`` validates and enriches the result.

        The adapter must not claim session completion or real-time freshness
        for an EOD/daily market.
        """
        transport = FakeTransport(responses=[FakeResponse(json_dict=_ok_payload())])
        result = _provider(transport).fetch_ohlcv(
            _provider_instrument(), Timeframe("1d"))
        assert result.last_candle_complete is True
        assert result.freshness == DataFreshness.UNKNOWN

    def test_requested_and_received_are_utc_ordered(self):
        transport = FakeTransport(responses=[FakeResponse(json_dict=_ok_payload())])
        result = _provider(transport).fetch_ohlcv(
            _provider_instrument(), Timeframe("1d"))
        for label in ("requested_at", "received_at"):
            ts = getattr(result, label)
            assert ts.tzinfo is not None
            assert ts.utcoffset() is not None
        assert result.requested_at <= result.received_at

    def test_missing_values_key_rejected(self):
        payload = {"status": "ok", "meta": {"symbol": "THYAO"}}
        transport = FakeTransport(responses=[FakeResponse(json_dict=payload)])
        provider = _provider(transport)
        with pytest.raises(InvalidResponseError):
            provider.fetch_ohlcv(_provider_instrument(), Timeframe("1d"))

    def test_values_not_a_list_rejected(self):
        payload = {"status": "ok", "meta": {}, "values": "nope"}
        transport = FakeTransport(responses=[FakeResponse(json_dict=payload)])
        provider = _provider(transport)
        with pytest.raises(InvalidResponseError):
            provider.fetch_ohlcv(_provider_instrument(), Timeframe("1d"))

    def test_non_object_values_row_rejected(self):
        payload = {"status": "ok", "values": ["not-an-object"]}
        transport = FakeTransport(responses=[FakeResponse(json_dict=payload)])
        provider = _provider(transport)
        with pytest.raises(InvalidResponseError):
            provider.fetch_ohlcv(_provider_instrument(), Timeframe("1d"))

    def test_status_not_ok_rejected(self):
        payload = {"status": "weird", "values": []}
        transport = FakeTransport(responses=[FakeResponse(json_dict=payload)])
        provider = _provider(transport)
        with pytest.raises(InvalidResponseError):
            provider.fetch_ohlcv(_provider_instrument(), Timeframe("1d"))

    def test_empty_values_insufficient_data(self):
        payload = _ok_payload(rows=[])
        transport = FakeTransport(responses=[FakeResponse(json_dict=payload)])
        provider = _provider(transport)
        with pytest.raises(InsufficientDataError):
            provider.fetch_ohlcv(_provider_instrument(), Timeframe("1d"))


# ===================================================================
# fetch_ohlcv — error mapping
# ===================================================================


class TestFetchOhlcvErrors:
    @pytest.fixture
    def provider(self):
        return _provider(
            FakeTransport(responses=[FakeResponse(json_dict=_ok_payload())])
        )

    def test_http_401_authentication_error(self):
        transport = FakeTransport(responses=[
            FakeResponse(status_code=401, json_dict=_error_payload(401, "Invalid API key")),
        ])
        with pytest.raises(AuthenticationError) as exc_info:
            _provider(transport).fetch_ohlcv(_provider_instrument(), Timeframe("1d"))
        _assert_redacted(exc_info.value)

    def test_http_403_provider_unavailable_error(self):
        """403 means the key/plan is valid but LACKS ACCESS to the
        requested market — not an invalid credential (that is 401)."""
        transport = FakeTransport(responses=[
            FakeResponse(status_code=403, json_dict=_error_payload(403, "permission")),
        ])
        with pytest.raises(ProviderUnavailableError) as exc_info:
            _provider(transport).fetch_ohlcv(_provider_instrument(), Timeframe("1d"))
        _assert_redacted(exc_info.value)

    def test_http_429_rate_limit_error(self):
        transport = FakeTransport(responses=[
            FakeResponse(status_code=429, json_dict=_error_payload(429, "rate limit")),
        ])
        with pytest.raises(RateLimitError) as exc_info:
            _provider(transport).fetch_ohlcv(_provider_instrument(), Timeframe("1d"))
        _assert_redacted(exc_info.value)

    def test_http_400_credit_message_rate_limit_error(self):
        transport = FakeTransport(responses=[
            FakeResponse(status_code=400, json_dict=_error_payload(400, "Insufficient credits for this request")),
        ])
        with pytest.raises(RateLimitError) as exc_info:
            _provider(transport).fetch_ohlcv(_provider_instrument(), Timeframe("1d"))
        _assert_redacted(exc_info.value)

    def test_http_400_quota_message_rate_limit_error_case_insensitive(self):
        transport = FakeTransport(responses=[
            FakeResponse(status_code=400, json_dict=_error_payload(400, "DAILY QUOTA LIMIT REACHED")),
        ])
        with pytest.raises(RateLimitError) as exc_info:
            _provider(transport).fetch_ohlcv(_provider_instrument(), Timeframe("1d"))
        _assert_redacted(exc_info.value)

    def test_http_400_other_invalid_response_error(self):
        transport = FakeTransport(responses=[
            FakeResponse(status_code=400, json_dict=_error_payload(400, "Invalid parameters")),
        ])
        with pytest.raises(InvalidResponseError) as exc_info:
            _provider(transport).fetch_ohlcv(_provider_instrument(), Timeframe("1d"))
        _assert_redacted(exc_info.value)

    def test_http_404_instrument_not_found(self):
        transport = FakeTransport(responses=[
            FakeResponse(status_code=404, json_dict=_error_payload(404, "symbol not found")),
        ])
        with pytest.raises(InstrumentNotFoundError) as exc_info:
            _provider(transport).fetch_ohlcv(_provider_instrument(), Timeframe("1d"))
        _assert_redacted(exc_info.value)

    def test_error_body_code_on_http_200_instrument_not_found(self):
        """Twelve Data reports API-level errors as HTTP 200 with an error body."""
        transport = FakeTransport(responses=[
            FakeResponse(status_code=200, json_dict=_error_payload(404, "symbol not found")),
        ])
        with pytest.raises(InstrumentNotFoundError) as exc_info:
            _provider(transport).fetch_ohlcv(_provider_instrument(), Timeframe("1d"))
        _assert_redacted(exc_info.value)

    def test_error_body_code_on_http_200_mapped(self):
        """HTTP-200 error bodies map with the same rules, 403 included."""
        for code, error_type in [
            (429, RateLimitError),
            (403, ProviderUnavailableError),
        ]:
            transport = FakeTransport(responses=[
                FakeResponse(status_code=200, json_dict=_error_payload(code, "error")),
            ])
            with pytest.raises(error_type) as exc_info:
                _provider(transport).fetch_ohlcv(
                    _provider_instrument(), Timeframe("1d"))
            _assert_redacted(exc_info.value)

    def test_http_500_provider_unavailable(self):
        transport = FakeTransport(responses=[
            FakeResponse(status_code=500, json_dict=_error_payload(500, "server error")),
        ])
        with pytest.raises(ProviderUnavailableError) as exc_info:
            _provider(transport).fetch_ohlcv(_provider_instrument(), Timeframe("1d"))
        _assert_redacted(exc_info.value)

    def test_transport_exception_network_error(self):
        error = requests.exceptions.ConnectionError("connection refused")
        transport = FakeTransport(side_effect=error)
        with pytest.raises(NetworkError) as exc_info:
            _provider(transport).fetch_ohlcv(_provider_instrument(), Timeframe("1d"))
        assert exc_info.value.__cause__ is error
        _assert_redacted(exc_info.value)

    def test_timeout_network_error(self):
        error = requests.exceptions.Timeout("timed out")
        transport = FakeTransport(side_effect=error)
        with pytest.raises(NetworkError) as exc_info:
            _provider(transport).fetch_ohlcv(_provider_instrument(), Timeframe("1d"))
        assert exc_info.value.__cause__ is error
        _assert_redacted(exc_info.value)

    def test_http_error_body_chained_from_http_error(self):
        """Non-200 status errors are chained from the requests HTTPError."""
        transport = FakeTransport(responses=[
            FakeResponse(status_code=429, json_dict={"status": "error", "message": "rate limit"}),
        ])
        with pytest.raises(RateLimitError) as exc_info:
            _provider(transport).fetch_ohlcv(_provider_instrument(), Timeframe("1d"))
        assert isinstance(exc_info.value.__cause__, requests.exceptions.HTTPError)


# ===================================================================
# search_instruments
# ===================================================================


def _search_payload(rows):
    return {"status": "ok", "data": rows}


def _search_row(symbol="THYAO", instrument_type="Common Stock", exchange="XIST",
                mic_code="XIST", instrument_name=None):
    return {
        "symbol": symbol,
        "instrument_name": instrument_name or f"{symbol} Name",
        "exchange": exchange,
        "mic_code": mic_code,
        "exchange_timezone": "Europe/Istanbul",
        "instrument_type": instrument_type,
        "country": "TR",
        "currency": "TRY",
    }


class TestSearchInstruments:
    def test_filters_common_stock_only(self):
        payload = _search_payload([
            _search_row("THYAO"),
            _search_row("SPY", instrument_type="ETF", mic_code="XNAS", exchange="NASDAQ"),
            _search_row("TATA", instrument_type="American Depositary Receipt",
                         mic_code="XNYS", exchange="NYSE"),
        ])
        transport = FakeTransport(responses=[FakeResponse(json_dict=payload)])
        results = _provider(transport).search_instruments("THYAO")
        assert len(results) == 1
        assert results[0].instrument.canonical_id == "EQUITY:XIST:THYAO"

    @pytest.mark.parametrize(
        "conflict_exchange,aliases,expected_venue,expected_venue_id",
        [
            ("NYSE", ["XIST", "BIST"], "XIST", "BIST"),
            ("NYSE", ["XNAS", "XNGS", "XNCM", "XNMS", "NASDAQ"], "XNAS", "NASDAQ"),
            ("NASDAQ", ["XNYS", "NYSE"], "XNYS", "NYSE"),
        ],
    )
    def test_search_venue_alias_normalization(
        self, conflict_exchange, aliases, expected_venue, expected_venue_id
    ):
        """Every venue alias canonicalizes to the MIC table.

        ``mic_code`` is authoritative — a conflicting ``exchange`` display
        name is ignored — and the display name is consulted only when
        ``mic_code`` is absent.  The required examples are covered here:
        AAPL with ``mic_code="XNGS"`` -> XNAS, and THYAO with
        ``exchange="XIST"`` (no ``mic_code``) -> XIST.
        """
        rows = []
        expected: dict[str, str] = {}
        for i, alias in enumerate(aliases):
            mic_symbol = f"S{2 * i}A"
            fb_symbol = f"S{2 * i}B"
            rows.append(_search_row(
                symbol=mic_symbol, mic_code=alias, exchange=conflict_exchange))
            rows.append(_search_row(
                symbol=fb_symbol, mic_code=None, exchange=alias))
            expected[mic_symbol] = expected_venue
            expected[fb_symbol] = expected_venue
        if "XNGS" in aliases:
            rows.append(_search_row(
                symbol="AAPL", mic_code="XNGS", exchange=conflict_exchange))
            expected["AAPL"] = expected_venue
        if "XIST" in aliases:
            rows.append(_search_row(
                symbol="THYAO", mic_code=None, exchange="XIST"))
            expected["THYAO"] = expected_venue
        transport = FakeTransport(responses=[
            FakeResponse(json_dict=_search_payload(rows)),
        ])
        results = _provider(transport).search_instruments("T")
        found = {r.instrument.symbol: r.instrument.venue for r in results}
        assert found == expected
        assert {r.provider_instrument.provider_venue_id for r in results} == {
            expected_venue_id
        }

    def test_search_unsupported_venue_skipped(self):
        """Venues outside the table (unsupported MIC or display name) are
        skipped — never guessed at.  ``mic_code`` remains authoritative:
        an unsupported MIC is skipped even when the display name maps."""
        for mic_code, exchange in [
            ("XLON", "NASDAQ"),  # unsupported MIC, mappable display name
            (None, "Brussels"),  # unsupported display name
            ("XTSE", "Toronto"),  # both unsupported
        ]:
            payload = _search_payload([
                _search_row(symbol="NOPE", mic_code=mic_code, exchange=exchange),
            ])
            transport = FakeTransport(responses=[FakeResponse(json_dict=payload)])
            assert _provider(transport).search_instruments("NOPE") == []

    def test_missing_instrument_type_skipped(self):
        row = _search_row("THYAO")
        del row["instrument_type"]
        payload = _search_payload([row])
        transport = FakeTransport(responses=[FakeResponse(json_dict=payload)])
        assert _provider(transport).search_instruments("THYAO") == []

    def test_missing_symbol_skipped(self):
        payload = _search_payload([_search_row(symbol=None)])
        transport = FakeTransport(responses=[FakeResponse(json_dict=payload)])
        assert _provider(transport).search_instruments("THYAO") == []

    def test_unrepresentable_symbol_skipped(self):
        """Symbols the canonical identity cannot express (e.g. dots) are
        skipped rather than guessed at."""
        payload = _search_payload([
            _search_row("BRK.B", exchange="NYSE", mic_code="XNYS"),
        ])
        transport = FakeTransport(responses=[FakeResponse(json_dict=payload)])
        assert _provider(transport).search_instruments("BRK") == []

    def test_display_name_falls_back_to_symbol(self):
        row = _search_row("THYAO")
        del row["instrument_name"]
        payload = _search_payload([row])
        transport = FakeTransport(responses=[FakeResponse(json_dict=payload)])
        results = _provider(transport).search_instruments("THYAO")
        assert results[0].display_name == "THYAO"

    def test_deterministic_ordering(self):
        payload = _search_payload([
            _search_row("ZZZ"),
            _search_row("AAA"),
            _search_row("MMM"),
        ])
        transport = FakeTransport(responses=[FakeResponse(json_dict=payload)])
        results = _provider(transport).search_instruments("THYAO")
        assert [r.instrument.symbol for r in results] == ["AAA", "MMM", "ZZZ"]

    def test_deduplicated_by_canonical_id(self):
        payload = _search_payload([
            _search_row("THYAO", instrument_name="First"),
            _search_row("THYAO", instrument_name="Second"),
        ])
        transport = FakeTransport(responses=[FakeResponse(json_dict=payload)])
        results = _provider(transport).search_instruments("THYAO")
        assert len(results) == 1

    def test_limit_truncated_after_filtering(self):
        payload = _search_payload([
            _search_row("AAA"),
            _search_row("BBB"),
            _search_row("CCC"),
            _search_row("DDD"),
        ])
        transport = FakeTransport(responses=[FakeResponse(json_dict=payload)])
        results = _provider(transport).search_instruments("THYAO", limit=2)
        assert [r.instrument.symbol for r in results] == ["AAA", "BBB"]

    def test_limit_none_uses_api_default_30(self):
        payload = _search_payload([_search_row("THYAO")])
        transport = FakeTransport(responses=[FakeResponse(json_dict=payload)])
        _provider(transport).search_instruments("THYAO")
        assert transport.calls[0]["params"]["outputsize"] == 30

    def test_limit_clamped_above_120(self):
        payload = _search_payload([_search_row("THYAO")])
        transport = FakeTransport(responses=[FakeResponse(json_dict=payload)])
        _provider(transport).search_instruments("THYAO", limit=500)
        assert transport.calls[0]["params"]["outputsize"] == _MAX_SEARCH_OUTPUTSIZE

    def test_invalid_limit_rejected(self):
        payload = _search_payload([_search_row("THYAO")])
        transport = FakeTransport(responses=[FakeResponse(json_dict=payload)])
        provider = _provider(transport)
        for bad in [0, -1, True, 2.5]:
            with pytest.raises(ValueError, match="limit"):
                provider.search_instruments("THYAO", limit=bad)  # type: ignore[arg-type]
        assert transport.calls == []

    def test_non_equity_asset_class_rejected(self):
        transport = FakeTransport(responses=[FakeResponse(json_dict=_search_payload([]))])
        provider = _provider(transport)
        for ac in [AssetClass.CRYPTO, AssetClass.ETF, AssetClass.INDEX]:
            with pytest.raises(ValueError, match="EQUITY"):
                provider.search_instruments("THYAO", asset_class=ac)
        assert transport.calls == []

    def test_equity_asset_class_accepted(self):
        payload = _search_payload([_search_row("THYAO")])
        transport = FakeTransport(responses=[FakeResponse(json_dict=payload)])
        results = _provider(transport).search_instruments(
            "THYAO", asset_class=AssetClass.EQUITY)
        assert len(results) == 1

    def test_url_is_symbol_search_endpoint(self):
        payload = _search_payload([_search_row("THYAO")])
        transport = FakeTransport(responses=[FakeResponse(json_dict=payload)])
        _provider(transport).search_instruments("THYAO")
        call = transport.calls[0]
        _assert_authorized(call)
        assert call["url"] == "https://api.twelvedata.com/symbol_search"

    def test_empty_data_returns_empty_list(self):
        payload = _search_payload([])
        transport = FakeTransport(responses=[FakeResponse(json_dict=payload)])
        assert _provider(transport).search_instruments("NOPE") == []

    def test_missing_data_key_rejected(self):
        payload = {"status": "ok"}
        transport = FakeTransport(responses=[FakeResponse(json_dict=payload)])
        with pytest.raises(InvalidResponseError):
            _provider(transport).search_instruments("THYAO")

    def test_transport_error_network_error(self):
        error = requests.exceptions.ConnectionError("boom")
        transport = FakeTransport(side_effect=error)
        with pytest.raises(NetworkError) as exc_info:
            _provider(transport).search_instruments("THYAO")
        assert exc_info.value.__cause__ is error
        _assert_redacted(exc_info.value)

    def test_api_error_body_mapped(self):
        payload = _error_payload(429, "rate limit reached")
        transport = FakeTransport(responses=[FakeResponse(json_dict=payload)])
        with pytest.raises(RateLimitError) as exc_info:
            _provider(transport).search_instruments("THYAO")
        _assert_redacted(exc_info.value)

    def test_result_type(self):
        payload = _search_payload([_search_row("THYAO")])
        transport = FakeTransport(responses=[FakeResponse(json_dict=payload)])
        results = _provider(transport).search_instruments("THYAO")
        assert isinstance(results[0], InstrumentSearchResult)
        assert results[0].provider_instrument.provider == "TWELVE_DATA"


# ===================================================================
# Credential redaction across every error path
# ===================================================================


class TestCredentialRedaction:
    """The injected API key must never surface in any exception message."""

    @pytest.mark.parametrize("status_code,json_dict", [
        (401, _error_payload(401, "Invalid API key")),
        (403, _error_payload(403, "no permission")),
        (429, _error_payload(429, "rate limit")),
        (400, _error_payload(400, "Insufficient credits")),
        (400, _error_payload(400, "bad params")),
        (404, _error_payload(404, "not found")),
        (500, _error_payload(500, "server error")),
        (200, _error_payload(401, "Invalid API key")),
        (200, {"status": "error", "code": 404, "message": "not found"}),
        (200, {"status": "ok", "values": []}),
    ])
    def test_fetch_error_messages_redacted(self, status_code, json_dict):
        transport = FakeTransport(
            responses=[FakeResponse(status_code=status_code, json_dict=json_dict)])
        provider = _provider(transport)
        with pytest.raises(Exception) as exc_info:
            provider.fetch_ohlcv(_provider_instrument(), Timeframe("1d"))
        _assert_redacted(exc_info.value)

    def test_fetch_error_messages_redacted_success(self):
        transport = FakeTransport(responses=[FakeResponse(json_dict=_ok_payload())])
        provider = _provider(transport)
        result = provider.fetch_ohlcv(_provider_instrument(), Timeframe("1d"))
        assert API_KEY not in str(result)

    def test_search_error_messages_redacted(self):
        transport = FakeTransport(responses=[
            FakeResponse(status_code=429, json_dict=_error_payload(429, "rate limit")),
        ])
        provider = _provider(transport)
        with pytest.raises(Exception) as exc_info:
            provider.search_instruments("THYAO")
        _assert_redacted(exc_info.value)


# ===================================================================
# No state mutation
# ===================================================================


class TestNoStateMutation:
    def test_trades_json_unchanged(self):
        """Fetching with the fake transport must never touch trades.json."""
        path = Path(__file__).resolve().parents[1] / "trades.json"
        before = path.read_bytes()
        transport = FakeTransport(responses=[
            FakeResponse(json_dict=_ok_payload()),
            FakeResponse(json_dict=_search_payload([_search_row("THYAO")])),
        ])
        provider = _provider(transport)
        provider.fetch_ohlcv(_provider_instrument(), Timeframe("1d"))
        provider.search_instruments("THYAO")
        after = path.read_bytes()
        assert before == after
