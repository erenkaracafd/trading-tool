"""Tests for Phase 2A3B — CcxtCryptoProvider.

Uses mocked ``DataFetcher``.  No network, no real ccxt.
"""

from __future__ import annotations

from datetime import datetime, timezone
from unittest.mock import MagicMock

import pandas as pd
import pytest

from trade_tool.instruments import (
    AdjustmentPolicy,
    AssetClass,
    Instrument,
    MarketType,
    ProviderInstrument,
    Timeframe,
)
from trade_tool.market_data.provider import (
    DataFreshness,
    InstrumentNotFoundError,
    InsufficientDataError,
    InvalidResponseError,
    MarketDataProvider,
    MarketDataResult,
    NetworkError,
    ProviderCapabilities,
    ProviderUnavailableError,
)
from trade_tool.market_data.providers.ccxt_crypto import (
    CcxtCryptoProvider,
    DataFetcher,
    _translate_datafetcher_error,
)

# ===================================================================
# Helpers
# ===================================================================

UTC = timezone.utc


def _sample_crypto(**kw):
    """Build a Binance SPOT crypto Instrument."""
    defaults = dict(
        venue="BINANCE", symbol="BTC",
        base_currency="BTC", quote_currency="USDT",
        market_type=MarketType.SPOT,
    )
    defaults.update(kw)
    return Instrument.crypto(**defaults)


def _equity_instrument(venue="XIST", symbol="THYAO"):
    return Instrument.equity(venue=venue, symbol=symbol)


def _valid_ohlcv_df(n=10):
    """Valid UTC-indexed OHLCV DataFrame."""
    idx = pd.date_range("2024-01-01", periods=n, freq="1h", tz="UTC")
    return pd.DataFrame(
        {"open": [100.0] * n, "high": [101.0] * n,
         "low": [99.0] * n, "close": [100.5] * n,
         "volume": [5000.0] * n},
        index=idx,
    )


def _pi(instrument=None, provider="CCXT_BINANCE",
        symbol="BTC/USDT", venue_id="binance"):
    return ProviderInstrument(
        instrument=instrument or _sample_crypto(),
        provider=provider,
        provider_symbol=symbol,
        provider_venue_id=venue_id,
    )


def _mock_fetcher(return_df=None, side_effect=None):
    """Create a MagicMock DataFetcher with controllable fetch_ohlcv."""
    fetcher = MagicMock(spec=DataFetcher)
    if side_effect is not None:
        fetcher.fetch_ohlcv.side_effect = side_effect
    else:
        fetcher.fetch_ohlcv.return_value = return_df or _valid_ohlcv_df()
    return fetcher


# ===================================================================
# Construction
# ===================================================================


class TestConstruction:
    def test_injected_fetcher_reused(self):
        fetcher = _mock_fetcher()
        provider = CcxtCryptoProvider(fetcher=fetcher)
        assert provider._fetcher is fetcher

    def test_default_constructor_creates_datafetcher(self):
        provider = CcxtCryptoProvider()
        assert isinstance(provider._fetcher, DataFetcher)
        # Exchange ID should be "binance"
        assert provider._fetcher.exchange.id == "binance"


# ===================================================================
# provider_id
# ===================================================================


class TestProviderId:
    def test_exact_value(self):
        provider = CcxtCryptoProvider(fetcher=_mock_fetcher())
        assert provider.provider_id == "CCXT_BINANCE"


# ===================================================================
# capabilities
# ===================================================================


