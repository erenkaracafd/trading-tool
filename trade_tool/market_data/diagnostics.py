"""Market-data diagnostics and conservative session-aware freshness analysis (Gate A).

Provides conservative diagnostics for regular exchange trading sessions (XIST, XNAS, XNYS),
session-aware daily candle freshness classification based on static weekday session templates,
and provider-neutral health representations.

In accordance with trade_tool/market_data/sessions.py, static templates do NOT represent
exchange holidays, exceptional closures, or half-days. Consequently, freshness states
are conservative assessments (CURRENT / POSSIBLY_STALE / UNKNOWN) rather than exchange-calendar
authoritative classifications.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time as dt_time, timedelta, timezone
from enum import Enum
from typing import Any
import zoneinfo

from trade_tool.market_data.provider import MarketDataResult
from trade_tool.market_data.sessions import get_venue_session


class ProviderHealthStatus(str, Enum):
    """Provider-neutral operational health classification."""

    UNCONFIGURED = "UNCONFIGURED"
    CONFIGURED = "CONFIGURED"
    RATE_LIMITED = "RATE_LIMITED"
    ERROR = "ERROR"


class EquityDailyFreshnessState(str, Enum):
    """Conservative, non-authoritative assessment of daily equity candle freshness.

    Derived from static regular weekday session templates only. Does NOT claim
    authoritative exchange-calendar knowledge because holidays, half-days,
    and exceptional closures are unrepresented in static templates.
    """

    CURRENT = "CURRENT"
    POSSIBLY_STALE = "POSSIBLY_STALE"
    UNKNOWN = "UNKNOWN"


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
    expected_completed_session_date: str
    freshness_state: EquityDailyFreshnessState
    freshness_reason: str
    limitations: str

    @property
    def freshness(self) -> str:
        """String representation of freshness state for diagnostic reporting."""
        return self.freshness_state.value

    def to_dict(self) -> dict[str, Any]:
        return {
            "venue": self.venue,
            "timezone": self.timezone,
            "venue_local_time": self.venue_local_time,
            "is_session_open": self.is_session_open,
            "session_status": self.session_status,
            "latest_candle_time": self.latest_candle_time,
            "latest_candle_date": self.latest_candle_date,
            "expected_completed_session_date": self.expected_completed_session_date,
            "freshness": self.freshness_state.value,
            "freshness_state": self.freshness_state.value,
            "freshness_reason": self.freshness_reason,
            "limitations": self.limitations,
        }


def _parse_time_str(time_str: str) -> dt_time:
    """Parse 'HH:MM' string into a datetime.time object."""
    parts = time_str.strip().split(":")
    return dt_time(int(parts[0]), int(parts[1]))


def _previous_trading_day(d: date, trading_days: tuple[int, ...]) -> date:
    """Step backward day-by-day until landing on a trading day strictly before d."""
    curr = d - timedelta(days=1)
    while curr.isoweekday() not in trading_days:
        curr -= timedelta(days=1)
    return curr


def _count_expected_trading_days_between(
    earlier: date, later: date, trading_days: tuple[int, ...]
) -> int:
    """Count how many weekday trading days fall in the half-open interval (earlier, later]."""
    if earlier >= later:
        return 0
    count = 0
    curr = earlier + timedelta(days=1)
    while curr <= later:
        if curr.isoweekday() in trading_days:
            count += 1
        curr += timedelta(days=1)
    return count


def diagnose_equity_daily_freshness(
    result: MarketDataResult,
    now_utc: datetime | None = None,
) -> EquityDailyDiagnostics:
    """Classify daily equity candle freshness and venue session status conservatively.

    Does NOT use naive 'today != candle day => stale' logic or calendar-day math.
    Reasons in terms of completed and in-progress weekday trading sessions.
    Acknowledges limitations of static session templates (unrepresented holidays,
    closures, and provider publication latencies).

    Args:
        result: The MarketDataResult to diagnose.
        now_utc: Optional UTC datetime for evaluation. Defaults to current UTC time.

    Returns:
        EquityDailyDiagnostics containing venue status, candle date, and conservative freshness details.
    """
    eval_now = now_utc if now_utc is not None else datetime.now(timezone.utc)
    if eval_now.tzinfo is None or eval_now.utcoffset() != timedelta(0):
        raise ValueError("now_utc must be a timezone-aware UTC datetime")

    venue = result.instrument.venue
    session_info = get_venue_session(venue)

    static_limitations = (
        f"Derived from static regular weekday session template for venue '{venue}'. "
        "Exchange holidays, half-days, exceptional closures, and provider EOD publication "
        "delays are not represented in static templates. This assessment is advisory and "
        "conservative, not exchange-calendar authoritative."
    )

    if session_info is None:
        last_candle_time = result.last_candle_time
        return EquityDailyDiagnostics(
            venue=venue,
            timezone="UNKNOWN",
            venue_local_time=eval_now.isoformat(),
            is_session_open=False,
            session_status="Unknown venue session",
            latest_candle_time=last_candle_time.isoformat(),
            latest_candle_date=str(last_candle_time.date()),
            expected_completed_session_date="UNKNOWN",
            freshness_state=EquityDailyFreshnessState.UNKNOWN,
            freshness_reason=f"No session template found for venue '{venue}'.",
            limitations=static_limitations,
        )

    tz_name = session_info.timezone or "UTC"
    try:
        venue_tz = zoneinfo.ZoneInfo(tz_name)
    except Exception:
        venue_tz = timezone.utc

    venue_local_dt = eval_now.astimezone(venue_tz)
    today = venue_local_dt.date()
    weekday = venue_local_dt.isoweekday()  # 1=Mon, ..., 7=Sun

    trading_days = session_info.trading_days if session_info.trading_days else (1, 2, 3, 4, 5)
    open_str = session_info.regular_open_local or "10:00"
    close_str = session_info.regular_close_local or "18:00"

    open_time = _parse_time_str(open_str)
    close_time = _parse_time_str(close_str)

    # 1. Determine session status and expected completed trading session date
    if weekday not in trading_days:
        is_open = False
        session_status = f"Closed (Weekend / non-trading day {venue_local_dt.strftime('%A')})"
        expected_completed_session = _previous_trading_day(today, trading_days)
    else:
        current_time = venue_local_dt.time()
        if current_time < open_time:
            is_open = False
            session_status = f"Closed (Pre-market; opens at {open_str} {tz_name})"
            expected_completed_session = _previous_trading_day(today, trading_days)
        elif current_time <= close_time:
            is_open = True
            session_status = f"Open (Regular session {open_str}-{close_str} {tz_name})"
            expected_completed_session = _previous_trading_day(today, trading_days)
        else:
            is_open = False
            session_status = f"Closed (Post-market; closed at {close_str} {tz_name})"
            expected_completed_session = today

    # 2. Analyze candle date vs session expectations
    last_candle_time = result.last_candle_time
    candle_date = last_candle_time.date()

    if candle_date > today:
        freshness_state = EquityDailyFreshnessState.UNKNOWN
        freshness_reason = (
            f"Latest candle timestamp ({candle_date}) is in the future relative to venue date ({today})."
        )
    elif candle_date == today:
        # Today's daily candle (forming intraday or finalized after close)
        freshness_state = EquityDailyFreshnessState.CURRENT
        freshness_reason = (
            f"Latest candle ({candle_date}) matches current venue trading day ({today})."
        )
    elif candle_date == expected_completed_session:
        # Matches the expected completed weekday session
        freshness_state = EquityDailyFreshnessState.CURRENT
        if is_open:
            freshness_reason = (
                f"Latest candle ({candle_date}) matches previous completed trading session; "
                f"current session ({today}) is in progress."
            )
        elif weekday not in trading_days:
            freshness_reason = (
                f"Latest candle ({candle_date}) matches last completed weekday session ({expected_completed_session})."
            )
        elif current_time < open_time:
            freshness_reason = (
                f"Latest candle ({candle_date}) matches previous completed trading session ({expected_completed_session}) "
                f"before today's market open."
            )
        else:
            freshness_reason = (
                f"Latest candle ({candle_date}) matches today's completed session ({expected_completed_session})."
            )
    elif (
        weekday in trading_days
        and current_time > close_time
        and candle_date == _previous_trading_day(today, trading_days)
    ):
        # Post-market on a trading day: today's session has closed, but provider publication
        # latency for EOD candles is unknown. Therefore previous session's candle is still considered plausible/current.
        freshness_state = EquityDailyFreshnessState.CURRENT
        freshness_reason = (
            f"Latest candle ({candle_date}) matches previous completed trading session; "
            f"today's session ({today}) has closed, but provider EOD candle publication may be pending."
        )
    elif candle_date < expected_completed_session:
        # Candle is older than the expected completed session
        baseline_for_missed = (
            _previous_trading_day(today, trading_days)
            if (weekday in trading_days and current_time > close_time)
            else expected_completed_session
        )
        missed_sessions = _count_expected_trading_days_between(
            candle_date, baseline_for_missed, trading_days
        )

        if missed_sessions >= 1:
            freshness_state = EquityDailyFreshnessState.POSSIBLY_STALE
            freshness_reason = (
                f"Latest candle ({candle_date}) is {missed_sessions} expected weekday session(s) behind "
                f"the expected completed session ({baseline_for_missed}). "
                f"May indicate delayed provider data or unrepresented exchange holiday(s)."
            )
        else:
            freshness_state = EquityDailyFreshnessState.CURRENT
            freshness_reason = (
                f"Latest candle ({candle_date}) is within expected template session window."
            )
    else:
        freshness_state = EquityDailyFreshnessState.UNKNOWN
        freshness_reason = f"Candle date ({candle_date}) does not align with template expectations."

    return EquityDailyDiagnostics(
        venue=venue,
        timezone=tz_name,
        venue_local_time=venue_local_dt.isoformat(),
        is_session_open=is_open,
        session_status=session_status,
        latest_candle_time=last_candle_time.isoformat(),
        latest_candle_date=str(candle_date),
        expected_completed_session_date=str(expected_completed_session),
        freshness_state=freshness_state,
        freshness_reason=freshness_reason,
        limitations=static_limitations,
    )
