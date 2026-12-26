"""Trade Tool — signal generation (dual-direction: LONG & SHORT, sentiment-filtered)."""

from __future__ import annotations

from typing import Optional, Union

from trade_tool.config import TREND_BREAKOUT, VALID_SIDES, StrategyConfig, TrendBreakoutConfig
from trade_tool.indicators import TechnicalIndicators

import numpy as np
import pandas as pd


# ---------------------------------------------------------------------------
# Signal generation (dual-direction: LONG & SHORT, sentiment-filtered)
# ---------------------------------------------------------------------------

class SignalGenerator:
    """Implements the triple-confirmation strategy for BOTH directions, with
    an optional sentiment veto on new entries.

    LONG  entry -> price above SMA200 AND RSI below oversold and turning up
                   AND MACD line crosses above the MACD signal line
                   AND (sentiment filter disabled OR sentiment_score >= -threshold).
    LONG  exit  -> RSI above the overbought threshold, OR MACD crosses below
                   its signal line. (Sentiment never blocks an exit.)
    SHORT entry -> price below SMA200 AND RSI above overbought and turning
                   down AND MACD line crosses below the MACD signal line
                   AND (sentiment filter disabled OR sentiment_score <= +threshold).
    SHORT exit  -> RSI below the oversold threshold, OR MACD crosses above
                   its signal line. (Sentiment never blocks an exit.)

    All technical conditions are computed vectorized (using .shift()) so every
    row's signal only depends on that row and the one before it — never on
    future data. This is what makes it safe to evaluate a specific "confirmed"
    row (the last CLOSED candle) without repainting. Sentiment is evaluated
    separately, at decision time, since it comes from an independent live feed
    rather than from the OHLCV series itself.

    Entries and exits are computed as four independent boolean columns; which
    one is actionable in any given moment depends on whether (and how) the
    symbol is currently positioned — that contextual decision, including the
    sentiment veto, is made by `evaluate()`, not baked into the columns
    themselves.
    """

    # label -> (color, human-readable reason)
    STATUS_STYLES: dict[str, tuple[str, str]] = {
        "LONG ENTRY": ("green", "Price above SMA200, RSI oversold and turning up, MACD crossed up."),
        "SHORT ENTRY": ("red", "Price below SMA200, RSI overbought and turning down, MACD crossed down."),
        "LONG EXIT": ("orange", "RSI overbought or MACD crossed down — long exit condition met."),
        "SHORT EXIT": ("orange", "RSI oversold or MACD crossed up — short exit condition met."),
        "HOLDING LONG": ("blue", "Long position open; no exit condition met on this candle."),
        "HOLDING SHORT": ("purple", "Short position open; no exit condition met on this candle."),
        "LONG BLOCKED (SENTIMENT)": ("gray", "Long entry conditions were met, but sentiment is bearish — entry rejected."),
        "SHORT BLOCKED (SENTIMENT)": ("gray", "Short entry conditions were met, but sentiment is bullish — entry rejected."),
        "NEUTRAL": ("gray", "No confirmed entry signal on this candle."),
    }

    def __init__(self, cfg: StrategyConfig):
        self.cfg = cfg

    def generate(self, df: pd.DataFrame) -> pd.DataFrame:
        if "sma_ready" not in df.columns:
            raise ValueError(
                "generate() requires an 'sma_ready' column "
                "(produced by TechnicalIndicators.apply_all). "
                "Refusing to generate entry signals without SMA readiness."
            )
        if not pd.api.types.is_bool_dtype(df["sma_ready"]) or df["sma_ready"].isna().any():
            raise ValueError(
                "'sma_ready' must be a boolean Series with no NaN values; "
                f"got dtype {df['sma_ready'].dtype!r}."
            )

        out = df.copy()

        macd_prev = out["macd"].shift(1)
        signal_prev = out["macd_signal"].shift(1)
        rsi_prev = out["rsi"].shift(1)

        macd_cross_up = (macd_prev <= signal_prev) & (out["macd"] > out["macd_signal"])
        macd_cross_down = (macd_prev >= signal_prev) & (out["macd"] < out["macd_signal"])
        rsi_turning_up = out["rsi"] > rsi_prev
        rsi_turning_down = out["rsi"] < rsi_prev

        # New entries are additionally gated on SMA readiness: the SMA200
        # comparison is only meaningful once a full window of closes exists.
        # Exits are never gated — an open position must always be able to exit.
        out["long_entry"] = (
            (out["close"] > out["sma200"])
            & (out["rsi"] < self.cfg.rsi_oversold)
            & rsi_turning_up
            & macd_cross_up
            & out["sma_ready"]
        )
        out["long_exit"] = (out["rsi"] > self.cfg.rsi_overbought) | macd_cross_down

        out["short_entry"] = (
            (out["close"] < out["sma200"])
            & (out["rsi"] > self.cfg.rsi_overbought)
            & rsi_turning_down
            & macd_cross_down
            & out["sma_ready"]
        )
        out["short_exit"] = (out["rsi"] < self.cfg.rsi_oversold) | macd_cross_up

        return out

    @classmethod
    def evaluate(cls, row: pd.Series, current_side: Optional[str],
                 sentiment_score: Optional[float] = None,
                 sentiment_reject_threshold: float = 0.2,
                 enable_sentiment_filter: bool = True) -> dict:
        """Determine the actionable status of a single (signal-tagged) row,
        given whatever position (if any) is currently open on that symbol,
        and an optional sentiment veto on NEW entries only.

        `sentiment_score=None` means "no sentiment data available" and the
        filter is skipped for this call (fails open on entries — a missing
        sentiment reading never blocks a trade, it just means the veto can't
        be evaluated).

        Returns a dict: {"action", "label", "color", "reason"} where action is
        one of "OPEN_LONG", "OPEN_SHORT", "CLOSE_LONG", "CLOSE_SHORT", "HOLD",
        "NONE".
        """
        if current_side is None:
            if bool(row.get("long_entry", False)):
                if (enable_sentiment_filter and sentiment_score is not None
                        and sentiment_score < -sentiment_reject_threshold):
                    label, action = "LONG BLOCKED (SENTIMENT)", "NONE"
                else:
                    label, action = "LONG ENTRY", "OPEN_LONG"
            elif bool(row.get("short_entry", False)):
                if (enable_sentiment_filter and sentiment_score is not None
                        and sentiment_score > sentiment_reject_threshold):
                    label, action = "SHORT BLOCKED (SENTIMENT)", "NONE"
                else:
                    label, action = "SHORT ENTRY", "OPEN_SHORT"
            else:
                label, action = "NEUTRAL", "NONE"
        elif current_side == "LONG":
            if bool(row.get("long_exit", False)):
                label, action = "LONG EXIT", "CLOSE_LONG"
            else:
                label, action = "HOLDING LONG", "HOLD"
        elif current_side == "SHORT":
            if bool(row.get("short_exit", False)):
                label, action = "SHORT EXIT", "CLOSE_SHORT"
            else:
                label, action = "HOLDING SHORT", "HOLD"
        else:
            raise ValueError(f"Unknown position side: {current_side!r}. Must be one of {VALID_SIDES}.")

        color, reason = cls.STATUS_STYLES[label]
        if row.get("strategy_id") == TREND_BREAKOUT_STRATEGY_ID:
            reason = _trend_breakout_reason(label, row, reason)
        return {"action": action, "label": label, "color": color, "reason": reason}


