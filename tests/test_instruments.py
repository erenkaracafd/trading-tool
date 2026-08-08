"""Characterisation tests for Phase 2A1 instrument domain.

All offline.  No network, no providers, no trading.
"""

from __future__ import annotations

import pytest

from trade_tool.instruments import (
    AdjustmentPolicy,
    AssetClass,
    Instrument,
    InstrumentSearchResult,
    MarketType,
    ProviderInstrument,
    Timeframe,
    VenueSessionInfo,
)

# ===================================================================
# A. Enum tests
# ===================================================================


class TestAssetClass:
    def test_values(self):
        assert AssetClass.CRYPTO.value == "crypto"
        assert AssetClass.EQUITY.value == "equity"
        assert AssetClass.ETF.value == "etf"
        assert AssetClass.INDEX.value == "index"
        assert len(AssetClass) == 4

    def test_futures_absent(self):
        assert not hasattr(AssetClass, "FUTURES")


class TestMarketType:
    def test_values(self):
        assert MarketType.SPOT.value == "spot"
        assert MarketType.PERPETUAL.value == "perpetual"
        assert len(MarketType) == 2

    def test_futures_absent(self):
        assert not hasattr(MarketType, "FUTURES")


class TestAdjustmentPolicy:
    def test_values(self):
        assert AdjustmentPolicy.RAW.value == "RAW"
        assert AdjustmentPolicy.SPLIT_ADJUSTED.value == "SPLIT_ADJUSTED"
        assert AdjustmentPolicy.TOTAL_RETURN.value == "TOTAL_RETURN"
        assert len(AdjustmentPolicy) == 3


# ===================================================================
# B & C. Timeframe
# ===================================================================

VALID_TIMEFRAMES = [
    ("1m", "1m"), ("5m", "5m"), ("15m", "15m"), ("30m", "30m"),
    ("1h", "1h"), ("4h", "4h"), ("12h", "12h"),
    ("1d", "1d"), ("7d", "7d"),
    ("2h", "2h"),   # proves no enum restriction
    ("60m", "60m"),
    ("999d", "999d"),
]


class TestTimeframeSuccess:
    @pytest.mark.parametrize("raw,expected", VALID_TIMEFRAMES)
    def test_construction_and_value(self, raw, expected):
        tf = Timeframe(raw)
        assert tf.value == expected

    @pytest.mark.parametrize("raw,_", VALID_TIMEFRAMES)
    def test_str(self, raw, _):
        assert str(Timeframe(raw)) == raw

    def test_equality(self):
        assert Timeframe("1h") == Timeframe("1h")
        assert Timeframe("1h") != Timeframe("4h")

    def test_hashable(self):
        s = {Timeframe("1h"), Timeframe("1h"), Timeframe("4h")}
        assert len(s) == 2

    def test_frozen(self):
        with pytest.raises(Exception):
            Timeframe("1h").value = "2h"  # type: ignore[misc]


INVALID_TIMEFRAMES = [
    "", "m", "h1", "1", "1M", " 1h", "1h ", "0h", "-1h", "1w",
    "1hour", "1.5h", "0m", "00h",
]


class TestTimeframeFailure:
    @pytest.mark.parametrize("raw", INVALID_TIMEFRAMES)
    def test_rejected(self, raw):
        with pytest.raises(ValueError):
            Timeframe(raw)


# ===================================================================
# D. Crypto instruments
# ===================================================================


