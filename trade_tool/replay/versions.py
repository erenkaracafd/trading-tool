"""The versions of the crypto rules that the rounds of DEC-1 compare (M2-1, M2-3).

Each version is data: the app's own rules and risk settings, changed only where
its row in the table of DEC-1 says so. ``VERSIONS`` are those of round 1,
``ROUND_2`` those of round 2. No version is added after a result is known.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Optional

from trade_tool.config import MIN_PLANNED_RISK_SHARE, TREND_BREAKOUT, TrendBreakoutConfig
from trade_tool.risk import RiskConfig


@dataclass(frozen=True)
class Version:
    rules: TrendBreakoutConfig
    risk: RiskConfig
    limit_order_cost: Optional[float] = None  # set: the entry is a limit order at this cost


_APP_RISK = RiskConfig(min_planned_risk_share=MIN_PLANNED_RISK_SHARE)
_WIDER_FIRST_STOP = replace(_APP_RISK, atr_stop_multiplier=2.5)
# BTC regime with EMA25 and EMA100, trend filter EMA50; an entry up to 15 minutes late (DEC-2).
_FOUR_HOURS = replace(
    TREND_BREAKOUT,
    timeframe="4h",
    regime_fast_ema=25,
    regime_slow_ema=100,
    trend_ema_period=50,
    max_entry_delay_minutes=15,
)

VERSIONS: dict[str, Version] = {
    "V1": Version(_FOUR_HOURS, _APP_RISK),
    "V2": Version(
        replace(TREND_BREAKOUT, breakout_lookback=48, trailing_atr_multiplier=3.5),
        _WIDER_FIRST_STOP,
    ),
    "V3": Version(replace(TREND_BREAKOUT, min_volume_ratio=1.2, min_atr_pct=1.2), _APP_RISK),
    "V4": Version(replace(_FOUR_HOURS, trailing_atr_multiplier=3.5), _WIDER_FIRST_STOP),
}

# Round 2: V4, the best of round 1, with limit orders for the entry at 0.03%.
_V5 = replace(VERSIONS["V4"], limit_order_cost=0.0003)

ROUND_2: dict[str, Version] = {
    "V5": _V5,
    "V6": replace(_V5, risk=replace(_V5.risk, max_risk_per_trade_pct=0.75)),
}