# ---------------------------------------------------------------------------
# Phase 1 crypto strategy: 1H trend breakout gated by the BTC regime
# ---------------------------------------------------------------------------

TREND_BREAKOUT_STRATEGY_ID = "TREND_BREAKOUT_1H"

REGIME_BULL = "BULL"
REGIME_BEAR = "BEAR"
REGIME_NEUTRAL = "NEUTRAL"
REGIME_WARMUP = "WARMUP"                # not enough closed BTC candles yet
REGIME_UNAVAILABLE = "UNAVAILABLE"      # no closed BTC candle for this time (or BTC fetch failed)
REGIME_TIMEFRAME_OFF = "TIMEFRAME_OFF"  # strategy is defined for one timeframe only

_ROUNDING = 1e-9  # a value exactly on an entry limit counts as on it, despite float rounding


def compute_btc_regime(btc_df: pd.DataFrame,
                       params: TrendBreakoutConfig = TREND_BREAKOUT) -> pd.Series:
    """BTC regime for every CLOSED candle of a freshly polled BTC frame.

    The last row of a polled frame is the still-forming candle, so it is
    dropped: another symbol's confirmed candle can only ever be matched with
    a BTC candle that has already closed (no lookahead).
    """
    closed = btc_df.iloc[:-1]
    close = closed["close"]
    fast = close.ewm(span=params.regime_fast_ema, adjust=False).mean()
    slow = close.ewm(span=params.regime_slow_ema, adjust=False).mean()

    regime = pd.Series(REGIME_NEUTRAL, index=closed.index, dtype=object)
    regime[(close > slow) & (fast > slow)] = REGIME_BULL
    regime[(close < slow) & (fast < slow)] = REGIME_BEAR
    ready = np.arange(1, len(closed) + 1) >= params.regime_min_history_bars
    regime[~ready] = REGIME_WARMUP
    return regime