class TestCapabilities:
    @pytest.fixture
    def caps(self):
        return CcxtCryptoProvider(fetcher=_mock_fetcher()).capabilities

    def test_provider(self, caps):
        assert caps.provider == "CCXT_BINANCE"

    def test_crypto_only(self, caps):
        assert caps.asset_classes == frozenset({AssetClass.CRYPTO})

    def test_exact_four_timeframes(self, caps):
        assert caps.supported_timeframes == frozenset({
            Timeframe("15m"), Timeframe("1h"),
            Timeframe("4h"), Timeframe("1d"),
        })

    def test_search_false(self, caps):
        assert caps.supports_search is False

    def test_intraday_true(self, caps):
        assert caps.supports_intraday is True

    def test_adjusted_false(self, caps):
        assert caps.supports_adjusted_ohlcv is False

    def test_streaming_false(self, caps):
        assert caps.supports_streaming is False

    def test_frozen(self, caps):
        with pytest.raises(Exception):
            caps.supports_search = True  # type: ignore[misc]

    def test_immutable_field_types(self, caps):
        """Ensure fields are the right types."""
        assert caps.max_lookback_candles is None
        assert caps.rate_limit_requests_per_second is None
        assert caps.max_instruments_per_request is None

    def test_shared_across_instances(self):
        """Capabilities is a module-level constant — same object."""
        caps1 = CcxtCryptoProvider(fetcher=_mock_fetcher()).capabilities
        caps2 = CcxtCryptoProvider(fetcher=_mock_fetcher()).capabilities
        assert caps1 is caps2


# ===================================================================
# Protocol check
# ===================================================================


class TestProtocol:
    def test_isinstance_market_data_provider(self):
        provider = CcxtCryptoProvider(fetcher=_mock_fetcher())
        assert isinstance(provider, MarketDataProvider)


# ===================================================================
# search_instruments
# ===================================================================


class TestSearchInstruments:
    def test_raises_not_implemented_error(self):
        provider = CcxtCryptoProvider(fetcher=_mock_fetcher())
        with pytest.raises(NotImplementedError, match="search"):
            provider.search_instruments("BTC")

    def test_message_mentions_supports_search(self):
        provider = CcxtCryptoProvider(fetcher=_mock_fetcher())
        with pytest.raises(NotImplementedError, match="supports_search"):
            provider.search_instruments("BTC")


# ===================================================================
# resolve_instrument
# ===================================================================


class TestResolveInstrument:
    @pytest.fixture
    def provider(self):
        return CcxtCryptoProvider(fetcher=_mock_fetcher())

    def test_valid_binance_spot_crypto(self, provider):
        inst = _sample_crypto()
        result = provider.resolve_instrument(inst)
        assert result is not None
        assert result.provider_symbol == "BTC/USDT"

    def test_provider_symbol_exact_format(self, provider):
        inst = _sample_crypto(base_currency="ETH", quote_currency="USDT",
                              symbol="ETH")
        result = provider.resolve_instrument(inst)
        assert result.provider_symbol == "ETH/USDT"

    def test_provider_venue_id_exact(self, provider):
        inst = _sample_crypto()
        result = provider.resolve_instrument(inst)
        assert result.provider_venue_id == "binance"

    def test_provider_field_matches_provider_id(self, provider):
        inst = _sample_crypto()
        result = provider.resolve_instrument(inst)
        assert result.provider == "CCXT_BINANCE"

    def test_instrument_preserved(self, provider):
        inst = _sample_crypto()
        result = provider.resolve_instrument(inst)
        assert result.instrument == inst

    def test_is_delisted_default_false(self, provider):
        inst = _sample_crypto()
        result = provider.resolve_instrument(inst)
        assert result.is_delisted is False

    def test_equity_returns_none(self, provider):
        inst = _equity_instrument()
        assert provider.resolve_instrument(inst) is None

    def test_etf_returns_none(self, provider):
        inst = Instrument.etf(venue="ARCX", symbol="SPY")
        assert provider.resolve_instrument(inst) is None

    def test_index_returns_none(self, provider):
        inst = Instrument.index(venue="XIST", symbol="XU100")
        assert provider.resolve_instrument(inst) is None

    def test_non_binance_crypto_returns_none(self, provider):
        inst = _sample_crypto(venue="OTHER")
        assert provider.resolve_instrument(inst) is None

    def test_binance_perpetual_returns_none(self, provider):
        inst = Instrument.crypto(
            venue="BINANCE", symbol="BTC",
            base_currency="BTC", quote_currency="USDT",
            market_type=MarketType.PERPETUAL,
        )
        assert provider.resolve_instrument(inst) is None

    def test_no_datafetcher_method_called(self):
        """resolve_instrument must not call any DataFetcher method."""
        fetcher = _mock_fetcher()
        provider = CcxtCryptoProvider(fetcher=fetcher)
        provider.resolve_instrument(_sample_crypto())
        fetcher.fetch_ohlcv.assert_not_called()


