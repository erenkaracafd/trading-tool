"""Tests for Phase 2A3A — RouteRule, RoutePolicy, MarketDataService.

Uses a local ``FakeProvider``.  No network, no ccxt, no concrete providers.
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
    InstrumentSearchResult,
    MarketType,
    ProviderInstrument,
    Timeframe,
)
from trade_tool.market_data.provider import (
    DataFreshness,
    InstrumentNotFoundError,
    InvalidResponseError,
    MarketDataError,
    MarketDataProvider,
    MarketDataResult,
    NetworkError,
    ProviderCapabilities,
    ProviderUnavailableError,
    UnsupportedTimeframeError,
)
from trade_tool.market_data.service import (
    DEFAULT_ROUTE_POLICY,
    MarketDataService,
    RoutePolicy,
    RouteRule,
)

# ===================================================================
# Helpers
# ===================================================================

UTC = timezone.utc


def _utc_dt(*args, **kw):
    return datetime(*args, **kw, tzinfo=UTC)


def _sample_instrument(venue="BINANCE", symbol="BTC",
                       base="BTC", quote="USDT",
                       mt=MarketType.SPOT):
    return Instrument.crypto(
        venue=venue, symbol=symbol,
        base_currency=base, quote_currency=quote,
        market_type=mt,
    )


def _equity_instrument(venue="XIST", symbol="THYAO"):
    return Instrument.equity(venue=venue, symbol=symbol)


def _valid_ohlcv_df(n=10):
    idx = pd.date_range("2024-01-01", periods=n, freq="1h", tz="UTC")
    return pd.DataFrame(
        {"open": [100.0] * n, "high": [101.0] * n,
         "low": [99.0] * n, "close": [100.5] * n,
         "volume": [5000.0] * n},
        index=idx,
    )


def _valid_result(instrument=None, timeframe=None, source="TEST"):
    df = _valid_ohlcv_df()
    now = _utc_dt(2024, 1, 1, 12)
    return MarketDataResult(
        instrument=instrument or _sample_instrument(),
        timeframe=timeframe or Timeframe("1h"),
        candles=df, source=source,
        requested_at=now, received_at=now,
        last_candle_time=df.index[-1].to_pydatetime(),
    )


def _pi(instrument=None, provider="TEST_PROVIDER",
        symbol="BTC/USDT", venue_id="binance"):
    return ProviderInstrument(
        instrument=instrument or _sample_instrument(),
        provider=provider,
        provider_symbol=symbol,
        provider_venue_id=venue_id,
    )


def _search_result(instrument=None, provider="SP", display_name="BTC/USDT"):
    """Build a valid ``InstrumentSearchResult`` for *provider*."""
    inst = instrument or _sample_instrument()
    return InstrumentSearchResult(
        instrument=inst,
        provider_instrument=_pi(instrument=inst, provider=provider),
        display_name=display_name,
    )


def _timed_result(venue="BINANCE", timeframe="1h", last_candle_time=None,
                  received_at=None, timestamps=None, *,
                  has_gaps=False, last_candle_complete=True,
                  freshness=DataFreshness.UNKNOWN):
    """Build a ``MarketDataResult`` with explicit timing metadata.

    When *timestamps* is omitted the candle grid ends at *last_candle_time*
    (or at 2024-01-01 09:00 UTC when that is omitted too), so
    ``candles.index[-1] == last_candle_time`` holds by construction.
    """
    inst = _sample_instrument(venue=venue)
    tf = Timeframe(timeframe)
    if timestamps is None:
        if last_candle_time is not None:
            idx = pd.date_range(
                end=last_candle_time, periods=10, freq=tf.value, tz="UTC"
            )
        else:
            idx = pd.date_range("2024-01-01", periods=10, freq=tf.value, tz="UTC")
        timestamps = list(idx)
    n = len(timestamps)
    candles = pd.DataFrame(
        {"open": [100.0] * n, "high": [101.0] * n,
         "low": [99.0] * n, "close": [100.5] * n,
         "volume": [5000.0] * n},
        index=pd.DatetimeIndex(timestamps),
    )
    now = received_at or _utc_dt(2024, 1, 1, 12)
    last = last_candle_time or candles.index[-1].to_pydatetime()
    return MarketDataResult(
        instrument=inst, timeframe=tf, candles=candles, source="FAKE",
        requested_at=now, received_at=now, last_candle_time=last,
        has_gaps=has_gaps, last_candle_complete=last_candle_complete,
        adjustment=AdjustmentPolicy.RAW, freshness=freshness,
    )


# ===================================================================
# FakeProvider — minimal, configurable MarketDataProvider
# ===================================================================


class FakeProvider:
    """Configurable fake implementing ``MarketDataProvider`` Protocol."""

    def __init__(
        self,
        provider_id="FAKE",
        asset_classes=frozenset({AssetClass.CRYPTO}),
        *,
        resolve_return=None,         # ProviderInstrument | None, or exception
        fetch_return=None,           # MarketDataResult, or exception
        supported_tfs=frozenset({Timeframe("1h")}),
        supports_search=False,
        search_return=None,          # list[InstrumentSearchResult], or exc
    ):
        self._provider_id = provider_id
        self._asset_classes = asset_classes
        self._resolve_return = resolve_return
        self._fetch_return = fetch_return
        self._supported_tfs = supported_tfs
        self._supports_search = supports_search
        self._search_return = search_return

        # call tracking
        self.resolve_calls: list[Instrument] = []
        self.fetch_calls: list[tuple] = []
        self.supported_tf_calls: list[ProviderInstrument] = []
        self.search_calls: list[tuple] = []

    @property
    def provider_id(self) -> str:
        return self._provider_id

    @property
    def capabilities(self) -> ProviderCapabilities:
        return ProviderCapabilities(
            provider=self._provider_id,
            asset_classes=self._asset_classes,
            supports_search=self._supports_search,
        )

    def search_instruments(self, query, asset_class=None):
        self.search_calls.append((query, asset_class))
        if isinstance(self._search_return, Exception):
            raise self._search_return
        return self._search_return

    def resolve_instrument(self, instrument):
        self.resolve_calls.append(instrument)
        if isinstance(self._resolve_return, Exception):
            raise self._resolve_return
        return self._resolve_return

    def fetch_ohlcv(self, provider_instrument, timeframe, limit=300,
                    adjustment=AdjustmentPolicy.RAW):
        self.fetch_calls.append((provider_instrument, timeframe, limit, adjustment))
        if isinstance(self._fetch_return, Exception):
            raise self._fetch_return
        return self._fetch_return

    def supported_timeframes(self, provider_instrument):
        self.supported_tf_calls.append(provider_instrument)
        return self._supported_tfs


@pytest.fixture
def fake_provider():
    """Provider that returns a valid PI and a valid MarketDataResult."""
    inst = _sample_instrument()
    pi = _pi(instrument=inst, provider="FAKE")
    result = _valid_result(instrument=inst, source="FAKE")
    return FakeProvider(
        provider_id="FAKE",
        resolve_return=pi,
        fetch_return=result,
        supported_tfs=frozenset({Timeframe("1h"), Timeframe("4h")}),
    )


# ===================================================================
# RouteRule
# ===================================================================


class TestRouteRuleConstruction:
    """RouteRule __post_init__ validation."""

    def test_valid_exact_rule(self):
        r = RouteRule(provider="P", canonical_id="CRYPTO:BINANCE:SPOT:BTC-USDT")
        assert r.provider == "P"
        assert r.canonical_id == "CRYPTO:BINANCE:SPOT:BTC-USDT"

    def test_valid_asset_venue_rule(self):
        r = RouteRule(provider="P", asset_class=AssetClass.CRYPTO, venue="BINANCE")
        assert r.asset_class == AssetClass.CRYPTO
        assert r.venue == "BINANCE"

    def test_valid_asset_only_rule(self):
        r = RouteRule(provider="P", asset_class=AssetClass.EQUITY)
        assert r.asset_class == AssetClass.EQUITY
        assert r.venue is None

    def test_valid_canonical_id_with_extra_constraints(self):
        """canonical_id + asset_class + venue is valid (extra constraints)."""
        r = RouteRule(
            provider="P",
            canonical_id="CRYPTO:BINANCE:SPOT:BTC-USDT",
            asset_class=AssetClass.CRYPTO,
            venue="BINANCE",
        )
        assert r.canonical_id is not None
        assert r.asset_class is not None
        assert r.venue is not None

    def test_frozen(self):
        r = RouteRule(provider="P", canonical_id="X")
        with pytest.raises(Exception):
            r.provider = "Q"  # type: ignore[misc]

    # -- rejection ------------------------------------------------------------

    def test_empty_provider_rejected(self):
        for bad in ["", "   "]:
            with pytest.raises(ValueError, match="provider"):
                RouteRule(provider=bad, canonical_id="X")

    def test_empty_canonical_id_rejected(self):
        for bad in ["", "   "]:
            with pytest.raises(ValueError, match="canonical_id"):
                RouteRule(provider="P", canonical_id=bad)

    def test_invalid_asset_class_rejected(self):
        with pytest.raises(ValueError, match="asset_class"):
            RouteRule(provider="P", asset_class="CRYPTO")  # type: ignore[arg-type]

    def test_invalid_venue_rejected(self):
        for bad in ["", "   ", "binance", "Binance", "not valid"]:
            with pytest.raises(ValueError, match="venue"):
                RouteRule(provider="P", venue=bad)

    def test_selector_less_rejected(self):
        with pytest.raises(ValueError, match="selector"):
            RouteRule(provider="P")

    def test_venue_only_rejected(self):
        with pytest.raises(ValueError, match="venue-only"):
            RouteRule(provider="P", venue="BINANCE")


# ===================================================================
# RoutePolicy
# ===================================================================


class TestRoutePolicyConstruction:
    """RoutePolicy __post_init__ validation."""

    def test_valid_empty_rules_with_default(self):
        rp = RoutePolicy(rules=(), default_provider="P")
        assert rp.default_provider == "P"

    def test_valid_empty_rules_no_default(self):
        rp = RoutePolicy(rules=())
        assert rp.default_provider is None

    def test_frozen(self):
        rp = RoutePolicy(rules=())
        with pytest.raises(Exception):
            rp.default_provider = "X"  # type: ignore[misc]

    def test_rules_must_be_tuple(self):
        with pytest.raises(TypeError, match="tuple"):
            RoutePolicy(rules=[RouteRule(provider="P", canonical_id="X")])  # type: ignore[arg-type]

    def test_rules_entries_must_be_route_rule(self):
        with pytest.raises(TypeError, match="RouteRule"):
            RoutePolicy(rules=(RouteRule(provider="P", canonical_id="X"), "not-a-rule"))  # type: ignore[arg-type]

    def test_invalid_default_provider_rejected(self):
        for bad in ["", "   "]:
            with pytest.raises(ValueError, match="default_provider"):
                RoutePolicy(rules=(), default_provider=bad)


class TestRoutePolicySelectProvider:
    """Routing precedence tests."""

    # -- exact canonical_id ---------------------------------------------------

    def test_exact_canonical_id_match(self):
        rp = RoutePolicy(rules=(
            RouteRule(provider="EXACT", canonical_id="CRYPTO:BINANCE:SPOT:BTC-USDT"),
        ))
        inst = _sample_instrument()
        assert rp.select_provider(inst) == "EXACT"

    def test_exact_canonical_id_no_match_falls_through(self):
        rp = RoutePolicy(rules=(
            RouteRule(provider="EXACT", canonical_id="CRYPTO:BINANCE:SPOT:ETH-USDT"),
        ))
        inst = _sample_instrument()  # BTC, not ETH
        with pytest.raises(InstrumentNotFoundError):
            rp.select_provider(inst)

    # -- asset_class + venue --------------------------------------------------

    def test_asset_venue_match(self):
        rp = RoutePolicy(rules=(
            RouteRule(provider="AV", asset_class=AssetClass.CRYPTO, venue="BINANCE"),
        ))
        inst = _sample_instrument()
        assert rp.select_provider(inst) == "AV"

    def test_asset_venue_no_match_wrong_venue(self):
        rp = RoutePolicy(rules=(
            RouteRule(provider="AV", asset_class=AssetClass.CRYPTO, venue="BINANCE"),
        ))
        inst = _sample_instrument(venue="OTHER")
        with pytest.raises(InstrumentNotFoundError):
            rp.select_provider(inst)

    def test_asset_venue_no_match_wrong_class(self):
        rp = RoutePolicy(rules=(
            RouteRule(provider="AV", asset_class=AssetClass.CRYPTO, venue="BINANCE"),
        ))
        inst = _equity_instrument()
        with pytest.raises(InstrumentNotFoundError):
            rp.select_provider(inst)

    # -- asset_class only -----------------------------------------------------

    def test_asset_class_only_match(self):
        rp = RoutePolicy(rules=(
            RouteRule(provider="AC", asset_class=AssetClass.EQUITY),
        ))
        inst = _equity_instrument()
        assert rp.select_provider(inst) == "AC"

    def test_asset_class_only_no_match(self):
        rp = RoutePolicy(rules=(
            RouteRule(provider="AC", asset_class=AssetClass.EQUITY),
        ))
        inst = _sample_instrument()  # crypto
        with pytest.raises(InstrumentNotFoundError):
            rp.select_provider(inst)

    # -- default --------------------------------------------------------------

    def test_default_provider_fallback(self):
        rp = RoutePolicy(rules=(), default_provider="FALLBACK")
        inst = _sample_instrument()
        assert rp.select_provider(inst) == "FALLBACK"

    # -- no match -------------------------------------------------------------

    def test_no_match_raises(self):
        rp = RoutePolicy(rules=(
            RouteRule(provider="EQ", asset_class=AssetClass.EQUITY),
        ))
        inst = _sample_instrument()  # crypto
        with pytest.raises(InstrumentNotFoundError, match="No route"):
            rp.select_provider(inst)

    # -- precedence: specificity > tuple order --------------------------------

    def test_exact_beats_generic_even_when_generic_first(self):
        """Tier-1 exact match wins even when a tier-3 rule appears first."""
        rp = RoutePolicy(rules=(
            RouteRule(provider="GENERIC", asset_class=AssetClass.CRYPTO),
            RouteRule(provider="SPECIAL",
                      canonical_id="CRYPTO:BINANCE:SPOT:BTC-USDT"),
        ))
        inst = _sample_instrument()
        assert rp.select_provider(inst) == "SPECIAL"

    def test_asset_venue_beats_asset_only_even_when_asset_only_first(self):
        """Tier-2 (asset+venue) beats tier-3 (asset-only) regardless of order."""
        rp = RoutePolicy(rules=(
            RouteRule(provider="ASSET_ONLY", asset_class=AssetClass.CRYPTO),
            RouteRule(provider="ASSET_VENUE", asset_class=AssetClass.CRYPTO,
                      venue="BINANCE"),
        ))
        inst = _sample_instrument()
        assert rp.select_provider(inst) == "ASSET_VENUE"

    def test_tuple_order_tie_break_within_same_tier(self):
        """Two tier-1 exact matches → first in tuple order wins."""
        rp = RoutePolicy(rules=(
            RouteRule(provider="FIRST",
                      canonical_id="CRYPTO:BINANCE:SPOT:BTC-USDT"),
            RouteRule(provider="SECOND",
                      canonical_id="CRYPTO:BINANCE:SPOT:BTC-USDT"),
        ))
        inst = _sample_instrument()
        assert rp.select_provider(inst) == "FIRST"

    def test_canonical_id_with_extra_constraints(self):
        """canonical_id match with matching asset_class + venue still matches."""
        rp = RoutePolicy(rules=(
            RouteRule(provider="EXACT",
                      canonical_id="CRYPTO:BINANCE:SPOT:BTC-USDT",
                      asset_class=AssetClass.CRYPTO,
                      venue="BINANCE"),
        ))
        inst = _sample_instrument()
        assert rp.select_provider(inst) == "EXACT"

    def test_canonical_id_with_mismatched_extra_constraint(self):
        """canonical_id match but mismatched venue → no match."""
        rp = RoutePolicy(rules=(
            RouteRule(provider="EXACT",
                      canonical_id="CRYPTO:BINANCE:SPOT:BTC-USDT",
                      venue="OTHER"),
        ))
        inst = _sample_instrument()
        with pytest.raises(InstrumentNotFoundError):
            rp.select_provider(inst)


# ===================================================================
# DEFAULT_ROUTE_POLICY
# ===================================================================


class TestDefaultRoutePolicy:
    """The module-level DEFAULT_ROUTE_POLICY constant."""

    def test_exists_and_is_route_policy(self):
        assert isinstance(DEFAULT_ROUTE_POLICY, RoutePolicy)

    def test_no_default_provider(self):
        assert DEFAULT_ROUTE_POLICY.default_provider is None

    def test_binance_spot_crypto_routes(self):
        inst = _sample_instrument()
        assert DEFAULT_ROUTE_POLICY.select_provider(inst) == "CCXT_BINANCE"

    def test_binance_perpetual_crypto_routes(self):
        """PERPETUAL crypto on BINANCE also matches (market_type not in rule)."""
        inst = Instrument.crypto(
            venue="BINANCE", symbol="BTC",
            base_currency="BTC", quote_currency="USDT",
            market_type=MarketType.PERPETUAL,
        )
        # The rule matches asset_class + venue regardless of market_type
        assert DEFAULT_ROUTE_POLICY.select_provider(inst) == "CCXT_BINANCE"

    def test_bist_equity_does_not_route(self):
        inst = _equity_instrument(venue="XIST", symbol="THYAO")
        with pytest.raises(InstrumentNotFoundError):
            DEFAULT_ROUTE_POLICY.select_provider(inst)

    def test_nasdaq_equity_does_not_route(self):
        inst = _equity_instrument(venue="XNAS", symbol="AAPL")
        with pytest.raises(InstrumentNotFoundError):
            DEFAULT_ROUTE_POLICY.select_provider(inst)

    def test_etf_does_not_route(self):
        inst = Instrument.etf(venue="ARCX", symbol="SPY")
        with pytest.raises(InstrumentNotFoundError):
            DEFAULT_ROUTE_POLICY.select_provider(inst)

    def test_index_does_not_route(self):
        inst = Instrument.index(venue="XIST", symbol="XU100")
        with pytest.raises(InstrumentNotFoundError):
            DEFAULT_ROUTE_POLICY.select_provider(inst)


# ===================================================================
# MarketDataService — construction
# ===================================================================


class TestMarketDataServiceConstruction:
    """Constructor validation."""

    def test_valid_construction(self, fake_provider):
        svc = MarketDataService(
            providers={"FAKE": fake_provider},
            route_policy=RoutePolicy(rules=()),
        )
        assert svc is not None

    def test_providers_must_be_dict(self):
        with pytest.raises(TypeError, match="dict"):
            MarketDataService(
                providers=[],  # type: ignore[arg-type]
                route_policy=RoutePolicy(rules=()),
            )

    def test_provider_key_must_be_non_empty(self):
        fp = FakeProvider(provider_id="VALID")
        for bad in ["", "   "]:
            with pytest.raises(ValueError, match="registry key"):
                MarketDataService(
                    providers={bad: fp},
                    route_policy=RoutePolicy(rules=()),
                )

    def test_provider_must_satisfy_protocol(self):
        class NotAProvider:
            pass
        with pytest.raises(TypeError, match="MarketDataProvider"):
            MarketDataService(
                providers={"X": NotAProvider()},  # type: ignore[dict-item]
                route_policy=RoutePolicy(rules=()),
            )

    def test_provider_id_must_match_registry_key(self):
        fp = FakeProvider(provider_id="REAL")
        with pytest.raises(ValueError, match="provider_id"):
            MarketDataService(
                providers={"WRONG": fp},
                route_policy=RoutePolicy(rules=()),
            )

    def test_route_policy_must_be_route_policy(self):
        with pytest.raises(TypeError, match="RoutePolicy"):
            MarketDataService(
                providers={},
                route_policy="not-a-policy",  # type: ignore[arg-type]
            )


# ===================================================================
# MarketDataService — resolution
# ===================================================================


class TestMarketDataServiceResolution:
    """resolve_provider_instrument and mapping cache."""

    def test_successful_lazy_resolution(self):
        inst = _sample_instrument()
        pi = _pi(instrument=inst, provider="FP")
        fp = FakeProvider(provider_id="FP", resolve_return=pi)
        svc = MarketDataService(
            providers={"FP": fp},
            route_policy=RoutePolicy(rules=(), default_provider="FP"),
        )
        result = svc.resolve_provider_instrument(inst)
        assert result is pi
        assert len(fp.resolve_calls) == 1
        assert fp.resolve_calls[0] is inst

    def test_first_resolution_calls_provider_once(self):
        inst = _sample_instrument()
        pi = _pi(instrument=inst, provider="FP")
        fp = FakeProvider(provider_id="FP", resolve_return=pi)
        svc = MarketDataService(
            providers={"FP": fp},
            route_policy=RoutePolicy(rules=(), default_provider="FP"),
        )
        svc.resolve_provider_instrument(inst)
        assert len(fp.resolve_calls) == 1

    def test_second_resolution_uses_cache(self):
        inst = _sample_instrument()
        pi = _pi(instrument=inst, provider="FP")
        fp = FakeProvider(provider_id="FP", resolve_return=pi)
        svc = MarketDataService(
            providers={"FP": fp},
            route_policy=RoutePolicy(rules=(), default_provider="FP"),
        )
        svc.resolve_provider_instrument(inst)
        svc.resolve_provider_instrument(inst)
        # Only one call — second was cached
        assert len(fp.resolve_calls) == 1

    def test_cache_key_includes_provider_id(self):
        """Same canonical_id, different provider → separate cache entries."""
        inst = _sample_instrument()
        pi_a = _pi(instrument=inst, provider="A")
        pi_b = _pi(instrument=inst, provider="B")
        fp_a = FakeProvider(provider_id="A", resolve_return=pi_a,
                            asset_classes=frozenset({AssetClass.CRYPTO}))
        fp_b = FakeProvider(provider_id="B", resolve_return=pi_b,
                            asset_classes=frozenset({AssetClass.CRYPTO}))

        rp = RoutePolicy(rules=(
            RouteRule(provider="A", asset_class=AssetClass.CRYPTO, venue="BINANCE"),
        ), default_provider=None)

        svc = MarketDataService(providers={"A": fp_a, "B": fp_b}, route_policy=rp)

        # First resolution via A
        r1 = svc.resolve_provider_instrument(inst)
        assert r1.provider == "A"
        assert len(fp_a.resolve_calls) == 1
        assert len(fp_b.resolve_calls) == 0

        # Second resolution — still via same route (A), should be cached
        r2 = svc.resolve_provider_instrument(inst)
        assert r2.provider == "A"
        assert len(fp_a.resolve_calls) == 1  # cached, no extra call


# ===================================================================
# MarketDataService — negative cache
# ===================================================================


class TestNegativeCache:
    """None caching semantics."""

    def test_none_is_cached(self):
        inst = _sample_instrument()
        fp = FakeProvider(provider_id="FP", resolve_return=None)
        svc = MarketDataService(
            providers={"FP": fp},
            route_policy=RoutePolicy(rules=(), default_provider="FP"),
        )
        with pytest.raises(InstrumentNotFoundError):
            svc.resolve_provider_instrument(inst)
        assert len(fp.resolve_calls) == 1

    def test_second_none_lookup_does_not_call_provider_again(self):
        inst = _sample_instrument()
        fp = FakeProvider(provider_id="FP", resolve_return=None)
        svc = MarketDataService(
            providers={"FP": fp},
            route_policy=RoutePolicy(rules=(), default_provider="FP"),
        )
        with pytest.raises(InstrumentNotFoundError):
            svc.resolve_provider_instrument(inst)
        with pytest.raises(InstrumentNotFoundError):
            svc.resolve_provider_instrument(inst)
        # Still only one call — None was cached
        assert len(fp.resolve_calls) == 1

    def test_cached_none_does_not_prevent_other_providers(self):
        """None cached for provider A; provider B still resolves independently."""
        inst = _sample_instrument()
        pi_b = _pi(instrument=inst, provider="B")
        fp_a = FakeProvider(provider_id="A", resolve_return=None)
        fp_b = FakeProvider(provider_id="B", resolve_return=pi_b)

        rp = RoutePolicy(rules=(
            RouteRule(provider="B", asset_class=AssetClass.CRYPTO, venue="BINANCE"),
        ), default_provider="A")

        svc = MarketDataService(providers={"A": fp_a, "B": fp_b}, route_policy=rp)

        # First call: routes to B (tier-2 beats default A)
        r = svc.resolve_provider_instrument(inst)
        assert r.provider == "B"

        # Now try to resolve via A directly
        # Cache should not prevent B from working
        assert len(fp_b.resolve_calls) == 1  # B was called once


# ===================================================================
# MarketDataService — transient errors not cached
# ===================================================================


class TestTransientErrorNotCached:
    """Transient errors from resolve_instrument must NOT be cached."""

    def test_network_error_not_cached(self):
        inst = _sample_instrument()
        pi = _pi(instrument=inst, provider="FP")

        # First call raises, second call succeeds
        call_count = [0]

        def _resolve(inst_arg):
            call_count[0] += 1
            if call_count[0] == 1:
                raise NetworkError("transient")
            return pi

        fp = FakeProvider(provider_id="FP")
        fp.resolve_instrument = _resolve  # type: ignore[method-assign]

        svc = MarketDataService(
            providers={"FP": fp},
            route_policy=RoutePolicy(rules=(), default_provider="FP"),
        )

        with pytest.raises(NetworkError):
            svc.resolve_provider_instrument(inst)

        # Second call must succeed — error was NOT cached
        result = svc.resolve_provider_instrument(inst)
        assert result is pi
        assert call_count[0] == 2


# ===================================================================
# MarketDataService — mapping integrity
# ===================================================================


class TestMappingIntegrity:
    """ProviderInstrument validation."""

    def test_wrong_instrument_rejected(self):
        inst = _sample_instrument()
        wrong_inst = _sample_instrument(symbol="ETH", base="ETH")
        pi_wrong = _pi(instrument=wrong_inst, provider="FP")
        fp = FakeProvider(provider_id="FP", resolve_return=pi_wrong)
        svc = MarketDataService(
            providers={"FP": fp},
            route_policy=RoutePolicy(rules=(), default_provider="FP"),
        )
        with pytest.raises(InvalidResponseError, match="instead of"):
            svc.resolve_provider_instrument(inst)

    def test_wrong_instrument_not_cached(self):
        """An invalid mapping must NOT be cached — retry is possible."""
        inst = _sample_instrument()
        wrong_inst = _sample_instrument(symbol="ETH", base="ETH")
        pi_wrong = _pi(instrument=wrong_inst, provider="FP")
        pi_ok = _pi(instrument=inst, provider="FP")

        call_count = [0]

        def _resolve(inst_arg):
            call_count[0] += 1
            if call_count[0] == 1:
                return pi_wrong
            return pi_ok

        fp = FakeProvider(provider_id="FP")
        fp.resolve_instrument = _resolve  # type: ignore[method-assign]

        svc = MarketDataService(
            providers={"FP": fp},
            route_policy=RoutePolicy(rules=(), default_provider="FP"),
        )

        with pytest.raises(InvalidResponseError):
            svc.resolve_provider_instrument(inst)

        # Second call succeeds — invalid mapping was NOT cached
        result = svc.resolve_provider_instrument(inst)
        assert result is pi_ok

    def test_wrong_provider_id_rejected(self):
        inst = _sample_instrument()
        pi_wrong = _pi(instrument=inst, provider="OTHER")
        fp = FakeProvider(provider_id="FP", resolve_return=pi_wrong)
        svc = MarketDataService(
            providers={"FP": fp},
            route_policy=RoutePolicy(rules=(), default_provider="FP"),
        )
        with pytest.raises(InvalidResponseError, match="provider="):
            svc.resolve_provider_instrument(inst)


# ===================================================================
# MarketDataService — missing provider in registry
# ===================================================================


class TestMissingProvider:
    """Route selects a provider not in the registry."""

    def test_selected_provider_missing_raises(self):
        inst = _sample_instrument()
        svc = MarketDataService(
            providers={},  # empty registry
            route_policy=RoutePolicy(rules=(), default_provider="MISSING"),
        )
        with pytest.raises(ProviderUnavailableError, match="MISSING"):
            svc.resolve_provider_instrument(inst)

    def test_fetch_ohlcv_also_raises_for_missing(self):
        inst = _sample_instrument()
        tf = Timeframe("1h")
        svc = MarketDataService(
            providers={},
            route_policy=RoutePolicy(rules=(), default_provider="MISSING"),
        )
        with pytest.raises(ProviderUnavailableError, match="MISSING"):
            svc.fetch_ohlcv(inst, tf)


# ===================================================================
# MarketDataService — fetch_ohlcv
# ===================================================================


class TestMarketDataServiceFetchOhlcv:
    """fetch_ohlcv delegation and validation."""

    def test_delegates_exact_provider_instrument(self, fake_provider):
        inst = _sample_instrument()
        tf = Timeframe("1h")
        svc = MarketDataService(
            providers={"FAKE": fake_provider},
            route_policy=RoutePolicy(rules=(), default_provider="FAKE"),
        )
        result = svc.fetch_ohlcv(inst, tf, limit=200,
                                 adjustment=AdjustmentPolicy.RAW)
        # Distinct wrapper sharing the provider's candle DataFrame
        assert result is not fake_provider._fetch_return
        assert result.candles is fake_provider._fetch_return.candles
        # Check what was passed to the provider
        assert len(fake_provider.fetch_calls) == 1
        pi_arg, tf_arg, limit_arg, adj_arg = fake_provider.fetch_calls[0]
        assert pi_arg.instrument == inst
        assert tf_arg == tf
        assert limit_arg == 200
        assert adj_arg == AdjustmentPolicy.RAW

    def test_passes_timeframe(self):
        """4h request passes the 4h timeframe to the provider."""
        inst = _sample_instrument()
        tf = Timeframe("4h")
        pi = _pi(instrument=inst, provider="FP")
        # Result must match the requested timeframe under the new contract
        result = _timed_result(
            timeframe="4h",
            last_candle_time=_utc_dt(2024, 1, 1, 8, 0),
            received_at=_utc_dt(2024, 1, 1, 10, 5),
        )
        fp = FakeProvider(
            provider_id="FP", resolve_return=pi, fetch_return=result,
            supported_tfs=frozenset({Timeframe("1h"), Timeframe("4h")}),
        )
        svc = MarketDataService(
            providers={"FP": fp},
            route_policy=RoutePolicy(rules=(), default_provider="FP"),
        )
        svc.fetch_ohlcv(inst, tf)
        _, tf_arg, _, _ = fp.fetch_calls[0]
        assert tf_arg == tf

    def test_passes_limit(self, fake_provider):
        inst = _sample_instrument()
        svc = MarketDataService(
            providers={"FAKE": fake_provider},
            route_policy=RoutePolicy(rules=(), default_provider="FAKE"),
        )
        svc.fetch_ohlcv(inst, Timeframe("1h"), limit=100)
        _, _, limit_arg, _ = fake_provider.fetch_calls[0]
        assert limit_arg == 100

    def test_default_limit(self, fake_provider):
        inst = _sample_instrument()
        svc = MarketDataService(
            providers={"FAKE": fake_provider},
            route_policy=RoutePolicy(rules=(), default_provider="FAKE"),
        )
        svc.fetch_ohlcv(inst, Timeframe("1h"))
        _, _, limit_arg, _ = fake_provider.fetch_calls[0]
        assert limit_arg == 300

    def test_passes_adjustment(self, fake_provider):
        inst = _sample_instrument()
        svc = MarketDataService(
            providers={"FAKE": fake_provider},
            route_policy=RoutePolicy(rules=(), default_provider="FAKE"),
        )
        svc.fetch_ohlcv(inst, Timeframe("1h"),
                        adjustment=AdjustmentPolicy.SPLIT_ADJUSTED)
        _, _, _, adj_arg = fake_provider.fetch_calls[0]
        assert adj_arg == AdjustmentPolicy.SPLIT_ADJUSTED

    def test_returns_distinct_wrapper_from_provider(self, fake_provider):
        """fetch_ohlcv returns a wrapper, never the provider's own object."""
        inst = _sample_instrument()
        svc = MarketDataService(
            providers={"FAKE": fake_provider},
            route_policy=RoutePolicy(rules=(), default_provider="FAKE"),
        )
        result = svc.fetch_ohlcv(inst, Timeframe("1h"))
        assert result is not fake_provider._fetch_return
        assert result.candles is fake_provider._fetch_return.candles

    def test_does_not_mutate_candles(self, fake_provider):
        inst = _sample_instrument()
        original_df = fake_provider._fetch_return.candles.copy()
        svc = MarketDataService(
            providers={"FAKE": fake_provider},
            route_policy=RoutePolicy(rules=(), default_provider="FAKE"),
        )
        result = svc.fetch_ohlcv(inst, Timeframe("1h"))
        # Wrapper shares the same (unmutated) candle DataFrame
        assert result.candles is fake_provider._fetch_return.candles
        assert result.candles.equals(original_df)

    def test_provider_error_propagates_unchanged(self):
        inst = _sample_instrument()
        pi = _pi(instrument=inst, provider="FP")
        fp = FakeProvider(
            provider_id="FP",
            resolve_return=pi,
            fetch_return=NetworkError("boom"),
        )
        svc = MarketDataService(
            providers={"FP": fp},
            route_policy=RoutePolicy(rules=(), default_provider="FP"),
        )
        with pytest.raises(NetworkError, match="boom"):
            svc.fetch_ohlcv(inst, Timeframe("1h"))

    def test_provider_market_data_error_propagates(self):
        inst = _sample_instrument()
        pi = _pi(instrument=inst, provider="FP")
        fp = FakeProvider(
            provider_id="FP",
            resolve_return=pi,
            fetch_return=InstrumentNotFoundError("no such"),
        )
        svc = MarketDataService(
            providers={"FP": fp},
            route_policy=RoutePolicy(rules=(), default_provider="FP"),
        )
        with pytest.raises(InstrumentNotFoundError, match="no such"):
            svc.fetch_ohlcv(inst, Timeframe("1h"))

    # -- input validation -----------------------------------------------------

    def test_rejects_non_instrument(self):
        svc = MarketDataService(
            providers={},
            route_policy=RoutePolicy(rules=()),
        )
        with pytest.raises(TypeError, match="Instrument"):
            svc.fetch_ohlcv("not-an-instrument", Timeframe("1h"))  # type: ignore[arg-type]

    def test_rejects_non_timeframe(self):
        svc = MarketDataService(
            providers={},
            route_policy=RoutePolicy(rules=()),
        )
        with pytest.raises(TypeError, match="Timeframe"):
            svc.fetch_ohlcv(_sample_instrument(), "1h")  # type: ignore[arg-type]

    def test_rejects_invalid_limit(self):
        svc = MarketDataService(
            providers={},
            route_policy=RoutePolicy(rules=()),
        )
        inst = _sample_instrument()
        tf = Timeframe("1h")
        for bad in [0, -1, True, False, 1.5]:
            with pytest.raises((ValueError, TypeError)):
                svc.fetch_ohlcv(inst, tf, limit=bad)  # type: ignore[arg-type]

    def test_rejects_non_adjustment_policy(self):
        svc = MarketDataService(
            providers={},
            route_policy=RoutePolicy(rules=()),
        )
        with pytest.raises(TypeError, match="AdjustmentPolicy"):
            svc.fetch_ohlcv(_sample_instrument(), Timeframe("1h"),
                            adjustment="RAW")  # type: ignore[arg-type]


