"""Trade Tool — deterministic candidate filtering and ranking engine (Phase 2C3).

Provides pure, stateless candidate scoring and multi-factor ranking over
multi-market scan DataFrames produced by `run_instrument_scan`.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional
import numpy as np
import pandas as pd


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
    sma200_slope: float
    return_1d: float
    dist_to_high_pct: float
    dist_to_low_pct: float
    composite_score: float
    reasons: tuple[str, ...]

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
            "sma200_slope": self.sma200_slope,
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


def score_candidate(df: pd.DataFrame, canonical_id: str) -> Optional[ScanCandidate]:
    """Extract indicator features and compute a deterministic composite score.

    Returns None if the DataFrame is empty or lacks required data.
    """
    if df is None or df.empty:
        return None

    row = df.iloc[-1]
    symbol = canonical_id.split(":")[-1] if ":" in canonical_id else canonical_id

    close = float(row.get("close", 0.0))
    if np.isnan(close) or close <= 0:
        return None

    rsi = float(row.get("rsi", 50.0))
    if np.isnan(rsi):
        rsi = 50.0

    macd_hist = float(row.get("macd_hist", 0.0))
    if np.isnan(macd_hist):
        macd_hist = 0.0

    atr_pct = float(row.get("atr_pct", 0.0))
    if np.isnan(atr_pct):
        atr_pct = 0.0

    rvol = float(row.get("rvol", 1.0))
    if np.isnan(rvol):
        rvol = 1.0

    sma200 = float(row.get("sma200", close))
    if np.isnan(sma200):
        sma200 = close

    sma200_slope = float(row.get("sma200_slope", 0.0))
    if np.isnan(sma200_slope):
        sma200_slope = 0.0

    return_1d = float(row.get("return_1d", 0.0))
    if np.isnan(return_1d):
        return_1d = 0.0

    dist_to_high = float(row.get("dist_to_high_pct", np.nan))
    dist_to_low = float(row.get("dist_to_low_pct", np.nan))

    signal = str(row.get("signal", "NEUTRAL"))

    score = 0.0
    reasons: list[str] = []

    # 1. Signal presence (+30 points)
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

    # 3. Trend strength (+20 points)
    if close > sma200 and sma200_slope > 0:
        score += 20.0
        reasons.append("Uptrend (above rising SMA200)")
    elif close < sma200 and sma200_slope < 0:
        if signal == "SELL":
            score += 20.0
            reasons.append("Downtrend (below falling SMA200)")

    # 4. RSI condition (+15 points)
    if rsi <= 35.0:
        score += 15.0
        reasons.append(f"RSI oversold ({rsi:.1f})")
    elif rsi >= 70.0:
        score += 10.0
        reasons.append(f"RSI overbought ({rsi:.1f})")

    # 5. Structure proximity (+10 points)
    if not np.isnan(dist_to_low) and dist_to_low <= 2.0:
        score += 10.0
        reasons.append(f"Near key support ({dist_to_low:.1f}%)")
    elif not np.isnan(dist_to_high) and dist_to_high <= 2.0:
        reasons.append(f"Near key resistance ({dist_to_high:.1f}%)")

    return ScanCandidate(
        canonical_id=canonical_id,
        symbol=symbol,
        signal=signal,
        close=close,
        rsi=rsi,
        macd_hist=macd_hist,
        atr_pct=atr_pct,
        rvol=rvol,
        sma200_slope=sma200_slope,
        return_1d=return_1d,
        dist_to_high_pct=0.0 if np.isnan(dist_to_high) else dist_to_high,
        dist_to_low_pct=0.0 if np.isnan(dist_to_low) else dist_to_low,
        composite_score=round(score, 2),
        reasons=tuple(reasons),
    )


def filter_and_rank_candidates(
    scan_data: dict[str, pd.DataFrame],
    criteria: Optional[ScannerCriteria] = None,
    top_n: int = 10,
) -> list[ScanCandidate]:
    """Filter and rank candidates from multi-market scan output.

    Pure, deterministic calculation with no lookahead.
    """
    if top_n <= 0:
        raise ValueError(f"top_n must be a positive int, got {top_n}")

    if not scan_data:
        return []

    candidates: list[ScanCandidate] = []
    for canonical_id, df in scan_data.items():
        candidate = score_candidate(df, canonical_id)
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
            if criteria.require_trend and candidate.sma200_slope <= 0:
                continue
            if criteria.signal_filter is not None and candidate.signal != criteria.signal_filter:
                continue

        candidates.append(candidate)

    candidates.sort(
        key=lambda c: (-c.composite_score, -c.rvol, -c.return_1d, c.canonical_id)
    )

    return candidates[:top_n]
