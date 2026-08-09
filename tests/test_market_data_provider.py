"""Characterisation tests for market-data provider contract — capabilities,
MarketDataResult, Protocol, and error hierarchy.

All offline.  No provider implementations needed.
"""

from __future__ import annotations

from datetime import datetime, timezone

import pandas as pd
import pytest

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
    InsufficientDataError,
    InstrumentNotFoundError,
    InvalidResponseError,
    MarketDataError,
    MarketDataProvider,
    MarketDataResult,
    NetworkError,
    ProviderCapabilities,
    ProviderUnavailableError,
    RateLimitError,
    UnsupportedTimeframeError,
    _is_utc_datetime,
    _is_utc_datetimeindex,
)

# ===================================================================
# Helpers
# ===================================================================

UTC = timezone.utc


def _utc_dt(*args, **kw):
    return datetime(*args, **kw, tzinfo=UTC)


def _sample_instrument():
    return Instrument.crypto(
        venue="BINANCE", symbol="BTC",
        base_currency="BTC", quote_currency="USDT",
        market_type=MarketType.SPOT,
    )


def _sample_provider_instrument():
    return ProviderInstrument(
        instrument=_sample_instrument(),
        provider="TEST_PROVIDER",
        provider_symbol="BTC/USDT",
        provider_venue_id="binance",
    )


def _valid_ohlcv_df(n=10):
    """Build a valid UTC-indexed OHLCV DataFrame."""
    idx = pd.date_range("2024-01-01", periods=n, freq="1h", tz="UTC")
    return pd.DataFrame(
        {"open": [100.0] * n, "high": [101.0] * n,
         "low": [99.0] * n, "close": [100.5] * n,
         "volume": [5000.0] * n},
        index=idx,
    )


# ===================================================================
# ProviderCapabilities
# ===================================================================


class TestProviderCapabilities:
    def test_valid_construction(self):
        caps = ProviderCapabilities(
            provider="TEST",
            asset_classes=frozenset({AssetClass.CRYPTO}),
            supported_timeframes=frozenset({Timeframe("1h")}),
            supports_search=True,
        )
        assert caps.provider == "TEST"
        assert caps.supports_search is True
        assert caps.supports_streaming is False

    def test_frozen_immutability(self):
        caps = ProviderCapabilities(
            provider="TEST",
            asset_classes=frozenset({AssetClass.CRYPTO}),
        )
        with pytest.raises(Exception):
            caps.provider = "OTHER"  # type: ignore[misc]

    def test_defaults(self):
        caps = ProviderCapabilities(
            provider="T", asset_classes=frozenset({AssetClass.CRYPTO}),
        )
        assert caps.supported_timeframes == frozenset()
        assert caps.supports_intraday is False
        assert caps.max_lookback_candles is None


# ===================================================================
# MarketDataResult — success
# ===================================================================


class TestMarketDataResultSuccess:
    def test_valid_result(self):
        inst = _sample_instrument()
        df = _valid_ohlcv_df()
        now = _utc_dt(2024, 1, 1, 12)
        result = MarketDataResult(
            instrument=inst,
            timeframe=Timeframe("1h"),
            candles=df,
            source="TEST",
            requested_at=now,
            received_at=now,
            last_candle_time=df.index[-1].to_pydatetime(),
        )
        assert result.instrument == inst
        assert result.timeframe == Timeframe("1h")
        assert result.adjustment == AdjustmentPolicy.RAW
        assert not result.has_gaps
        assert result.last_candle_complete

    def test_extra_columns_allowed(self):
        df = _valid_ohlcv_df()
        df["extra"] = 1.0
        result = MarketDataResult(
            instrument=_sample_instrument(),
            timeframe=Timeframe("1h"), candles=df, source="T",
            requested_at=_utc_dt(2024, 1, 1, 12),
            received_at=_utc_dt(2024, 1, 1, 12),
            last_candle_time=df.index[-1].to_pydatetime(),
        )
        assert "extra" in result.candles.columns

    def test_adjustment_policy_stored(self):
        df = _valid_ohlcv_df()
        result = MarketDataResult(
            instrument=_sample_instrument(),
            timeframe=Timeframe("1h"), candles=df, source="T",
            requested_at=_utc_dt(2024, 1, 1, 12),
            received_at=_utc_dt(2024, 1, 1, 12),
            last_candle_time=df.index[-1].to_pydatetime(),
            adjustment=AdjustmentPolicy.SPLIT_ADJUSTED,
        )
        assert result.adjustment == AdjustmentPolicy.SPLIT_ADJUSTED


