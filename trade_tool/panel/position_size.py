"""How much can be bought without risking more than a given part of the money (DEC-17).

The calculation of the panel: no page, no network, nothing but ``Decimal``, so that
1,000 / (1.1 - 1.0) is 10,000 and not 9,999.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_DOWN, Decimal, localcontext

_LEAST_RISK_PCT = Decimal("0.5")
_MOST_RISK_PCT = Decimal("1")
_CRYPTO_STEP = Decimal("0.000001")


@dataclass(frozen=True)
class PositionPlan:
    """One planned purchase. The percentages are shares of the capital."""

    quantity: Decimal
    value: Decimal
    loss: Decimal  # when the price falls to the stop
    weight_pct: Decimal
    loss_pct: Decimal
    total_risk: Decimal  # the open risk and this loss
    total_risk_pct: Decimal
    limited_by_capital: bool


def plan_position(
    *,
    capital: Decimal,
    entry_price: Decimal,
    stop_price: Decimal,
    risk_pct: Decimal,
    whole_units: bool,
    open_risk: Decimal = Decimal(0),
) -> PositionPlan:
    """The largest quantity that loses at most *risk_pct* of *capital* at the stop.

    There is no credit: the purchase never costs more than *capital*. A quantity of 0
    is a valid answer.
    """
    numbers = (capital, entry_price, stop_price, risk_pct, open_risk)
    if not all(number.is_finite() for number in numbers):
        raise ValueError("every number has to be finite")
    if capital <= 0 or entry_price <= 0:
        raise ValueError("capital and entry price have to be above 0")
    if not 0 <= stop_price < entry_price:
        raise ValueError("the stop has to be 0 or more and below the entry price")
    if not _LEAST_RISK_PCT <= risk_pct <= _MOST_RISK_PCT:
        raise ValueError("the risk share has to be from 0.5 to 1 percent")
    if open_risk < 0:
        raise ValueError("the open risk cannot be below 0")

    step = Decimal(1) if whole_units else _CRYPTO_STEP
    with localcontext() as context:
        context.prec = 50
        context.rounding = ROUND_DOWN  # a quantity is never rounded up
        distance = entry_price - stop_price
        by_risk = (capital * risk_pct / 100 / distance).quantize(step)
        by_capital = (capital / entry_price).quantize(step)
        quantity = min(by_risk, by_capital)
        value = quantity * entry_price
        loss = quantity * distance
        total_risk = open_risk + loss
        return PositionPlan(
            quantity=quantity,
            value=value,
            loss=loss,
            weight_pct=value * 100 / capital,
            loss_pct=loss * 100 / capital,
            total_risk=total_risk,
            total_risk_pct=total_risk * 100 / capital,
            limited_by_capital=by_capital < by_risk,
        )
