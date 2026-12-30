"""The versions of the daily stock rules that the rounds compare (M5-6, M10-2).

Each version is data: what a purchase needs, its stops and its other exits, as in its row of
the table of its decision. ``VERSIONS`` (B1 to B4, BIST, DEC-8) and ``US_VERSIONS`` (U1 to U4,
US stocks, DEC-11) are those of round 1; ``round_2`` and ``us_round_2`` make the two versions
of round 2 from the best of them. No version is added after a result is known.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Optional

from trade_tool.stocks.engine import MAX_POSITIONS

# Alike in every version, or the default of a field of ``Version``.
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
    """One row of a table. A condition that is not set is not asked for."""

    first_stop_atr: float  # the first stop: the purchase price minus this times ATR14
    trailing_stop_atr: Optional[float]  # None: the stop does not follow the price
    breakout_days: Optional[int] = None  # close above the highest high of these days before
    trend_ema: Optional[int] = None  # close above the EMA of these days
    fast_ema: Optional[int] = None  # the EMA of these days above the trend EMA
    trend_sma: Optional[int] = None  # close above the SMA of these days
    min_adx: Optional[float] = None  # ADX14 above this
    min_volume_ratio: Optional[float] = None  # volume above this times its average
    max_rsi: Optional[float] = None  # the RSI of rsi_days below this
    close_above_open: bool = False
    rebalance_days: Optional[int] = None  # set: decided by rank, every so many trading days
    max_days: Optional[int] = None  # sold at the close of this trading day, the purchase is day 1
    weight: Optional[float] = None  # share of the equity of a purchase; None: sized by risk
    index_days: int = 200  # purchases only while the index closes above its SMA of these days
    stocks_per_day: Optional[int] = STOCKS_PER_DAY  # None: every member of the index on the day
    ema_pair: Optional[tuple[int, int]] = None  # the EMA of the first above that of the second
    rsi_days: int = RSI_DAYS  # for max_rsi and for the order by the lowest RSI
    exit_sma: Optional[int] = None  # a held stock that closes above the SMA of these days is sold
    # The rank: the return from the close return_days rows ago to the close skip_days rows ago,
    # over the deviation of the last deviation_days daily returns.
    return_days: int = RETURN_DAYS
    skip_days: int = 0
    deviation_days: int = DEVIATION_DAYS
    kept_ranks: int = KEPT_RANKS  # a held stock ranked worse is sold on a rebalancing day
    max_positions: int = MAX_POSITIONS  # for the ``Terms`` of the run; the rules do not count
    volume_breaks_ties: bool = True  # False: a tie goes to the median of value, then the name


VERSIONS: dict[str, Version] = {
    "B1": Version(2.0, 2.5, breakout_days=10, trend_ema=50, min_adx=18.0, min_volume_ratio=1.0),
    "B2": Version(2.5, 3.5, breakout_days=20, trend_ema=100, min_adx=18.0),
    "B3": Version(2.0, 2.5, trend_ema=200, fast_ema=50, max_rsi=35.0, close_above_open=True, max_days=20),
    "B4": Version(2.5, 3.0, trend_sma=100, rebalance_days=10, weight=0.10),
}

# Alike in every US version: every member of the S&P 500 on the day, no tie by the volume.
_US = {"stocks_per_day": None, "volume_breaks_ties": False}
# U1 and U2 buy a dip in a rising trend and sell into the recovery.
_DIP = {**_US, "trend_sma": 200, "exit_sma": 5, "max_days": 10}
# U3 and U4 hold the strongest stocks and look every 21 trading days.
_STRONG = {
    **_US, "trend_sma": 200, "rebalance_days": 21, "weight": 0.10,
    "skip_days": 21, "deviation_days": 60, "kept_ranks": 20,
}

US_VERSIONS: dict[str, Version] = {
    "U1": Version(3.0, None, max_rsi=10.0, rsi_days=2, **_DIP),
    "U2": Version(2.5, None, max_rsi=30.0, rsi_days=5, ema_pair=(50, 200), **_DIP),
    "U3": Version(3.0, 4.0, return_days=252, **_STRONG),
    "U4": Version(3.0, 3.5, return_days=126, **_STRONG),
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


def us_round_2(best: Version) -> dict[str, Version]:
    """U5 and U6, made from the best version of round 1."""
    if best.rebalance_days:  # U3 and U4 hold more stocks
        other = replace(best, max_positions=15, weight=1 / 15, kept_ranks=30)
    else:  # U1 and U2 sell later
        other = replace(best, exit_sma=10)
    return {"U5": replace(best, index_days=150), "U6": other}