# ===================================================================
# MarketDataResult — failures
# ===================================================================


class TestMarketDataResultFailures:
    def _valid(self, **overrides):
        df = _valid_ohlcv_df()
        now = _utc_dt(2024, 1, 1, 12)
        kw = dict(
            instrument=_sample_instrument(),
            timeframe=Timeframe("1h"), candles=df, source="TEST",
            requested_at=now, received_at=now,
            last_candle_time=df.index[-1].to_pydatetime(),
        )
        kw.update(overrides)
        return MarketDataResult(**kw)

    def test_rejects_non_dataframe(self):
        with pytest.raises(TypeError):
            self._valid(candles=[1, 2, 3])  # type: ignore[arg-type]

    def test_rejects_missing_ohlcv_column(self):
        df = pd.DataFrame(
            {"open": [1.0], "high": [1.0], "low": [1.0], "close": [1.0]},
            index=pd.DatetimeIndex(
                [pd.Timestamp("2024-01-01", tz="UTC")]),
        )
        with pytest.raises(ValueError, match="volume"):
            self._valid(candles=df)

    def test_rejects_non_datetimeindex(self):
        df = pd.DataFrame(
            {"open": [1.0], "high": [1.0], "low": [1.0], "close": [1.0],
             "volume": [1.0]},
            index=[0],
        )
        with pytest.raises(ValueError):
            self._valid(candles=df)

    def test_rejects_naive_datetimeindex(self):
        df = pd.DataFrame(
            {"open": [1.0], "high": [1.0], "low": [1.0], "close": [1.0],
             "volume": [1.0]},
            index=pd.DatetimeIndex([pd.Timestamp("2024-01-01")]),
        )
        with pytest.raises(ValueError):
            self._valid(candles=df)

    def test_rejects_non_utc_datetimeindex(self):
        df = pd.DataFrame(
            {"open": [1.0], "high": [1.0], "low": [1.0], "close": [1.0],
             "volume": [1.0]},
            index=pd.date_range("2024-01-01", periods=1, freq="1h",
                                tz="America/New_York"),
        )
        with pytest.raises(ValueError):
            self._valid(candles=df)

    def test_rejects_unsorted_index(self):
        df = _valid_ohlcv_df(3)
        df = pd.concat([df.iloc[[2]], df.iloc[[0]], df.iloc[[1]]])
        with pytest.raises(ValueError, match="sorted"):
            self._valid(candles=df)

    def test_rejects_duplicate_timestamps(self):
        df = _valid_ohlcv_df(3)
        df = pd.concat([df, df.iloc[[0]]]).sort_index()
        with pytest.raises(ValueError, match="duplicate"):
            self._valid(candles=df)

    def test_rejects_empty_source(self):
        for bad in ["", "   "]:
            with pytest.raises(ValueError, match="source"):
                self._valid(source=bad)

    def test_rejects_naive_requested_at(self):
        with pytest.raises(ValueError):
            self._valid(requested_at=datetime(2024, 1, 1, 12))

    def test_rejects_naive_received_at(self):
        with pytest.raises(ValueError):
            self._valid(received_at=datetime(2024, 1, 1, 12))

    def test_rejects_naive_last_candle_time(self):
        with pytest.raises(ValueError):
            self._valid(last_candle_time=datetime(2024, 1, 1, 12))

    def test_rejects_wrong_adjustment_type(self):
        with pytest.raises(TypeError):
            self._valid(adjustment="RAW")  # type: ignore[arg-type]


# ===================================================================
# UTC helpers
# ===================================================================


class TestUtcHelpers:
    def test_utc_datetimeindex_accepted(self):
        idx = pd.date_range("2024-01-01", periods=5, freq="1h", tz="UTC")
        assert _is_utc_datetimeindex(idx)

    def test_naive_index_rejected(self):
        idx = pd.DatetimeIndex([pd.Timestamp("2024-01-01")])
        assert not _is_utc_datetimeindex(idx)

    def test_non_datetimeindex_rejected(self):
        assert not _is_utc_datetimeindex(pd.Index([0, 1, 2]))

    def test_utc_datetime_accepted(self):
        assert _is_utc_datetime(datetime(2024, 1, 1, tzinfo=UTC))

    def test_naive_datetime_rejected(self):
        assert not _is_utc_datetime(datetime(2024, 1, 1))


