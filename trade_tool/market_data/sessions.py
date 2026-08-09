"""Static venue-session metadata.

Phase 2A4A: Binance 24/7 crypto session only.  Equity sessions are Phase 2A5+.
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

# Immutable internal mapping
_VENUES: dict[str, VenueSessionInfo] = {
    "BINANCE": _BINANCE_SESSION,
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
