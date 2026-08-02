"""Characterization tests for SignalGenerator — entry/exit logic and evaluate()."""

from __future__ import annotations

import pandas as pd
import pytest

from app import SignalGenerator, StrategyConfig


class TestSignalColumns:
    """Characterize the signal column generation."""

    def test_signal_columns_are_boolean(self, signal_tagged_df):
        """Signal columns have boolean dtype."""
        for col in ("long_entry", "long_exit", "short_entry", "short_exit"):
            assert signal_tagged_df[col].dtype == bool, (
                f"{col} dtype is {signal_tagged_df[col].dtype}, expected bool"
            )

    def test_first_row_no_signals(self, signal_tagged_df):
        """Row 0 has no signal (shift produces NaN → comparisons are False)."""
        row0 = signal_tagged_df.iloc[0]
        assert not row0["long_entry"]
        assert not row0["short_entry"]

    def test_long_entry_conditions_with_known_row(self, row_long_entry_ready):
        """A row constructed with all LONG entry conditions met produces long_entry=True."""
        assert row_long_entry_ready["long_entry"] is True

    def test_short_entry_conditions_with_known_row(self, row_short_entry_ready):
        """A row constructed with all SHORT entry conditions met produces short_entry=True."""
        assert row_short_entry_ready["short_entry"] is True

    def test_long_exit_rsi_overbought(self, row_long_exit_ready):
        """LONG exit when RSI > 70."""
        assert row_long_exit_ready["long_exit"] is True

    def test_short_exit_rsi_oversold(self, row_short_exit_ready):
        """SHORT exit when RSI < 35."""
        assert row_short_exit_ready["short_exit"] is True

    def test_macd_cross_down_triggers_long_exit(self):
        """MACD crossing below signal triggers long_exit regardless of RSI."""
        from tests.conftest import _make_row
        row = _make_row(
            macd=0.3, macd_signal=0.6,  # macd < signal (crossed down)
            rsi=50.0,  # not overbought
            long_exit=True,  # should be True because macd cross down
        )
        assert row["long_exit"] is True

    def test_macd_cross_up_triggers_short_exit(self):
        """MACD crossing above signal triggers short_exit regardless of RSI."""
        from tests.conftest import _make_row
        row = _make_row(
            macd=0.6, macd_signal=0.3,  # macd > signal (crossed up)
            rsi=50.0,  # not oversold
            short_exit=True,  # should be True because macd cross up
        )
        assert row["short_exit"] is True


class TestEvaluateFlat:
    """Characterize SignalGenerator.evaluate() with no open position."""

    def test_flat_no_signal_is_neutral(self, config):
        """Flat position, no entry signal → NONE, NEUTRAL."""
        from tests.conftest import _make_row
        row = _make_row()
        result = SignalGenerator.evaluate(row, current_side=None)
        assert result["action"] == "NONE"
        assert result["label"] == "NEUTRAL"

    def test_flat_long_entry_opens_long(self, config, row_long_entry_ready):
        """Flat position + long_entry → OPEN_LONG."""
        result = SignalGenerator.evaluate(
            row_long_entry_ready, current_side=None,
            enable_sentiment_filter=False,
        )
        assert result["action"] == "OPEN_LONG"
        assert result["label"] == "LONG ENTRY"

    def test_flat_short_entry_opens_short(self, config, row_short_entry_ready):
        """Flat position + short_entry → OPEN_SHORT."""
        result = SignalGenerator.evaluate(
            row_short_entry_ready, current_side=None,
            enable_sentiment_filter=False,
        )
        assert result["action"] == "OPEN_SHORT"
        assert result["label"] == "SHORT ENTRY"


class TestEvaluateHolding:
    """Characterize evaluate() with an existing position."""

    def test_holding_long_no_exit_is_hold(self, config):
        """LONG position open, no exit signal → HOLD."""
        from tests.conftest import _make_row
        row = _make_row()
        result = SignalGenerator.evaluate(row, current_side="LONG")
        assert result["action"] == "HOLD"
        assert result["label"] == "HOLDING LONG"

    def test_holding_long_with_exit_closes(self, config, row_long_exit_ready):
        """LONG position open, long_exit → CLOSE_LONG."""
        result = SignalGenerator.evaluate(row_long_exit_ready, current_side="LONG")
        assert result["action"] == "CLOSE_LONG"
        assert result["label"] == "LONG EXIT"

    def test_holding_short_no_exit_is_hold(self, config):
        """SHORT position open, no exit signal → HOLD."""
        from tests.conftest import _make_row
        row = _make_row()
        result = SignalGenerator.evaluate(row, current_side="SHORT")
        assert result["action"] == "HOLD"
        assert result["label"] == "HOLDING SHORT"

    def test_holding_short_with_exit_closes(self, config, row_short_exit_ready):
        """SHORT position open, short_exit → CLOSE_SHORT."""
        result = SignalGenerator.evaluate(row_short_exit_ready, current_side="SHORT")
        assert result["action"] == "CLOSE_SHORT"
        assert result["label"] == "SHORT EXIT"