class TestCryptoInstrument:
    def test_spot_btc_usdt(self):
        inst = Instrument.crypto(
            venue="BINANCE", symbol="BTC",
            base_currency="BTC", quote_currency="USDT",
            market_type=MarketType.SPOT,
        )
        assert inst.canonical_id == "CRYPTO:BINANCE:SPOT:BTC-USDT"
        assert inst.asset_class == AssetClass.CRYPTO
        assert inst.venue == "BINANCE"
        assert inst.symbol == "BTC"
        assert inst.base_currency == "BTC"
        assert inst.quote_currency == "USDT"
        assert inst.market_type == MarketType.SPOT
        assert inst.trading_currency is None
        assert inst.timezone == "UTC"

    def test_perpetual_btc_usdt(self):
        inst = Instrument.crypto(
            venue="BINANCE", symbol="BTC",
            base_currency="BTC", quote_currency="USDT",
            market_type=MarketType.PERPETUAL,
        )
        assert inst.canonical_id == "CRYPTO:BINANCE:PERPETUAL:BTC-USDT"
        assert inst.market_type == MarketType.PERPETUAL

    def test_spot_vs_perpetual_inequality(self):
        spot = Instrument.crypto(
            venue="BINANCE", symbol="BTC",
            base_currency="BTC", quote_currency="USDT",
            market_type=MarketType.SPOT,
        )
        perp = Instrument.crypto(
            venue="BINANCE", symbol="BTC",
            base_currency="BTC", quote_currency="USDT",
            market_type=MarketType.PERPETUAL,
        )
        assert spot != perp
        assert hash(spot) != hash(perp)

    def test_normalises_uppercase(self):
        inst = Instrument.crypto(
            venue="BINANCE", symbol="btc",
            base_currency="btc", quote_currency="usdt",
            market_type=MarketType.SPOT,
        )
        assert inst.symbol == "BTC"
        assert inst.base_currency == "BTC"
        assert inst.quote_currency == "USDT"

    def test_rejects_missing_base(self):
        with pytest.raises(ValueError):
            Instrument.crypto(
                venue="BINANCE", symbol="BTC",
                base_currency="", quote_currency="USDT",
                market_type=MarketType.SPOT,
            )

    def test_rejects_trading_currency(self):
        with pytest.raises(TypeError):
            Instrument.crypto(
                venue="BINANCE", symbol="BTC",
                base_currency="BTC", quote_currency="USDT",
                market_type=MarketType.SPOT,
                trading_currency="USDT",
            )

    def test_rejects_wrong_canonical_id(self):
        with pytest.raises(ValueError):
            Instrument(
                canonical_id="EQUITY:BINANCE:BTC",
                asset_class=AssetClass.CRYPTO,
                venue="BINANCE", symbol="BTC",
                base_currency="BTC", quote_currency="USDT",
                market_type=MarketType.SPOT,
            )

    def test_provider_absent(self):
        inst = Instrument.crypto(
            venue="BINANCE", symbol="BTC",
            base_currency="BTC", quote_currency="USDT",
            market_type=MarketType.SPOT,
        )
        assert not hasattr(inst, "provider")


# ===================================================================
# E. Equity instruments
# ===================================================================


class TestEquityInstrument:
    def test_thyao(self):
        inst = Instrument.equity(
            venue="XIST", symbol="THYAO",
            trading_currency="TRY",
        )
        assert inst.canonical_id == "EQUITY:XIST:THYAO"
        assert inst.asset_class == AssetClass.EQUITY
        assert inst.market_type is None
        assert inst.base_currency is None
        assert inst.quote_currency is None
        assert inst.trading_currency == "TRY"

    def test_aapl(self):
        inst = Instrument.equity(
            venue="XNAS", symbol="AAPL",
            trading_currency="USD",
        )
        assert inst.canonical_id == "EQUITY:XNAS:AAPL"

    def test_without_trading_currency(self):
        inst = Instrument.equity(venue="XIST", symbol="THYAO")
        assert inst.canonical_id == "EQUITY:XIST:THYAO"
        assert inst.trading_currency is None

    def test_rejects_market_type(self):
        with pytest.raises(TypeError):
            Instrument.equity(
                venue="XIST", symbol="THYAO",
                market_type=MarketType.SPOT,
            )

    def test_rejects_base_currency(self):
        with pytest.raises(TypeError):
            Instrument.equity(
                venue="XIST", symbol="THYAO",
                base_currency="THYAO",
            )

    def test_rejects_crypto_canonical_id(self):
        with pytest.raises(ValueError):
            Instrument(
                canonical_id="CRYPTO:XIST:SPOT:THYAO-TRY",
                asset_class=AssetClass.EQUITY,
                venue="XIST", symbol="THYAO",
                trading_currency="TRY",
            )


