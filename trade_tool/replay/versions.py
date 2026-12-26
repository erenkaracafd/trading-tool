"""The versions of the crypto rules that round 1 of DEC-1 compares (M2-1).

Each version is data: the app's own rules and risk settings, changed only where
its row in the table of DEC-1 says so. No version is added after a result is
known.
"""

from __future__ import annotations

from dataclasses import dataclass, replace

from trade_tool.config import MIN_PLANNED_RISK_SHARE, TREND_BREAKOUT, TrendBreakoutConfig
from trade_tool.risk import RiskConfig


@dataclass(frozen=True)
class Version:
    rules: TrendBreakoutConfig
    risk: RiskConfig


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