# ===================================================================
# Error hierarchy
# ===================================================================


class TestErrorHierarchy:
    @pytest.mark.parametrize("cls", [
        InstrumentNotFoundError,
        UnsupportedTimeframeError,
        AuthenticationError,
        RateLimitError,
        NetworkError,
        ProviderUnavailableError,
        InvalidResponseError,
        InsufficientDataError,
    ])
    def test_derives_from_market_data_error(self, cls):
        assert issubclass(cls, MarketDataError)

    def test_market_data_error_is_exception(self):
        assert issubclass(MarketDataError, Exception)


# ===================================================================
# Protocol structural check
# ===================================================================


class FakeProvider:
    """Minimal fake provider to verify the Protocol is implementable."""

    @property
    def provider_id(self) -> str:
        return "FAKE"

    @property
    def capabilities(self) -> ProviderCapabilities:
        return ProviderCapabilities(
            provider="FAKE",
            asset_classes=frozenset({AssetClass.CRYPTO}),
        )

    def search_instruments(self, query, asset_class=None):
        return []

    def resolve_instrument(self, instrument):
        return None

    def fetch_ohlcv(self, provider_instrument, timeframe, limit=300,
                    adjustment=AdjustmentPolicy.RAW):
        raise NotImplementedError

    def supported_timeframes(self, provider_instrument):
        return frozenset()


class TestProtocolShape:
    def test_fake_provider_is_market_data_provider(self):
        fp = FakeProvider()
        assert isinstance(fp, MarketDataProvider)

    def test_provider_id_property(self):
        assert FakeProvider().provider_id == "FAKE"

    def test_capabilities_property(self):
        caps = FakeProvider().capabilities
        assert isinstance(caps, ProviderCapabilities)


# ===================================================================
# UTC validation regression tests
# ===================================================================


class TestUtcDatetimeRejectsNonUtc:
    @pytest.mark.parametrize("tz", [
        pytest.param(__import__("zoneinfo").ZoneInfo("America/New_York"),
                     id="America/New_York"),
        pytest.param(__import__("zoneinfo").ZoneInfo("Europe/Istanbul"),
                     id="Europe/Istanbul"),
    ])
    def test_non_utc_aware_rejected(self, tz):
        """Non-UTC aware datetimes are rejected for all timestamp fields."""
        for field in ("requested_at", "received_at", "last_candle_time"):
            kw = {
                "instrument": _sample_instrument(),
                "timeframe": Timeframe("1h"),
                "candles": _valid_ohlcv_df(),
                "source": "TEST",
                "requested_at": _utc_dt(2024, 1, 1, 12),
                "received_at": _utc_dt(2024, 1, 1, 12),
                "last_candle_time": _valid_ohlcv_df().index[-1].to_pydatetime(),
            }
            kw[field] = datetime(2024, 1, 1, 12, tzinfo=tz)
            with pytest.raises(ValueError, match="must be timezone-aware UTC"):
                MarketDataResult(**kw)

    def test_utc_datetime_accepted(self):
        """timezone.utc is accepted."""
        result = MarketDataResult(
            instrument=_sample_instrument(),
            timeframe=Timeframe("1h"),
            candles=_valid_ohlcv_df(),
            source="T",
            requested_at=_utc_dt(2024, 1, 1, 12),
            received_at=_utc_dt(2024, 1, 1, 12),
            last_candle_time=_valid_ohlcv_df().index[-1].to_pydatetime(),
        )
        assert result.requested_at.tzinfo is not None

    def test_zoneinfo_utc_accepted(self):
        """ZoneInfo('UTC') is accepted."""
        import zoneinfo
        utc_tz = zoneinfo.ZoneInfo("UTC")
        result = MarketDataResult(
            instrument=_sample_instrument(),
            timeframe=Timeframe("1h"),
            candles=_valid_ohlcv_df(),
            source="T",
            requested_at=datetime(2024, 1, 1, 12, tzinfo=utc_tz),
            received_at=datetime(2024, 1, 1, 12, tzinfo=utc_tz),
            last_candle_time=_valid_ohlcv_df().index[-1].to_pydatetime(),
        )
        assert result.requested_at.tzinfo is not None


