"""Tests for venue session metadata lookup.

Covers the Binance 24/7 crypto session (Phase 2A4A) and the conservative
equity regular-session templates for XIST, XNAS and XNYS (Phase 2A5B).
These are metadata-only templates: no freshness, candle-completion or
missing-candle-gap derivation is tested or implied.
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from trade_tool.instruments import VenueSessionInfo
from trade_tool.market_data.sessions import get_venue_session

WINTER_DAY = date(2024, 1, 15)
SUMMER_DAY = date(2024, 7, 15)


class TestGetVenueSession:
    def test_binance_returns_session_info(self):
        result = get_venue_session("BINANCE")
        assert result is not None
        assert isinstance(result, VenueSessionInfo)

    def test_binance_venue_exact(self):
        result = get_venue_session("BINANCE")
        assert result.venue == "BINANCE"

    def test_binance_timezone_utc(self):
        result = get_venue_session("BINANCE")
        assert result.timezone == "UTC"

    def test_binance_is_24_7(self):
        result = get_venue_session("BINANCE")
        assert result.is_24_7 is True

    def test_binance_no_session_times(self):
        result = get_venue_session("BINANCE")
        assert result.regular_open_local is None
        assert result.regular_close_local is None
        assert result.trading_days is None

    def test_unknown_venue_returns_none(self):
        assert get_venue_session("XETR") is None

    def test_other_unknown_venue_returns_none(self):
        assert get_venue_session("XXXX") is None

    def test_empty_string_returns_none(self):
        assert get_venue_session("") is None

    def test_result_is_frozen(self):
        """VenueSessionInfo is a frozen dataclass — cannot mutate."""
        result = get_venue_session("BINANCE")
        with pytest.raises(Exception):
            result.is_24_7 = False  # type: ignore[misc]


class TestEquitySessions:
    @pytest.mark.parametrize(
        ("venue", "expected"),
        [
            (
                "XIST",
                VenueSessionInfo(
                    venue="XIST",
                    timezone="Europe/Istanbul",
                    is_24_7=False,
                    regular_open_local="10:00",
                    regular_close_local="18:10",
                    trading_days=(1, 2, 3, 4, 5),
                ),
            ),
            (
                "XNAS",
                VenueSessionInfo(
                    venue="XNAS",
                    timezone="America/New_York",
                    is_24_7=False,
                    regular_open_local="09:30",
                    regular_close_local="16:00",
                    trading_days=(1, 2, 3, 4, 5),
                ),
            ),
            (
                "XNYS",
                VenueSessionInfo(
                    venue="XNYS",
                    timezone="America/New_York",
                    is_24_7=False,
                    regular_open_local="09:30",
                    regular_close_local="16:00",
                    trading_days=(1, 2, 3, 4, 5),
                ),
            ),
        ],
    )
    def test_equity_venue_fields_exact(self, venue, expected):
        result = get_venue_session(venue)
        assert result is not None
        assert result.venue == expected.venue
        assert result.timezone == expected.timezone
        assert result.is_24_7 == expected.is_24_7
        assert result.regular_open_local == expected.regular_open_local
        assert result.regular_close_local == expected.regular_close_local
        assert result.trading_days == expected.trading_days

    @pytest.mark.parametrize("venue", ["XIST", "XNAS", "XNYS"])
    def test_equity_session_is_not_24_7(self, venue):
        result = get_venue_session(venue)
        assert result is not None
        assert result.is_24_7 is False

    @pytest.mark.parametrize("venue", ["XIST", "XNAS", "XNYS"])
    def test_equity_session_weekdays_only(self, venue):
        result = get_venue_session(venue)
        assert result is not None
        assert result.trading_days == (1, 2, 3, 4, 5)

    @pytest.mark.parametrize("venue", ["XIST", "XNAS", "XNYS"])
    def test_equity_result_is_frozen(self, venue):
        """Equity session metadata is immutable — cannot mutate."""
        result = get_venue_session(venue)
        assert result is not None
        with pytest.raises(Exception):
            result.regular_open_local = "11:00"  # type: ignore[misc]


class TestEquityTimezoneMetadata:
    @pytest.mark.parametrize(
        "venue, tz_name",
        [
            ("XIST", "Europe/Istanbul"),
            ("XNAS", "America/New_York"),
            ("XNYS", "America/New_York"),
            ("BINANCE", "UTC"),
        ],
    )
    def test_zoneinfo_accepts_venue_timezone(self, venue, tz_name):
        """IANA timezone names must construct through ``zoneinfo``."""
        info = get_venue_session(venue)
        assert info is not None
        assert info.timezone == tz_name
        assert ZoneInfo(tz_name).key == tz_name

    @pytest.mark.parametrize("venue", ["XNAS", "XNYS"])
    def test_new_york_winter_open_is_utc_minus_5(self, venue):
        """2024-01-15 is EST (UTC-5): 09:30 local == 14:30 UTC."""
        info = get_venue_session(venue)
        assert info is not None
        local = datetime.combine(
            WINTER_DAY,
            time.fromisoformat(info.regular_open_local),
            tzinfo=ZoneInfo(info.timezone),
        )
        assert local.utcoffset() == timedelta(hours=-5)
        assert local.astimezone(timezone.utc) == datetime(
            2024, 1, 15, 14, 30, tzinfo=timezone.utc
        )

    @pytest.mark.parametrize("venue", ["XNAS", "XNYS"])
    def test_new_york_summer_open_is_utc_minus_4(self, venue):
        """2024-07-15 is EDT (UTC-4): 09:30 local == 13:30 UTC."""
        info = get_venue_session(venue)
        assert info is not None
        local = datetime.combine(
            SUMMER_DAY,
            time.fromisoformat(info.regular_open_local),
            tzinfo=ZoneInfo(info.timezone),
        )
        assert local.utcoffset() == timedelta(hours=-4)
        assert local.astimezone(timezone.utc) == datetime(
            2024, 7, 15, 13, 30, tzinfo=timezone.utc
        )

    def test_istanbul_utc_plus_3_both_winter_and_summer(self):
        """Istanbul is UTC+3 year-round (since 2016): 10:00 local == 07:00 UTC
        on both fixed dates."""
        info = get_venue_session("XIST")
        assert info is not None
        winter_local = datetime.combine(
            WINTER_DAY,
            time.fromisoformat(info.regular_open_local),
            tzinfo=ZoneInfo(info.timezone),
        )
        summer_local = datetime.combine(
            SUMMER_DAY,
            time.fromisoformat(info.regular_open_local),
            tzinfo=ZoneInfo(info.timezone),
        )
        assert winter_local.utcoffset() == timedelta(hours=3)
        assert summer_local.utcoffset() == timedelta(hours=3)
        assert winter_local.astimezone(timezone.utc) == datetime(
            2024, 1, 15, 7, 0, tzinfo=timezone.utc
        )
        assert summer_local.astimezone(timezone.utc) == datetime(
            2024, 7, 15, 7, 0, tzinfo=timezone.utc
        )


class TestNoServiceTimingDerivation:
    def test_equity_template_gates_freshness_derivation(self):
        """MarketDataService gates enrichment on ``is_24_7``: with equity
        templates ``is_24_7 is False``, the service must NOT derive equity
        freshness, candle completion or missing-candle gaps from these
        weekday templates."""
        result = get_venue_session("XIST")
        assert result is not None
        assert result.is_24_7 is False
