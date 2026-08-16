"""Trade Tool — signal generation (dual-direction: LONG & SHORT, sentiment-filtered)."""

from __future__ import annotations

from typing import Optional

from trade_tool.config import VALID_SIDES, StrategyConfig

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
        return {"action": action, "label": label, "color": color, "reason": reason}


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
