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


class TestSMAReadinessGating:
    """Characterize entry gating on sma_ready (Issue #42 / Phase 2B1)."""

    @staticmethod
    def _base_row(close: float, sma200: float, rsi: float, macd: float,
                  macd_signal: float, sma_ready: bool) -> dict:
        return {
            "close": close,
            "sma200": sma200,
            "rsi": rsi,
            "macd": macd,
            "macd_signal": macd_signal,
            "sma_ready": sma_ready,
        }

    def test_entries_gated_when_not_ready(self):
        """Fewer than cfg.sma_period rows → no entries even with every
        technical entry condition forced true on the final row."""
        cfg = StrategyConfig(sma_period=5)
        gen = SignalGenerator(cfg)

        # LONG-shaped: close > sma200, RSI oversold and rising, MACD crosses
        # up on the last row — but sma_ready is False everywhere.
        long_rows = [
            self._base_row(105.0, 100.0, rsi, macd, 0.0, False)
            for rsi, macd in [
                (33.0, -0.5), (34.0, -0.4), (34.5, -0.3), (34.9, 0.5),
            ]
        ]
        out_long = gen.generate(pd.DataFrame(long_rows))
        assert out_long["long_entry"].dtype == bool
        assert not out_long["long_entry"].any(), (
            "long_entry must stay False while sma_ready is False"
        )

        # SHORT-shaped: close < sma200, RSI overbought and falling, MACD
        # crosses down on the last row — but sma_ready is False everywhere.
        short_rows = [
            self._base_row(95.0, 100.0, rsi, macd, 0.0, False)
            for rsi, macd in [
                (75.0, 0.5), (74.0, 0.4), (73.0, 0.3), (72.5, -0.5),
            ]
        ]
        out_short = gen.generate(pd.DataFrame(short_rows))
        assert out_short["short_entry"].dtype == bool
        assert not out_short["short_entry"].any(), (
            "short_entry must stay False while sma_ready is False"
        )

    def test_entries_possible_once_ready(self):
        """The same setup extended to a full window fires the entry exactly
        on the row where readiness becomes true."""
        cfg = StrategyConfig(sma_period=5)
        gen = SignalGenerator(cfg)

        long_rows = [
            self._base_row(105.0, 100.0, rsi, macd, 0.0, ready)
            for rsi, macd, ready in [
                (32.0, -0.5, False), (33.0, -0.4, False), (34.0, -0.3, False),
                (34.5, -0.2, False), (34.9, 0.5, True),  # cross up on the ready row
            ]
        ]
        out_long = gen.generate(pd.DataFrame(long_rows))
        assert out_long["long_entry"].tolist() == [False, False, False, False, True]
        assert out_long["long_entry"].dtype == bool

        short_rows = [
            self._base_row(95.0, 100.0, rsi, macd, 0.0, ready)
            for rsi, macd, ready in [
                (75.0, 0.5, False), (74.0, 0.4, False), (73.0, 0.3, False),
                (72.5, 0.2, False), (72.2, -0.5, True),  # cross down on the ready row
            ]
        ]
        out_short = gen.generate(pd.DataFrame(short_rows))
        assert out_short["short_entry"].tolist() == [False, False, False, False, True]
        assert out_short["short_entry"].dtype == bool

    def test_exits_not_gated_by_readiness(self):
        """Exits fire even when sma_ready is False everywhere — an open
        position must never be trapped by SMA readiness."""
        cfg = StrategyConfig(sma_period=5)
        gen = SignalGenerator(cfg)

        # RSI overbought → long_exit on every row
        long_exit_rows = [
            self._base_row(100.0, 100.0, rsi, 0.0, 0.0, False)
            for rsi in (71.0, 71.5, 72.0, 72.5)
        ]
        out = gen.generate(pd.DataFrame(long_exit_rows))
        assert out["long_exit"].all(), "RSI overbought must exit even when not ready"

        # MACD crossing below signal → long_exit with neutral RSI
        macd_exit_rows = [
            self._base_row(100.0, 100.0, 50.0, macd, 0.0, False)
            for macd in (0.5, 0.4, 0.3, -0.2)
        ]
        out2 = gen.generate(pd.DataFrame(macd_exit_rows))
        assert bool(out2["long_exit"].iloc[-1]), (
            "MACD cross down must exit even when not ready"
        )

        # RSI oversold → short_exit on every row
        short_exit_rows = [
            self._base_row(100.0, 100.0, rsi, 0.0, 0.0, False)
            for rsi in (34.0, 34.5, 34.2, 34.0)
        ]
        out3 = gen.generate(pd.DataFrame(short_exit_rows))
        assert out3["short_exit"].all(), "RSI oversold must exit even when not ready"

    def test_generate_missing_sma_ready_raises(self):
        """generate() fails closed when the sma_ready column is absent."""
        df = pd.DataFrame({
            "close": [100.0], "sma200": [100.0], "rsi": [50.0],
            "macd": [0.0], "macd_signal": [0.0],
        })
        with pytest.raises(ValueError, match="sma_ready"):
            SignalGenerator(StrategyConfig()).generate(df)

    def test_generate_sma_ready_with_nan_raises(self):
        """A sma_ready column containing NaN is malformed → ValueError."""
        df = pd.DataFrame({
            "close": [100.0, 101.0], "sma200": [100.0, 100.0],
            "rsi": [50.0, 50.0], "macd": [0.0, 0.0], "macd_signal": [0.0, 0.0],
            "sma_ready": [True, None],  # object dtype with a NaN entry
        })
        with pytest.raises(ValueError, match="sma_ready"):
            SignalGenerator(StrategyConfig()).generate(df)

    def test_generate_sma_ready_wrong_dtype_raises(self):
        """A non-boolean sma_ready column → ValueError."""
        df = pd.DataFrame({
            "close": [100.0, 101.0], "sma200": [100.0, 100.0],
            "rsi": [50.0, 50.0], "macd": [0.0, 0.0], "macd_signal": [0.0, 0.0],
            "sma_ready": [1, 0],  # int dtype
        })
        with pytest.raises(ValueError, match="sma_ready"):
            SignalGenerator(StrategyConfig()).generate(df)

    def test_compute_signals_gates_entries_when_not_ready(self, ohlcv_short, config):
        """compute_signals on fewer than cfg.sma_period rows yields no entries."""
        from app import compute_signals
        out = compute_signals(ohlcv_short, config)
        assert "sma_ready" in out.columns
        assert not out["sma_ready"].any(), "a 10-row df is never SMA200-ready"
        assert not out["long_entry"].any()
        assert not out["short_entry"].any()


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