class TrendBreakoutSignalGenerator:
    """Phase 1 crypto strategy (see ``TrendBreakoutConfig``).

    Every condition uses the signal candle and earlier candles only: the
    breakout levels are shifted by one candle and the BTC regime comes from
    closed BTC candles. There are no exit signals; positions leave through
    the ATR stop or the ATR trailing stop.
    """

    def __init__(self, params: TrendBreakoutConfig = TREND_BREAKOUT):
        self.params = params

    def generate(self, df: pd.DataFrame,
                 regime: Union[pd.Series, str, None]) -> pd.DataFrame:
        """Add the breakout columns and the four entry/exit flags.

        ``regime`` is a per-candle Series from ``compute_btc_regime``, a single
        regime label for every row, or None when BTC data is unavailable.
        Anything other than BULL/BEAR on the signal candle blocks entries.
        """
        p = self.params
        out = df.copy()
        out["ema_trend"] = TechnicalIndicators.ema(out, period=p.trend_ema_period)
        out["adx"] = TechnicalIndicators.adx(out, period=p.adx_period)
        out["breakout_high"] = TechnicalIndicators.prior_high(out, window=p.breakout_lookback)
        out["breakout_low"] = TechnicalIndicators.prior_low(out, window=p.breakout_lookback)

        if regime is None:
            aligned = pd.Series(REGIME_UNAVAILABLE, index=out.index, dtype=object)
        elif isinstance(regime, str):
            aligned = pd.Series(regime, index=out.index, dtype=object)
        else:
            aligned = regime.reindex(out.index).astype(object).where(
                lambda s: s.notna(), REGIME_UNAVAILABLE
            )
        out["btc_regime"] = aligned

        ready = pd.Series(np.arange(1, len(out) + 1) >= p.min_history_bars, index=out.index)
        trending = out["adx"] > p.adx_threshold
        # The optional conditions, for both directions. A comparison with NaN is False.
        wanted = pd.Series(True, index=out.index)
        if p.min_volume_ratio is not None:
            wanted &= out["volume"] > p.min_volume_ratio * out["vol_sma20"] * (1 + _ROUNDING)
        if p.min_atr_pct is not None:
            wanted &= out["atr"] >= p.min_atr_pct / 100.0 * out["close"] * (1 - _ROUNDING)
        out["long_entry"] = (
            (aligned == REGIME_BULL)
            & (out["close"] > out["breakout_high"])
            & (out["close"] > out["ema_trend"])
            & trending
            & ready
            & wanted
        )
        out["short_entry"] = (
            (aligned == REGIME_BEAR)
            & (out["close"] < out["breakout_low"])
            & (out["close"] < out["ema_trend"])
            & trending
            & ready
            & wanted
        )
        out["long_exit"] = False
        out["short_exit"] = False
        out["strategy_id"] = TREND_BREAKOUT_STRATEGY_ID
        return out