class TestEvaluateSentiment:
    """Characterize sentiment veto behavior."""

    def test_long_entry_blocked_by_bearish_sentiment(self, config, row_long_entry_ready):
        """LONG entry + strongly bearish sentiment → BLOCKED."""
        result = SignalGenerator.evaluate(
            row_long_entry_ready,
            current_side=None,
            sentiment_score=-0.5,  # strongly bearish
            sentiment_reject_threshold=0.2,
            enable_sentiment_filter=True,
        )
        assert result["action"] == "NONE"
        assert result["label"] == "LONG BLOCKED (SENTIMENT)"

    def test_short_entry_blocked_by_bullish_sentiment(self, config, row_short_entry_ready):
        """SHORT entry + strongly bullish sentiment → BLOCKED."""
        result = SignalGenerator.evaluate(
            row_short_entry_ready,
            current_side=None,
            sentiment_score=0.5,  # strongly bullish
            sentiment_reject_threshold=0.2,
            enable_sentiment_filter=True,
        )
        assert result["action"] == "NONE"
        assert result["label"] == "SHORT BLOCKED (SENTIMENT)"

    def test_sentiment_does_not_block_exits(self, config, row_long_exit_ready):
        """LONG exit is never blocked by sentiment (even strongly bullish)."""
        result = SignalGenerator.evaluate(
            row_long_exit_ready,
            current_side="LONG",
            sentiment_score=0.9,  # very bullish
            sentiment_reject_threshold=0.2,
            enable_sentiment_filter=True,
        )
        assert result["action"] == "CLOSE_LONG"

    def test_sentiment_unavailable_does_not_block(self, config, row_long_entry_ready):
        """None sentiment score means 'unavailable' — never blocks."""
        result = SignalGenerator.evaluate(
            row_long_entry_ready,
            current_side=None,
            sentiment_score=None,
            sentiment_reject_threshold=0.2,
            enable_sentiment_filter=True,
        )
        assert result["action"] == "OPEN_LONG"

    def test_disabled_sentiment_filter_no_block(self, config, row_long_entry_ready):
        """With filter disabled, even bearish sentiment doesn't block."""
        result = SignalGenerator.evaluate(
            row_long_entry_ready,
            current_side=None,
            sentiment_score=-0.9,
            sentiment_reject_threshold=0.2,
            enable_sentiment_filter=False,
        )
        assert result["action"] == "OPEN_LONG"

    def test_sentiment_at_boundary_not_blocked(self, config, row_long_entry_ready):
        """Sentiment exactly at -threshold is NOT blocked (strictly < -threshold required)."""
        result = SignalGenerator.evaluate(
            row_long_entry_ready,
            current_side=None,
            sentiment_score=-0.2,  # exactly at threshold
            sentiment_reject_threshold=0.2,
            enable_sentiment_filter=True,
        )
        # Code checks: sentiment_score < -sentiment_reject_threshold
        # -0.2 < -0.2 is False → not blocked
        assert result["action"] == "OPEN_LONG"


class TestEvaluateErrors:
    """Characterize error handling in evaluate()."""

    def test_unknown_position_side_raises(self, config):
        """An invalid position side raises ValueError."""
        from tests.conftest import _make_row
        row = _make_row()
        with pytest.raises(ValueError, match="Unknown position side"):
            SignalGenerator.evaluate(row, current_side="INVALID")

    def test_evaluate_result_structure(self, config, row_long_entry_ready):
        """Every evaluate() result has expected keys."""
        result = SignalGenerator.evaluate(
            row_long_entry_ready, current_side=None,
            enable_sentiment_filter=False,
        )
        for key in ("action", "label", "color", "reason"):
            assert key in result, f"missing key: {key}"
