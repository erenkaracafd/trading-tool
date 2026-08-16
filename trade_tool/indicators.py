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
        return out