class TestUtcDatetimeIndexRejectsNonUtc:
    def test_utc_index_accepted(self):
        df = _valid_ohlcv_df()
        MarketDataResult(
            instrument=_sample_instrument(),
            timeframe=Timeframe("1h"), candles=df, source="T",
            requested_at=_utc_dt(2024, 1, 1, 12),
            received_at=_utc_dt(2024, 1, 1, 12),
            last_candle_time=df.index[-1].to_pydatetime(),
        )

    def test_america_new_york_index_rejected(self):
        df = pd.DataFrame(
            {"open": [1.0], "high": [1.0], "low": [1.0],
             "close": [1.0], "volume": [1.0]},
            index=pd.date_range("2024-01-01", periods=1, freq="1h",
                                tz="America/New_York"),
        )
        with pytest.raises(ValueError):
            MarketDataResult(
                instrument=_sample_instrument(),
                timeframe=Timeframe("1h"), candles=df, source="T",
                requested_at=_utc_dt(2024, 1, 1, 12),
                received_at=_utc_dt(2024, 1, 1, 12),
                last_candle_time=_utc_dt(2024, 1, 1, 12),
            )


# ===================================================================
# ProviderCapabilities validation
# ===================================================================


class TestProviderCapabilitiesValidation:
    def test_valid_minimal(self):
        caps = ProviderCapabilities(
            provider="TEST",
            asset_classes=frozenset({AssetClass.CRYPTO}),
        )
        assert caps.provider == "TEST"

    def test_empty_provider_rejected(self):
        for bad in ["", "   "]:
            with pytest.raises(ValueError, match="provider"):
                ProviderCapabilities(
                    provider=bad,
                    asset_classes=frozenset({AssetClass.CRYPTO}),
                )

    def test_empty_asset_classes_rejected(self):
        with pytest.raises(ValueError, match="asset_classes"):
            ProviderCapabilities(
                provider="T", asset_classes=frozenset(),
            )

    def test_non_frozenset_asset_classes_rejected(self):
        with pytest.raises(TypeError):
            ProviderCapabilities(
                provider="T",
                asset_classes={AssetClass.CRYPTO},  # type: ignore[arg-type]
            )

    def test_asset_classes_must_contain_enum(self):
        with pytest.raises(TypeError):
            ProviderCapabilities(
                provider="T",
                asset_classes=frozenset(["CRYPTO"]),  # type: ignore[arg-type]
            )

    def test_timeframes_must_contain_timeframe(self):
        with pytest.raises(TypeError):
            ProviderCapabilities(
                provider="T",
                asset_classes=frozenset({AssetClass.CRYPTO}),
                supported_timeframes=frozenset(["1h"]),  # type: ignore[arg-type]
            )

    def test_empty_timeframes_allowed(self):
        caps = ProviderCapabilities(
            provider="T",
            asset_classes=frozenset({AssetClass.CRYPTO}),
            supported_timeframes=frozenset(),
        )
        assert caps.supported_timeframes == frozenset()

    def test_bool_flags_must_be_bool(self):
        with pytest.raises(TypeError):
            ProviderCapabilities(
                provider="T",
                asset_classes=frozenset({AssetClass.CRYPTO}),
                supports_search=1,  # type: ignore[arg-type]
            )

    def test_max_lookback_bool_rejected(self):
        with pytest.raises(TypeError, match="max_lookback"):
            ProviderCapabilities(
                provider="T",
                asset_classes=frozenset({AssetClass.CRYPTO}),
                max_lookback_candles=True,  # type: ignore[arg-type]
            )

    def test_max_lookback_positive_required(self):
        with pytest.raises(ValueError, match="positive"):
            ProviderCapabilities(
                provider="T",
                asset_classes=frozenset({AssetClass.CRYPTO}),
                max_lookback_candles=0,
            )

    def test_rate_limit_bool_rejected(self):
        with pytest.raises(TypeError, match="rate_limit"):
            ProviderCapabilities(
                provider="T",
                asset_classes=frozenset({AssetClass.CRYPTO}),
                rate_limit_requests_per_second=True,  # type: ignore[arg-type]
            )

    def test_max_instruments_bool_rejected(self):
        with pytest.raises(TypeError, match="max_instruments"):
            ProviderCapabilities(
                provider="T",
                asset_classes=frozenset({AssetClass.CRYPTO}),
                max_instruments_per_request=True,  # type: ignore[arg-type]
            )


