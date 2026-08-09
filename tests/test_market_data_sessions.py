"""Tests for Phase 2A4A — session metadata lookup."""

from __future__ import annotations

import pytest

from trade_tool.instruments import VenueSessionInfo
from trade_tool.market_data.sessions import get_venue_session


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
        assert get_venue_session("XIST") is None

    def test_nasdaq_returns_none(self):
        assert get_venue_session("XNAS") is None

    def test_empty_string_returns_none(self):
        assert get_venue_session("") is None

    def test_result_is_frozen(self):
        """VenueSessionInfo is a frozen dataclass — cannot mutate."""
        result = get_venue_session("BINANCE")
        with pytest.raises(Exception):
            result.is_24_7 = False  # type: ignore[misc]