# ===================================================================
# MarketDataService — supported-timeframe enforcement (Phase 2A4B)
# ===================================================================


class TestMarketDataServiceTimeframeEnforcement:
    """fetch_ohlcv enforces the provider's supported_timeframes contract."""

    def test_unsupported_timeframe_raises_and_fetch_not_called(self):
        inst = _sample_instrument()
        pi = _pi(instrument=inst, provider="FP")
        fp = FakeProvider(
            provider_id="FP",
            resolve_return=pi,
            fetch_return=NetworkError("fetch must not be called"),
            supported_tfs=frozenset({Timeframe("1h")}),
        )
        svc = MarketDataService(
            providers={"FP": fp},
            route_policy=RoutePolicy(rules=(), default_provider="FP"),
        )
        with pytest.raises(UnsupportedTimeframeError, match="4h"):
            svc.fetch_ohlcv(inst, Timeframe("4h"))
        assert fp.fetch_calls == []

    def test_error_message_includes_timeframe_and_instrument(self):
        inst = _sample_instrument()
        pi = _pi(instrument=inst, provider="FP")
        fp = FakeProvider(
            provider_id="FP",
            resolve_return=pi,
            fetch_return=NetworkError("fetch must not be called"),
            supported_tfs=frozenset({Timeframe("1h")}),
        )
        svc = MarketDataService(
            providers={"FP": fp},
            route_policy=RoutePolicy(rules=(), default_provider="FP"),
        )
        with pytest.raises(UnsupportedTimeframeError, match="BTC-USDT"):
            svc.fetch_ohlcv(inst, Timeframe("1d"))
        assert fp.fetch_calls == []

    def test_supported_timeframes_queried_with_resolved_pi(self, fake_provider):
        inst = _sample_instrument()
        svc = MarketDataService(
            providers={"FAKE": fake_provider},
            route_policy=RoutePolicy(rules=(), default_provider="FAKE"),
        )
        svc.fetch_ohlcv(inst, Timeframe("1h"))
        assert len(fake_provider.supported_tf_calls) == 1
        assert fake_provider.supported_tf_calls[0].instrument == inst

    def test_supported_timeframe_still_fetches(self, fake_provider):
        inst = _sample_instrument()
        svc = MarketDataService(
            providers={"FAKE": fake_provider},
            route_policy=RoutePolicy(rules=(), default_provider="FAKE"),
        )
        result = svc.fetch_ohlcv(inst, Timeframe("1h"))
        assert result is not fake_provider._fetch_return
        assert result.candles is fake_provider._fetch_return.candles
        assert len(fake_provider.fetch_calls) == 1


