"""What the purchases of the maintainer have brought (DEC-17): the calculation of the panel.

No file, no network, no page.  A stock of XIST is in lira, everything else in dollars.  Where a
series has no value for a day, the last one before it counts.  The figures are ``float``.  ``None``
says that a figure cannot be told because data are missing; it never becomes 0 instead.
"""

from __future__ import annotations

from bisect import bisect_left, bisect_right
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date

import pandas as pd

from trade_tool.instruments import instrument_from_canonical_id
from trade_tool.panel.positions import Position

_FAR = 0.25  # a price this far from the close of its day is to be asked about
_LATE = 14  # closes that begin more than these days after a purchase miss its falls
# A close exactly at the stop has to count, and Yahoo's prices carry the noise of 32-bit
# numbers (434.1 comes as 434.1000061), whose relative error is at most 6e-8.
_AT_STOP = 1 + 1e-7


@dataclass(frozen=True)
class PositionFigures:
    """One position.  ``cost`` and ``value`` are in the money of its market, ``_try`` in lira and
    ``_usd`` in dollars; a ``gain_pct`` is in the same money as its name says."""

    position: Position
    cost: float
    cost_try: float | None
    cost_usd: float | None
    value: float | None  # None: the instrument has no prices
    value_try: float | None
    value_usd: float | None
    gain_pct: float | None
    gain_pct_try: float | None
    gain_pct_usd: float | None
    waiting: bool  # no close since the purchase: the value is the cost
    at_stop: bool  # held, and the last close since the purchase is at its stop or below
    worst_fall_pct: float | None  # in the money of its market
    index_gain_pct: dict[str, float | None]  # in dollars, over the time of the position
    fits_the_day: bool


@dataclass(frozen=True)
class Totals:
    """Positions together; ``None`` when a dollar rate that a figure needs is missing."""

    cost_try: float | None
    cost_usd: float | None
    value_try: float | None
    value_usd: float | None
    gain_pct_try: float | None
    gain_pct_usd: float | None


@dataclass(frozen=True)
class OpenTotals(Totals):
    """The open positions that have a value."""

    index_value_usd: dict[str, float | None]  # the same dollars, put into the index
    index_gain_pct: dict[str, float | None]
    open_risk_try: float | None  # down to the stops
    open_risk_usd: float | None
    without_stop: int


@dataclass(frozen=True)
class PortfolioFigures:
    positions: list[PositionFigures]  # in the order of the positions that came in
    open_totals: OpenTotals
    sold_totals: Totals
    worst_fall_pct: float | None  # all of it, in dollars; None without a purchase or late closes
    last_day: date  # the last one that is known, of a close, of the dollar rate or of an entry


def _by_day(series: pd.Series | None) -> tuple[list[date], list[float]]:
    """The days of *series* and their values, oldest first.  Only a value above 0 counts."""
    if series is None or series.empty:
        return [], []
    series = series[series > 0]
    found = dict(zip(pd.to_datetime(series.index).date, series.astype(float)))
    days = sorted(found)
    return days, [found[day] for day in days]


def _at(table: tuple, day: date) -> float | None:
    """The value of *day* in *table*, or the last one before it."""
    days, values = table
    upto = bisect_right(days, day)
    return values[upto - 1] if upto else None


def _in_both(amount: float | None, lira: bool, rate: float | None) -> tuple:
    """*amount*, in lira if *lira* and else in dollars, as a pair of lira and dollars."""
    if amount is None:
        return None, None
    if lira:
        return amount, None if rate is None else amount / rate
    return None if rate is None else amount * rate, amount


def _gain_pct(value: float | None, cost: float | None) -> float | None:
    return None if value is None or not cost else (value / cost - 1) * 100


def _total(amounts) -> float | None:
    """The sum, or ``None`` when one of the amounts cannot be told."""
    amounts = list(amounts)
    return None if None in amounts else sum(amounts, 0.0)


def _worst_fall_pct(levels: list[float]) -> float:
    """The largest fall from a high along *levels*, in percent; 0 when they never fell."""
    high = worst = 0.0
    for level in levels:
        high = max(high, level)
        worst = max(worst, 1 - level / high)
    return worst * 100


def _index_in_dollars(index: tuple, money: str, rates: tuple, day: date) -> float | None:
    level = _at(index, day)
    if level is None or money == "USD":
        return level
    rate = _at(rates, day)
    return None if rate is None else level / rate


def _begins_late(days: list, day: date) -> bool:
    """Whether the closes begin so long after *day* that a fall since may be missing."""
    return bool(days) and (days[0] - day).days > _LATE