# ===================================================================
# supported_timeframes
# ===================================================================


class TestSupportedTimeframes:
    @pytest.fixture
    def provider(self):
        return CcxtCryptoProvider(fetcher=_mock_fetcher())

    def test_valid_pi_returns_frozenset(self, provider):
        pi = _pi()
        result = provider.supported_timeframes(pi)
        assert isinstance(result, frozenset)
        assert Timeframe("1h") in result

    def test_exact_four_timeframes(self, provider):
        pi = _pi()
        result = provider.supported_timeframes(pi)
        assert result == frozenset({
            Timeframe("15m"), Timeframe("1h"),
            Timeframe("4h"), Timeframe("1d"),
        })

    def test_foreign_provider_pi_rejected(self, provider):
        pi = _pi(provider="OTHER_PROVIDER")
        with pytest.raises(InvalidResponseError, match="OTHER_PROVIDER"):
            provider.supported_timeframes(pi)

    def test_unsupported_instrument_pi_rejected(self, provider):
        inst = _equity_instrument()
        pi = _pi(instrument=inst, symbol="THYAO")
        with pytest.raises(InvalidResponseError):
            provider.supported_timeframes(pi)

    def test_perpetual_pi_rejected(self, provider):
        inst = Instrument.crypto(
            venue="BINANCE", symbol="BTC",
            base_currency="BTC", quote_currency="USDT",
            market_type=MarketType.PERPETUAL,
        )
        pi = _pi(instrument=inst)
        with pytest.raises(InvalidResponseError):
            provider.supported_timeframes(pi)


# ===================================================================
# fetch_ohlcv — success
# ===================================================================


class TestFetchOhlcvSuccess:
    @pytest.fixture
    def fetcher(self):
        return _mock_fetcher()

    @pytest.fixture
    def provider(self, fetcher):
        return CcxtCryptoProvider(fetcher=fetcher)

    def test_exact_provider_symbol_passed(self, provider, fetcher):
        inst = _sample_crypto()
        pi = _pi(instrument=inst, symbol="BTC/USDT")
        provider.fetch_ohlcv(pi, Timeframe("1h"))
        fetcher.fetch_ohlcv.assert_called_once()
        call_symbol = fetcher.fetch_ohlcv.call_args[0][0]
        assert call_symbol == "BTC/USDT"

    def test_timeframe_value_passed(self, provider, fetcher):
        pi = _pi()
        provider.fetch_ohlcv(pi, Timeframe("4h"))
        call_tf = fetcher.fetch_ohlcv.call_args[0][1]
        assert call_tf == "4h"

    def test_limit_passed(self, provider, fetcher):
        pi = _pi()
        provider.fetch_ohlcv(pi, Timeframe("1h"), limit=123)
        # limit passed as 3rd positional arg
        call_limit = fetcher.fetch_ohlcv.call_args[0][2]
        assert call_limit == 123

    def test_default_limit(self, provider, fetcher):
        pi = _pi()
        provider.fetch_ohlcv(pi, Timeframe("1h"))
        call_limit = fetcher.fetch_ohlcv.call_args[0][2]
        assert call_limit == 300

    def test_result_instrument_preserved(self, provider):
        inst = _sample_crypto()
        pi = _pi(instrument=inst)
        result = provider.fetch_ohlcv(pi, Timeframe("1h"))
        assert result.instrument == inst

    def test_result_timeframe_preserved(self, provider):
        pi = _pi()
        tf = Timeframe("4h")
        result = provider.fetch_ohlcv(pi, tf)
        assert result.timeframe == tf

    def test_source_exact(self, provider):
        pi = _pi()
        result = provider.fetch_ohlcv(pi, Timeframe("1h"))
        assert result.source == "CCXT_BINANCE"

    def test_adjustment_raw(self, provider):
        pi = _pi()
        result = provider.fetch_ohlcv(pi, Timeframe("1h"))
        assert result.adjustment == AdjustmentPolicy.RAW

    def test_has_gaps_raw_default(self, provider):
        """``has_gaps`` is the raw dataclass default, not a provider guess.

        Gap detection is session-aware and owned by ``MarketDataService``;
        direct provider output must not be treated as session-aware metadata.
        """
        pi = _pi()
        result = provider.fetch_ohlcv(pi, Timeframe("1h"))
        assert result.has_gaps is False

    def test_completion_and_freshness_raw_defaults(self, provider):
        """Completion and freshness are raw dataclass defaults until
        ``MarketDataService`` validates and enriches the result.

        Guards against reintroducing provider-side timing guesses: the
        adapter supplies only OHLCV, identity, source, timestamps, and
        adjustment — never timing metadata.
        """
        pi = _pi()
        result = provider.fetch_ohlcv(pi, Timeframe("1h"))
        assert result.last_candle_complete is True
        assert result.freshness == DataFreshness.UNKNOWN

    def test_dataframe_preserved_exact(self, provider, fetcher):
        """The DataFrame object returned by DataFetcher is used as-is."""
        df = _valid_ohlcv_df(5)
        fetcher.fetch_ohlcv.return_value = df
        pi = _pi()
        result = provider.fetch_ohlcv(pi, Timeframe("1h"))
        assert result.candles is df

    def test_requested_at_is_utc(self, provider):
        pi = _pi()
        result = provider.fetch_ohlcv(pi, Timeframe("1h"))
        assert result.requested_at.tzinfo is not None
        assert result.requested_at.utcoffset() is not None

    def test_received_at_is_utc(self, provider):
        pi = _pi()
        result = provider.fetch_ohlcv(pi, Timeframe("1h"))
        assert result.received_at.tzinfo is not None
        assert result.received_at.utcoffset() is not None

    def test_requested_at_before_or_equal_received_at(self, provider):
        pi = _pi()
        result = provider.fetch_ohlcv(pi, Timeframe("1h"))
        assert result.requested_at <= result.received_at

    def test_last_candle_time_matches_dataframe(self, provider, fetcher):
        df = _valid_ohlcv_df(10)
        fetcher.fetch_ohlcv.return_value = df
        pi = _pi()
        result = provider.fetch_ohlcv(pi, Timeframe("1h"))
        assert result.last_candle_time == df.index[-1].to_pydatetime()