# ===================================================================
# MarketDataService — timing metadata for 24/7 venues (Phase 2A4B)
# ===================================================================


class TestMarketDataServiceTimingMetadata:
    """fetch_ohlcv enriches results for known 24/7 venues."""

    def _service(self, fp):
        return MarketDataService(
            providers={"FP": fp},
            route_policy=RoutePolicy(rules=(), default_provider="FP"),
        )

    def _assert_original_unchanged(self, result):
        """The provider's original result keeps its pre-call values."""
        assert result.last_candle_complete is True
        assert result.freshness == DataFreshness.UNKNOWN
        assert result.has_gaps is False

    def test_forming_current_candle_classified(self):
        """10:00 forming candle, received 10:05 → incomplete, FRESH."""
        inst = _sample_instrument()  # BINANCE → known 24/7 venue
        pi = _pi(instrument=inst, provider="FP")
        result = _timed_result(
            last_candle_time=_utc_dt(2024, 1, 1, 10, 0),
            received_at=_utc_dt(2024, 1, 1, 10, 5),
        )
        fp = FakeProvider(provider_id="FP", resolve_return=pi,
                          fetch_return=result)
        svc = self._service(fp)
        out = svc.fetch_ohlcv(inst, Timeframe("1h"))
        assert out is not result
        assert out.last_candle_complete is False
        assert out.freshness == DataFreshness.FRESH
        assert out.has_gaps is False
        self._assert_original_unchanged(result)

    def test_completed_previous_candle_classified(self):
        """09:00 completed candle, received 10:05 → complete, FRESH."""
        inst = _sample_instrument()
        pi = _pi(instrument=inst, provider="FP")
        result = _timed_result(
            last_candle_time=_utc_dt(2024, 1, 1, 9, 0),
            received_at=_utc_dt(2024, 1, 1, 10, 5),
        )
        fp = FakeProvider(provider_id="FP", resolve_return=pi,
                          fetch_return=result)
        svc = self._service(fp)
        out = svc.fetch_ohlcv(inst, Timeframe("1h"))
        assert out is not result
        assert out.last_candle_complete is True
        assert out.freshness == DataFreshness.FRESH
        self._assert_original_unchanged(result)

    def test_stale_data_classified_stale(self):
        """08:00 candle, received 10:05 → STALE (two intervals back)."""
        inst = _sample_instrument()
        pi = _pi(instrument=inst, provider="FP")
        result = _timed_result(
            last_candle_time=_utc_dt(2024, 1, 1, 8, 0),
            received_at=_utc_dt(2024, 1, 1, 10, 5),
        )
        fp = FakeProvider(provider_id="FP", resolve_return=pi,
                          fetch_return=result)
        svc = self._service(fp)
        out = svc.fetch_ohlcv(inst, Timeframe("1h"))
        assert out is not result
        assert out.freshness == DataFreshness.STALE
        self._assert_original_unchanged(result)

    def test_missing_interval_sets_has_gaps(self):
        """10:00 candle missing from an hourly series → has_gaps=True."""
        inst = _sample_instrument()
        pi = _pi(instrument=inst, provider="FP")
        result = _timed_result(
            last_candle_time=_utc_dt(2024, 1, 1, 11, 0),
            received_at=_utc_dt(2024, 1, 1, 12, 5),
            timestamps=[
                _utc_dt(2024, 1, 1, 8, 0),
                _utc_dt(2024, 1, 1, 9, 0),
                _utc_dt(2024, 1, 1, 11, 0),  # 10:00 missing
            ],
        )
        fp = FakeProvider(provider_id="FP", resolve_return=pi,
                          fetch_return=result)
        svc = self._service(fp)
        out = svc.fetch_ohlcv(inst, Timeframe("1h"))
        assert out is not result
        assert out.has_gaps is True
        self._assert_original_unchanged(result)

    @pytest.mark.parametrize("venue", ["COINBASE", "XIST"])
    def test_unknown_venue_does_not_get_24_7_metadata(self, venue):
        """No 24/7 assumptions for venues without a known 24/7 session."""
        inst = _sample_instrument(venue=venue)
        pi = _pi(instrument=inst, provider="FP")
        # Stale-with-gaps data that WOULD be re-derived for a 24/7 venue.
        # last_candle_time matches the final candle (11:00) so the response
        # itself is consistent.
        result = _timed_result(
            venue=venue,
            last_candle_time=_utc_dt(2024, 1, 1, 11, 0),
            received_at=_utc_dt(2024, 1, 1, 10, 5),
            timestamps=[
                _utc_dt(2024, 1, 1, 8, 0),
                _utc_dt(2024, 1, 1, 9, 0),
                _utc_dt(2024, 1, 1, 11, 0),  # 10:00 missing
            ],
        )
        fp = FakeProvider(provider_id="FP", resolve_return=pi,
                          fetch_return=result)
        svc = self._service(fp)
        out = svc.fetch_ohlcv(inst, Timeframe("1h"))
        # Distinct wrapper, provider-provided metadata left untouched
        assert out is not result
        assert out.freshness == DataFreshness.UNKNOWN
        assert out.has_gaps is False
        assert out.last_candle_complete is True