def _position(
    position: Position, closes: tuple, rates: tuple, indexes: Mapping, last_day: date
) -> tuple:
    """The figures of one position, whether it is in lira, and its closes while it was held."""
    lira = instrument_from_canonical_id(position.instrument).venue == "XIST"
    sold = position.sold_day is not None
    days, values = closes
    first = bisect_left(days, position.day)  # only closes from the purchase day on count
    upto = bisect_left(days, position.sold_day) if sold else len(days)
    held = days[first:upto], values[first:upto]

    quantity, price = float(position.quantity), float(position.price)
    if sold:
        last = float(position.sold_price)
    elif days:
        last = held[1][-1] if held[1] else price
    else:
        last = None
    end = position.sold_day or last_day
    cost = quantity * price
    value = None if last is None else quantity * last
    cost_try, cost_usd = _in_both(cost, lira, _at(rates, position.day))
    value_try, value_usd = _in_both(value, lira, _at(rates, end))
    close = _at(closes, position.day)
    figures = PositionFigures(
        position=position,
        cost=cost, cost_try=cost_try, cost_usd=cost_usd,
        value=value, value_try=value_try, value_usd=value_usd,
        gain_pct=_gain_pct(value, cost),
        gain_pct_try=_gain_pct(value_try, cost_try),
        gain_pct_usd=_gain_pct(value_usd, cost_usd),
        waiting=not sold and bool(days) and not held[1],
        at_stop=(not sold and position.stop is not None and bool(held[1])
                 and held[1][-1] <= float(position.stop) * _AT_STOP),
        worst_fall_pct=(
            _worst_fall_pct([price, *held[1], *([last] if sold else [])])
            if days and not _begins_late(days, position.day) else None
        ),
        index_gain_pct={
            name: _gain_pct(_index_in_dollars(index, money, rates, end),
                            _index_in_dollars(index, money, rates, position.day))
            for name, (index, money) in indexes.items()
        },
        fits_the_day=close is None or abs(price - close) <= _FAR * close,
    )
    return figures, lira, held


def _line_fall_pct(positions: list, rates: tuple) -> float | None:
    """The worst fall of the whole portfolio in dollars, without the effect of new money.

    Each day, what is held or bought on it is divided by what the same positions were worth the day
    before (what was bought on that day: its cost).  These factors, one after the other, give a
    line that starts at 1.  *positions* are triples of a position, whether it is in lira, and its
    closes while it was held.  A sold position is part of the line up to its sale, at that price.
    """
    if not positions:
        return None
    days = set(rates[0])
    for position, _, held in positions:
        days.update(held[0], [position.day, position.sold_day or position.day])
    first = min(position.day for position, _, _ in positions)
    level, line, worth = 1.0, [1.0], {}
    for day in sorted(day for day in days if day >= first):
        now = before = 0.0
        rate = _at(rates, day)
        for number, (position, lira, held) in enumerate(positions):
            if not position.day <= day <= (position.sold_day or date.max):
                continue
            sale = day == position.sold_day
            price = position.sold_price if sale else _at(held, day) or position.price
            value = _in_both(float(position.quantity) * float(price), lira, rate)[1]
            if value is None:
                return None
            if day == position.day:
                cost = float(position.quantity) * float(position.price)
                worth[number] = _in_both(cost, lira, rate)[1]
            before += worth[number]
            now += value
            worth[number] = value
        if before:
            level *= now / before
            line.append(level)
    return _worst_fall_pct(line)


def _sums(figures: list[PositionFigures]) -> dict:
    """The fields of ``Totals`` for *figures* together."""
    sums = {name: _total(getattr(one, name) for one in figures)
            for name in ("cost_try", "cost_usd", "value_try", "value_usd")}
    return {**sums,
            "gain_pct_try": _gain_pct(sums["value_try"], sums["cost_try"]),
            "gain_pct_usd": _gain_pct(sums["value_usd"], sums["cost_usd"])}


