"""Market-data diagnostics and session-aware freshness analysis (Gate A).

Provides safe diagnostics for regular exchange trading sessions (XIST, XNAS, XNYS),
data freshness classification that respects weekends and non-trading hours,
and provider-neutral health representations.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time as dt_time, timedelta, timezone
from enum import Enum
from typing import Any
import zoneinfo

from trade_tool.market_data.provider import DataFreshness, MarketDataResult
from trade_tool.market_data.sessions import get_venue_session


class ProviderHealthStatus(str, Enum):
    """Provider-neutral operational health classification."""

    UNCONFIGURED = "UNCONFIGURED"
    CONFIGURED = "CONFIGURED"
    RATE_LIMITED = "RATE_LIMITED"
    ERROR = "ERROR"


@dataclass(frozen=True)
class EquityDailyDiagnostics:
    """Safe, detailed session and freshness diagnostics for an equity result."""

    venue: str
    timezone: str
    venue_local_time: str
    is_session_open: bool
    session_status: str
    latest_candle_time: str
    latest_candle_date: str
    freshness: str
    freshness_reason: str
    limitations: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "venue": self.venue,
            "timezone": self.timezone,
            "venue_local_time": self.venue_local_time,
            "is_session_open": self.is_session_open,
            "session_status": self.session_status,
            "latest_candle_time": self.latest_candle_time,
            "latest_candle_date": self.latest_candle_date,
            "freshness": self.freshness,
            "freshness_reason": self.freshness_reason,
            "limitations": self.limitations,
        }


def _parse_time_str(time_str: str) -> dt_time:
    """Parse 'HH:MM' string into a datetime.time object."""
    parts = time_str.strip().split(":")
    return dt_time(int(parts[0]), int(parts[1]))


def _get_most_recent_expected_trading_date(
    current_local_dt: datetime,
    session_open_time: dt_time,
    trading_days: tuple[int, ...],
) -> date:
    """Determine the most recent completed or active trading session date.

    If current time is before session open on a trading day, today's session has
    not yet started, so the expected most recent trading session is the previous
    trading day.
    """
    check_dt = current_local_dt
    # If today is a trading day, but the session has not opened yet,
    # the most recent session is yesterday or earlier.
    if check_dt.isoweekday() in trading_days and check_dt.time() < session_open_time:
        check_dt -= timedelta(days=1)

    # Roll back until we land on a recognized trading day (e.g. Mon-Fri)
    while check_dt.isoweekday() not in trading_days:
        check_dt -= timedelta(days=1)

    return check_dt.date()


def diagnose_equity_daily_freshness(
    result: MarketDataResult,
    now_utc: datetime | None = None,
) -> EquityDailyDiagnostics:
    """Classify daily equity candle freshness and venue session status.

    Does NOT use naive 'today != candle day => stale' logic. Properly accounts
    for weekends, non-trading hours, and local venue timezones (such as
    Europe/Istanbul for XIST).

    Args:
        result: The MarketDataResult to diagnose.
        now_utc: Optional UTC datetime for evaluation. Defaults to current UTC time.

    Returns:
        EquityDailyDiagnostics containing venue status, candle date, and freshness details.
    """
    eval_now = now_utc if now_utc is not None else datetime.now(timezone.utc)
    if eval_now.tzinfo is None or eval_now.utcoffset() != timedelta(0):
        raise ValueError("now_utc must be a timezone-aware UTC datetime")

    venue = result.instrument.venue
    session_info = get_venue_session(venue)

    # Default fallback for unknown venues
    tz_name = session_info.timezone if session_info is not None else "UTC"
    try:
        venue_tz = zoneinfo.ZoneInfo(tz_name)
    except Exception:
        venue_tz = timezone.utc

    venue_local_dt = eval_now.astimezone(venue_tz)
    weekday = venue_local_dt.isoweekday()  # 1=Mon, ..., 7=Sun

    trading_days = session_info.trading_days if (session_info and session_info.trading_days) else (1, 2, 3, 4, 5)
    open_str = session_info.regular_open_local if session_info else "10:00"
    close_str = session_info.regular_close_local if session_info else "18:00"

    open_time = _parse_time_str(open_str) if open_str else dt_time(10, 0)
    close_time = _parse_time_str(close_str) if close_str else dt_time(18, 0)

    # Determine session status
    if weekday not in trading_days:
        is_open = False
        session_status = f"Closed (Weekend / non-trading day {venue_local_dt.strftime('%A')})"
    else:
        current_time = venue_local_dt.time()
        if current_time < open_time:
            is_open = False
            session_status = f"Closed (Pre-market; opens at {open_str} {tz_name})"
        elif current_time <= close_time:
            is_open = True
            session_status = f"Open (Regular session {open_str}-{close_str} {tz_name})"
        else:
            is_open = False
            session_status = f"Closed (Post-market; closed at {close_str} {tz_name})"

    # Analyze candle timestamp
    last_candle_time = result.last_candle_time
    candle_date = last_candle_time.date()

    expected_recent_date = _get_most_recent_expected_trading_date(
        venue_local_dt, open_time, trading_days
    )

    days_lag = (expected_recent_date - candle_date).days

    if days_lag <= 0:
        # Candle is from today or the most recent expected trading day
        freshness = "FRESH"
        freshness_reason = (
            f"Latest candle ({candle_date}) matches expected most recent trading session "
            f"({expected_recent_date})."
        )
    elif days_lag == 1 and is_open:
        # If session is currently in progress, having previous session's EOD candle
        # is standard behavior for EOD providers before market close.
        freshness = "FRESH"
        freshness_reason = (
            f"Latest candle ({candle_date}) is from the previous completed session; "
            f"current session ({expected_recent_date}) is in progress."
        )
    else:
        freshness = "STALE"
        freshness_reason = (
            f"Latest candle ({candle_date}) lags expected trading date "
            f"({expected_recent_date}) by {days_lag} calendar day(s)."
        )

    limitations = (
        "Session evaluated against static regular-session templates (Monday-Friday). "
        "Exchange holidays, exceptional closures, and half-day schedules are not represented. "
        "Weekends and off-hours are not flagged as stale data errors."
    )

    return EquityDailyDiagnostics(
        venue=venue,
        timezone=tz_name,
        venue_local_time=venue_local_dt.isoformat(),
        is_session_open=is_open,
        session_status=session_status,
        latest_candle_time=last_candle_time.isoformat(),
        latest_candle_date=str(candle_date),
        freshness=freshness,
        freshness_reason=freshness_reason,
        limitations=limitations,
    )