# ===================================================================
# F & G. ETF and Index
# ===================================================================


class TestETF:
    def test_spy(self):
        inst = Instrument.etf(
            venue="ARCX", symbol="SPY",
            trading_currency="USD",
        )
        assert inst.canonical_id == "ETF:ARCX:SPY"
        assert inst.asset_class == AssetClass.ETF
        assert inst.market_type is None


class TestIndex:
    def test_xu100(self):
        inst = Instrument.index(venue="XIST", symbol="XU100")
        assert inst.canonical_id == "INDEX:XIST:XU100"
        assert inst.asset_class == AssetClass.INDEX
        assert inst.market_type is None

    def test_rejects_crypto_fields(self):
        with pytest.raises(TypeError):
            Instrument.index(
                venue="XIST", symbol="XU100",
                base_currency="XU100",
            )


# ===================================================================
# H. Equality / hash
# ===================================================================


class TestEqualityAndHash:
    def test_same_id_different_metadata_equal(self):
        a = Instrument.equity(
            venue="XIST", symbol="THYAO",
            trading_currency="TRY",
            display_name="THY",
            timezone="Europe/Istanbul",
        )
        b = Instrument.equity(
            venue="XIST", symbol="THYAO",
            trading_currency="USD",      # different metadata
            display_name="Turkish Airlines",
            timezone="UTC",
        )
        assert a == b
        assert hash(a) == hash(b)
        assert len({a, b}) == 1

    def test_different_id_unequal(self):
        a = Instrument.equity(venue="XIST", symbol="THYAO")
        b = Instrument.equity(venue="XNAS", symbol="AAPL")
        assert a != b
        assert hash(a) != hash(b)

    def test_non_instrument_returns_notimplemented(self):
        a = Instrument.equity(venue="XIST", symbol="THYAO")
        assert a != "EQUITY:XIST:THYAO"
        assert a != 42
        assert a is not None

    def test_set_deduplication(self):
        a = Instrument.equity(venue="XIST", symbol="THYAO",
                              display_name="A")
        b = Instrument.equity(venue="XIST", symbol="THYAO",
                              display_name="B")
        assert len({a, b}) == 1

    def test_dict_key(self):
        a = Instrument.equity(venue="XIST", symbol="THYAO",
                              display_name="A")
        b = Instrument.equity(venue="XIST", symbol="THYAO",
                              display_name="B")
        d = {a: 1}
        assert d[b] == 1


# ===================================================================
# I. Canonical consistency
# ===================================================================


class TestCanonicalConsistency:
    def test_wrong_venue_rejected(self):
        with pytest.raises(ValueError):
            Instrument.equity(venue="XNAS", symbol="THYAO").__class__(  # type: ignore[call-arg]
                canonical_id="EQUITY:XIST:THYAO",
                asset_class=AssetClass.EQUITY,
                venue="XNAS", symbol="THYAO",
            )

    def test_wrong_crypto_market_type_rejected(self):
        with pytest.raises(ValueError):
            Instrument(
                canonical_id="CRYPTO:BINANCE:PERPETUAL:BTC-USDT",
                asset_class=AssetClass.CRYPTO,
                venue="BINANCE", symbol="BTC",
                base_currency="BTC", quote_currency="USDT",
                market_type=MarketType.SPOT,  # contradicts canonical_id
            )

    def test_equity_id_on_crypto_rejected(self):
        with pytest.raises(ValueError):
            Instrument(
                canonical_id="EQUITY:BINANCE:BTC",
                asset_class=AssetClass.CRYPTO,
                venue="BINANCE", symbol="BTC",
                base_currency="BTC", quote_currency="USDT",
                market_type=MarketType.SPOT,
            )


# ===================================================================
# J. Venue
# ===================================================================