def calculate_portfolio(
    positions: Sequence[Position],
    *,
    closes: Mapping[str, pd.Series | None],
    dollar_in_lira: pd.Series | None,
    indexes: Mapping[str, tuple[pd.Series | None, str]],
) -> PortfolioFigures:
    """Each position, the open ones together, the sold ones together and the worst fall.

    *closes* are the closed daily closes by canonical ID, *dollar_in_lira* is the price of one
    dollar, and *indexes* maps a name to the series of an index and its money, ``USD`` or ``TRY``.
    All series are by day.  A series may be missing: what cannot be told then is ``None``.
    """
    if any(money not in ("USD", "TRY") for _, money in indexes.values()):
        raise ValueError("the money of an index is USD or TRY")
    rates = _by_day(dollar_in_lira)
    tables = {name: (_by_day(series), money) for name, (series, money) in indexes.items()}
    prices = [_by_day(closes.get(each.instrument)) for each in positions]
    # The last day that is known, of a close, of the dollar rate or of an entry.  An open position
    # is compared with the indexes up to this day, so that both cover the same time.
    known = [days[-1] for days, _ in [rates, *prices] if days]
    known += [each.sold_day or each.day for each in positions]
    last_day = max(known, default=date.max)
    rows = [_position(each, own, rates, tables, last_day)
            for each, own in zip(positions, prices)]

    held_open = [(one, lira) for one, lira, _ in rows
                 if one.position.sold_day is None and one.value is not None]
    opened = [one for one, _ in held_open]
    sums = _sums(opened)
    index_value = {
        name: _total(None if one.cost_usd is None or one.index_gain_pct[name] is None
                     else one.cost_usd * (1 + one.index_gain_pct[name] / 100) for one in opened)
        for name in tables
    }
    latest = _at(rates, date.max)
    late = any(_begins_late(days, each.day) for each, (days, _) in zip(positions, prices))
    risks = [
        _in_both(max(0.0, one.value - float(one.position.quantity) * float(one.position.stop)),
                 lira, latest)
        for one, lira in held_open if one.position.stop is not None
    ]
    return PortfolioFigures(
        positions=[one for one, _, _ in rows],
        open_totals=OpenTotals(
            **sums,
            index_value_usd=index_value,
            index_gain_pct={name: _gain_pct(value, sums["cost_usd"])
                            for name, value in index_value.items()},
            open_risk_try=_total(in_lira for in_lira, _ in risks),
            open_risk_usd=_total(in_dollars for _, in_dollars in risks),
            without_stop=sum(one.position.stop is None for one in opened),
        ),
        sold_totals=Totals(**_sums([one for one, _, _ in rows if one.position.sold_day])),
        worst_fall_pct=None if late else _line_fall_pct(
            [(one.position, lira, held) for one, lira, held in rows if one.value is not None],
            rates,
        ),
        last_day=last_day,
    )


def _held_open(result: PortfolioFigures) -> list[PositionFigures]:
    """The open positions that have a value: those of ``open_totals``."""
    return [one for one in result.positions
            if one.position.sold_day is None and one.value is not None]


def days_of_open(
    result: PortfolioFigures,
    *,
    closes: Mapping[str, pd.Series | None],
    dollar_in_lira: pd.Series | None,
    indexes: Mapping[str, tuple[pd.Series | None, str]],
) -> list[date]:
    """The days for which ``open_by_day`` has figures, oldest first: from the first purchase that
    is open and has a value on, the days of such purchases and each day with a close of one of
    them, a dollar rate or a level of an index, up to the last day that is known."""
    held = _held_open(result)
    if not held:
        return []
    days = {one.position.day for one in held}
    for series in [dollar_in_lira, *(series for series, _ in indexes.values()),
                   *(closes.get(one.position.instrument) for one in held)]:
        days.update(_by_day(series)[0])
    first = min(one.position.day for one in held)
    return sorted(day for day in days if first <= day <= result.last_day)


def open_by_day(
    result: PortfolioFigures,
    *,
    closes: Mapping[str, pd.Series | None],
    dollar_in_lira: pd.Series | None,
    indexes: Mapping[str, tuple[pd.Series | None, str]],
) -> pd.DataFrame:
    """The open purchases that have a value, in dollars, for each of ``days_of_open``.

    ``cost`` is what those made by then have cost, ``value`` what they were worth, and the column
    of an index what the same dollars were worth in it; an index that cannot be told for one of
    them has no column.  The last row holds the figures of ``result.open_totals``.  *result* is
    that of ``calculate_portfolio`` for the same series, and its ``open_totals`` must tell
    ``cost_usd`` and ``value_usd``.
    """
    rates = _by_day(dollar_in_lira)
    told = {name: (_by_day(series), money) for name, (series, money) in indexes.items()
            if result.open_totals.index_value_usd[name] is not None}
    held = []
    for one in _held_open(result):
        days, values = _by_day(closes.get(one.position.instrument))
        first = bisect_left(days, one.position.day)  # only closes from the purchase day on count
        lira = instrument_from_canonical_id(one.position.instrument).venue == "XIST"
        held.append((one, lira, (days[first:], values[first:])))
    days = days_of_open(result, closes=closes, dollar_in_lira=dollar_in_lira, indexes=indexes)
    rows = []
    for day in days:
        row = dict.fromkeys(("cost", "value", *told), 0.0)
        for one, lira, since in held:
            position = one.position
            if position.day > day:
                continue
            price = _at(since, day) or float(position.price)  # without a close: what it cost
            row["cost"] += one.cost_usd
            row["value"] += _in_both(float(position.quantity) * price, lira, _at(rates, day))[1]
            for name, (index, money) in told.items():
                gain = _gain_pct(_index_in_dollars(index, money, rates, day),
                                 _index_in_dollars(index, money, rates, position.day))
                row[name] += one.cost_usd * (1 + gain / 100)
        rows.append(row)
    return pd.DataFrame(rows, index=days)
