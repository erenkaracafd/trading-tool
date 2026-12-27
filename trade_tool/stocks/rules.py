"""The versions of the BIST rules that the rounds of DEC-8 compare (M5-6).

Each version is data: what a purchase needs, its stops and its other exits, as in its row of
the table of DEC-8. ``VERSIONS`` are those of round 1; ``round_2`` makes B5 and B6 from the
best of them. No version is added after a result is known.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Optional

# Alike in every version.
STOCKS_PER_DAY = 30  # the members of the BIST 100 with the highest median of value
MEDIAN_DAYS = 60  # the trading days of the exchange that this median covers
ATR_DAYS = 14
ADX_DAYS = 14
RSI_DAYS = 5
VOLUME_DAYS = 20  # the average of the volume, the day itself included
# The rank of B4: the return of these trading days over the deviation of these daily returns.
RETURN_DAYS = 60
DEVIATION_DAYS = 20
KEPT_RANKS = 15  # a held stock ranked worse than this is sold on a rebalancing day


@dataclass(frozen=True)
class Version:
    """One row of the table. A condition that is not set is not asked for."""

    first_stop_atr: float  # the first stop: the purchase price minus this times ATR14
    trailing_stop_atr: float
    breakout_days: Optional[int] = None  # close above the highest high of these days before
    trend_ema: Optional[int] = None  # close above the EMA of these days
    fast_ema: Optional[int] = None  # the EMA of these days above the trend EMA
    trend_sma: Optional[int] = None  # close above the SMA of these days
    min_adx: Optional[float] = None  # ADX14 above this
    min_volume_ratio: Optional[float] = None  # volume above this times its average
    max_rsi: Optional[float] = None  # RSI(5) below this
    close_above_open: bool = False
    rebalance_days: Optional[int] = None  # set: decided by rank, every so many trading days
    max_days: Optional[int] = None  # sold at the close of this trading day, the purchase is day 1
    weight: Optional[float] = None  # share of the equity of a purchase; None: sized by risk
    index_days: int = 200  # purchases only while the BIST 100 closes above its SMA of these days


VERSIONS: dict[str, Version] = {
    "B1": Version(2.0, 2.5, breakout_days=10, trend_ema=50, min_adx=18.0, min_volume_ratio=1.0),
    "B2": Version(2.5, 3.5, breakout_days=20, trend_ema=100, min_adx=18.0),
    "B3": Version(2.0, 2.5, trend_ema=200, fast_ema=50, max_rsi=35.0, close_above_open=True, max_days=20),
    "B4": Version(2.5, 3.0, trend_sma=100, rebalance_days=10, weight=0.10),
}


def round_2(best: Version) -> dict[str, Version]:
    """B5 and B6, made from the best version of round 1."""
    if best.rebalance_days:  # B4 rebalances less often instead, its stops stay
        other = replace(best, rebalance_days=20)
    else:
        other = replace(
            best,
            first_stop_atr=best.first_stop_atr + 0.5,
            trailing_stop_atr=best.trailing_stop_atr + 0.5,
        )
    return {"B5": replace(best, index_days=100), "B6": other}
