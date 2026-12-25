"""Trade Tool — technical indicators (RSI, MACD, SMA)."""

from __future__ import annotations

from trade_tool.config import StrategyConfig

import numpy as np
import pandas as pd


# ---------------------------------------------------------------------------
# Indicators
# ---------------------------------------------------------------------------

class TechnicalIndicators:
    """Pure, stateless indicator calculations added as columns to a copy of the df."""

    @staticmethod
    def rsi(df: pd.DataFrame, period: int = 14, column: str = "close") -> pd.Series:
        """Wilder RSI with explicit zero-gain/zero-loss semantics.

        After warm-up:
        - avg_gain > 0 and avg_loss == 0  -> exactly 100.0 (pure uptrend)
        - avg_gain == 0 and avg_loss > 0  -> exactly 0.0 (pure downtrend)
        - both zero (flat prices)         -> 50.0 (neutral)
        - both non-zero                   -> standard Wilder formula
        Before warm-up (EWM min_periods not met) every row is filled
        with the neutral 50.0. The result contains no NaN or inf.
        """
        delta = df[column].diff()
        gain = delta.clip(lower=0)
        loss = -delta.clip(upper=0)
        avg_gain = gain.ewm(alpha=1 / period, min_periods=period, adjust=False).mean()
        avg_loss = loss.ewm(alpha=1 / period, min_periods=period, adjust=False).mean()
        rs = avg_gain / avg_loss.replace(0, np.nan)  # zero-loss rows -> NaN rs (no div-by-zero)
        rsi = 100 - (100 / (1 + rs))                 # zero-gain rows -> rs=0 -> RSI 0
        rsi = rsi.mask((avg_gain > 0) & (avg_loss == 0), 100.0)  # zero-loss rows -> exactly 100
        rsi = rsi.fillna(50)                         # warm-up + flat (both-zero) -> 50
        return rsi

    @staticmethod
    def macd(df: pd.DataFrame, fast: int = 12, slow: int = 26, signal: int = 9,
              column: str = "close") -> tuple[pd.Series, pd.Series, pd.Series]:
        ema_fast = df[column].ewm(span=fast, adjust=False).mean()
        ema_slow = df[column].ewm(span=slow, adjust=False).mean()
        macd_line = ema_fast - ema_slow
        signal_line = macd_line.ewm(span=signal, adjust=False).mean()
        histogram = macd_line - signal_line
        return macd_line, signal_line, histogram

    @staticmethod
    def sma(df: pd.DataFrame, period: int = 200, column: str = "close") -> pd.Series:
        return df[column].rolling(window=period, min_periods=1).mean()

    @staticmethod
    def sma_ready(df: pd.DataFrame, period: int = 200, column: str = "close") -> pd.Series:
        """Boolean readiness Series: True only once the rolling window holds
        `period` valid (non-NaN) close observations. NaN closes delay
        readiness; there is no look-ahead (row N uses only rows through N)."""
        return df[column].rolling(window=period, min_periods=period).count() >= period

    @staticmethod
    def true_range(df: pd.DataFrame, high_col: str = "high", low_col: str = "low",
                   close_col: str = "close") -> pd.Series:
        """True Range (TR):
        TR = max(high - low, abs(high - prev_close), abs(low - prev_close)).
        For the first row (no prev_close), returns high - low.
        """
        high = df[high_col]
        low = df[low_col]
        close = df[close_col]
        prev_close = close.shift(1)
        tr1 = high - low
        tr2 = (high - prev_close).abs()
        tr3 = (low - prev_close).abs()
        tr = pd.concat([tr1, tr2, tr3], axis=1).max(axis=1)
        return tr.fillna(tr1)

    @classmethod
    def atr(cls, df: pd.DataFrame, period: int = 14, high_col: str = "high",
            low_col: str = "low", close_col: str = "close") -> pd.Series:
        """Average True Range (ATR) using Wilder's exponential smoothing (alpha=1/period)."""
        tr = cls.true_range(df, high_col=high_col, low_col=low_col, close_col=close_col)
        return tr.ewm(alpha=1 / period, min_periods=1, adjust=False).mean()

    @classmethod
    def atr_pct(cls, df: pd.DataFrame, period: int = 14, high_col: str = "high",
                low_col: str = "low", close_col: str = "close") -> pd.Series:
        """ATR as a percentage of current close: (ATR / close) * 100.0."""
        atr_val = cls.atr(df, period=period, high_col=high_col, low_col=low_col, close_col=close_col)
        close = df[close_col].replace(0, np.nan)
        pct = (atr_val / close) * 100.0
        return pct.fillna(0.0)

    @staticmethod
    def volume_sma(df: pd.DataFrame, period: int = 20, volume_col: str = "volume") -> pd.Series:
        """Rolling mean volume over `period` periods (min_periods=1)."""
        if volume_col not in df.columns:
            return pd.Series(0.0, index=df.index)
        return df[volume_col].rolling(window=period, min_periods=1).mean()

    @classmethod
    def relative_volume(cls, df: pd.DataFrame, period: int = 20, volume_col: str = "volume") -> pd.Series:
        """Relative Volume (RVOL): current volume divided by volume SMA.

        Returns 1.0 when volume is zero, missing, or matches the average.
        """
        if volume_col not in df.columns:
            return pd.Series(1.0, index=df.index)
        vol = df[volume_col]
        avg_vol = cls.volume_sma(df, period=period, volume_col=volume_col)
        denom = avg_vol.replace(0, np.nan)
        rvol = vol / denom
        return rvol.fillna(1.0)

    @staticmethod
    def ema(df: pd.DataFrame, period: int = 20, column: str = "close") -> pd.Series:
        """Exponential Moving Average (EMA)."""
        return df[column].ewm(span=period, adjust=False).mean()

    @classmethod
    def adx(cls, df: pd.DataFrame, period: int = 14, high_col: str = "high",
            low_col: str = "low", close_col: str = "close") -> pd.Series:
        """Average Directional Index with Wilder smoothing (alpha=1/period).

        NaN until ``2 * period`` candles exist, so a half-initialised value is
        never mistaken for trend strength.
        """
        high = df[high_col]
        low = df[low_col]
        up_move = high.diff()
        down_move = -low.diff()
        plus_dm = up_move.where((up_move > down_move) & (up_move > 0), 0.0)
        minus_dm = down_move.where((down_move > up_move) & (down_move > 0), 0.0)

        alpha = 1 / period
        tr = cls.true_range(df, high_col=high_col, low_col=low_col, close_col=close_col)
        smoothed_tr = tr.ewm(alpha=alpha, adjust=False).mean().replace(0.0, np.nan)
        plus_di = 100.0 * plus_dm.ewm(alpha=alpha, adjust=False).mean() / smoothed_tr
        minus_di = 100.0 * minus_dm.ewm(alpha=alpha, adjust=False).mean() / smoothed_tr
        di_sum = plus_di + minus_di
        dx = (100.0 * (plus_di - minus_di).abs() / di_sum).where(di_sum > 0, 0.0)
        adx = dx.ewm(alpha=alpha, adjust=False).mean()

        ready = pd.Series(np.arange(1, len(df) + 1), index=df.index) >= 2 * period
        return adx.where(ready)

    @staticmethod
    def prior_high(df: pd.DataFrame, window: int = 20, high_col: str = "high") -> pd.Series:
        """Highest high of the ``window`` candles BEFORE each row (shifted by one,
        so a row never compares against itself). NaN until ``window`` earlier
        candles exist."""
        return df[high_col].rolling(window=window, min_periods=window).max().shift(1)

    @staticmethod
    def prior_low(df: pd.DataFrame, window: int = 20, low_col: str = "low") -> pd.Series:
        """Lowest low of the ``window`` candles BEFORE each row (shifted by one)."""
        return df[low_col].rolling(window=window, min_periods=window).min().shift(1)

    @classmethod
    def sma_slope(cls, df: pd.DataFrame, period: int = 200, lookback: int = 5,
                 column: str = "close") -> pd.Series:
        """Percentage slope of SMA over `lookback` bars: ((SMA - SMA_prev) / SMA_prev) * 100."""
        sma_vals = cls.sma(df, period=period, column=column)
        prev_sma = sma_vals.shift(lookback).replace(0, np.nan)
        slope = ((sma_vals - prev_sma) / prev_sma) * 100.0
        return slope.fillna(0.0)

    @staticmethod
    def returns(df: pd.DataFrame, periods: int = 1, column: str = "close") -> pd.Series:
        """Percentage price return over `periods` bars: ((Close - Close_prev) / Close_prev) * 100."""
        prev_close = df[column].shift(periods).replace(0, np.nan)
        ret = ((df[column] - prev_close) / prev_close) * 100.0
        return ret.fillna(0.0)

    @staticmethod
    def recent_high(df: pd.DataFrame, window: int = 20, high_col: str = "high") -> pd.Series:
        """Rolling maximum high over `window` periods (min_periods=1)."""
        if high_col not in df.columns:
            return pd.Series(0.0, index=df.index)
        return df[high_col].rolling(window=window, min_periods=1).max()

    @staticmethod
    def recent_low(df: pd.DataFrame, window: int = 20, low_col: str = "low") -> pd.Series:
        """Rolling minimum low over `window` periods (min_periods=1)."""
        if low_col not in df.columns:
            return pd.Series(0.0, index=df.index)
        return df[low_col].rolling(window=window, min_periods=1).min()

    @classmethod
    def dist_to_recent_high_pct(cls, df: pd.DataFrame, window: int = 20, high_col: str = "high",
                               close_col: str = "close") -> pd.Series:
        """Percentage distance to recent high: ((recent_high - close) / close) * 100."""
        r_high = cls.recent_high(df, window=window, high_col=high_col)
        close = df[close_col].replace(0, np.nan)
        dist = ((r_high - df[close_col]) / close) * 100.0
        return dist.fillna(0.0)

    @classmethod
    def dist_to_recent_low_pct(cls, df: pd.DataFrame, window: int = 20, low_col: str = "low",
                              close_col: str = "close") -> pd.Series:
        """Percentage distance to recent low: ((close - recent_low) / close) * 100."""
        r_low = cls.recent_low(df, window=window, low_col=low_col)
        close = df[close_col].replace(0, np.nan)
        dist = ((df[close_col] - r_low) / close) * 100.0
        return dist.fillna(0.0)

    @classmethod
    def apply_all(cls, df: pd.DataFrame, cfg: StrategyConfig) -> pd.DataFrame:
        out = df.copy()
        out["rsi"] = cls.rsi(out, cfg.rsi_period)
        macd_line, signal_line, hist = cls.macd(out, cfg.macd_fast, cfg.macd_slow, cfg.macd_signal)
        out["macd"] = macd_line
        out["macd_signal"] = signal_line
        out["macd_hist"] = hist
        out["sma200"] = cls.sma(out, cfg.sma_period)
        out["sma_ready"] = cls.sma_ready(out, cfg.sma_period)

        # Phase 2C deterministic features (observational)
        if "close" in out.columns:
            out["ema20"] = cls.ema(out, period=20)
            out["ema50"] = cls.ema(out, period=50)
            out["sma200_slope"] = cls.sma_slope(out, period=cfg.sma_period, lookback=5)
            ret_1 = cls.returns(out, periods=1)
            out["return_1bar"] = ret_1
            out["return_1d"] = ret_1  # backwards-compatible alias for daily scan

        if "high" in out.columns and "low" in out.columns and "close" in out.columns:
            out["atr"] = cls.atr(out, period=14)
            out["atr_pct"] = cls.atr_pct(out, period=14)
            out["recent_high_20"] = cls.recent_high(out, window=20)
            out["recent_low_20"] = cls.recent_low(out, window=20)
            out["dist_to_high_pct"] = cls.dist_to_recent_high_pct(out, window=20)
            out["dist_to_low_pct"] = cls.dist_to_recent_low_pct(out, window=20)

        if "volume" in out.columns:
            out["vol_sma20"] = cls.volume_sma(out, period=20)
            out["rvol"] = cls.relative_volume(out, period=20)
        return out