# ===================================================================
# fetch_ohlcv — adjustment rejection
# ===================================================================


class TestFetchOhlcvAdjustment:
    def test_split_adjusted_raises(self):
        provider = CcxtCryptoProvider(fetcher=_mock_fetcher())
        pi = _pi()
        with pytest.raises(NotImplementedError, match="RAW"):
            provider.fetch_ohlcv(pi, Timeframe("1h"),
                               adjustment=AdjustmentPolicy.SPLIT_ADJUSTED)

    def test_total_return_raises(self):
        provider = CcxtCryptoProvider(fetcher=_mock_fetcher())
        pi = _pi()
        with pytest.raises(NotImplementedError, match="RAW"):
            provider.fetch_ohlcv(pi, Timeframe("1h"),
                               adjustment=AdjustmentPolicy.TOTAL_RETURN)

    def test_datafetcher_not_called_on_bad_adjustment(self):
        fetcher = _mock_fetcher()
        provider = CcxtCryptoProvider(fetcher=fetcher)
        pi = _pi()
        with pytest.raises(NotImplementedError):
            provider.fetch_ohlcv(pi, Timeframe("1h"),
                               adjustment=AdjustmentPolicy.SPLIT_ADJUSTED)
        fetcher.fetch_ohlcv.assert_not_called()


# ===================================================================
# Error translation
# ===================================================================