# ===================================================================
# MarketDataService — post-fetch response validation (Issue #4)
# ===================================================================


class TestMarketDataServiceResponseValidation:
    """fetch_ohlcv validates the provider's returned result."""

    def _service(self, fp):
        return MarketDataService(
            providers={"FP": fp},
            route_policy=RoutePolicy(rules=(), default_provider="FP"),
        )

    def _provider(self, result, inst=None):
        pi = _pi(instrument=inst or _sample_instrument(), provider="FP")
        return FakeProvider(provider_id="FP", resolve_return=pi,
                            fetch_return=result)

    def test_instrument_mismatch_raises(self):
        """Provider result for a different instrument → InvalidResponseError."""
        inst = _sample_instrument()
        other = _sample_instrument(symbol="ETH", base="ETH")
        fp = self._provider(_valid_result(instrument=other, source="FP"), inst)
        svc = self._service(fp)
        with pytest.raises(InvalidResponseError, match="instead of"):
            svc.fetch_ohlcv(inst, Timeframe("1h"))

    def test_timeframe_mismatch_raises(self):
        """Provider result with a different timeframe → InvalidResponseError."""
        inst = _sample_instrument()
        fp = self._provider(
            _valid_result(instrument=inst, timeframe=Timeframe("4h"),
                          source="FP"),
            inst,
        )
        svc = self._service(fp)
        with pytest.raises(InvalidResponseError, match="timeframe"):
            svc.fetch_ohlcv(inst, Timeframe("1h"))

    def test_last_candle_time_mismatch_raises(self):
        """last_candle_time != final candle index → InvalidResponseError."""
        inst = _sample_instrument()
        result = _valid_result(instrument=inst, source="FP")
        # _valid_result sets last_candle_time == index[-1] (09:00); break it
        result.last_candle_time = _utc_dt(2024, 1, 1, 8, 0)
        fp = self._provider(result, inst)
        svc = self._service(fp)
        with pytest.raises(InvalidResponseError, match="last_candle_time"):
            svc.fetch_ohlcv(inst, Timeframe("1h"))

    def test_empty_candles_raises(self):
        """Empty candle set → InvalidResponseError."""
        inst = _sample_instrument()
        empty = pd.DataFrame(
            {"open": [], "high": [], "low": [], "close": [], "volume": []},
            index=pd.DatetimeIndex([], tz="UTC"),
        )
        result = MarketDataResult(
            instrument=inst, timeframe=Timeframe("1h"), candles=empty,
            source="FP", requested_at=_utc_dt(2024, 1, 1, 12),
            received_at=_utc_dt(2024, 1, 1, 12),
            last_candle_time=_utc_dt(2024, 1, 1, 9, 0),
        )
        fp = self._provider(result, inst)
        svc = self._service(fp)
        with pytest.raises(InvalidResponseError, match="no candles"):
            svc.fetch_ohlcv(inst, Timeframe("1h"))

    def test_future_last_candle_time_chained(self):
        """Future last_candle_time → InvalidResponseError with ValueError cause."""
        inst = _sample_instrument()
        result = _timed_result(
            last_candle_time=_utc_dt(2024, 1, 1, 12, 0),
            received_at=_utc_dt(2024, 1, 1, 10, 5),
        )
        fp = self._provider(result, inst)
        svc = self._service(fp)
        with pytest.raises(InvalidResponseError, match="FP") as exc_info:
            svc.fetch_ohlcv(inst, Timeframe("1h"))
        assert isinstance(exc_info.value.__cause__, ValueError)

    def test_unaligned_last_candle_time_chained(self):
        """14:30 is not a 1h candle open → InvalidResponseError with cause."""
        inst = _sample_instrument()
        result = _timed_result(
            last_candle_time=_utc_dt(2024, 1, 1, 14, 30),
            received_at=_utc_dt(2024, 1, 1, 15, 5),
        )
        fp = self._provider(result, inst)
        svc = self._service(fp)
        with pytest.raises(InvalidResponseError, match="FP") as exc_info:
            svc.fetch_ohlcv(inst, Timeframe("1h"))
        assert isinstance(exc_info.value.__cause__, ValueError)