def _trend_breakout_reason(label: str, row: pd.Series, default: str) -> str:
    p = TREND_BREAKOUT
    regime = row.get("btc_regime", REGIME_UNAVAILABLE)
    if label == "LONG ENTRY":
        return (f"BTC regime BULL; close broke above the previous {p.breakout_lookback}-candle high, "
                f"above EMA{p.trend_ema_period}, ADX{p.adx_period} > {p.adx_threshold:g}.")
    if label == "SHORT ENTRY":
        return (f"BTC regime BEAR; close broke below the previous {p.breakout_lookback}-candle low, "
                f"below EMA{p.trend_ema_period}, ADX{p.adx_period} > {p.adx_threshold:g}.")
    if label in ("HOLDING LONG", "HOLDING SHORT"):
        return ("Position open; it exits only through the ATR stop or the "
                f"{p.trailing_atr_multiplier:g}x ATR trailing stop (no fixed take-profit).")
    if label == "NEUTRAL":
        if regime in (REGIME_BULL, REGIME_BEAR):
            return f"BTC regime {regime}; no breakout entry on this candle."
        if regime == REGIME_NEUTRAL:
            return "BTC regime NEUTRAL — no new positions."
        if regime == REGIME_TIMEFRAME_OFF:
            return f"The Phase 1 strategy trades {p.timeframe} candles only — entries are off on this timeframe."
        return f"BTC regime unavailable ({regime}) — new entries are blocked."
    return default


def breakout_entry_rank(row: pd.Series, side: str, symbol: str,
                        params: TrendBreakoutConfig = TREND_BREAKOUT) -> Optional[dict]:
    """Ranking inputs of a Phase 1 entry that competes with others on one candle.

    ``breakout_atr_dist`` (ATR14s between the close and the broken level) ranks
    smallest first, so stretched candles are not chased. ``breakout_volume_ratio``
    (volume / SMA20 volume, 0.0 when unknown) ranks largest first and
    ``breakout_liquidity_rank`` (place in ``params.entry_priority``) smallest first.
    None when the distance cannot be computed.
    """
    close, atr = float(row["close"]), float(row.get("atr", np.nan))
    if side == "LONG":
        distance = close - float(row.get("breakout_high", np.nan))
    else:
        distance = float(row.get("breakout_low", np.nan)) - close
    if not (np.isfinite(distance) and np.isfinite(atr) and atr > 0):
        return None

    volume, avg_volume = float(row.get("volume", np.nan)), float(row.get("vol_sma20", np.nan))
    has_volume = np.isfinite(volume) and np.isfinite(avg_volume) and avg_volume > 0
    base = symbol.rsplit(":", 1)[-1].replace("-", "/").split("/")[0].upper()
    order = params.entry_priority
    return {
        # Rounded so that equal ratios of differently priced coins compare equal.
        "breakout_atr_dist": round(distance / atr, 9),
        "breakout_volume_ratio": round(volume / avg_volume, 9) if has_volume else 0.0,
        "breakout_liquidity_rank": order.index(base) if base in order else len(order),
    }


def get_confirmed_row(df: pd.DataFrame) -> pd.Series:
    """Return the last COMPLETED candle (index -2), never the still-forming one (-1).

    This is the anti-repainting guard: the most recent row in a freshly polled
    OHLCV series is almost always an in-progress candle whose close price (and
    therefore whose indicator values and signals) will keep changing until it
    closes. Trading decisions must never be based on it.
    """
    if len(df) < 2:
        return df.iloc[-1]
    return df.iloc[-2]


def get_live_row(df: pd.DataFrame) -> pd.Series:
    """Return the most recent (possibly still-forming) candle — for display /
    price monitoring purposes only, never for signal-based trade entry/exit."""
    return df.iloc[-1]