class TestVenue:
    @pytest.mark.parametrize("venue", [
        "BINANCE", "XIST", "XNAS", "XNYS", "ARCX",
    ])
    def test_valid(self, venue):
        inst = Instrument.equity(venue=venue, symbol="TEST")
        assert inst.venue == venue

    def test_factory_normalises_lowercase(self):
        """Factory normalises lowercase venue to uppercase."""
        inst = Instrument.equity(venue="xist", symbol="TEST")
        assert inst.venue == "XIST"

    @pytest.mark.parametrize("venue", ["", " ", "X IST"])
    def test_factory_rejects_invalid(self, venue):
        with pytest.raises(ValueError):
            Instrument.equity(venue=venue, symbol="TEST")

    @pytest.mark.parametrize("venue", ["", " ", "xist", "X IST"])
    def test_direct_constructor_rejects_invalid(self, venue):
        with pytest.raises(ValueError):
            Instrument(
                canonical_id="EQUITY:XNAS:TEST",
                asset_class=AssetClass.EQUITY,
                venue=venue, symbol="TEST",
            )


# ===================================================================
# K. Timezone
# ===================================================================


class TestTimezone:
    @pytest.mark.parametrize("tz", [
        "UTC", "Europe/Istanbul", "America/New_York",
    ])
    def test_valid(self, tz):
        inst = Instrument.equity(venue="XIST", symbol="THYAO",
                                 timezone=tz)
        assert inst.timezone == tz

    def test_invalid(self):
        with pytest.raises(ValueError):
            Instrument.equity(venue="XIST", symbol="THYAO",
                              timezone="Not/A_Timezone")


# ===================================================================
# L. ProviderInstrument
# ===================================================================


class TestProviderInstrument:
    def test_valid_construction(self):
        inst = Instrument.crypto(
            venue="BINANCE", symbol="BTC",
            base_currency="BTC", quote_currency="USDT",
            market_type=MarketType.SPOT,
        )
        pi = ProviderInstrument(
            instrument=inst, provider="CCXT_BINANCE",
            provider_symbol="BTC/USDT",
            provider_venue_id="binance",
        )
        assert pi.instrument is inst
        assert pi.provider == "CCXT_BINANCE"
        assert pi.is_delisted is False

    def test_frozen_immutability(self):
        inst = Instrument.crypto(
            venue="BINANCE", symbol="BTC",
            base_currency="BTC", quote_currency="USDT",
            market_type=MarketType.SPOT,
        )
        pi = ProviderInstrument(
            instrument=inst, provider="CCXT_BINANCE",
            provider_symbol="BTC/USDT",
            provider_venue_id="binance",
        )
        with pytest.raises(Exception):
            pi.provider_symbol = "ETH/USDT"  # type: ignore[misc]

    def test_empty_provider_rejected(self):
        inst = Instrument.crypto(
            venue="BINANCE", symbol="BTC",
            base_currency="BTC", quote_currency="USDT",
            market_type=MarketType.SPOT,
        )
        with pytest.raises(ValueError):
            ProviderInstrument(
                instrument=inst, provider="",
                provider_symbol="BTC/USDT",
                provider_venue_id="binance",
            )
        with pytest.raises(ValueError):
            ProviderInstrument(
                instrument=inst, provider="CCXT_BINANCE",
                provider_symbol="",
                provider_venue_id="binance",
            )
        with pytest.raises(ValueError):
            ProviderInstrument(
                instrument=inst, provider="CCXT_BINANCE",
                provider_symbol="BTC/USDT",
                provider_venue_id="",
            )

    def test_one_instrument_two_providers(self):
        inst = Instrument.crypto(
            venue="BINANCE", symbol="BTC",
            base_currency="BTC", quote_currency="USDT",
            market_type=MarketType.SPOT,
        )
        p1 = ProviderInstrument(
            instrument=inst, provider="CCXT_BINANCE",
            provider_symbol="BTC/USDT",
            provider_venue_id="binance",
        )
        p2 = ProviderInstrument(
            instrument=inst, provider="OTHER",
            provider_symbol="BTC-USD",
            provider_venue_id="other_ex",
        )
        assert p1.instrument == p2.instrument
        assert p1.provider != p2.provider

    def test_provider_metadata_does_not_alter_instrument_identity(self):
        inst = Instrument.crypto(
            venue="BINANCE", symbol="BTC",
            base_currency="BTC", quote_currency="USDT",
            market_type=MarketType.SPOT,
        )
        pi = ProviderInstrument(
            instrument=inst, provider="CCXT_BINANCE",
            provider_symbol="BTC/USDT",
            provider_venue_id="binance",
        )
        assert pi.instrument == inst

    def test_no_generic_metadata_field(self):
        inst = Instrument.crypto(
            venue="BINANCE", symbol="BTC",
            base_currency="BTC", quote_currency="USDT",
            market_type=MarketType.SPOT,
        )
        pi = ProviderInstrument(
            instrument=inst, provider="CCXT_BINANCE",
            provider_symbol="BTC/USDT",
            provider_venue_id="binance",
        )
        assert not hasattr(pi, "metadata")