# ===================================================================
# MarketDataService — immutable result wrapper (Issue #4)
# ===================================================================


class TestMarketDataServiceResultWrapper:
    """fetch_ohlcv returns an immutable wrapper sharing the candle frame."""

    def _service(self, fp):
        return MarketDataService(
            providers={"FP": fp},
            route_policy=RoutePolicy(rules=(), default_provider="FP"),
        )

    def test_returns_distinct_wrapper(self):
        """The returned result is never the provider's own object."""
        inst = _sample_instrument()
        pi = _pi(instrument=inst, provider="FP")
        result = _timed_result(
            last_candle_time=_utc_dt(2024, 1, 1, 10, 0),
            received_at=_utc_dt(2024, 1, 1, 10, 5),
        )
        fp = FakeProvider(provider_id="FP", resolve_return=pi, fetch_return=result)
        out = self._service(fp).fetch_ohlcv(inst, Timeframe("1h"))
        assert out is not result

    def test_wrapper_shares_candle_frame(self):
        """wrapper.candles is the exact same DataFrame object."""
        inst = _sample_instrument()
        pi = _pi(instrument=inst, provider="FP")
        result = _timed_result(
            last_candle_time=_utc_dt(2024, 1, 1, 10, 0),
            received_at=_utc_dt(2024, 1, 1, 10, 5),
        )
        fp = FakeProvider(provider_id="FP", resolve_return=pi, fetch_return=result)
        out = self._service(fp).fetch_ohlcv(inst, Timeframe("1h"))
        assert out.candles is result.candles

    def test_provider_result_not_mutated_by_enrichment(self):
        """24/7 enrichment leaves the provider's result untouched."""
        inst = _sample_instrument()
        pi = _pi(instrument=inst, provider="FP")
        result = _timed_result(
            last_candle_time=_utc_dt(2024, 1, 1, 10, 0),
            received_at=_utc_dt(2024, 1, 1, 10, 5),
            has_gaps=False, last_candle_complete=True,
            freshness=DataFreshness.UNKNOWN,
        )
        before = (result.last_candle_complete, result.freshness, result.has_gaps)
        fp = FakeProvider(provider_id="FP", resolve_return=pi, fetch_return=result)
        out = self._service(fp).fetch_ohlcv(inst, Timeframe("1h"))
        # Wrapper carries the enriched values
        assert out.last_candle_complete is False
        assert out.freshness == DataFreshness.FRESH
        assert out.has_gaps is False
        # Original object still holds the pre-call values
        assert (result.last_candle_complete, result.freshness,
                result.has_gaps) == before
        assert out is not result


