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

    def test_rsi_rising_prices_exactly_100_after_warmup(self, ohlcv_rising):
        """Monotonically rising prices → RSI exactly 100.0 after warm-up.

        Issue #42 (Phase 2B1) fixes the old buggy zero-loss collapse to 50:
        avg_gain > 0 with avg_loss == 0 must produce exactly 100.0, never
        the neutral fill value, and the series must be finite everywhere.
        """
        result = TechnicalIndicators.rsi(ohlcv_rising, period=14)
        assert np.isfinite(result).all(), "RSI must be finite everywhere"
        assert not result.isna().any(), "RSI must never be NaN"
        after_warmup = result.iloc[20:]
        assert (after_warmup == 100.0).all(), (
            f"RSI on pure uptrend (zero loss) should be exactly 100.0, "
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

    def test_rsi_falling_prices_exactly_0_after_warmup(self, ohlcv_falling):
        """Monotonically falling prices → RSI exactly 0.0 after warm-up."""
        result = TechnicalIndicators.rsi(ohlcv_falling, period=14)
        after_warmup = result.iloc[20:]
        assert (after_warmup == 0.0).all(), (
            f"RSI on pure downtrend (zero gain) should be exactly 0.0, "
            f"got values ranging from {after_warmup.min():.1f} to {after_warmup.max():.1f}"
        )
        assert np.isfinite(result).all()

    def test_rsi_flat_prices_exactly_50_after_warmup(self):
        """Flat prices → RSI exactly 50.0 after warm-up (both averages zero)."""
        n = 40
        flat = pd.DataFrame({"close": [100.0] * n})
        result = TechnicalIndicators.rsi(flat, period=14)
        assert (result.iloc[13:] == 50.0).all(), (
            "flat prices (zero gain and zero loss) must stay at the neutral 50.0"
        )

    def test_rsi_pre_warmup_neutral_and_finite(self):
        """Before warm-up every row is the neutral 50.0 and the series is finite."""
        closes = np.linspace(100.0, 120.0, 10)
        df = pd.DataFrame({"close": closes})
        result = TechnicalIndicators.rsi(df, period=14)
        assert (result == 50.0).all(), "pre-warm-up rows must be exactly the neutral 50.0"
        assert np.isfinite(result).all()

    @pytest.mark.parametrize(
        "fixture_name",
        ["ohlcv_300", "ohlcv_short", "ohlcv_flat", "ohlcv_rising", "ohlcv_falling"],
    )
    def test_rsi_no_nan_or_inf_any_regime(self, request, fixture_name):
        """RSI contains no NaN and no inf across every characterized regime."""
        df = request.getfixturevalue(fixture_name)
        result = TechnicalIndicators.rsi(df, period=14)
        assert result.isna().sum() == 0, f"NaN found in RSI for {fixture_name}"
        assert np.isfinite(result).all(), f"non-finite values found in RSI for {fixture_name}"

    @staticmethod
    def _wilder_ewm(values: np.ndarray, period: int) -> np.ndarray:
        """Independent explicit Wilder recursion (alpha=1/period, adjust=False).

        Matches pandas' ewm(alpha=1/period, min_periods=period, adjust=False)
        without using pandas: y0 = first observation; y_i = alpha*x_i +
        (1-alpha)*y_{i-1}; NaN until `period` observations were seen.
        """
        alpha = 1.0 / period
        out: list = []
        prev = None
        count = 0
        for value in values:
            if np.isnan(value):
                out.append(np.nan)
                continue
            prev = value if prev is None else alpha * value + (1 - alpha) * prev
            count += 1
            out.append(prev if count >= period else np.nan)
        return np.asarray(out, dtype=float)

    @staticmethod
    def _reference_rsi(closes: list, period: int) -> np.ndarray:
        """Independent reference RSI: explicit EWM + explicit zero-regime masking."""
        deltas = np.diff(np.asarray(closes, dtype=float))
        gains = np.clip(deltas, 0.0, None)
        losses = -np.clip(deltas, None, 0.0)
        avg_gain = TestRSI._wilder_ewm(gains, period)
        avg_loss = TestRSI._wilder_ewm(losses, period)
        with np.errstate(all="ignore"):
            rs = avg_gain / np.where(avg_loss == 0.0, np.nan, avg_loss)
        rsi = 100.0 - (100.0 / (1.0 + rs))
        rsi = np.where((avg_gain > 0) & (avg_loss == 0), 100.0, rsi)
        rsi = np.where(np.isnan(rsi), 50.0, rsi)
        return rsi

    @pytest.mark.parametrize(
        "closes",
        [
            # fall first: zero-gain regime (RSI 0), then mixed movement
            [100.0, 98.0, 96.0, 94.0, 96.0, 98.0, 100.0, 102.0, 104.0, 106.0, 108.0, 110.0],
            # rise first: zero-loss regime (RSI 100), then mixed movement
            [100.0, 102.0, 104.0, 106.0, 104.0, 102.0, 100.0, 98.0, 96.0, 94.0, 92.0, 90.0],
        ],
    )
    def test_rsi_mixed_series_matches_independent_reference(self, closes):
        """RSI equals an independent explicit gain/loss EWM reference.

        The reference implements the Wilder recursion by hand (no pandas
        ewm) and applies the zero-regime semantics explicitly, so the test
        does not share the production smoothing code path.
        """
        period = 4
        df = pd.DataFrame({"close": closes})
        result = TechnicalIndicators.rsi(df, period=period)

        expected = np.full(len(closes), 50.0)
        expected[1:] = TestRSI._reference_rsi(closes, period)

        assert np.allclose(result.values, expected, rtol=1e-12, atol=1e-12), (
            f"RSI diverged from the independent reference:\n"
            f"got      {result.tolist()}\nexpected {expected.tolist()}"
        )

    def test_rsi_transition_rising_then_flat(self):
        """Rise (zero loss → 100) then flat: avg_loss stays 0 → RSI stays 100."""
        closes = list(np.linspace(100.0, 140.0, 21)) + [140.0] * 10
        result = TechnicalIndicators.rsi(pd.DataFrame({"close": closes}), period=14)
        assert (result.iloc[20:] == 100.0).all(), (
            "during the rise avg_loss == 0 (→ 100) and during the flat "
            "avg_loss remains exactly 0 while avg_gain > 0 (→ 100)"
        )

    def test_rsi_transition_falling_then_flat(self):
        """Fall (zero gain → 0) then flat: avg_gain stays 0 → RSI stays 0."""
        closes = list(np.linspace(100.0, 60.0, 21)) + [60.0] * 10
        result = TechnicalIndicators.rsi(pd.DataFrame({"close": closes}), period=14)
        assert (result.iloc[20:] == 0.0).all(), (
            "during the fall avg_gain == 0 (→ 0) and during the flat "
            "avg_gain remains exactly 0 while avg_loss > 0 (→ 0)"
        )

    def test_rsi_transition_mixed_after_zero_loss_regime(self):
        """Once real losses appear after a pure rise, RSI leaves exactly 100."""
        n_rise = 15
        closes = list(np.linspace(100.0, 114.0, n_rise)) + [112.0, 110.0, 108.0]
        result = TechnicalIndicators.rsi(pd.DataFrame({"close": closes}), period=7)
        # the diff() leading NaN adds one warm-up row: first value at row 7
        assert (result.iloc[7:n_rise] == 100.0).all(), "zero-loss rows must be exactly 100.0"
        assert (result.iloc[n_rise:] < 100.0).all(), (
            "after a loss the standard formula must apply (RSI < 100)"
        )
        assert (result.iloc[n_rise:] > 0.0).all(), "mixed rows must stay above 0"

    def test_rsi_non_default_period(self):
        """period=7: rising → exactly 100, falling → exactly 0 after warm-up."""
        rising = pd.DataFrame({"close": np.linspace(100.0, 120.0, 20)})
        falling = pd.DataFrame({"close": np.linspace(100.0, 80.0, 20)})
        r = TechnicalIndicators.rsi(rising, period=7)
        f = TechnicalIndicators.rsi(falling, period=7)
        # warm-up: rows 0-6 (min_periods=7 plus the diff() leading NaN)
        assert (r.iloc[7:] == 100.0).all(), "rising with period=7 must be exactly 100.0"
        assert (f.iloc[7:] == 0.0).all(), "falling with period=7 must be exactly 0.0"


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


class TestSMAReady:
    """Characterize sma_ready() — boolean full-window readiness for the SMA."""

    def test_sma_ready_false_until_full_window(self):
        """Readiness is False through period-1 and True from the first full window."""
        n = 10
        df = pd.DataFrame({"close": np.arange(1.0, n + 1.0)})
        result = TechnicalIndicators.sma_ready(df, period=5)
        assert result.dtype == bool
        assert not result.iloc[:4].any(), "first period-1 rows must be False"
        assert result.iloc[4:].all(), "rows from the first full window on must be True"

    def test_sma_ready_default_period_on_ohlcv_300(self, ohlcv_300):
        """Default period 200: False through row 198, True from row 199."""
        result = TechnicalIndicators.sma_ready(ohlcv_300)  # default period=200
        assert result.dtype == bool
        assert not result.iloc[:199].any(), "rows 0-198 must be False (window not full)"
        assert result.iloc[199:].all(), "rows 199-299 must be True (window full)"

    def test_sma_ready_nan_close_delays_readiness(self):
        """A NaN close delays readiness until it falls out of the window."""
        closes = [1.0, 2.0, 3.0, np.nan, 5.0, 6.0, 7.0, 8.0, 9.0]
        result = TechnicalIndicators.sma_ready(pd.DataFrame({"close": closes}), period=5)
        assert result.tolist() == [False] * 8 + [True], (
            "the NaN close keeps the window under 5 valid observations "
            "until it falls out at the last row"
        )

    def test_sma_ready_partial_sma_values_remain_available(self, ohlcv_short):
        """Readiness is False while the display SMA still has partial numeric values."""
        sma = TechnicalIndicators.sma(ohlcv_short, period=200)
        ready = TechnicalIndicators.sma_ready(ohlcv_short, period=200)
        assert not sma.isna().any(), "min_periods=1 keeps display SMA values available"
        assert not ready.any(), "a 10-row df is never SMA200-ready"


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

    def test_apply_all_adds_sma_ready(self, ohlcv_300):
        """apply_all adds a boolean sma_ready column matching sma_ready()."""
        cfg = StrategyConfig()
        result = TechnicalIndicators.apply_all(ohlcv_300, cfg)
        assert "sma_ready" in result.columns, "apply_all must emit sma_ready"
        assert result["sma_ready"].dtype == bool
        expected = TechnicalIndicators.sma_ready(ohlcv_300, period=cfg.sma_period)
        assert result["sma_ready"].tolist() == expected.tolist()

    def test_apply_all_adds_phase_2c_features(self, ohlcv_300):
        """apply_all adds all Phase 2C deterministic feature columns."""
        cfg = StrategyConfig()
        result = TechnicalIndicators.apply_all(ohlcv_300, cfg)
        for col in (
            "atr", "atr_pct", "vol_sma20", "rvol", "ema20", "ema50",
            "sma200_slope", "return_1bar", "return_1d", "recent_high_20", "recent_low_20",
            "dist_to_high_pct", "dist_to_low_pct",
        ):
            assert col in result.columns, f"missing Phase 2C feature column: {col}"
            assert not result[col].isna().any(), f"unexpected NaN in column {col}"
            assert not np.isinf(result[col]).any(), f"unexpected inf in column {col}"
        assert result["return_1bar"].equals(result["return_1d"])


class TestTrueRange:
    """Characterize True Range calculation."""

    def test_true_range_normal_and_gaps(self):
        """TR correctly computes normal range, gap up, gap down, and inside bar."""
        df = pd.DataFrame([
            {"high": 105.0, "low": 95.0, "close": 100.0},  # row 0: TR = 10 (first row high - low)
            {"high": 115.0, "low": 108.0, "close": 110.0}, # row 1: Gap up -> max(7, 15, 8) = 15
            {"high": 95.0, "low": 85.0, "close": 90.0},   # row 2: Gap down -> max(10, 15, 25) = 25
            {"high": 92.0, "low": 88.0, "close": 90.0},   # row 3: Inside bar -> max(4, 2, 2) = 4
        ])
        tr = TechnicalIndicators.true_range(df)
        assert list(tr) == [10.0, 15.0, 25.0, 4.0]


class TestATR:
    """Characterize ATR and ATR% calculations."""

    def test_atr_and_atr_pct(self):
        """ATR and ATR% compute smoothly and match formula expectations."""
        df = pd.DataFrame([
            {"high": 105.0, "low": 95.0, "close": 100.0},
            {"high": 110.0, "low": 98.0, "close": 105.0},
            {"high": 115.0, "low": 102.0, "close": 110.0},
        ])
        atr = TechnicalIndicators.atr(df, period=3)
        atr_pct = TechnicalIndicators.atr_pct(df, period=3)

        assert len(atr) == 3
        assert len(atr_pct) == 3
        assert (atr > 0).all()
        # Verify atr_pct = (atr / close) * 100
        for i in range(len(df)):
            expected_pct = (atr.iloc[i] / df["close"].iloc[i]) * 100.0
            assert abs(atr_pct.iloc[i] - expected_pct) < 1e-9

    def test_atr_pct_zero_close_handled(self):
        """Zero close price yields 0.0 without division-by-zero error."""
        df = pd.DataFrame([
            {"high": 10.0, "low": 5.0, "close": 0.0},
        ])
        atr_pct = TechnicalIndicators.atr_pct(df, period=14)
        assert atr_pct.iloc[0] == 0.0


class TestVolumeFeatures:
    """Characterize Volume SMA and RVOL calculations."""

    def test_volume_sma_and_rvol(self):
        """Volume SMA and RVOL compute accurately."""
        df = pd.DataFrame([
            {"volume": 100.0},
            {"volume": 100.0},
            {"volume": 200.0},  # average of [100, 100, 200] is 133.33 -> rvol = 200 / 133.33 = 1.5
        ])
        vol_sma = TechnicalIndicators.volume_sma(df, period=3)
        rvol = TechnicalIndicators.relative_volume(df, period=3)

        assert vol_sma.iloc[0] == 100.0
        assert vol_sma.iloc[1] == 100.0
        assert abs(vol_sma.iloc[2] - 133.333333333) < 1e-5

        assert rvol.iloc[0] == 1.0
        assert rvol.iloc[1] == 1.0
        assert abs(rvol.iloc[2] - 1.5) < 1e-5

    def test_zero_and_missing_volume_handled(self):
        """Zero volume or missing volume column returns clean fallback defaults."""
        df_zero = pd.DataFrame([{"volume": 0.0}, {"volume": 0.0}])
        rvol_zero = TechnicalIndicators.relative_volume(df_zero, period=2)
        assert (rvol_zero == 1.0).all()

        df_novol = pd.DataFrame([{"close": 100.0}])
        vol_sma_novol = TechnicalIndicators.volume_sma(df_novol, period=20)
        rvol_novol = TechnicalIndicators.relative_volume(df_novol, period=20)
        assert vol_sma_novol.iloc[0] == 0.0
        assert rvol_novol.iloc[0] == 1.0


class TestEMA:
    """Characterize EMA calculations."""

    def test_ema_basic(self):
        """EMA computes accurately over given period."""
        df = pd.DataFrame([{"close": 10.0}, {"close": 20.0}, {"close": 30.0}])
        ema = TechnicalIndicators.ema(df, period=2)
        assert len(ema) == 3
        assert (ema > 0).all()


class TestSMASlope:
    """Characterize SMA slope calculations."""

    def test_sma_slope_rising_and_falling(self):
        """Rising SMA produces positive slope, falling produces negative, flat produces zero."""
        df_rising = pd.DataFrame([{"close": float(i)} for i in range(10, 30)])
        slope_rising = TechnicalIndicators.sma_slope(df_rising, period=5, lookback=2)
        assert slope_rising.iloc[-1] > 0

        df_falling = pd.DataFrame([{"close": float(30 - i)} for i in range(20)])
        slope_falling = TechnicalIndicators.sma_slope(df_falling, period=5, lookback=2)
        assert slope_falling.iloc[-1] < 0

        df_flat = pd.DataFrame([{"close": 100.0} for _ in range(20)])
        slope_flat = TechnicalIndicators.sma_slope(df_flat, period=5, lookback=2)
        assert slope_flat.iloc[-1] == 0.0


class TestReturns:
    """Characterize returns calculations."""

    def test_returns_percentage(self):
        """Returns correctly compute percentage change over period."""
        df = pd.DataFrame([{"close": 100.0}, {"close": 110.0}, {"close": 99.0}])
        ret_1 = TechnicalIndicators.returns(df, periods=1)
        assert ret_1.iloc[0] == 0.0  # first row filled with 0.0
        assert abs(ret_1.iloc[1] - 10.0) < 1e-9
        assert abs(ret_1.iloc[2] - (-10.0)) < 1e-9


class TestMarketStructure:
    """Characterize recent high/low and distance percentages."""

    def test_recent_high_low_and_distance(self):
        """Recent high/low and distance percentages compute accurately."""
        df = pd.DataFrame([
            {"high": 120.0, "low": 80.0, "close": 100.0},
            {"high": 110.0, "low": 90.0, "close": 100.0},
            {"high": 105.0, "low": 95.0, "close": 100.0},
        ])
        r_high = TechnicalIndicators.recent_high(df, window=3)
        r_low = TechnicalIndicators.recent_low(df, window=3)
        dist_high = TechnicalIndicators.dist_to_recent_high_pct(df, window=3)
        dist_low = TechnicalIndicators.dist_to_recent_low_pct(df, window=3)

        assert r_high.iloc[-1] == 120.0
        assert r_low.iloc[-1] == 80.0
        assert abs(dist_high.iloc[-1] - 20.0) < 1e-9  # (120 - 100) / 100 * 100 = 20%
        assert abs(dist_low.iloc[-1] - 20.0) < 1e-9   # (100 - 80) / 100 * 100 = 20%
