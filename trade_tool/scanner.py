"""Trade Tool — deterministic candidate filtering and ranking engine (Phase 2C3).

Provides pure, stateless candidate scoring and multi-factor ranking over
multi-market scan DataFrames produced by `run_instrument_scan` or `compute_signals`.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional
import numpy as np
import pandas as pd

from trade_tool.signals import get_confirmed_row, get_live_row


@dataclass(frozen=True)
class ScanCandidate:
    """Represents a scored candidate from multi-market scan analysis."""

    canonical_id: str
    symbol: str
    signal: str
    close: float
    rsi: float
    macd_hist: float
    atr_pct: float
    rvol: float
    sma200: float
    sma200_slope: float
    return_1bar: float
    dist_to_high_pct: float
    dist_to_low_pct: float
    composite_score: float
    reasons: tuple[str, ...]
    return_1d: float = 0.0

    def __post_init__(self):
        # Synchronize return_1d alias with return_1bar if not explicitly set differently
        if self.return_1d == 0.0 and self.return_1bar != 0.0:
            object.__setattr__(self, "return_1d", self.return_1bar)

    def to_dict(self) -> dict:
        return {
            "canonical_id": self.canonical_id,
            "symbol": self.symbol,
            "signal": self.signal,
            "close": self.close,
            "rsi": self.rsi,
            "macd_hist": self.macd_hist,
            "atr_pct": self.atr_pct,
            "rvol": self.rvol,
            "sma200": self.sma200,
            "sma200_slope": self.sma200_slope,
            "return_1bar": self.return_1bar,
            "return_1d": self.return_1d,
            "dist_to_high_pct": self.dist_to_high_pct,
            "dist_to_low_pct": self.dist_to_low_pct,
            "composite_score": self.composite_score,
            "reasons": list(self.reasons),
        }


@dataclass(frozen=True)
class ScannerCriteria:
    """Deterministic pre-filter criteria for scanner candidate selection."""

    min_rvol: Optional[float] = None
    min_atr_pct: Optional[float] = None
    max_atr_pct: Optional[float] = None
    min_rsi: Optional[float] = None
    max_rsi: Optional[float] = None
    require_trend: bool = False
    signal_filter: Optional[str] = None


def _safe_float(val, default: float = 0.0) -> float:
    """Safely extract a float value, handling None, NaN, inf, and invalid types."""
    if val is None:
        return default
    try:
        f = float(val)
        return default if (np.isnan(f) or np.isinf(f)) else f
    except (ValueError, TypeError):
        return default


def _is_truthy_signal(val) -> bool:
    """Check if a signal indicator value is genuinely truthy (avoiding bool(np.nan) == True)."""
    if val is None or pd.isna(val):
        return False
    if isinstance(val, (bool, np.bool_)):
        return bool(val)
    if isinstance(val, (int, np.integer)):
        return val == 1
    return False


def _extract_signal_from_row(row: pd.Series) -> str:
    """Extract directional candidate signal ('BUY', 'SELL', 'NEUTRAL') from candle row.

    Interprets real pipeline columns ('long_entry', 'short_entry') as well as
    explicit string signal columns.
    """
    if _is_truthy_signal(row.get("long_entry")):
        return "BUY"
    if _is_truthy_signal(row.get("short_entry")):
        return "SELL"
    raw_signal = row.get("signal")
    if isinstance(raw_signal, str) and raw_signal.upper() in ("BUY", "SELL", "NEUTRAL"):
        return raw_signal.upper()
    return "NEUTRAL"


def score_candidate(
    df: pd.DataFrame,
    canonical_id: str,
    use_confirmed: bool = True,
) -> Optional[ScanCandidate]:
    """Extract indicator features and compute a deterministic composite score.

    By default, uses `get_confirmed_row(df)` to prevent repainting from live,
    unclosed candles.

    Returns None if the DataFrame is empty or lacks required data.
    """
    if df is None or df.empty:
        return None

    row = get_confirmed_row(df) if use_confirmed else get_live_row(df)
    symbol = canonical_id.split(":")[-1] if ":" in canonical_id else canonical_id

    close = _safe_float(row.get("close"), default=0.0)
    if close <= 0.0:
        return None

    rsi = _safe_float(row.get("rsi"), default=50.0)
    macd_hist = _safe_float(row.get("macd_hist"), default=0.0)
    atr_pct = _safe_float(row.get("atr_pct"), default=0.0)
    rvol = _safe_float(row.get("rvol"), default=1.0)
    sma200 = _safe_float(row.get("sma200"), default=close)
    sma200_slope = _safe_float(row.get("sma200_slope"), default=0.0)

    # Timeframe-independent return (support return_1bar with fallback to return_1d)
    return_1bar = _safe_float(row.get("return_1bar", row.get("return_1d")), default=0.0)

    raw_dist_to_high = row.get("dist_to_high_pct")
    dist_to_high = (
        _safe_float(raw_dist_to_high, default=np.nan)
        if raw_dist_to_high is not None
        else np.nan
    )

    raw_dist_to_low = row.get("dist_to_low_pct")
    dist_to_low = (
        _safe_float(raw_dist_to_low, default=np.nan)
        if raw_dist_to_low is not None
        else np.nan
    )

    signal = _extract_signal_from_row(row)

    score = 0.0
    reasons: list[str] = []

    # 1. Directional signal presence (+30 points)
    if signal == "BUY":
        score += 30.0
        reasons.append("Buy signal")
    elif signal == "SELL":
        score += 30.0
        reasons.append("Sell signal")

    # 2. Volume expansion (+up to 25 points)
    if rvol >= 2.0:
        score += 25.0
        reasons.append(f"High volume surge (RVOL={rvol:.1f}x)")
    elif rvol >= 1.3:
        score += 15.0
        reasons.append(f"Volume expansion (RVOL={rvol:.1f}x)")

    # 3. Directional trend alignment (+20 points)
    if signal == "BUY":
        if close > sma200 and sma200_slope > 0:
            score += 20.0
            reasons.append("Uptrend (above rising SMA200)")
    elif signal == "SELL":
        if close < sma200 and sma200_slope < 0:
            score += 20.0
            reasons.append("Downtrend (below falling SMA200)")
    else:  # NEUTRAL
        if close > sma200 and sma200_slope > 0:
            score += 10.0
            reasons.append("Uptrend (above rising SMA200)")
        elif close < sma200 and sma200_slope < 0:
            score += 10.0
            reasons.append("Downtrend (below falling SMA200)")

    # 4. Directional RSI condition (+15 points)
    if signal == "BUY" or (signal == "NEUTRAL" and rsi <= 35.0):
        if rsi <= 35.0:
            score += 15.0
            reasons.append(f"RSI oversold ({rsi:.1f})")
    elif signal == "SELL" or (signal == "NEUTRAL" and rsi >= 70.0):
        if rsi >= 70.0:
            score += 15.0
            reasons.append(f"RSI overbought ({rsi:.1f})")

    # 5. Directional structure proximity (+10 points)
    if signal == "BUY" or signal == "NEUTRAL":
        if not np.isnan(dist_to_low) and dist_to_low <= 2.0:
            score += 10.0
            reasons.append(f"Near key support ({dist_to_low:.1f}%)")
    if signal == "SELL" or signal == "NEUTRAL":
        if not np.isnan(dist_to_high) and dist_to_high <= 2.0:
            score += 10.0
            reasons.append(f"Near key resistance ({dist_to_high:.1f}%)")

    # 6. Directional MACD histogram momentum (+10 points)
    if signal == "BUY" and macd_hist > 0:
        score += 10.0
        reasons.append("MACD histogram positive")
    elif signal == "SELL" and macd_hist < 0:
        score += 10.0
        reasons.append("MACD histogram negative")

    return ScanCandidate(
        canonical_id=canonical_id,
        symbol=symbol,
        signal=signal,
        close=close,
        rsi=rsi,
        macd_hist=macd_hist,
        atr_pct=atr_pct,
        rvol=rvol,
        sma200=sma200,
        sma200_slope=sma200_slope,
        return_1bar=return_1bar,
        return_1d=return_1bar,
        dist_to_high_pct=0.0 if np.isnan(dist_to_high) else dist_to_high,
        dist_to_low_pct=0.0 if np.isnan(dist_to_low) else dist_to_low,
        composite_score=round(score, 2),
        reasons=tuple(reasons),
    )


def filter_and_rank_candidates(
    scan_data: dict[str, pd.DataFrame],
    criteria: Optional[ScannerCriteria] = None,
    top_n: int = 10,
    use_confirmed: bool = True,
) -> list[ScanCandidate]:
    """Filter and rank candidates from multi-market scan output.

    Pure, deterministic calculation with no lookahead.
    """
    if isinstance(top_n, bool) or not isinstance(top_n, int) or top_n <= 0:
        raise ValueError(f"top_n must be a positive int, got {top_n!r}")

    if not scan_data:
        return []

    candidates: list[ScanCandidate] = []
    for canonical_id, df in scan_data.items():
        candidate = score_candidate(df, canonical_id, use_confirmed=use_confirmed)
        if candidate is None:
            continue

        if criteria is not None:
            if criteria.min_rvol is not None and candidate.rvol < criteria.min_rvol:
                continue
            if criteria.min_atr_pct is not None and candidate.atr_pct < criteria.min_atr_pct:
                continue
            if criteria.max_atr_pct is not None and candidate.atr_pct > criteria.max_atr_pct:
                continue
            if criteria.min_rsi is not None and candidate.rsi < criteria.min_rsi:
                continue
            if criteria.max_rsi is not None and candidate.rsi > criteria.max_rsi:
                continue
            if criteria.signal_filter is not None and candidate.signal != criteria.signal_filter:
                continue
            if criteria.require_trend:
                # Directional trend alignment requirement
                if candidate.signal == "BUY":
                    if candidate.close <= candidate.sma200 or candidate.sma200_slope <= 0:
                        continue
                elif candidate.signal == "SELL":
                    if candidate.close >= candidate.sma200 or candidate.sma200_slope >= 0:
                        continue
                else:
                    # Neutral candidate has no direction to align with trend (fail-closed)
                    continue

        candidates.append(candidate)

    # Sort deterministically by composite_score desc, rvol desc, return_1bar desc, canonical_id asc
    candidates.sort(
        key=lambda c: (-c.composite_score, -c.rvol, -c.return_1bar, c.canonical_id)
    )

    return candidates[:top_n]