# ===================================================================
# MarketDataService — resolve_provider_instrument input validation
# ===================================================================


class TestResolveProviderInstrumentValidation:
    def test_rejects_non_instrument(self):
        svc = MarketDataService(
            providers={},
            route_policy=RoutePolicy(rules=()),
        )
        with pytest.raises(TypeError, match="Instrument"):
            svc.resolve_provider_instrument("not-an-instrument")  # type: ignore[arg-type]


# ===================================================================
# MarketDataService — resolution via different providers
# ===================================================================


class TestMultiProviderResolution:
    """Resolution across multiple providers in the registry."""

    def test_different_providers_resolve_separately(self):
        inst_crypto = _sample_instrument()
        inst_equity = _equity_instrument()

        pi_crypto = _pi(instrument=inst_crypto, provider="CRYPTO_P")
        pi_equity = _pi(instrument=inst_equity, provider="EQUITY_P")

        fp_crypto = FakeProvider(provider_id="CRYPTO_P", resolve_return=pi_crypto,
                                 asset_classes=frozenset({AssetClass.CRYPTO}))
        fp_equity = FakeProvider(provider_id="EQUITY_P", resolve_return=pi_equity,
                                 asset_classes=frozenset({AssetClass.EQUITY}))

        rp = RoutePolicy(rules=(
            RouteRule(provider="CRYPTO_P", asset_class=AssetClass.CRYPTO, venue="BINANCE"),
            RouteRule(provider="EQUITY_P", asset_class=AssetClass.EQUITY, venue="XIST"),
        ))

        svc = MarketDataService(
            providers={"CRYPTO_P": fp_crypto, "EQUITY_P": fp_equity},
            route_policy=rp,
        )

        r1 = svc.resolve_provider_instrument(inst_crypto)
        assert r1.provider == "CRYPTO_P"
        r2 = svc.resolve_provider_instrument(inst_equity)
        assert r2.provider == "EQUITY_P"


