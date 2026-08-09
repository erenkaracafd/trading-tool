"""Tests for Phase 2A4A — timing utilities (pure functions).

No network.  No sleeps.  All timestamps passed explicitly.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pandas as pd
import pytest

from trade_tool.instruments import Timeframe
from trade_tool.market_data.provider import DataFreshness
from trade_tool.market_data.timing import (
    classify_freshness_24_7,
    detect_gaps_24_7,
    expected_current_candle_open,
    is_last_candle_complete,
    timeframe_to_timedelta,
)

# ===================================================================
# Helpers
# ===================================================================

UTC = timezone.utc


def _utc(*args):
    return datetime(*args, tzinfo=UTC)


# ===================================================================
# Timeframe → timedelta
# ===================================================================


class TestTimeframeToTimedelta:
    def test_15m(self):
        assert timeframe_to_timedelta(Timeframe("15m")) == timedelta(minutes=15)

    def test_1h(self):
        assert timeframe_to_timedelta(Timeframe("1h")) == timedelta(hours=1)

    def test_4h(self):
        assert timeframe_to_timedelta(Timeframe("4h")) == timedelta(hours=4)

    def test_1d(self):
        assert timeframe_to_timedelta(Timeframe("1d")) == timedelta(days=1)

    def test_5m(self):
        assert timeframe_to_timedelta(Timeframe("5m")) == timedelta(minutes=5)

    def test_2h(self):
        assert timeframe_to_timedelta(Timeframe("2h")) == timedelta(hours=2)

    def test_30m(self):
        assert timeframe_to_timedelta(Timeframe("30m")) == timedelta(minutes=30)

    def test_10d(self):
        assert timeframe_to_timedelta(Timeframe("10d")) == timedelta(days=10)

    def test_rejects_non_timeframe(self):
        with pytest.raises(TypeError, match="Timeframe"):
            timeframe_to_timedelta("1h")  # type: ignore[arg-type]


# ===================================================================
# Candle completion
# ===================================================================


class TestIsLastCandleComplete:
    def test_15m_before_close(self):
        """10:00 candle, received 10:14:59 → not complete."""
        complete = is_last_candle_complete(
            _utc(2024, 1, 1, 10, 0, 0),
            Timeframe("15m"),
            _utc(2024, 1, 1, 10, 14, 59),
        )
        assert complete is False

    def test_15m_exact_close(self):
        """10:00 candle, received 10:15:00 → complete."""
        complete = is_last_candle_complete(
            _utc(2024, 1, 1, 10, 0, 0),
            Timeframe("15m"),
            _utc(2024, 1, 1, 10, 15, 0),
        )
        assert complete is True

    def test_15m_after_close(self):
        """10:00 candle, received 10:15:01 → complete."""
        complete = is_last_candle_complete(
            _utc(2024, 1, 1, 10, 0, 0),
            Timeframe("15m"),
            _utc(2024, 1, 1, 10, 15, 1),
        )
        assert complete is True

    def test_1h_before_close(self):
        complete = is_last_candle_complete(
            _utc(2024, 1, 1, 10, 0, 0),
            Timeframe("1h"),
            _utc(2024, 1, 1, 10, 59, 59),
        )
        assert complete is False

    def test_1h_exact_close(self):
        complete = is_last_candle_complete(
            _utc(2024, 1, 1, 10, 0, 0),
            Timeframe("1h"),
            _utc(2024, 1, 1, 11, 0, 0),
        )
        assert complete is True

    def test_1d_before_close(self):
        complete = is_last_candle_complete(
            _utc(2024, 1, 1, 0, 0, 0),
            Timeframe("1d"),
            _utc(2024, 1, 1, 23, 59, 59),
        )
        assert complete is False

    def test_1d_exact_close(self):
        complete = is_last_candle_complete(
            _utc(2024, 1, 1, 0, 0, 0),
            Timeframe("1d"),
            _utc(2024, 1, 2, 0, 0, 0),
        )
        assert complete is True

    def test_rejects_naive_last_candle_time(self):
        with pytest.raises(ValueError, match="naive"):
            is_last_candle_complete(
                datetime(2024, 1, 1, 10, 0),
                Timeframe("15m"),
                _utc(2024, 1, 1, 10, 15),
            )

    def test_rejects_naive_received_at(self):
        with pytest.raises(ValueError, match="naive"):
            is_last_candle_complete(
                _utc(2024, 1, 1, 10, 0),
                Timeframe("15m"),
                datetime(2024, 1, 1, 10, 15),
            )

    def test_rejects_received_before_last_candle(self):
        with pytest.raises(ValueError, match="must not precede"):
            is_last_candle_complete(
                _utc(2024, 1, 1, 10, 0),
                Timeframe("15m"),
                _utc(2024, 1, 1, 9, 59),
            )


# ===================================================================
# Expected current candle open
# ===================================================================


class TestExpectedCurrentCandleOpen:
    def test_15m_boundary(self):
        """10:00:00 → 10:00."""
        result = expected_current_candle_open(
            _utc(2024, 1, 1, 10, 0, 0),
            Timeframe("15m"),
        )
        assert result == _utc(2024, 1, 1, 10, 0, 0)

    def test_15m_inside_bucket(self):
        """10:14:59 → 10:00."""
        result = expected_current_candle_open(
            _utc(2024, 1, 1, 10, 14, 59),
            Timeframe("15m"),
        )
        assert result == _utc(2024, 1, 1, 10, 0, 0)

    def test_15m_next_boundary(self):
        """10:15:00 → 10:15."""
        result = expected_current_candle_open(
            _utc(2024, 1, 1, 10, 15, 0),
            Timeframe("15m"),
        )
        assert result == _utc(2024, 1, 1, 10, 15, 0)

    def test_15m_mid_bucket(self):
        """10:44:00 → 10:30."""
        result = expected_current_candle_open(
            _utc(2024, 1, 1, 10, 44, 0),
            Timeframe("15m"),
        )
        assert result == _utc(2024, 1, 1, 10, 30, 0)

    def test_1h_boundary(self):
        result = expected_current_candle_open(
            _utc(2024, 1, 1, 10, 0, 0),
            Timeframe("1h"),
        )
        assert result == _utc(2024, 1, 1, 10, 0, 0)

    def test_1h_inside(self):
        result = expected_current_candle_open(
            _utc(2024, 1, 1, 10, 5, 0),
            Timeframe("1h"),
        )
        assert result == _utc(2024, 1, 1, 10, 0, 0)

    def test_1h_next(self):
        result = expected_current_candle_open(
            _utc(2024, 1, 1, 11, 0, 0),
            Timeframe("1h"),
        )
        assert result == _utc(2024, 1, 1, 11, 0, 0)

    def test_4h(self):
        result = expected_current_candle_open(
            _utc(2024, 1, 1, 15, 30, 0),
            Timeframe("4h"),
        )
        assert result == _utc(2024, 1, 1, 12, 0, 0)

    def test_1d_midnight(self):
        result = expected_current_candle_open(
            _utc(2024, 1, 2, 14, 0, 0),
            Timeframe("1d"),
        )
        assert result == _utc(2024, 1, 2, 0, 0, 0)

    def test_rejects_naive(self):
        with pytest.raises(ValueError, match="naive"):
            expected_current_candle_open(
                datetime(2024, 1, 1, 10, 0),
                Timeframe("1h"),
            )


# ===================================================================
# Freshness classification (24/7)
# ===================================================================


class TestClassifyFreshness24_7:
    def test_current_forming_candle_fresh(self):
        """10:00 candle open, received 10:05, current open=10:00 → FRESH."""
        result = classify_freshness_24_7(
            _utc(2024, 1, 1, 10, 0),
            Timeframe("1h"),
            _utc(2024, 1, 1, 10, 5),
        )
        assert result == DataFreshness.FRESH

    def test_previous_completed_candle_fresh(self):
        """09:00 candle open, received 10:05, current=10:00, prev=09:00 → FRESH."""
        result = classify_freshness_24_7(
            _utc(2024, 1, 1, 9, 0),
            Timeframe("1h"),
            _utc(2024, 1, 1, 10, 5),
        )
        assert result == DataFreshness.FRESH

    def test_two_intervals_old_stale(self):
        """08:00 open, received 10:05, current=10:00, prev=09:00 → STALE."""
        result = classify_freshness_24_7(
            _utc(2024, 1, 1, 8, 0),
            Timeframe("1h"),
            _utc(2024, 1, 1, 10, 5),
        )
        assert result == DataFreshness.STALE

    def test_many_intervals_old_stale(self):
        """06:00 open, received 15:05 → STALE."""
        result = classify_freshness_24_7(
            _utc(2024, 1, 1, 6, 0),
            Timeframe("1h"),
            _utc(2024, 1, 1, 15, 5),
        )
        assert result == DataFreshness.STALE

    def test_future_candle_raises(self):
        """11:00 open, received 10:05 → ValueError."""
        with pytest.raises(ValueError, match="after current"):
            classify_freshness_24_7(
                _utc(2024, 1, 1, 11, 0),
                Timeframe("1h"),
                _utc(2024, 1, 1, 10, 5),
            )

    # -- manual-scan regression: late scan must remain FRESH ------------------

    def test_late_scan_current_candle_fresh(self):
        """received 15:05, 1h, last_candle=15:00 → FRESH."""
        result = classify_freshness_24_7(
            _utc(2024, 1, 1, 15, 0),
            Timeframe("1h"),
            _utc(2024, 1, 1, 15, 5),
        )
        assert result == DataFreshness.FRESH

    def test_late_scan_previous_candle_fresh(self):
        """received 15:05, 1h, last_candle=14:00 → FRESH."""
        result = classify_freshness_24_7(
            _utc(2024, 1, 1, 14, 0),
            Timeframe("1h"),
            _utc(2024, 1, 1, 15, 5),
        )
        assert result == DataFreshness.FRESH

    def test_late_scan_two_back_stale(self):
        """received 15:05, 1h, last_candle=13:00 → STALE."""
        result = classify_freshness_24_7(
            _utc(2024, 1, 1, 13, 0),
            Timeframe("1h"),
            _utc(2024, 1, 1, 15, 5),
        )
        assert result == DataFreshness.STALE

    # -- 15m examples ---------------------------------------------------------

    def test_15m_current_forming_fresh(self):
        result = classify_freshness_24_7(
            _utc(2024, 1, 1, 10, 0),
            Timeframe("15m"),
            _utc(2024, 1, 1, 10, 5),
        )
        assert result == DataFreshness.FRESH

    def test_15m_previous_fresh(self):
        result = classify_freshness_24_7(
            _utc(2024, 1, 1, 9, 45),
            Timeframe("15m"),
            _utc(2024, 1, 1, 10, 5),
        )
        assert result == DataFreshness.FRESH

    def test_15m_two_back_stale(self):
        result = classify_freshness_24_7(
            _utc(2024, 1, 1, 9, 30),
            Timeframe("15m"),
            _utc(2024, 1, 1, 10, 5),
        )
        assert result == DataFreshness.STALE

    # -- UTC validation -------------------------------------------------------

    def test_rejects_naive_last_candle(self):
        with pytest.raises(ValueError, match="naive"):
            classify_freshness_24_7(
                datetime(2024, 1, 1, 10, 0),
                Timeframe("1h"),
                _utc(2024, 1, 1, 10, 5),
            )

    def test_rejects_naive_received(self):
        with pytest.raises(ValueError, match="naive"):
            classify_freshness_24_7(
                _utc(2024, 1, 1, 10, 0),
                Timeframe("1h"),
                datetime(2024, 1, 1, 10, 5),
            )

    # -- returned values are never UNKNOWN ------------------------------------

    def test_never_returns_unknown(self):
        """classify_freshness_24_7 returns only FRESH or STALE."""
        result = classify_freshness_24_7(
            _utc(2024, 1, 1, 10, 0),
            Timeframe("1h"),
            _utc(2024, 1, 1, 10, 5),
        )
        assert result in (DataFreshness.FRESH, DataFreshness.STALE)
        assert result != DataFreshness.UNKNOWN


# ===================================================================
# Gap detection (24/7)
# ===================================================================


def _make_df(timestamps: list[datetime]):
    """Build a minimal valid OHLCV DataFrame with given UTC timestamps."""
    n = len(timestamps)
    idx = pd.DatetimeIndex(timestamps)
    return pd.DataFrame(
        {"open": [100.0] * n, "high": [101.0] * n,
         "low": [99.0] * n, "close": [100.5] * n,
         "volume": [5000.0] * n},
        index=idx,
    )


class TestDetectGaps24_7:
    def test_no_gaps(self):
        tss = pd.date_range("2024-01-01", periods=5, freq="1h", tz="UTC")
        df = _make_df(list(tss))
        assert detect_gaps_24_7(df, Timeframe("1h")) is False

    def test_single_gap(self):
        tss = [
            _utc(2024, 1, 1, 10, 0),
            _utc(2024, 1, 1, 11, 0),
            _utc(2024, 1, 1, 13, 0),  # gap: 12:00 missing
        ]
        df = _make_df(tss)
        assert detect_gaps_24_7(df, Timeframe("1h")) is True

    def test_exact_spacing_no_gap(self):
        """Timestamps exactly 1h apart → no gap."""
        tss = pd.date_range("2024-01-01", periods=3, freq="1h", tz="UTC")
        df = _make_df(list(tss))
        assert detect_gaps_24_7(df, Timeframe("1h")) is False

    def test_one_second_over_is_gap(self):
        """1s more than expected interval → gap."""
        tss = [
            _utc(2024, 1, 1, 10, 0),
            _utc(2024, 1, 1, 11, 0, 1),  # 1h 1s later
        ]
        df = _make_df(tss)
        assert detect_gaps_24_7(df, Timeframe("1h")) is True

    def test_multiple_gaps(self):
        tss = [
            _utc(2024, 1, 1, 10, 0),
            _utc(2024, 1, 1, 12, 0),  # gap
            _utc(2024, 1, 1, 15, 0),  # gap
        ]
        df = _make_df(tss)
        assert detect_gaps_24_7(df, Timeframe("1h")) is True

    def test_single_row_no_gap(self):
        tss = [_utc(2024, 1, 1, 10, 0)]
        df = _make_df(tss)
        assert detect_gaps_24_7(df, Timeframe("1h")) is False

    def test_empty_no_gap(self):
        df = _make_df([])
        assert detect_gaps_24_7(df, Timeframe("1h")) is False

    def test_does_not_mutate_dataframe(self):
        tss = pd.date_range("2024-01-01", periods=3, freq="1h", tz="UTC")
        df = _make_df(list(tss))
        original_index = df.index.copy()
        detect_gaps_24_7(df, Timeframe("1h"))
        assert df.index.equals(original_index)

    def test_rejects_non_utc_index(self):
        idx = pd.DatetimeIndex([pd.Timestamp("2024-01-01")])
        df = pd.DataFrame(
            {"open": [1.0], "high": [1.0], "low": [1.0],
             "close": [1.0], "volume": [1.0]},
            index=idx,
        )
        with pytest.raises(ValueError, match="UTC"):
            detect_gaps_24_7(df, Timeframe("1h"))


# ===================================================================
# Timeframe zero-duration rejection
# ===================================================================


class TestTimeframeRejectsZeroDuration:
    """Timeframe construction already rejects 0m / 0h / 0d."""

    def test_0m_rejected(self):
        with pytest.raises(ValueError):
            Timeframe("0m")

    def test_0h_rejected(self):
        with pytest.raises(ValueError):
            Timeframe("0h")

    def test_0d_rejected(self):
        with pytest.raises(ValueError):
            Timeframe("0d")

    def test_00m_rejected(self):
        with pytest.raises(ValueError):
            Timeframe("00m")

    def test_00h_rejected(self):
        with pytest.raises(ValueError):
            Timeframe("00h")


# ===================================================================
# Candle-grid alignment
# ===================================================================


class TestCandleGridAlignment:
    """classify_freshness_24_7 rejects unaligned last_candle_time."""

    def test_1h_unaligned_rejected(self):
        """14:30 is not a valid 1h candle open."""
        with pytest.raises(ValueError, match="not aligned"):
            classify_freshness_24_7(
                _utc(2024, 1, 1, 14, 30),
                Timeframe("1h"),
                _utc(2024, 1, 1, 15, 5),
            )

    def test_15m_unaligned_rejected(self):
        """14:07 is not a valid 15m candle open."""
        with pytest.raises(ValueError, match="not aligned"):
            classify_freshness_24_7(
                _utc(2024, 1, 1, 14, 7),
                Timeframe("15m"),
                _utc(2024, 1, 1, 15, 5),
            )

    def test_4h_unaligned_rejected(self):
        """06:00 is not epoch-aligned for 4h buckets (00, 04, 08, ...).
        Epoch 1970-01-01 00:00 UTC → 4h bucket at 2024-01-01 04:00,
        not 06:00.  06:00 would be a valid boundary if the epoch were
        different or buckets were exchange-anchored, but our epoch is
        Unix 00:00 UTC."""
        # 2024-01-01 06:00 is NOT epoch-aligned to a 4h bucket:
        # 1970-01-01 00:00 + N × 4h → 00:00, 04:00, 08:00, ...
        # 06:00 sits between 04:00 and 08:00
        with pytest.raises(ValueError, match="not aligned"):
            classify_freshness_24_7(
                _utc(2024, 1, 1, 6, 0),
                Timeframe("4h"),
                _utc(2024, 1, 1, 8, 5),
            )

    def test_valid_boundaries_still_classify(self):
        """Aligned boundaries continue to produce FRESH/STALE."""
        # 14:00 is aligned for 1h — should classify normally
        result = classify_freshness_24_7(
            _utc(2024, 1, 1, 14, 0),
            Timeframe("1h"),
            _utc(2024, 1, 1, 15, 5),
        )
        assert result == DataFreshness.FRESH

    def test_4h_epoch_aligned_accepted(self):
        """04:00 is epoch-aligned for 4h — accepted."""
        result = classify_freshness_24_7(
            _utc(2024, 1, 1, 4, 0),
            Timeframe("4h"),
            _utc(2024, 1, 1, 7, 0),
        )
        assert result == DataFreshness.FRESH


# ===================================================================
# Extended expected_current_candle_open boundary tests
# ===================================================================


class TestExpectedCurrentCandleOpenExtended:
    """Lock exact boundary semantics."""

    def test_1h_15959_to_1500(self):
        result = expected_current_candle_open(
            _utc(2024, 1, 1, 15, 59, 59),
            Timeframe("1h"),
        )
        assert result == _utc(2024, 1, 1, 15, 0, 0)

    def test_1h_1600_to_1600(self):
        result = expected_current_candle_open(
            _utc(2024, 1, 1, 16, 0, 0),
            Timeframe("1h"),
        )
        assert result == _utc(2024, 1, 1, 16, 0, 0)

    def test_15m_101459_to_1000(self):
        result = expected_current_candle_open(
            _utc(2024, 1, 1, 10, 14, 59),
            Timeframe("15m"),
        )
        assert result == _utc(2024, 1, 1, 10, 0, 0)

    def test_15m_101500_to_1015(self):
        result = expected_current_candle_open(
            _utc(2024, 1, 1, 10, 15, 0),
            Timeframe("15m"),
        )
        assert result == _utc(2024, 1, 1, 10, 15, 0)

    def test_15m_104400_to_1030(self):
        result = expected_current_candle_open(
            _utc(2024, 1, 1, 10, 44, 0),
            Timeframe("15m"),
        )
        assert result == _utc(2024, 1, 1, 10, 30, 0)

    def test_4h_0000_to_0000(self):
        result = expected_current_candle_open(
            _utc(2024, 1, 1, 0, 0, 0),
            Timeframe("4h"),
        )
        assert result == _utc(2024, 1, 1, 0, 0, 0)

    def test_4h_035959_to_0000(self):
        result = expected_current_candle_open(
            _utc(2024, 1, 1, 3, 59, 59),
            Timeframe("4h"),
        )
        assert result == _utc(2024, 1, 1, 0, 0, 0)

    def test_4h_0400_to_0400(self):
        result = expected_current_candle_open(
            _utc(2024, 1, 1, 4, 0, 0),
            Timeframe("4h"),
        )
        assert result == _utc(2024, 1, 1, 4, 0, 0)

    def test_4h_075959_to_0400(self):
        result = expected_current_candle_open(
            _utc(2024, 1, 1, 7, 59, 59),
            Timeframe("4h"),
        )
        assert result == _utc(2024, 1, 1, 4, 0, 0)

    def test_4h_0800_to_0800(self):
        result = expected_current_candle_open(
            _utc(2024, 1, 1, 8, 0, 0),
            Timeframe("4h"),
        )
        assert result == _utc(2024, 1, 1, 8, 0, 0)

    def test_1d_235959_to_midnight(self):
        result = expected_current_candle_open(
            _utc(2024, 1, 2, 23, 59, 59),
            Timeframe("1d"),
        )
        assert result == _utc(2024, 1, 2, 0, 0, 0)

    def test_1d_midnight_to_midnight(self):
        result = expected_current_candle_open(
            _utc(2024, 1, 3, 0, 0, 0),
            Timeframe("1d"),
        )
        assert result == _utc(2024, 1, 3, 0, 0, 0)