class TestErrorTranslation:
    """Characterise every RuntimeError → MarketDataError mapping."""

    def test_unknown_trading_pair(self):
        e = RuntimeError("Unknown trading pair 'BTC/USDT' on binance.")
        translated = _translate_datafetcher_error(e)
        assert isinstance(translated, InstrumentNotFoundError)

    def test_network_error(self):
        e = RuntimeError("Network error while contacting binance: timeout")
        translated = _translate_datafetcher_error(e)
        assert isinstance(translated, NetworkError)

    def test_exchange_error(self):
        e = RuntimeError("Exchange error from binance: overloaded")
        translated = _translate_datafetcher_error(e)
        assert isinstance(translated, ProviderUnavailableError)

    def test_no_ohlcv_data(self):
        e = RuntimeError(
            "No OHLCV data returned for BTC/USDT @ 1h.")
        translated = _translate_datafetcher_error(e)
        assert isinstance(translated, InsufficientDataError)

    def test_too_few_candles(self):
        e = RuntimeError(
            "Too few candles returned for BTC/USDT @ 1h to evaluate signals.")
        translated = _translate_datafetcher_error(e)
        assert isinstance(translated, InsufficientDataError)

    def test_unexpected_error(self):
        e = RuntimeError("Unexpected error fetching OHLCV data: disk full")
        translated = _translate_datafetcher_error(e)
        assert isinstance(translated, InvalidResponseError)

    def test_unknown_runtime_error_fallback(self):
        e = RuntimeError("some completely new error pattern")
        translated = _translate_datafetcher_error(e)
        assert isinstance(translated, InvalidResponseError)

    def test_exception_chaining_in_fetch(self):
        """Exception from fetch_ohlcv has original RuntimeError as __cause__."""
        e = RuntimeError("Network error while contacting binance: timeout")
        fetcher = _mock_fetcher(side_effect=e)
        provider = CcxtCryptoProvider(fetcher=fetcher)
        pi = _pi()
        with pytest.raises(NetworkError) as exc_info:
            provider.fetch_ohlcv(pi, Timeframe("1h"))
        assert exc_info.value.__cause__ is e


# ===================================================================
# fetch_ohlcv — input validation
# ===================================================================


class TestFetchOhlcvInputValidation:
    @pytest.fixture
    def provider(self):
        return CcxtCryptoProvider(fetcher=_mock_fetcher())

    def test_foreign_provider_instrument_rejected(self, provider):
        pi = _pi(provider="OTHER")
        with pytest.raises(InvalidResponseError, match="OTHER"):
            provider.fetch_ohlcv(pi, Timeframe("1h"))

    def test_wrong_asset_class_rejected(self, provider):
        inst = _equity_instrument()
        pi = _pi(instrument=inst, symbol="THYAO")
        with pytest.raises(InvalidResponseError):
            provider.fetch_ohlcv(pi, Timeframe("1h"))

    def test_wrong_venue_rejected(self, provider):
        inst = _sample_crypto(venue="KRAKEN")
        pi = _pi(instrument=inst, symbol="BTC/USDT")
        with pytest.raises(InvalidResponseError):
            provider.fetch_ohlcv(pi, Timeframe("1h"))

    def test_perpetual_rejected(self, provider):
        inst = Instrument.crypto(
            venue="BINANCE", symbol="BTC",
            base_currency="BTC", quote_currency="USDT",
            market_type=MarketType.PERPETUAL,
        )
        pi = _pi(instrument=inst)
        with pytest.raises(InvalidResponseError):
            provider.fetch_ohlcv(pi, Timeframe("1h"))

    def test_non_provider_instrument_rejected(self, provider):
        with pytest.raises(TypeError, match="ProviderInstrument"):
            provider.fetch_ohlcv("not-a-pi", Timeframe("1h"))  # type: ignore[arg-type]

    def test_non_timeframe_rejected(self, provider):
        pi = _pi()
        with pytest.raises(TypeError, match="Timeframe"):
            provider.fetch_ohlcv(pi, "1h")  # type: ignore[arg-type]

    def test_invalid_limit_rejected(self, provider):
        pi = _pi()
        for bad in [0, -1, -5]:
            with pytest.raises(ValueError, match="limit"):
                provider.fetch_ohlcv(pi, Timeframe("1h"), limit=bad)

    def test_bool_limit_rejected(self, provider):
        pi = _pi()
        for bad in [True, False]:
            with pytest.raises(ValueError, match="limit"):
                provider.fetch_ohlcv(pi, Timeframe("1h"), limit=bad)  # type: ignore[arg-type]

    def test_non_adjustment_policy_rejected(self, provider):
        pi = _pi()
        with pytest.raises(TypeError, match="AdjustmentPolicy"):
            provider.fetch_ohlcv(pi, Timeframe("1h"), adjustment="RAW")  # type: ignore[arg-type]