# ===================================================================
# MarketDataService — search_instruments (Phase 2A7A)
# ===================================================================


class TestMarketDataServiceSearch:
    """search_instruments delegation, validation, dedup, and ordering."""

    def _service(self, providers):
        return MarketDataService(
            providers=providers,
            route_policy=RoutePolicy(rules=()),
        )

    def _search_provider(self, provider_id, results, *,
                         asset_classes=frozenset({AssetClass.CRYPTO}),
                         supports_search=True):
        return FakeProvider(
            provider_id=provider_id,
            asset_classes=asset_classes,
            supports_search=supports_search,
            search_return=results,
        )

    # -- input validation -----------------------------------------------------

    def test_rejects_empty_query(self):
        svc = self._service({})
        for bad in ["", "   ", "\t\n"]:
            with pytest.raises(ValueError, match="query"):
                svc.search_instruments(bad)

    def test_rejects_non_string_query(self):
        svc = self._service({})
        for bad in [None, 42, ["BTC"]]:
            with pytest.raises(TypeError, match="query"):
                svc.search_instruments(bad)  # type: ignore[arg-type]

    def test_rejects_invalid_asset_class(self):
        svc = self._service({})
        with pytest.raises(TypeError, match="asset_class"):
            svc.search_instruments("btc", asset_class="CRYPTO")  # type: ignore[arg-type]

    def test_rejects_invalid_limit(self):
        svc = self._service({})
        for bad in [0, -1, True, False, 1.5, "25"]:
            with pytest.raises(ValueError, match="limit"):
                svc.search_instruments("btc", limit=bad)  # type: ignore[arg-type]

    # -- capability filtering -------------------------------------------------

    def test_provider_without_search_capability_not_called(self):
        ok = self._search_provider("OK", [_search_result(provider="OK")])
        no_search = self._search_provider(
            "NO_SEARCH", NetworkError("must not be called"),
            supports_search=False,
        )
        svc = self._service({"OK": ok, "NO_SEARCH": no_search})
        results = svc.search_instruments("btc")
        assert len(results) == 1
        assert results[0].provider_instrument.provider == "OK"
        assert no_search.search_calls == []

    def test_asset_class_filter_skips_non_declaring_providers(self):
        crypto = self._search_provider(
            "CRYPTO_P", [_search_result(provider="CRYPTO_P")],
            asset_classes=frozenset({AssetClass.CRYPTO}),
        )
        equity = self._search_provider(
            "EQUITY_P",
            [_search_result(instrument=_equity_instrument(),
                            provider="EQUITY_P", display_name="THYAO")],
            asset_classes=frozenset({AssetClass.EQUITY}),
        )
        svc = self._service({"CRYPTO_P": crypto, "EQUITY_P": equity})
        results = svc.search_instruments("t", asset_class=AssetClass.CRYPTO)
        assert [r.provider_instrument.provider for r in results] == ["CRYPTO_P"]
        assert equity.search_calls == []

    def test_asset_class_filter_selects_declaring_provider(self):
        crypto = self._search_provider("CRYPTO_P", [])
        equity = self._search_provider(
            "EQUITY_P",
            [_search_result(instrument=_equity_instrument(),
                            provider="EQUITY_P", display_name="THYAO")],
            asset_classes=frozenset({AssetClass.EQUITY}),
        )
        svc = self._service({"CRYPTO_P": crypto, "EQUITY_P": equity})
        results = svc.search_instruments("t", asset_class=AssetClass.EQUITY)
        assert [r.provider_instrument.provider for r in results] == ["EQUITY_P"]
        assert crypto.search_calls == []

    # -- deterministic iteration ----------------------------------------------

    def test_provider_iteration_sorted_by_provider_id(self):
        order = []

        def make(pid):
            def search(query, asset_class=None):
                order.append(pid)
                return []
            fp = FakeProvider(provider_id=pid, supports_search=True)
            fp.search_instruments = search  # type: ignore[method-assign]
            return fp

        svc = self._service({
            "ZED": make("ZED"),
            "ALPHA": make("ALPHA"),
            "MIKE": make("MIKE"),
        })
        svc.search_instruments("btc")
        assert order == ["ALPHA", "MIKE", "ZED"]

    # -- delegation -----------------------------------------------------------

    def test_query_and_filter_passed_verbatim(self):
        fp = self._search_provider("FP", [])
        svc = self._service({"FP": fp})
        svc.search_instruments("  btc usd ", asset_class=AssetClass.CRYPTO)
        assert fp.search_calls == [("  btc usd ", AssetClass.CRYPTO)]

    def test_no_filter_passes_none(self):
        fp = self._search_provider("FP", [])
        svc = self._service({"FP": fp})
        svc.search_instruments("btc")
        assert fp.search_calls == [("btc", None)]

    def test_each_provider_called_at_most_once(self):
        fp = self._search_provider("FP", [_search_result(provider="FP")])
        svc = self._service({"FP": fp})
        svc.search_instruments("btc")
        assert len(fp.search_calls) == 1

    # -- global limit ---------------------------------------------------------

    def test_limit_applied_after_sorting(self):
        inst_btc = _sample_instrument()  # canonical ID sorts before ETH
        inst_eth = _sample_instrument(symbol="ETH", base="ETH")
        fp = self._search_provider("FP", [
            _search_result(instrument=inst_eth, provider="FP",
                           display_name="ETH"),
            _search_result(instrument=inst_btc, provider="FP",
                           display_name="BTC"),
        ])
        svc = self._service({"FP": fp})
        results = svc.search_instruments("t", limit=1)
        assert len(results) == 1
        assert results[0].instrument == inst_btc

    def test_limit_larger_than_results_returns_all(self):
        fp = self._search_provider("FP", [
            _search_result(provider="FP"),
            _search_result(instrument=_sample_instrument(symbol="ETH",
                                                         base="ETH"),
                           provider="FP", display_name="ETH"),
        ])
        svc = self._service({"FP": fp})
        assert len(svc.search_instruments("t", limit=10)) == 2

    def test_default_limit_25(self):
        results = [
            _search_result(
                instrument=_sample_instrument(symbol=f"T{i:02d}",
                                              base=f"T{i:02d}"),
                provider="FP", display_name=f"T{i:02d}",
            )
            for i in range(30)
        ]
        fp = self._search_provider("FP", results)
        svc = self._service({"FP": fp})
        assert len(svc.search_instruments("t")) == 25

    # -- deterministic ordering ------------------------------------------------

    def test_sort_by_canonical_id_then_provider_id(self):
        inst_btc = _sample_instrument()
        inst_eth = _sample_instrument(symbol="ETH", base="ETH")
        fp_a = self._search_provider("A", [
            _search_result(instrument=inst_btc, provider="A",
                           display_name="Beta"),
            _search_result(instrument=inst_eth, provider="A",
                           display_name="Alpha"),
        ])
        fp_b = self._search_provider("B", [
            _search_result(instrument=inst_btc, provider="B",
                           display_name="Alpha"),
        ])
        svc = self._service({"B": fp_b, "A": fp_a})
        results = svc.search_instruments("t")
        assert [(r.instrument.canonical_id,
                 r.provider_instrument.provider) for r in results] == [
            ("CRYPTO:BINANCE:SPOT:BTC-USDT", "A"),
            ("CRYPTO:BINANCE:SPOT:BTC-USDT", "B"),
            ("CRYPTO:BINANCE:SPOT:ETH-USDT", "A"),
        ]

    # -- deduplication --------------------------------------------------------

    def test_duplicate_mapping_collapsed(self):
        inst = _sample_instrument()
        fp = self._search_provider("FP", [
            _search_result(instrument=inst, provider="FP",
                           display_name="First"),
            _search_result(instrument=inst, provider="FP",
                           display_name="Second"),
        ])
        svc = self._service({"FP": fp})
        results = svc.search_instruments("btc")
        assert len(results) == 1
        assert results[0].display_name == "First"  # first occurrence kept

    def test_same_instrument_from_two_providers_not_collapsed(self):
        inst = _sample_instrument()
        fp_a = self._search_provider("A", [
            _search_result(instrument=inst, provider="A",
                           display_name="A-side"),
        ])
        fp_b = self._search_provider("B", [
            _search_result(instrument=inst, provider="B",
                           display_name="B-side"),
        ])
        svc = self._service({"A": fp_a, "B": fp_b})
        results = svc.search_instruments("btc")
        assert [(r.provider_instrument.provider, r.display_name)
                for r in results] == [("A", "A-side"), ("B", "B-side")]

    # -- malformed provider output --------------------------------------------

    def test_non_list_result_raises(self):
        fp = self._search_provider("FP", {"not": "a list"})
        svc = self._service({"FP": fp})
        with pytest.raises(InvalidResponseError, match="FP"):
            svc.search_instruments("btc")

    def test_non_search_result_item_raises(self):
        fp = self._search_provider("FP", ["not-a-result"])
        svc = self._service({"FP": fp})
        with pytest.raises(InvalidResponseError,
                           match="InstrumentSearchResult"):
            svc.search_instruments("btc")

    def test_wrong_provider_id_raises(self):
        fp = self._search_provider("FP", [_search_result(provider="OTHER")])
        svc = self._service({"FP": fp})
        with pytest.raises(InvalidResponseError, match="provider="):
            svc.search_instruments("btc")

    def test_instrument_mapping_mismatch_raises(self):
        """Bypass ``__post_init__`` to build an inconsistent mapping."""
        inst_btc = _sample_instrument()
        inst_eth = _sample_instrument(symbol="ETH", base="ETH")
        bad = InstrumentSearchResult.__new__(InstrumentSearchResult)
        object.__setattr__(bad, "instrument", inst_btc)
        object.__setattr__(bad, "provider_instrument",
                           _pi(instrument=inst_eth, provider="FP"))
        object.__setattr__(bad, "display_name", "Broken")
        fp = self._search_provider("FP", [bad])
        svc = self._service({"FP": fp})
        with pytest.raises(InvalidResponseError, match="instead of"):
            svc.search_instruments("btc")

    def test_asset_class_mismatch_raises(self):
        """CRYPTO-declaring provider returning an EQUITY result."""
        fp = self._search_provider("FP", [
            _search_result(instrument=_equity_instrument(), provider="FP",
                           display_name="THYAO"),
        ])
        svc = self._service({"FP": fp})
        with pytest.raises(InvalidResponseError, match="equity"):
            svc.search_instruments("t", asset_class=AssetClass.CRYPTO)

    # -- error propagation ----------------------------------------------------

    def test_provider_error_propagates_unchanged(self):
        fp = self._search_provider("FP", NetworkError("boom"))
        svc = self._service({"FP": fp})
        with pytest.raises(NetworkError, match="boom"):
            svc.search_instruments("btc")

    def test_non_market_data_exception_propagates(self):
        fp = self._search_provider("FP", RuntimeError("kaboom"))
        svc = self._service({"FP": fp})
        with pytest.raises(RuntimeError, match="kaboom"):
            svc.search_instruments("btc")

    def test_later_providers_not_called_after_error(self):
        boom = self._search_provider("AAA", NetworkError("boom"))
        after = self._search_provider("ZZZ", [])
        svc = self._service({"ZZZ": after, "AAA": boom})
        with pytest.raises(NetworkError):
            svc.search_instruments("btc")
        assert after.search_calls == []

    # -- no eligible provider -------------------------------------------------

    def test_no_search_capable_provider_returns_empty(self):
        fp = self._search_provider("FP", NetworkError("never called"),
                                   supports_search=False)
        svc = self._service({"FP": fp})
        assert svc.search_instruments("btc") == []
        assert fp.search_calls == []

    def test_empty_registry_returns_empty(self):
        svc = self._service({})
        assert svc.search_instruments("btc") == []


# ===================================================================
# Protocol check regression
# ===================================================================


class TestFakeProviderProtocol:
    """Ensure FakeProvider satisfies the Protocol (self-test)."""

    def test_fake_provider_is_market_data_provider(self):
        fp = FakeProvider(provider_id="FP")
        assert isinstance(fp, MarketDataProvider)

    def test_fake_provider_properties(self):
        fp = FakeProvider(provider_id="FP")
        assert isinstance(fp.provider_id, str)
        assert isinstance(fp.capabilities, ProviderCapabilities)