# ===================================================================
# M. VenueSessionInfo
# ===================================================================


class TestVenueSessionInfo:
    def test_24_7_crypto(self):
        vsi = VenueSessionInfo(
            venue="BINANCE", timezone="UTC", is_24_7=True,
            trading_days=(1, 2, 3, 4, 5, 6, 7),
        )
        assert vsi.is_24_7
        assert vsi.regular_open_local is None
        assert vsi.regular_close_local is None
        assert len(vsi.trading_days) == 7  # type: ignore[arg-type]

    def test_session_based_bist(self):
        vsi = VenueSessionInfo(
            venue="XIST", timezone="Europe/Istanbul",
            regular_open_local="10:00",
            regular_close_local="18:00",
            trading_days=(1, 2, 3, 4, 5),
        )
        assert not vsi.is_24_7
        assert vsi.regular_open_local == "10:00"
        assert vsi.regular_close_local == "18:00"

    def test_session_based_nyse(self):
        vsi = VenueSessionInfo(
            venue="XNYS", timezone="America/New_York",
            regular_open_local="09:30",
            regular_close_local="16:00",
            trading_days=(1, 2, 3, 4, 5),
        )
        assert str(vsi.regular_open_local) == "09:30"  # type: ignore[arg-type]

    def test_invalid_timezone(self):
        with pytest.raises(ValueError):
            VenueSessionInfo(
                venue="XIST", timezone="Not/A_Zone",
                regular_open_local="10:00",
                regular_close_local="18:00",
            )

    @pytest.mark.parametrize("bad", [
        "9:30", "24:00", "12:60", "09.30", "9.30",
    ])
    def test_invalid_hh_mm(self, bad):
        with pytest.raises(ValueError):
            VenueSessionInfo(
                venue="XIST", timezone="Europe/Istanbul",
                regular_open_local=bad,
                regular_close_local="18:00",
            )

    def test_duplicate_trading_day_rejected(self):
        with pytest.raises(ValueError):
            VenueSessionInfo(
                venue="XIST", timezone="Europe/Istanbul",
                trading_days=(1, 1, 2, 3, 4, 5),
            )

    @pytest.mark.parametrize("bad", [0, 8, -1])
    def test_trading_day_out_of_range(self, bad):
        with pytest.raises(ValueError):
            VenueSessionInfo(
                venue="XIST", timezone="Europe/Istanbul",
                trading_days=(1, bad),
            )

    def test_frozen_immutability(self):
        vsi = VenueSessionInfo(venue="BINANCE", timezone="UTC",
                               is_24_7=True)
        with pytest.raises(Exception):
            vsi.is_24_7 = False  # type: ignore[misc]

    def test_empty_trading_days_rejected(self):
        with pytest.raises(ValueError):
            VenueSessionInfo(
                venue="XIST", timezone="Europe/Istanbul",
                trading_days=(),
            )


# ===================================================================
# N. InstrumentSearchResult
# ===================================================================


