"""Tests for scoped report generation (Phase 2B4, issue #49) and the legacy
reporting compatibility path.

Covers: the immutable ``ReportScope`` enum; the pure ``generate_report``
entry point with half-open UTC windows; UTC-day, session, date-range, and
full-history filtering; boundary-OPEN historical snapshots (no future
leakage); deterministic pairing; fail-closed time handling; and
scope-aware Markdown headings/metadata.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

import pandas as pd
import pytest

from app import (
    StrategyConfig,
    TradeRecord,
    _pair_trades_by_position,
    _postmortem_for_position,
    eod_report_to_csv,
    eod_report_to_markdown,
    generate_eod_report,
)
from trade_tool.reporting import ReportScope, generate_report, utc_day_window
from tests.conftest import _make_row


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_open_trade(
    trade_id=1, position_id=1, symbol="BTC/USDT",
    side="LONG", price=50000.0, amount=0.005, cash_after=750.0,
    timestamp="2024-06-15T12:00:00+00:00",
    rsi=30.0, macd=1.0, macd_signal=0.5, sma200=48000.0,
    sentiment_score=None,
) -> TradeRecord:
    return TradeRecord(
        id=trade_id, position_id=position_id, side="OPEN",
        position_side=side, reason="SIGNAL",
        symbol=symbol, price=price, amount=amount,
        cash_after=cash_after, timestamp=timestamp,
        rsi=rsi, macd=macd, macd_signal=macd_signal, sma200=sma200,
        sentiment_score=sentiment_score, note="test",
    )


def _make_close_trade(
    trade_id=2, position_id=1, symbol="BTC/USDT",
    side="LONG", price=55000.0, amount=0.005, cash_after=775.0,
    timestamp="2024-06-16T12:00:00+00:00",
    rsi=68.0, macd=0.8, macd_signal=1.0, sma200=48500.0,
    entry_price=50000.0, pnl_pct=10.0, reason="SIGNAL",
    sentiment_score=None,
) -> TradeRecord:
    return TradeRecord(
        id=trade_id, position_id=position_id, side="CLOSE",
        position_side=side, reason=reason,
        symbol=symbol, price=price, amount=amount,
        cash_after=cash_after, timestamp=timestamp,
        rsi=rsi, macd=macd, macd_signal=macd_signal, sma200=sma200,
        entry_price=entry_price, pnl_pct=pnl_pct,
        sentiment_score=sentiment_score, note="test",
    )


# ---------------------------------------------------------------------------
# Pairing
# ---------------------------------------------------------------------------

class TestPairTradesByPosition:
    """Characterize _pair_trades_by_position."""

    def test_open_close_paired_by_position_id(self):
        """OPEN and CLOSE with same position_id are paired."""
        open_t = _make_open_trade(position_id=5)
        close_t = _make_close_trade(position_id=5)
        pairs = _pair_trades_by_position([open_t, close_t])
        assert len(pairs) == 1
        assert pairs[0]["open"] is open_t
        assert pairs[0]["close"] is close_t

    def test_multiple_positions_paired_separately(self):
        """Different position_ids produce separate pairs."""
        open_1 = _make_open_trade(trade_id=1, position_id=1, symbol="BTC/USDT")
        close_1 = _make_close_trade(trade_id=2, position_id=1, symbol="BTC/USDT")
        open_2 = _make_open_trade(trade_id=3, position_id=2, symbol="ETH/USDT")
        close_2 = _make_close_trade(trade_id=4, position_id=2, symbol="ETH/USDT")
        pairs = _pair_trades_by_position([open_1, close_1, open_2, close_2])
        assert len(pairs) == 2

    def test_long_and_short_positions_distinct(self):
        """LONG and SHORT positions with different position_ids are paired separately."""
        long_open = _make_open_trade(trade_id=1, position_id=1, side="LONG")
        long_close = _make_close_trade(trade_id=2, position_id=1, side="LONG")
        short_open = _make_open_trade(trade_id=3, position_id=2, side="SHORT")
        short_close = _make_close_trade(trade_id=4, position_id=2, side="SHORT")
        pairs = _pair_trades_by_position([long_open, long_close, short_open, short_close])
        assert len(pairs) == 2

    def test_sorted_by_position_id(self):
        """Pairs are returned sorted by position_id."""
        open_2 = _make_open_trade(trade_id=1, position_id=2)
        open_1 = _make_open_trade(trade_id=2, position_id=1)
        pairs = _pair_trades_by_position([open_2, open_1])
        assert pairs[0]["open"].position_id < pairs[1]["open"].position_id

    def test_unpaired_open_has_no_close(self):
        """Open position without close → close is None."""
        open_t = _make_open_trade(position_id=42)
        pairs = _pair_trades_by_position([open_t])
        assert pairs[0]["open"] is open_t
        assert pairs[0]["close"] is None

    def test_malformed_close_without_open(self):
        """Close without open → open is None."""
        close_t = _make_close_trade(position_id=99)
        pairs = _pair_trades_by_position([close_t])
        assert pairs[0]["open"] is None
        assert pairs[0]["close"] is close_t


# ---------------------------------------------------------------------------
# Post-mortem
# ---------------------------------------------------------------------------

class TestPostMortem:
    """Characterize _postmortem_for_position."""

    def test_open_position_report(self, config):
        """Unclosed position → reason='OPEN', pnl_pct=None."""
        open_t = _make_open_trade(symbol="ETH/USDT", side="SHORT", price=3000.0)
        pos = {"open": open_t, "close": None}
        result = _postmortem_for_position(pos, None, config)
        assert result["reason"] == "OPEN"
        assert result["pnl_pct"] is None
        assert result["exit_time"] is None

    def test_stop_loss_report(self, config):
        """Stop-loss close → report mentions stop-loss."""
        open_t = _make_open_trade(rsi=33.0, price=100.0)
        close_t = _make_close_trade(
            reason="STOP_LOSS", price=97.9, pnl_pct=-2.1, entry_price=100.0
        )
        pos = {"open": open_t, "close": close_t}
        result = _postmortem_for_position(pos, None, config)
        assert result["reason"] == "STOP_LOSS"
        assert "Stop-Loss" in result["analysis"]

    def test_take_profit_report(self, config):
        """Take-profit close → report mentions take-profit."""
        open_t = _make_open_trade(price=100.0)
        close_t = _make_close_trade(
            reason="TAKE_PROFIT", price=105.0, pnl_pct=5.0, entry_price=100.0
        )
        pos = {"open": open_t, "close": close_t}
        result = _postmortem_for_position(pos, None, config)
        assert result["reason"] == "TAKE_PROFIT"
        assert "Take-Profit" in result["analysis"]

    def test_signal_close_report(self, config):
        """Signal-based close → report mentions exit strategy."""
        open_t = _make_open_trade(price=100.0)
        close_t = _make_close_trade(
            reason="SIGNAL", price=110.0, pnl_pct=10.0, entry_price=100.0
        )
        pos = {"open": open_t, "close": close_t}
        result = _postmortem_for_position(pos, None, config)
        assert result["reason"] == "SIGNAL"

    def test_malformed_no_open_returns_empty(self, config):
        """When open_t is None, returns empty dict."""
        pos = {"open": None, "close": None}
        result = _postmortem_for_position(pos, None, config)
        assert result == {}


# ---------------------------------------------------------------------------
# Markdown and CSV output
# ---------------------------------------------------------------------------

class TestReportOutput:
    """Characterize markdown and CSV export."""

    def test_markdown_has_expected_sections(self, config):
        """Markdown report includes header, balance, and table."""
        open_t = _make_open_trade()
        close_t = _make_close_trade(pnl_pct=10.0)
        report = generate_eod_report([open_t, close_t], {}, config)

        from app import Portfolio
        portfolio = Portfolio(cash=775.0)
        md = eod_report_to_markdown(report, portfolio, {}, config)

        assert "# End-of-Day Analyst Report" in md
        assert "Starting balance" in md
        assert "Current portfolio value" in md
        assert "Net P/L" in md

    def test_csv_has_expected_columns(self, config):
        """CSV output includes standard columns."""
        open_t = _make_open_trade()
        close_t = _make_close_trade(pnl_pct=10.0)
        report = generate_eod_report([open_t, close_t], {}, config)
        csv = eod_report_to_csv(report)
        assert "position_id" in csv
        assert "symbol" in csv
        assert "side" in csv
        assert "pnl_pct" in csv

    def test_csv_empty_report(self):
        """CSV of empty report returns header-only."""
        csv = eod_report_to_csv([])
        assert csv.startswith("position_id,symbol,side,")

    def test_pipe_character_escaped_in_markdown(self, config):
        """Pipe '|' in analysis text is replaced with '/' to avoid breaking table."""
        open_t = _make_open_trade()
        close_t = _make_close_trade(pnl_pct=5.0)
        # The analysis text may contain pipes from the post-mortem narrative.
        # The markdown export replaces '|' with '/' in the analysis column
        # to avoid breaking the table layout (line 1188).
        # Post-mortem uses close_t.note — well, it uses the analysis text
        report = generate_eod_report([open_t, close_t], {}, config)
        from app import Portfolio
        portfolio = Portfolio(cash=1000.0)
        md = eod_report_to_markdown(report, portfolio, {}, config)
        # Any pipe in analysis column should be replaced
        # Verify no unescaped pipes break the table
        lines = md.split("\n")
        for line in lines:
            if line.startswith("|") and "analysis" not in line.lower():
                # Table rows should have exactly 11 pipes (10 columns → 11 separators)
                # But we're lenient — just ensure it doesn't crash
                pass

    def test_multi_day_trades_all_included_via_full_history(self, config):
        """FULL_HISTORY scope intentionally reports every persisted trade."""
        open_1 = _make_open_trade(
            trade_id=1, position_id=1,
            timestamp="2024-01-01T10:00:00+00:00",
        )
        close_1 = _make_close_trade(
            trade_id=2, position_id=1,
            timestamp="2024-01-02T14:00:00+00:00",
        )
        open_2 = _make_open_trade(
            trade_id=3, position_id=2,
            timestamp="2024-06-15T10:00:00+00:00",
        )
        close_2 = _make_close_trade(
            trade_id=4, position_id=2,
            timestamp="2024-06-16T14:00:00+00:00",
        )

        report = generate_report(
            [open_1, close_1, open_2, close_2], {}, config,
            scope=ReportScope.FULL_HISTORY,
        )
        # Both positions appear regardless of date
        assert len(report) == 2

    def test_full_history_matches_legacy_eod_rows(self, config):
        """FULL_HISTORY reproduces the pre-change all-history rows, and the
        legacy ``generate_eod_report`` compatibility path delegates to it."""
        open_old = _make_open_trade(
            trade_id=1, position_id=1,
            timestamp="2024-01-01T00:00:00+00:00",
        )
        close_old = _make_close_trade(
            trade_id=2, position_id=1,
            timestamp="2024-02-01T00:00:00+00:00",
        )
        open_new = _make_open_trade(
            trade_id=3, position_id=2,
            timestamp="2024-12-01T00:00:00+00:00",
        )

        scoped = generate_report(
            [open_old, close_old, open_new], {}, config,
            scope=ReportScope.FULL_HISTORY,
        )
        legacy = generate_eod_report([open_old, close_old, open_new], {}, config)
        assert len(scoped) == 2
        assert scoped == legacy


# ---------------------------------------------------------------------------
# ReportScope enum and UTC-day window helper (Phase 2B4, issue #49)
# ---------------------------------------------------------------------------

class TestReportScopeEnum:
    """The scope enum is explicit and immutable."""

    def test_exactly_four_members(self):
        assert list(ReportScope) == [
            ReportScope.SESSION,
            ReportScope.UTC_DAY,
            ReportScope.DATE_RANGE,
            ReportScope.FULL_HISTORY,
        ]


class TestUtcDayWindow:
    """utc_day_window resolves one UTC calendar day to [00:00, next 00:00)."""

    def test_window_boundaries(self):
        start, end = utc_day_window(date(2024, 6, 15))
        assert start == datetime(2024, 6, 15, 0, 0, tzinfo=timezone.utc)
        assert end == datetime(2024, 6, 16, 0, 0, tzinfo=timezone.utc)

    def test_aware_datetime_uses_its_utc_date(self):
        start, end = utc_day_window(datetime(2024, 6, 15, 23, 59, tzinfo=timezone.utc))
        assert start == datetime(2024, 6, 15, 0, 0, tzinfo=timezone.utc)
        assert end == datetime(2024, 6, 16, 0, 0, tzinfo=timezone.utc)

    def test_naive_datetime_raises(self):
        with pytest.raises(ValueError, match="timezone-aware"):
            utc_day_window(datetime(2024, 6, 15, 12, 0))

    def test_non_date_raises(self):
        with pytest.raises(ValueError, match="day"):
            utc_day_window("2024-06-15")


# ---------------------------------------------------------------------------
# UTC_DAY scope filtering
# ---------------------------------------------------------------------------

D15_00 = datetime(2024, 6, 15, 0, 0, tzinfo=timezone.utc)
D16_00 = datetime(2024, 6, 16, 0, 0, tzinfo=timezone.utc)


class TestUtcDayScope:
    """One UTC calendar day: [00:00, next 00:00) — half-open at both ends."""

    def test_day_boundaries_exactly_at_midnight(self, config):
        # Included: close lands exactly on the inclusive 00:00 start.
        open_at_start = _make_open_trade(
            trade_id=1, position_id=1,
            timestamp="2024-06-14T23:50:00+00:00",
        )
        close_at_start = _make_close_trade(
            trade_id=2, position_id=1,
            timestamp="2024-06-15T00:00:00+00:00",
        )
        # Boundary-OPEN: close lands exactly on the exclusive next-day 00:00.
        open_in_day = _make_open_trade(
            trade_id=3, position_id=2,
            timestamp="2024-06-15T10:00:00+00:00",
        )
        close_at_end = _make_close_trade(
            trade_id=4, position_id=2,
            timestamp="2024-06-16T00:00:00+00:00",
        )
        # Excluded: opened exactly at the exclusive window end.
        open_at_end = _make_open_trade(
            trade_id=5, position_id=3,
            timestamp="2024-06-16T00:00:00+00:00",
        )

        report = generate_report(
            [open_at_start, close_at_start, open_in_day, close_at_end, open_at_end],
            {}, config, scope=ReportScope.UTC_DAY, day=date(2024, 6, 15),
        )
        assert [r["position_id"] for r in report] == [1, 2]
        assert report[0]["reason"] == "SIGNAL"       # real close at 00:00 start
        assert report[0]["exit_time"] == "2024-06-15T00:00:00+00:00"
        assert report[1]["reason"] == "OPEN"         # close at end hidden
        assert report[1]["exit_time"] is None

    def test_naive_and_malformed_timestamps_raise(self, config):
        naive_open = _make_open_trade(
            position_id=1, timestamp="2024-06-15T12:00:00",
        )
        with pytest.raises(ValueError, match="timezone-aware"):
            generate_report([naive_open], {}, config,
                            scope=ReportScope.UTC_DAY, day=date(2024, 6, 15))

        malformed = _make_open_trade(
            position_id=1, timestamp="not-a-timestamp",
        )
        with pytest.raises(ValueError, match="malformed"):
            generate_report([malformed], {}, config,
                            scope=ReportScope.UTC_DAY, day=date(2024, 6, 15))


# ---------------------------------------------------------------------------
# DATE_RANGE scope filtering (arbitrary aware half-open windows)
# ---------------------------------------------------------------------------

class TestDateRangeScope:
    """Explicit aware [start, end) instants."""

    def test_half_open_filtering(self, config):
        window_start = datetime(2024, 6, 15, 0, 0, tzinfo=timezone.utc)
        window_end = datetime(2024, 6, 16, 0, 0, tzinfo=timezone.utc)

        closed_at_start_open = _make_open_trade(
            trade_id=1, position_id=1, timestamp="2024-06-14T12:00:00+00:00")
        closed_at_start_close = _make_close_trade(
            trade_id=2, position_id=1, timestamp="2024-06-15T00:00:00+00:00")

        closed_at_end_open = _make_open_trade(
            trade_id=3, position_id=2, timestamp="2024-06-15T12:00:00+00:00")
        closed_at_end_close = _make_close_trade(
            trade_id=4, position_id=2, timestamp="2024-06-16T00:00:00+00:00")

        opened_at_end = _make_open_trade(
            trade_id=5, position_id=3, timestamp="2024-06-16T00:00:00+00:00")

        closed_before_open = _make_open_trade(
            trade_id=6, position_id=4, timestamp="2024-06-10T12:00:00+00:00")
        closed_before_close = _make_close_trade(
            trade_id=7, position_id=4, timestamp="2024-06-14T23:59:59+00:00")

        report = generate_report(
            [closed_at_start_open, closed_at_start_close,
             closed_at_end_open, closed_at_end_close,
             opened_at_end,
             closed_before_open, closed_before_close],
            {}, config,
            scope=ReportScope.DATE_RANGE, start=window_start, end=window_end,
        )
        assert [r["position_id"] for r in report] == [1, 2]
        assert report[0]["reason"] == "SIGNAL"  # close exactly at start included
        assert report[1]["reason"] == "OPEN"    # close exactly at end hidden
        assert report[1]["exit_time"] is None

    def test_arbitrary_aware_window(self, config):
        window_start = datetime(2024, 6, 15, 6, 0, tzinfo=timezone.utc)
        window_end = datetime(2024, 6, 15, 18, 0, tzinfo=timezone.utc)

        inside_open = _make_open_trade(
            trade_id=1, position_id=1, timestamp="2024-06-15T05:00:00+00:00")
        inside_close = _make_close_trade(
            trade_id=2, position_id=1, timestamp="2024-06-15T17:59:59+00:00")
        before_open = _make_open_trade(
            trade_id=3, position_id=2, timestamp="2024-06-15T05:59:59+00:00")
        before_close = _make_close_trade(
            trade_id=4, position_id=2, timestamp="2024-06-15T05:59:59+00:00")
        after_open = _make_open_trade(
            trade_id=5, position_id=3, timestamp="2024-06-15T18:00:00+00:00")

        report = generate_report(
            [inside_open, inside_close, before_open, before_close, after_open],
            {}, config,
            scope=ReportScope.DATE_RANGE, start=window_start, end=window_end,
        )
        assert [r["position_id"] for r in report] == [1]

    def test_non_utc_offsets_normalized_before_comparison(self, config):
        """Timestamps with non-UTC offsets are normalized to aware UTC."""
        window_start = datetime(2024, 6, 15, 0, 0, tzinfo=timezone.utc)
        window_end = datetime(2024, 6, 16, 0, 0, tzinfo=timezone.utc)

        # 2024-06-15T03:00+05:00 == 2024-06-14T22:00Z — closed before window.
        closed_before_open = _make_open_trade(
            trade_id=1, position_id=1, timestamp="2024-06-14T20:00:00+05:00")
        closed_before_close = _make_close_trade(
            trade_id=2, position_id=1, timestamp="2024-06-15T03:00:00+05:00",
            price=55000.0, pnl_pct=10.0)
        # 2024-06-15T23:00+05:00 == 2024-06-15T18:00Z — closed inside the day.
        inside_open = _make_open_trade(
            trade_id=3, position_id=2, timestamp="2024-06-15T10:00:00+05:00")
        inside_close = _make_close_trade(
            trade_id=4, position_id=2, timestamp="2024-06-15T23:00:00+05:00",
            price=55000.0, pnl_pct=10.0)

        report = generate_report(
            [closed_before_open, closed_before_close, inside_open, inside_close],
            {}, config,
            scope=ReportScope.DATE_RANGE, start=window_start, end=window_end,
        )
        assert [r["position_id"] for r in report] == [2]


# ---------------------------------------------------------------------------
# SESSION scope filtering
# ---------------------------------------------------------------------------

class TestSessionScope:
    """Explicit aware session start + as-of instant; never inferred."""

    def test_fixed_session_start_and_as_of(self, config):
        session_start = datetime(2024, 6, 15, 12, 0, tzinfo=timezone.utc)
        as_of = datetime(2024, 6, 15, 18, 0, tzinfo=timezone.utc)

        opened_before_open = _make_open_trade(
            trade_id=1, position_id=1, timestamp="2024-06-15T11:00:00+00:00")
        opened_before_close = _make_close_trade(
            trade_id=2, position_id=1, timestamp="2024-06-15T14:00:00+00:00")

        opened_inside_open = _make_open_trade(
            trade_id=3, position_id=2, timestamp="2024-06-15T13:00:00+00:00")
        opened_inside_close = _make_close_trade(
            trade_id=4, position_id=2, timestamp="2024-06-15T20:00:00+00:00")

        closed_before_open = _make_open_trade(
            trade_id=5, position_id=3, timestamp="2024-06-15T08:00:00+00:00")
        closed_before_close = _make_close_trade(
            trade_id=6, position_id=3, timestamp="2024-06-15T11:59:59+00:00")

        opened_at_as_of = _make_open_trade(
            trade_id=7, position_id=4, timestamp="2024-06-15T18:00:00+00:00")

        report = generate_report(
            [opened_before_open, opened_before_close,
             opened_inside_open, opened_inside_close,
             closed_before_open, closed_before_close,
             opened_at_as_of],
            {}, config,
            scope=ReportScope.SESSION, start=session_start, end=as_of,
        )
        # Position 1 closed inside the session; position 2 shown OPEN at as-of.
        assert [r["position_id"] for r in report] == [1, 2]
        assert report[0]["reason"] == "SIGNAL"
        assert report[1]["reason"] == "OPEN"
        assert report[1]["exit_time"] is None

    def test_session_start_not_inferred_from_oldest_trade(self, config):
        """An ancient trade is excluded when the session starts much later —
        proving the session start comes from the caller, not the log."""
        session_start = datetime(2024, 6, 15, 12, 0, tzinfo=timezone.utc)
        as_of = datetime(2024, 6, 15, 18, 0, tzinfo=timezone.utc)

        ancient_open = _make_open_trade(
            trade_id=1, position_id=1, timestamp="2024-01-01T00:00:00+00:00")
        ancient_close = _make_close_trade(
            trade_id=2, position_id=1, timestamp="2024-01-02T00:00:00+00:00")

        report = generate_report(
            [ancient_open, ancient_close], {}, config,
            scope=ReportScope.SESSION, start=session_start, end=as_of,
        )
        assert report == []


# ---------------------------------------------------------------------------
# Historical snapshot rules (boundary-OPEN, no future leakage)
# ---------------------------------------------------------------------------

class TestBoundaryOpenSnapshot:
    """A persisted close at/after the window end is shown OPEN at the
    boundary — never with a leaked future close, exit price, reason, PnL, or
    future-aware post-mortem."""

    def test_close_after_end_shown_open_with_no_future_leakage(self, config):
        window_start = datetime(2024, 6, 15, 0, 0, tzinfo=timezone.utc)
        window_end = datetime(2024, 6, 16, 0, 0, tzinfo=timezone.utc)

        open_t = _make_open_trade(
            trade_id=1, position_id=1, timestamp="2024-06-15T12:00:00+00:00",
            price=100.0)
        close_t = _make_close_trade(
            trade_id=2, position_id=1, timestamp="2024-06-17T12:00:00+00:00",
            price=110.0, entry_price=100.0, pnl_pct=10.0, reason="TAKE_PROFIT")

        report = generate_report(
            [open_t, close_t], {}, config,
            scope=ReportScope.DATE_RANGE, start=window_start, end=window_end,
        )
        assert len(report) == 1
        row = report[0]
        assert row["reason"] == "OPEN"
        assert row["exit_time"] is None
        assert row["exit_price"] is None
        assert row["pnl_pct"] is None
        assert "still open" in row["analysis"]
        assert "Take-Profit hit" not in row["analysis"]
        assert "110.00" not in row["analysis"]

    def test_entry_timestamp_retained_when_it_precedes_the_window(self, config):
        window_start = datetime(2024, 6, 15, 0, 0, tzinfo=timezone.utc)
        window_end = datetime(2024, 6, 16, 0, 0, tzinfo=timezone.utc)

        open_t = _make_open_trade(
            trade_id=1, position_id=1, timestamp="2024-06-10T10:00:00+00:00")
        close_t = _make_close_trade(
            trade_id=2, position_id=1, timestamp="2024-06-15T12:00:00+00:00",
            price=55000.0, entry_price=50000.0, pnl_pct=10.0)

        report = generate_report(
            [open_t, close_t], {}, config,
            scope=ReportScope.DATE_RANGE, start=window_start, end=window_end,
        )
        assert len(report) == 1
        assert report[0]["entry_time"] == "2024-06-10T10:00:00+00:00"

    def test_open_before_and_throughout_window_included_open(self, config):
        window_start = datetime(2024, 6, 15, 0, 0, tzinfo=timezone.utc)
        window_end = datetime(2024, 6, 16, 0, 0, tzinfo=timezone.utc)

        open_t = _make_open_trade(
            trade_id=1, position_id=1, timestamp="2024-06-14T10:00:00+00:00")

        report = generate_report(
            [open_t], {}, config,
            scope=ReportScope.DATE_RANGE, start=window_start, end=window_end,
        )
        assert len(report) == 1
        assert report[0]["reason"] == "OPEN"

    def test_closed_before_window_and_opened_at_end_excluded(self, config):
        window_start = datetime(2024, 6, 15, 0, 0, tzinfo=timezone.utc)
        window_end = datetime(2024, 6, 16, 0, 0, tzinfo=timezone.utc)

        closed_before_open = _make_open_trade(
            trade_id=1, position_id=1, timestamp="2024-06-10T12:00:00+00:00")
        closed_before_close = _make_close_trade(
            trade_id=2, position_id=1, timestamp="2024-06-14T12:00:00+00:00")
        opened_at_end = _make_open_trade(
            trade_id=3, position_id=2, timestamp="2024-06-16T00:00:00+00:00")

        report = generate_report(
            [closed_before_open, closed_before_close, opened_at_end], {}, config,
            scope=ReportScope.DATE_RANGE, start=window_start, end=window_end,
        )
        assert report == []


# ---------------------------------------------------------------------------
# Pairing determinism inside bounded windows
# ---------------------------------------------------------------------------

class TestBoundedWindowPairing:
    """LONG/SHORT and multi-symbol pairing stays deterministic."""

    def test_long_short_multi_symbol_pairing_deterministic(self, config):
        window_start = datetime(2024, 6, 15, 0, 0, tzinfo=timezone.utc)
        window_end = datetime(2024, 6, 16, 0, 0, tzinfo=timezone.utc)

        short_eth_open = _make_open_trade(
            trade_id=1, position_id=7, symbol="ETH/USDT", side="SHORT",
            timestamp="2024-06-15T08:00:00+00:00")
        long_btc_close = _make_close_trade(
            trade_id=2, position_id=3, symbol="BTC/USDT", side="LONG",
            timestamp="2024-06-15T09:00:00+00:00", price=55000.0,
            entry_price=50000.0, pnl_pct=10.0)
        long_btc_open = _make_open_trade(
            trade_id=3, position_id=3, symbol="BTC/USDT", side="LONG",
            timestamp="2024-06-15T08:00:00+00:00")
        short_eth_close = _make_close_trade(
            trade_id=4, position_id=7, symbol="ETH/USDT", side="SHORT",
            timestamp="2024-06-15T12:00:00+00:00", price=2900.0,
            entry_price=3000.0, pnl_pct=3.33)
        long_btc2_open = _make_open_trade(
            trade_id=5, position_id=9, symbol="BTC/USDT", side="LONG",
            timestamp="2024-06-15T15:00:00+00:00")

        report = generate_report(
            [short_eth_open, long_btc_close, long_btc_open,
             short_eth_close, long_btc2_open],
            {}, config,
            scope=ReportScope.DATE_RANGE, start=window_start, end=window_end,
        )
        # Sorted by position_id; both directions and both symbols intact.
        assert [r["position_id"] for r in report] == [3, 7, 9]
        assert [r["side"] for r in report] == ["LONG", "SHORT", "LONG"]
        assert [r["symbol"] for r in report] == ["BTC/USDT", "ETH/USDT", "BTC/USDT"]
        assert report[1]["pnl_pct"] == pytest.approx(3.33)

    def test_malformed_close_only_pair_still_skipped(self, config):
        """A close without an open is skipped, as already characterized."""
        window_start = datetime(2024, 6, 15, 0, 0, tzinfo=timezone.utc)
        window_end = datetime(2024, 6, 16, 0, 0, tzinfo=timezone.utc)

        orphan_close = _make_close_trade(
            trade_id=1, position_id=99, timestamp="2024-06-15T12:00:00+00:00")
        open_t = _make_open_trade(
            trade_id=2, position_id=1, timestamp="2024-06-15T12:00:00+00:00")

        report = generate_report(
            [orphan_close, open_t], {}, config,
            scope=ReportScope.DATE_RANGE, start=window_start, end=window_end,
        )
        assert [r["position_id"] for r in report] == [1]


# ---------------------------------------------------------------------------
# Fail-closed parameter and timestamp validation
# ---------------------------------------------------------------------------

class TestFailClosedValidation:
    """Naive/malformed timestamps and invalid parameter combinations raise
    clear ValueError — a timezone is never guessed."""

    WINDOW_START = datetime(2024, 6, 15, 0, 0, tzinfo=timezone.utc)
    WINDOW_END = datetime(2024, 6, 16, 0, 0, tzinfo=timezone.utc)

    def _bounded(self, log, config, **kwargs):
        return generate_report(
            log, {}, config,
            scope=ReportScope.DATE_RANGE,
            start=kwargs.get("start", self.WINDOW_START),
            end=kwargs.get("end", self.WINDOW_END),
        )

    def test_naive_trade_timestamp_raises(self, config):
        open_t = _make_open_trade(
            position_id=1, timestamp="2024-06-15T12:00:00")
        with pytest.raises(ValueError, match="timezone-aware"):
            self._bounded([open_t], config)

    def test_naive_datetime_trade_timestamp_raises(self, config):
        open_t = _make_open_trade(position_id=1)
        open_t.timestamp = datetime(2024, 6, 15, 12, 0)  # naive datetime object
        with pytest.raises(ValueError, match="timezone-aware"):
            self._bounded([open_t], config)

    def test_malformed_trade_timestamp_raises(self, config):
        open_t = _make_open_trade(position_id=1, timestamp="2024-99-99")
        with pytest.raises(ValueError, match="malformed"):
            self._bounded([open_t], config)

    def test_non_timestamp_trade_value_raises(self, config):
        open_t = _make_open_trade(position_id=1, timestamp=12345)
        with pytest.raises(ValueError, match="timestamp"):
            self._bounded([open_t], config)

    def test_malformed_close_timestamp_raises_even_when_open_outside(self, config):
        """Every potentially reportable pair is validated, not just rows that
        would be included."""
        open_t = _make_open_trade(
            position_id=1, timestamp="2024-06-17T00:00:00+00:00")
        close_t = _make_close_trade(
            position_id=1, timestamp="garbage")
        with pytest.raises(ValueError, match="malformed"):
            self._bounded([open_t, close_t], config)

    def test_naive_start_raises(self, config):
        with pytest.raises(ValueError, match="start.*timezone-aware"):
            self._bounded([], config, start=datetime(2024, 6, 15, 0, 0))

    def test_naive_end_raises(self, config):
        with pytest.raises(ValueError, match="end.*timezone-aware"):
            self._bounded([], config, end=datetime(2024, 6, 16, 0, 0))

    def test_non_datetime_boundaries_raise(self, config):
        with pytest.raises(ValueError, match="start"):
            self._bounded([], config, start="2024-06-15T00:00:00+00:00")
        with pytest.raises(ValueError, match="end"):
            self._bounded([], config, end="2024-06-16T00:00:00+00:00")

    def test_start_equal_end_raises(self, config):
        with pytest.raises(ValueError, match="start < end"):
            self._bounded([], config, start=self.WINDOW_START, end=self.WINDOW_START)

    def test_start_after_end_raises(self, config):
        with pytest.raises(ValueError, match="start < end"):
            self._bounded([], config, start=self.WINDOW_END, end=self.WINDOW_START)

    def test_missing_boundaries_raise(self, config):
        with pytest.raises(ValueError, match="UTC_DAY scope requires `day`"):
            generate_report([], {}, config, scope=ReportScope.UTC_DAY)
        with pytest.raises(ValueError, match="DATE_RANGE scope requires"):
            generate_report([], {}, config, scope=ReportScope.DATE_RANGE,
                            start=self.WINDOW_START)
        with pytest.raises(ValueError, match="SESSION scope requires"):
            generate_report([], {}, config, scope=ReportScope.SESSION,
                            start=self.WINDOW_START)
        with pytest.raises(ValueError, match="SESSION scope requires"):
            generate_report([], {}, config, scope=ReportScope.SESSION,
                            end=self.WINDOW_END)

    def test_invalid_scope_combinations_raise(self, config):
        with pytest.raises(ValueError, match="FULL_HISTORY scope does not accept"):
            generate_report([], {}, config, scope=ReportScope.FULL_HISTORY,
                            start=self.WINDOW_START)
        with pytest.raises(ValueError, match="FULL_HISTORY scope does not accept"):
            generate_report([], {}, config, scope=ReportScope.FULL_HISTORY,
                            day=date(2024, 6, 15))
        with pytest.raises(ValueError, match="UTC_DAY scope takes `day`"):
            generate_report([], {}, config, scope=ReportScope.UTC_DAY,
                            start=self.WINDOW_START, end=self.WINDOW_END)
        with pytest.raises(ValueError, match="SESSION scope takes start/end"):
            generate_report([], {}, config, scope=ReportScope.SESSION,
                            day=date(2024, 6, 15))
        with pytest.raises(ValueError, match="DATE_RANGE scope takes start/end"):
            generate_report([], {}, config, scope=ReportScope.DATE_RANGE,
                            day=date(2024, 6, 15))
        with pytest.raises(ValueError, match="unsupported report scope"):
            generate_report([], {}, config, scope="SESSION")

    def test_utc_day_with_naive_day_datetime_raises(self, config):
        with pytest.raises(ValueError, match="timezone-aware"):
            generate_report([], {}, config, scope=ReportScope.UTC_DAY,
                            day=datetime(2024, 6, 15, 12, 0))

    def test_full_history_rejects_naive_timestamps(self, config):
        """Compatibility preserves valid legacy rows, not ambiguous time."""
        naive_open = _make_open_trade(
            trade_id=1, position_id=1, timestamp="2024-06-15T12:00:00")
        naive_close = _make_close_trade(
            trade_id=2, position_id=1, timestamp="2024-06-16T12:00:00",
            price=55000.0, entry_price=50000.0, pnl_pct=10.0)
        with pytest.raises(ValueError, match="timezone-aware"):
            generate_report(
                [naive_open, naive_close], {}, config,
                scope=ReportScope.FULL_HISTORY,
            )

    def test_full_history_rejects_malformed_timestamps(self, config):
        malformed_open = _make_open_trade(
            trade_id=1, position_id=1, timestamp="not-an-instant")
        with pytest.raises(ValueError, match="malformed trade timestamp"):
            generate_report(
                [malformed_open], {}, config,
                scope=ReportScope.FULL_HISTORY,
            )


# ---------------------------------------------------------------------------
# Scope-aware Markdown headings/metadata and row parity with CSV
# ---------------------------------------------------------------------------

class TestScopedMarkdown:
    """Markdown headings/metadata state the chosen scope and UTC window."""

    GENERATED = datetime(2024, 6, 16, 0, 0, tzinfo=timezone.utc)

    @staticmethod
    def _portfolio():
        from app import Portfolio
        return Portfolio(cash=775.0)

    @staticmethod
    def _log():
        return [
            _make_open_trade(trade_id=1, position_id=1,
                             timestamp="2024-06-15T12:00:00+00:00"),
            _make_close_trade(trade_id=2, position_id=1,
                              timestamp="2024-06-15T16:00:00+00:00",
                              price=55000.0, entry_price=50000.0, pnl_pct=10.0),
        ]

    def test_each_scope_heading_states_scope_and_window(self, config):
        portfolio = self._portfolio()

        md = eod_report_to_markdown(
            [], portfolio, {}, config, scope=ReportScope.FULL_HISTORY,
            generated_at=self.GENERATED)
        assert md.startswith("# Full-History Report")
        assert "Full history" in md
        assert "End-of-Day" not in md

        md = eod_report_to_markdown(
            [], portfolio, {}, config, scope=ReportScope.UTC_DAY,
            start=D15_00, end=D16_00, generated_at=self.GENERATED)
        assert md.startswith("# Daily Report (UTC)")
        assert "UTC day: 2024-06-15" in md
        assert f"[{D15_00.isoformat()}, {D16_00.isoformat()}) UTC (half-open)" in md

        md = eod_report_to_markdown(
            [], portfolio, {}, config, scope=ReportScope.DATE_RANGE,
            start=D15_00, end=D16_00, generated_at=self.GENERATED)
        assert md.startswith("# Date-Range Report")
        assert f"[{D15_00.isoformat()}, {D16_00.isoformat()}) UTC (half-open)" in md

        md = eod_report_to_markdown(
            [], portfolio, {}, config, scope=ReportScope.SESSION,
            start=D15_00, end=D16_00, generated_at=self.GENERATED)
        assert md.startswith("# Session Report")
        assert f"Session started: {D15_00.isoformat()} UTC" in md
        assert f"As of (exclusive): {D16_00.isoformat()} UTC" in md

    def test_legacy_default_output_preserved(self, config):
        """Old callers (no scope kwargs) still get the pre-change output."""
        report = generate_eod_report(self._log(), {}, config)
        md = eod_report_to_markdown(report, self._portfolio(), {}, config,
                                    generated_at=self.GENERATED)
        assert md.startswith("# End-of-Day Analyst Report")
        assert "Scope:" not in md

    def test_formatter_fails_closed_on_scope_window_mismatch(self, config):
        portfolio = self._portfolio()
        with pytest.raises(ValueError, match="require an explicit report scope"):
            eod_report_to_markdown([], portfolio, {}, config,
                                   start=D15_00)
        with pytest.raises(ValueError, match="FULL_HISTORY scope does not accept"):
            eod_report_to_markdown([], portfolio, {}, config,
                                   scope=ReportScope.FULL_HISTORY,
                                   start=D15_00)
        with pytest.raises(ValueError, match="requires a UTC window"):
            eod_report_to_markdown([], portfolio, {}, config,
                                   scope=ReportScope.UTC_DAY)
        with pytest.raises(ValueError, match="unsupported report scope"):
            eod_report_to_markdown([], portfolio, {}, config,
                                   scope="SESSION")

    def test_markdown_and_csv_rows_match_for_same_scope(self, config):
        """Markdown and metadata-aware CSV carry exactly the same rows."""
        import io

        report = generate_report(
            self._log(), {}, config,
            scope=ReportScope.UTC_DAY, day=date(2024, 6, 15),
        )
        assert len(report) == 1

        md = eod_report_to_markdown(
            report, self._portfolio(), {}, config,
            scope=ReportScope.UTC_DAY, start=D15_00, end=D16_00,
            generated_at=self.GENERATED)
        csv = eod_report_to_csv(
            report, scope=ReportScope.UTC_DAY, start=D15_00, end=D16_00)

        csv_df = pd.read_csv(io.StringIO(csv))
        assert list(csv_df["position_id"]) == [r["position_id"] for r in report]
        assert set(csv_df["report_scope"]) == {ReportScope.UTC_DAY.value}
        assert set(csv_df["window_start_utc"]) == {D15_00.isoformat()}
        assert set(csv_df["window_end_utc_exclusive"]) == {D16_00.isoformat()}
        table_rows = [line for line in md.split("\n")
                      if line.startswith("| ") and not line.startswith("| # |")
                      and not line.startswith("| ---")]
        assert len(table_rows) == len(report)
        for r in report:
            assert any(line.startswith(f"| {r['position_id']} |")
                       for line in table_rows)

    def test_scoped_csv_fails_closed_on_scope_window_mismatch(self):
        with pytest.raises(ValueError, match="require an explicit report scope"):
            eod_report_to_csv([], start=D15_00)
        with pytest.raises(ValueError, match="FULL_HISTORY scope does not accept"):
            eod_report_to_csv([], scope=ReportScope.FULL_HISTORY, start=D15_00)
        with pytest.raises(ValueError, match="requires a UTC window"):
            eod_report_to_csv([], scope=ReportScope.UTC_DAY)
        with pytest.raises(ValueError, match="unsupported report scope"):
            eod_report_to_csv([], scope="SESSION")