# ===================================================================
# DataFreshness — Phase 2A4A
# ===================================================================


class TestDataFreshnessEnum:
    """Characterize the DataFreshness enum."""

    def test_exact_members(self):
        from trade_tool.market_data.provider import DataFreshness
        members = set(DataFreshness)
        assert members == {
            DataFreshness.FRESH,
            DataFreshness.STALE,
            DataFreshness.UNKNOWN,
        }

    def test_no_forming_member(self):
        from trade_tool.market_data.provider import DataFreshness
        assert not hasattr(DataFreshness, "FORMING")
        # Enumerate names to be certain
        names = {m.name for m in DataFreshness}
        assert "FORMING" not in names


class TestMarketDataResultFreshness:
    """Characterize the freshness field on MarketDataResult."""

    def test_default_is_unknown(self):
        from trade_tool.market_data.provider import (
            DataFreshness,
            MarketDataResult,
        )
        df = _valid_ohlcv_df()
        now = _utc_dt(2024, 1, 1, 12)
        result = MarketDataResult(
            instrument=_sample_instrument(),
            timeframe=Timeframe("1h"),
            candles=df,
            source="T",
            requested_at=now,
            received_at=now,
            last_candle_time=df.index[-1].to_pydatetime(),
        )
        assert result.freshness == DataFreshness.UNKNOWN

    def test_explicit_fresh_accepted(self):
        from trade_tool.market_data.provider import (
            DataFreshness,
            MarketDataResult,
        )
        df = _valid_ohlcv_df()
        now = _utc_dt(2024, 1, 1, 12)
        result = MarketDataResult(
            instrument=_sample_instrument(),
            timeframe=Timeframe("1h"),
            candles=df,
            source="T",
            requested_at=now,
            received_at=now,
            last_candle_time=df.index[-1].to_pydatetime(),
            freshness=DataFreshness.FRESH,
        )
        assert result.freshness == DataFreshness.FRESH

    def test_explicit_stale_accepted(self):
        from trade_tool.market_data.provider import (
            DataFreshness,
            MarketDataResult,
        )
        df = _valid_ohlcv_df()
        now = _utc_dt(2024, 1, 1, 12)
        result = MarketDataResult(
            instrument=_sample_instrument(),
            timeframe=Timeframe("1h"),
            candles=df,
            source="T",
            requested_at=now,
            received_at=now,
            last_candle_time=df.index[-1].to_pydatetime(),
            freshness=DataFreshness.STALE,
        )
        assert result.freshness == DataFreshness.STALE

    def test_invalid_freshness_rejected(self):
        from trade_tool.market_data.provider import MarketDataResult
        df = _valid_ohlcv_df()
        now = _utc_dt(2024, 1, 1, 12)
        with pytest.raises(TypeError, match="DataFreshness"):
            MarketDataResult(
                instrument=_sample_instrument(),
                timeframe=Timeframe("1h"),
                candles=df,
                source="T",
                requested_at=now,
                received_at=now,
                last_candle_time=df.index[-1].to_pydatetime(),
                freshness="FRESH",  # type: ignore[arg-type]
            )

    def test_backward_compatible_construction(self):
        """Existing construction without freshness still works (default UNKNOWN)."""
        from trade_tool.market_data.provider import (
            DataFreshness,
            MarketDataResult,
        )
        df = _valid_ohlcv_df()
        now = _utc_dt(2024, 1, 1, 12)
        # Omit freshness entirely — must default to UNKNOWN
        result = MarketDataResult(
            instrument=_sample_instrument(),
            timeframe=Timeframe("1h"),
            candles=df,
            source="T",
            requested_at=now,
            received_at=now,
            last_candle_time=df.index[-1].to_pydatetime(),
        )
        assert result.freshness == DataFreshness.UNKNOWN