class TestInstrumentSearchResult:
    def test_valid(self):
        inst = Instrument.equity(venue="XIST", symbol="THYAO",
                                 trading_currency="TRY",
                                 display_name="Turk Hava Yollari")
        pi = ProviderInstrument(
            instrument=inst, provider="CCXT_BINANCE",
            provider_symbol="THYAO.IS",
            provider_venue_id="xist",
        )
        sr = InstrumentSearchResult(
            instrument=inst,
            provider_instrument=pi,
            display_name=inst.display_name or inst.symbol,
        )
        assert sr.instrument == inst
        assert sr.provider_instrument is pi
        assert sr.display_name

    def test_mismatched_instrument_rejected(self):
        inst = Instrument.equity(venue="XIST", symbol="THYAO")
        other = Instrument.equity(venue="XNAS", symbol="AAPL")
        pi = ProviderInstrument(
            instrument=inst, provider="CCXT",
            provider_symbol="THYAO", provider_venue_id="xist",
        )
        with pytest.raises(ValueError):
            InstrumentSearchResult(
                instrument=other,
                provider_instrument=pi,
                display_name="THY",
            )

    def test_empty_display_name_rejected(self):
        inst = Instrument.equity(venue="XIST", symbol="THYAO")
        pi = ProviderInstrument(
            instrument=inst, provider="CCXT",
            provider_symbol="THYAO", provider_venue_id="xist",
        )
        with pytest.raises(ValueError):
            InstrumentSearchResult(
                instrument=inst, provider_instrument=pi,
                display_name="",
            )

    def test_frozen_immutability(self):
        inst = Instrument.equity(venue="XIST", symbol="THYAO")
        pi = ProviderInstrument(
            instrument=inst, provider="CCXT",
            provider_symbol="THYAO", provider_venue_id="xist",
        )
        sr = InstrumentSearchResult(
            instrument=inst, provider_instrument=pi,
            display_name="THY",
        )
        with pytest.raises(Exception):
            sr.display_name = "New"  # type: ignore[misc]


# ===================================================================
# Phase 2A1 correction tests
# ===================================================================


class TestCryptoSymbolBaseConsistency:
    def test_symbol_equals_base_accepted(self):
        inst = Instrument.crypto(
            venue="BINANCE", symbol="BTC",
            base_currency="BTC", quote_currency="USDT",
            market_type=MarketType.SPOT,
        )
        assert inst.symbol == "BTC"
        assert inst.symbol == inst.base_currency

    def test_symbol_not_equal_base_rejected_by_factory(self):
        with pytest.raises(ValueError):
            Instrument.crypto(
                venue="BINANCE", symbol="ETH",
                base_currency="BTC", quote_currency="USDT",
                market_type=MarketType.SPOT,
            )

    def test_symbol_not_equal_base_rejected_direct(self):
        with pytest.raises(ValueError):
            Instrument(
                canonical_id="CRYPTO:BINANCE:SPOT:BTC-USDT",
                asset_class=AssetClass.CRYPTO,
                venue="BINANCE", symbol="ETH",
                base_currency="BTC", quote_currency="USDT",
                market_type=MarketType.SPOT,
            )


class TestDirectConstructorCasing:
    @pytest.mark.parametrize("field,value,label", [
        ("symbol", "thyao", "symbol"),
        ("base_currency", "btc", "base_currency"),
        ("quote_currency", "usdt", "quote_currency"),
        ("trading_currency", "try", "trading_currency"),
    ])
    def test_lowercase_rejected(self, field, value, label):
        kwargs: dict = {
            "canonical_id": "EQUITY:XIST:THYAO",
            "asset_class": AssetClass.EQUITY,
            "venue": "XIST",
            "symbol": "THYAO",
        }
        kwargs[field] = value
        with pytest.raises(ValueError):
            Instrument(**kwargs)

    def test_factories_produce_uppercase(self):
        inst = Instrument.crypto(
            venue="binance", symbol="btc",
            base_currency="btc", quote_currency="usdt",
            market_type=MarketType.SPOT,
        )
        assert inst.venue == "BINANCE"
        assert inst.symbol == "BTC"
        assert inst.base_currency == "BTC"
        assert inst.quote_currency == "USDT"
        assert inst.canonical_id == "CRYPTO:BINANCE:SPOT:BTC-USDT"


