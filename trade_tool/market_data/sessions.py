"""Static venue-session metadata.

Phase 2A5B: conservative equity regular-session templates for XIST
(Borsa Istanbul, Europe/Istanbul, full session 10:00-18:10: continuous
auction 10:00-18:00, closing and single-price phases 18:00-18:10) and
XNAS/XNYS (Nasdaq/NYSE, America/New_York, regular market 09:30-16:00,
Monday-Friday), alongside the Binance 24/7 crypto session.

Limitations of these equity templates:

* They describe only the regular weekday session window.
* Exchange holidays, exceptional closures and half-day schedules are not
  represented.
* Extended, pre-market and post-market sessions are not represented.
* Callers must not infer authoritative freshness, candle completion or
  missing-candle gaps from these weekday templates alone.
"""

from __future__ import annotations

from trade_tool.instruments import VenueSessionInfo

# ---------------------------------------------------------------------------
# Known sessions
# ---------------------------------------------------------------------------

_BINANCE_SESSION = VenueSessionInfo(
    venue="BINANCE",
    timezone="UTC",
    is_24_7=True,
    regular_open_local=None,
    regular_close_local=None,
    trading_days=None,
)

# Conservative regular-session templates only.  See module docstring for the
# limitations (holidays, closures, half-days, extended sessions, freshness).
_XIST_SESSION = VenueSessionInfo(
    venue="XIST",
    timezone="Europe/Istanbul",
    is_24_7=False,
    regular_open_local="10:00",
    regular_close_local="18:10",
    trading_days=(1, 2, 3, 4, 5),
)

_XNAS_SESSION = VenueSessionInfo(
    venue="XNAS",
    timezone="America/New_York",
    is_24_7=False,
    regular_open_local="09:30",
    regular_close_local="16:00",
    trading_days=(1, 2, 3, 4, 5),
)

_XNYS_SESSION = VenueSessionInfo(
    venue="XNYS",
    timezone="America/New_York",
    is_24_7=False,
    regular_open_local="09:30",
    regular_close_local="16:00",
    trading_days=(1, 2, 3, 4, 5),
)

# Immutable internal mapping
_VENUES: dict[str, VenueSessionInfo] = {
    "BINANCE": _BINANCE_SESSION,
    "XIST": _XIST_SESSION,
    "XNAS": _XNAS_SESSION,
    "XNYS": _XNYS_SESSION,
}


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def get_venue_session(venue: str) -> VenueSessionInfo | None:
    """Return the ``VenueSessionInfo`` for *venue*, or ``None`` if unknown.

    The returned object is immutable (frozen dataclass).  Callers cannot
    mutate the shared session metadata.
    """
    return _VENUES.get(venue)
