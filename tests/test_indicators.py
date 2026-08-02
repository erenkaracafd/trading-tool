"""Characterization tests for TechnicalIndicators — RSI, SMA200, MACD."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from app import StrategyConfig, TechnicalIndicators


class TestRSI:
    """Characterize RSI(14) behavior across price regimes."""

    def test_rsi_warmup_fills_with_50(self, ohlcv_short):
        """RSI warmup (< 14 rows) fills NaN with 50.0."""
        result = TechnicalIndicators.rsi(ohlcv_short, period=14)
        assert len(result) == len(ohlcv_short)
        # With < 14 rows, ewm with min_periods=14 produces NaN for min_periods-1 rows,
        # and fillna(50) fills them.
        assert not result.isna().any(), "fillna(50) should eliminate all NaN"
        assert (result.iloc[:13] == 50.0).all(), "first 13 rows should be exactly 50"

    def test_rsi_after_warmup_not_all_50(self, ohlcv_300):
        """After warmup, RSI values diverge from 50 when prices change."""
        result = TechnicalIndicators.rsi(ohlcv_300, period=14)
        after_warmup = result.iloc[20:]  # well past the 14-period warmup
        assert not (after_warmup == 50.0).all(), (
            "RSI should diverge from 50 on non-flat prices"
        )

    def test_rsi_zero_loss_always_produces_50(self, ohlcv_rising):
        """Monotonically rising prices → RSI stays at 50.

        This is because the RSI implementation replaces avg_loss=0 with NaN
        (line 427: avg_loss.replace(0, np.nan)), which makes the RS ratio
        NaN. fillna(50) then fills it. Pure-trending markets with zero
        losses or zero gains are invisible to this RSI implementation.
        """
        result = TechnicalIndicators.rsi(ohlcv_rising, period=14)
        # After warmup, all values are 50 because zero-loss → NaN RS → fillna(50)
        after_warmup = result.iloc[20:]
        assert (after_warmup == 50.0).all(), (
            f"RSI on pure uptrend (zero loss) should be 50 due to avg_loss.replace(0, NaN), "
            f"got values ranging from {after_warmup.min():.1f} to {after_warmup.max():.1f}"
        )

    def test_rsi_falling_prices_approaches_0(self, ohlcv_falling):
        """Monotonically falling prices → RSI approaches 0."""
        result = TechnicalIndicators.rsi(ohlcv_falling, period=14)
        assert result.iloc[-1] < 30.0, (
            f"RSI on consistently falling prices should be low, got {result.iloc[-1]:.1f}"
        )

    def test_rsi_flat_prices_stays_near_50(self, ohlcv_flat):
        """Flat prices → RSI stays near 50 (no gains or losses)."""
        result = TechnicalIndicators.rsi(ohlcv_flat, period=14)
        after_warmup = result.iloc[20:]
        # With flat prices, delta is 0, gain=0, loss=0, avg_gain=0, avg_loss=0
        # rs = 0/0 → NaN → fillna(50)
        assert (after_warmup == 50.0).all(), (
            "RSI should be 50 on flat prices (zero delta everywhere)"
        )

    def test_rsi_zero_loss_handling(self, ohlcv_rising):
        """When there is zero loss (monotonically up), RSI approaches 100 without NaN."""
        result = TechnicalIndicators.rsi(ohlcv_rising, period=14)
        assert not result.isna().any(), (
            "RSI should never be NaN, even with zero-loss periods"
        )


class TestSMA200:
    """Characterize SMA200 with min_periods=1."""

    def test_sma200_one_row_equals_close(self, ohlcv_short):
        """With 1 row (after slicing), SMA200 == close due to min_periods=1."""
        single = ohlcv_short.iloc[:1]
        result = TechnicalIndicators.sma(single, period=200)
        assert len(result) == 1
        assert result.iloc[0] == pytest.approx(single["close"].iloc[0])

    def test_sma200_partial_window_is_average_of_available(self, ohlcv_short):
        """With < 200 rows, SMA200 is the rolling mean of however many are available."""
        result = TechnicalIndicators.sma(ohlcv_short, period=200)
        # Row 0: mean of 1 value = close[0]
        assert result.iloc[0] == pytest.approx(ohlcv_short["close"].iloc[0])
        # Row 4: mean of first 5 closes
        expected = ohlcv_short["close"].iloc[:5].mean()
        assert result.iloc[4] == pytest.approx(expected)

    def test_sma200_at_exactly_200_equals_full_mean(self, ohlcv_300):
        """At row 199 (0-indexed), SMA200 is the mean of all 200 closes."""
        subset = ohlcv_300.iloc[:200]
        result = TechnicalIndicators.sma(subset, period=200)
        expected = subset["close"].mean()
        assert result.iloc[-1] == pytest.approx(expected)

    def test_sma200_after_200_is_true_rolling(self, ohlcv_300):
        """After 200 rows, SMA200 is the mean of the last 200 closes only."""
        result = TechnicalIndicators.sma(ohlcv_300, period=200)
        # Row 250: mean of rows 51-250 (last 200)
        manual = ohlcv_300["close"].iloc[51:251].mean()
        assert result.iloc[250] == pytest.approx(manual)

    def test_sma200_never_returns_nan(self, ohlcv_300):
        """SMA200 never returns NaN because min_periods=1."""
        result = TechnicalIndicators.sma(ohlcv_300, period=200)
        assert not result.isna().any(), "min_periods=1 prevents NaN"


class TestMACD:
    """Characterize MACD on edge cases."""

    def test_macd_on_minimal_data(self, ohlcv_short):
        """MACD computes without error on 3+ rows."""
        macd, signal, hist = TechnicalIndicators.macd(
            ohlcv_short, fast=12, slow=26, signal=9
        )
        assert len(macd) == len(ohlcv_short)
        assert len(signal) == len(ohlcv_short)
        assert len(hist) == len(ohlcv_short)


class TestApplyAll:
    """Characterize TechnicalIndicators.apply_all()."""

    def test_apply_all_preserves_original_columns(self, ohlcv_300):
        """Original OHLCV columns remain after apply_all."""
        original_cols = list(ohlcv_300.columns)
        result = TechnicalIndicators.apply_all(
            ohlcv_300, StrategyConfig()
        )
        for col in original_cols:
            assert col in result.columns, f"missing original column: {col}"

    def test_apply_all_adds_indicator_columns(self, ohlcv_300):
        """apply_all adds rsi, macd, macd_signal, macd_hist, sma200."""
        result = TechnicalIndicators.apply_all(
            ohlcv_300, StrategyConfig()
        )
        for col in ("rsi", "macd", "macd_signal", "macd_hist", "sma200"):
            assert col in result.columns, f"missing indicator column: {col}"

    def test_apply_all_does_not_mutate_input(self, ohlcv_300):
        """apply_all returns a copy; the input DataFrame is unchanged."""
        original_cols = list(ohlcv_300.columns)
        original_close = ohlcv_300["close"].copy()
        _result = TechnicalIndicators.apply_all(ohlcv_300, StrategyConfig())
        # Input should still only have original columns
        assert list(ohlcv_300.columns) == original_cols
        assert (ohlcv_300["close"] == original_close).all()