class TestVenueSessionInfoVenue:
    def test_shares_venue_validation_with_instrument(self):
        """Same invalid venues rejected by both types."""
        for bad in ["", " ", "xist"]:
            with pytest.raises(ValueError):
                VenueSessionInfo(
                    venue=bad, timezone="UTC", is_24_7=True)

    def test_valid_venues_accepted(self):
        for v in ["BINANCE", "XIST", "XNAS"]:
            VenueSessionInfo(venue=v, timezone="UTC", is_24_7=True)


class TestTradingDays:
    def test_tuple_accepted(self):
        vsi = VenueSessionInfo(
            venue="XIST", timezone="Europe/Istanbul",
            trading_days=(1, 2, 3, 4, 5),
        )
        assert vsi.trading_days == (1, 2, 3, 4, 5)

    def test_full_week_accepted(self):
        vsi = VenueSessionInfo(
            venue="BINANCE", timezone="UTC", is_24_7=True,
            trading_days=(1, 2, 3, 4, 5, 6, 7),
        )
        assert len(vsi.trading_days) == 7  # type: ignore[arg-type]

    def test_list_rejected(self):
        with pytest.raises(ValueError):
            VenueSessionInfo(
                venue="XIST", timezone="Europe/Istanbul",
                trading_days=[1, 2, 3, 4, 5],  # type: ignore[arg-type]
            )

    def test_empty_tuple_rejected(self):
        with pytest.raises(ValueError):
            VenueSessionInfo(
                venue="XIST", timezone="Europe/Istanbul",
                trading_days=(),
            )

    def test_bool_element_rejected(self):
        with pytest.raises(ValueError):
            VenueSessionInfo(
                venue="XIST", timezone="Europe/Istanbul",
                trading_days=(True, 2, 3),  # type: ignore[arg-type]
            )

    @pytest.mark.parametrize("bad", [0, 8])
    def test_out_of_range_rejected(self, bad):
        with pytest.raises(ValueError):
            VenueSessionInfo(
                venue="XIST", timezone="Europe/Istanbul",
                trading_days=(1, bad),
            )

    def test_duplicate_rejected(self):
        with pytest.raises(ValueError):
            VenueSessionInfo(
                venue="XIST", timezone="Europe/Istanbul",
                trading_days=(1, 1, 2, 3, 4, 5),
            )


class TestSessionTimesRegardlessOfIs247:
    def test_none_accepted_when_24_7(self):
        vsi = VenueSessionInfo(
            venue="BINANCE", timezone="UTC", is_24_7=True)
        assert vsi.regular_open_local is None
        assert vsi.regular_close_local is None

    def test_valid_times_with_24_7_accepted(self):
        vsi = VenueSessionInfo(
            venue="BINANCE", timezone="UTC", is_24_7=True,
            regular_open_local="00:00",
            regular_close_local="23:59",
        )
        assert vsi.regular_open_local == "00:00"

    @pytest.mark.parametrize("bad", ["9:30", "24:00", "09.30"])
    def test_invalid_hhmm_rejected_regardless_of_is_24_7(self, bad):
        with pytest.raises(ValueError):
            VenueSessionInfo(
                venue="BINANCE", timezone="UTC", is_24_7=True,
                regular_open_local=bad,
            )


class TestWhitespaceOnlyRejected:
    def test_provider_whitespace_only_rejected(self):
        inst = Instrument.crypto(
            venue="BINANCE", symbol="BTC",
            base_currency="BTC", quote_currency="USDT",
            market_type=MarketType.SPOT,
        )
        for bad in ["", "   "]:
            with pytest.raises(ValueError):
                ProviderInstrument(
                    instrument=inst, provider=bad,
                    provider_symbol="BTC/USDT",
                    provider_venue_id="binance",
                )

    def test_display_name_whitespace_only_rejected(self):
        inst = Instrument.equity(venue="XIST", symbol="THYAO")
        pi = ProviderInstrument(
            instrument=inst, provider="CCXT",
            provider_symbol="THYAO", provider_venue_id="xist",
        )
        for bad in ["", "   "]:
            with pytest.raises(ValueError):
                InstrumentSearchResult(
                    instrument=inst, provider_instrument=pi,
                    display_name=bad,
                )
