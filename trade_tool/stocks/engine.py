"""Turn the decisions of a daily stock strategy into the trades of an account.

The rules are the maintainer's: DEC-8 for BIST, DEC-11 for US stocks. The engine knows no
strategy and no data source: ``run`` takes the trading days, the bars of each stock and an
object that decides at each close, so a replay and a paper account can use the same code.
It works with the real prices and shares of each day and writes nothing. The account is in
the money of the prices; one on BIST prices can also be in US dollars, with the dollar
rates (DEC-16). ``Terms`` holds what else differs between markets.
"""

from __future__ import annotations

import math
from collections import Counter
from dataclasses import dataclass
from datetime import date
from typing import Mapping, Optional, Sequence

from trade_tool.stocks.model import Bar, Decision, Strategy

# The numbers of DEC-8. Where DEC-11 has others, ``Terms`` holds them.
INITIAL_CASH = 100_000.0  # in the money of the prices
RISK_SHARE = 0.005  # planned risk of a trade, as a share of the equity
MIN_PLANNED_SHARE = 0.35  # of the planned risk or value; a smaller position is not bought
MAX_POSITIONS = 10
MAX_STOCK_SHARE = 0.15  # most of the equity in one stock
MIN_STOP_DISTANCE = 0.02  # of the opening price
MAX_STOP_DISTANCE = 0.15
MAX_OPENING_GAP = 0.03  # above the reference price
DAILY_LOSS_LIMIT = 0.05  # of the equity at the close of the day before
COST_SHARE = 0.0015  # of the value of each purchase and each sale
DIVIDEND_TAX = 0.15

# Floating-point noise must not decide a comparison of prices or cost a whole share.
_TOLERANCE = 1e-9


@dataclass(frozen=True)
class Terms:
    """What differs between markets; the defaults are the numbers of DEC-8."""

    cost_share: float = COST_SHARE
    dividend_tax: float = DIVIDEND_TAX
    max_positions: int = MAX_POSITIONS
    price_limits: bool = True  # False: no stock is ever locked


US_TERMS = Terms(cost_share=0.001, dividend_tax=0.20, price_limits=False)  # DEC-11


@dataclass(frozen=True)
class Trade:
    """A closed trade. The prices are in the money of the market, the sums in that of the account.

    ``shares`` are those bought; after a split another number is sold. ``risk`` is
    their number times the distance to the first stop, ``costs`` cover both fills,
    ``dividends`` are net of tax and ``result`` is everything. ``reason`` is
    "sell", "stop", "max_days" or "bars_end". In dollars, ``risk`` counts at the
    rate of the purchase, and ``costs`` also hold what changing money cost, that
    of the dividends included.
    """

    symbol: str
    entry_day: date
    entry_price: float
    exit_day: date
    exit_price: float
    shares: int
    first_stop: float
    risk: float
    costs: float
    dividends: float
    result: float
    reason: str

    @property
    def r(self) -> float:
        """The result in units of the risk."""
        return self.result / self.risk


@dataclass
class Position:
    """A held stock.

    ``entry_price``, ``shares_bought``, ``first_stop``, ``risk`` and ``entry_rate`` are
    those of the purchase; ``shares``, ``stop``, ``highest`` and ``last_close`` follow
    the splits and dividends since. ``risk`` and ``dividends`` are money of the account,
    the prices are in the money of the market.
    """

    symbol: str
    entry_day: date
    entry_price: float
    shares_bought: int
    first_stop: float
    risk: float
    shares: float
    stop: float
    highest: float  # highest price since the purchase
    last_close: float
    dividends: float = 0.0  # received so far, net of tax
    days_held: int = 0  # trading days of the run, the day of the purchase included
    due: Optional[str] = None  # the reason of a sale that is still waiting
    entry_rate: float = 1.0  # the market's money for one of the account's at the purchase


@dataclass(frozen=True)
class DayEnd:
    """The account after a day, in its money: free cash, and cash plus each position."""

    day: date
    cash: float
    equity: float


@dataclass(frozen=True)
class RunResult:
    """What a run leaves behind for a report.

    ``skipped`` counts the purchases that were not made, by reason: "no_bar", "gap",
    "full", "stop_too_wide", "too_small" and "daily_loss".
    """

    trades: tuple[Trade, ...]  # in the order in which they closed
    days: tuple[DayEnd, ...]
    positions: tuple[Position, ...]  # still open
    skipped: dict[str, int]
    settings: dict  # everything that shaped the run, ready for JSON


def run(
    days: Sequence[date],
    bars: Mapping[str, Mapping[date, Bar]],
    strategy: Strategy,
    *,
    first_stop_atr: float,
    trailing_stop_atr: Optional[float],
    max_days: Optional[int] = None,
    weight: Optional[float] = None,
    initial_cash: float = INITIAL_CASH,
    usd_try: Optional[Mapping[date, float]] = None,
    conversion_cost: float = 0.0,
    terms: Terms = Terms(),
    final_prices: Optional[Mapping[str, float]] = None,
) -> RunResult:
    """What ``strategy`` would have made on ``days``, on the ``terms`` of its market.

    ``bars[symbol][day]`` is a stock's bar on a day on which it traded. ``weight``
    buys that share of the equity instead of sizing by the risk, and ``max_days``
    sells at the close of a position's last day. Without ``trailing_stop_atr`` a stop
    moves only with splits and dividends. ``final_prices[symbol]`` is what a position
    closes at when the stock's bars end before the run does (a takeover, a failure);
    without it the last close counts. Days out of order, bars, an ATR or a final price
    that cannot be true and decisions that break ``Decision`` raise ``ValueError``.

    ``usd_try``, the TRY for one dollar by day, makes it an account in dollars
    (DEC-16): cash, equity, risk, costs, dividends and results. Everything that a
    day brings is changed at that day's rate, and ``conversion_cost`` is the share
    of each change that is lost. ``initial_cash`` is in the money of the prices either
    way and changes at the first rate without that cost. Prices, stops and every rule
    stay in TRY.
    """
    days = list(days)
    final_prices = final_prices or {}
    _check(days, bars, final_prices)
    rates = _rates(days, usd_try, conversion_cost)
    ends = _ends(days, bars)
    cash = equity = float(initial_cash) / rates[days[0]]  # the equity of the last close
    positions: dict[str, Position] = {}
    closes: dict[str, float] = {}  # each stock's last close, in the prices of its day
    orders = Decision()  # what the last close decided
    trades: list[Trade] = []
    day_ends: list[DayEnd] = []
    skipped: Counter[str] = Counter()

    def sell(symbol: str, day: date, price: float, reason: str) -> None:
        nonlocal cash
        position = positions.pop(symbol)
        value = position.shares * price / rates[day]
        cash += value * (1 - terms.cost_share) * (1 - conversion_cost)
        paid = position.shares_bought * position.entry_price / position.entry_rate
        # The cost of both fills, and of the money changed for them and the dividends.
        changed = (
            paid * (1 + terms.cost_share) + value * (1 - terms.cost_share) + position.dividends
        )
        costs = (paid + value) * terms.cost_share + changed * conversion_cost
        trades.append(Trade(
            symbol, position.entry_day, position.entry_price, day, price,
            position.shares_bought, position.first_stop, position.risk, costs,
            position.dividends, value - paid - costs + position.dividends, reason,
        ))

    for number, day in enumerate(days):
        rate = rates[day]
        today = {symbol: series[day] for symbol, series in bars.items() if day in series}
        closed_before = len(trades)
        start_equity = equity  # at the close of the day before

        # 1. Ex-date, before the opening. A reference matters only where a stock can lock.
        references = {
            symbol: (closes[symbol] - bar.dividend) / bar.split
            for symbol, bar in today.items()
            if terms.price_limits and symbol in closes
        }
        for symbol, position in positions.items():
            bar = today.get(symbol)
            if bar is not None:
                received = position.shares * bar.dividend * (1 - terms.dividend_tax) / rate
                cash += received * (1 - conversion_cost)
                position.dividends += received
                position.shares *= bar.split
                position.stop = (position.stop - bar.dividend) / bar.split
                position.highest = (position.highest - bar.dividend) / bar.split

        # 2. Opening, sales.
        for symbol, position in list(positions.items()):
            bar = today.get(symbol)
            reason = position.due or ("sell" if symbol in orders.sells else None)
            if reason is None and bar is not None and _reached(bar.open, position.stop):
                reason = "stop"
            if reason is None:
                continue
            if bar is None or _locked(bar, references.get(symbol)):
                position.due = reason
            else:
                sell(symbol, day, bar.open, reason)

        # 3. Opening, purchases, in the order of the decision.
        for candidate in orders.buys:
            symbol = candidate.symbol
            bar = today.get(symbol)
            if bar is None:
                skipped["no_bar"] += 1
                continue
            reference = (candidate.close - bar.dividend) / bar.split
            if _above(bar.open, reference * (1 + MAX_OPENING_GAP)):
                skipped["gap"] += 1
                continue
            if len(positions) >= terms.max_positions:
                skipped["full"] += 1
                continue
            distance = first_stop_atr * candidate.atr / bar.split
            if _above(distance, MAX_STOP_DISTANCE * bar.open):
                skipped["stop_too_wide"] += 1
                continue
            distance = max(distance, MIN_STOP_DISTANCE * bar.open)
            price = bar.open / rate  # of one share, in the money of the account
            shares = _shares(
                price, distance / rate, equity, cash, weight, terms.cost_share, conversion_cost
            )
            if not shares:
                skipped["too_small"] += 1
                continue
            cash -= _paid(shares, price, terms.cost_share, conversion_cost)
            stop = bar.open - distance
            positions[symbol] = Position(
                symbol, day, bar.open, shares, stop, shares * distance / rate,
                shares=shares, stop=stop, highest=bar.open, last_close=bar.open, entry_rate=rate,
            )

        # 4. During the day.
        for symbol, position in list(positions.items()):
            bar = today.get(symbol)
            if bar is None or _locked(bar, references.get(symbol)):
                continue
            if _reached(bar.low, position.stop):
                sell(symbol, day, position.stop, "stop")

        # 5. Close.
        for symbol, position in list(positions.items()):
            position.days_held += 1
            bar = today.get(symbol)
            expired = max_days is not None and position.days_held >= max_days
            if expired and bar is not None and not _locked(bar, references.get(symbol)):
                sell(symbol, day, bar.close, "max_days")
            elif ends.get(symbol) == day:  # no opening will follow
                sell(symbol, day, final_prices.get(symbol, bar.close), "bars_end")
            elif expired:
                position.due = position.due or "max_days"

        # 6. Equity.
        closes.update((symbol, bar.close) for symbol, bar in today.items())
        for position in positions.values():
            position.last_close = closes[position.symbol]
        equity = cash + sum(p.shares * p.last_close for p in positions.values()) / rate
        day_ends.append(DayEnd(day, cash, equity))

        # 7. Trailing stop; it holds from the next day on.
        for symbol, position in positions.items():
            bar = today.get(symbol)
            if bar is not None:
                position.highest = max(position.highest, bar.high)
                if trailing_stop_atr is not None:
                    atr = _checked_atr(strategy.atr(day, symbol), symbol, day)
                    position.stop = max(position.stop, position.highest - trailing_stop_atr * atr)

        # 8. Decision; nothing is decided on the last day.
        if number + 1 < len(days):
            decision = strategy.decide(day, tuple(positions))
            _check_decision(decision, positions, day)
            leaving = sum(1 for s, p in positions.items() if p.due or s in decision.sells)
            buys = decision.buys[:terms.max_positions - len(positions) + leaving]
            lost = -sum(trade.result for trade in trades[closed_before:])
            if buys and lost >= DAILY_LOSS_LIMIT * start_equity * (1 - _TOLERANCE):
                skipped["daily_loss"] += len(buys)
                buys = ()
            orders = Decision(buys, decision.sells)

    return RunResult(
        trades=tuple(trades),
        days=tuple(day_ends),
        positions=tuple(positions.values()),
        skipped=dict(skipped),
        settings={
            "first_day": days[0].isoformat(),
            "last_day": days[-1].isoformat(),
            "first_stop_atr": first_stop_atr,
            "trailing_stop_atr": trailing_stop_atr,
            "max_days": max_days,
            "weight": weight,
            "initial_cash": initial_cash,
            "risk_share": RISK_SHARE,
            "min_planned_share": MIN_PLANNED_SHARE,
            "max_positions": terms.max_positions,
            "max_stock_share": MAX_STOCK_SHARE,
            "min_stop_distance": MIN_STOP_DISTANCE,
            "max_stop_distance": MAX_STOP_DISTANCE,
            "max_opening_gap": MAX_OPENING_GAP,
            "daily_loss_limit": DAILY_LOSS_LIMIT,
            "cost_share": terms.cost_share,
            "dividend_tax": terms.dividend_tax,
            **({} if terms.price_limits else {"price_limits": False}),
            **({} if usd_try is None else {"currency": "USD", "conversion_cost": conversion_cost}),
        },
    )


def _paid(shares: int, price: float, cost_share: float, conversion_cost: float) -> float:
    """What a purchase takes from the cash; ``price`` is one share in the account's money."""
    return shares * price * (1 + cost_share) * (1 + conversion_cost)


def _shares(
    price: float,
    distance: float,
    equity: float,
    cash: float,
    weight: Optional[float],
    cost_share: float,
    conversion_cost: float,
) -> int:
    """Whole shares to buy at ``price``; 0 when too little is left (the 35% rule).

    The plan is an amount of risk, or with ``weight`` an amount of value. All sums,
    ``price`` and ``distance`` too, are in the money of the account.
    """
    if weight is None:
        planned, per_share = RISK_SHARE * equity, distance
    else:
        planned, per_share = weight * equity, price
    shares = math.floor(min(planned / per_share, MAX_STOCK_SHARE * equity / price) + _TOLERANCE)
    shares = min(shares, math.floor(cash / _paid(1, price, cost_share, conversion_cost)))
    if _paid(shares, price, cost_share, conversion_cost) > cash:  # rounding: never below zero
        shares -= 1
    if shares < 1 or shares * per_share < MIN_PLANNED_SHARE * planned * (1 - _TOLERANCE):
        return 0
    return shares


def _rates(
    days: Sequence[date], usd_try: Optional[Mapping[date, float]], conversion_cost: float
) -> dict[date, float]:
    """The market's money for one of the account's on each day: TRY for a dollar, else 1."""
    if usd_try is None:
        if conversion_cost:
            raise ValueError("a conversion cost belongs to an account in dollars")
        return dict.fromkeys(days, 1.0)
    if not 0 <= conversion_cost < 1:
        raise ValueError(f"the conversion cost is {conversion_cost}")
    rates = {}
    for day in days:
        rate = usd_try.get(day)
        if rate is None or not (math.isfinite(rate) and rate > 0):
            raise ValueError(f"{day}: no US dollar rate")
        rates[day] = rate
    return rates


def _reached(price: float, stop: float) -> bool:
    """Whether a price is at or below the stop."""
    return price <= stop * (1 + _TOLERANCE)


def _above(value: float, limit: float) -> bool:
    return value > limit * (1 + _TOLERANCE)


def _locked(bar: Bar, reference: Optional[float]) -> bool:
    """One single price below the reference price: locked at the lower limit."""
    return reference is not None and bar.high == bar.low and _above(reference, bar.low)


def _ends(
    days: Sequence[date], bars: Mapping[str, Mapping[date, Bar]]
) -> dict[str, Optional[date]]:
    """The last day with a bar of each stock whose bars end before the run does."""
    run_days = set(days)
    return {
        symbol: max((day for day in series if day in run_days), default=None)
        for symbol, series in bars.items()
        if series and max(series) < days[-1]
    }


def _check(
    days: Sequence[date],
    bars: Mapping[str, Mapping[date, Bar]],
    final_prices: Mapping[str, float],
) -> None:
    """Refuse an empty run, days out of order and bars or final prices that cannot be true."""
    if not days:
        raise ValueError("no trading days")
    for symbol, price in final_prices.items():
        if not (math.isfinite(price) and price >= 0):
            raise ValueError(f"{symbol}: the final price is {price}")
    for earlier, later in zip(days, days[1:]):
        if later <= earlier:
            raise ValueError(f"days out of order: {later} after {earlier}")
    for symbol, series in bars.items():
        for day, bar in series.items():
            prices = (bar.open, bar.high, bar.low, bar.close)
            if not all(math.isfinite(x) and x > 0 for x in (*prices, bar.split)):
                problem = "a price or the split is not a positive number"
            elif not (math.isfinite(bar.dividend) and bar.dividend >= 0):
                problem = "the dividend is not a number of at least 0"
            elif bar.high < max(prices) or bar.low > min(prices):
                problem = "the high or the low is on the wrong side"
            else:
                continue
            raise ValueError(f"{symbol} {day}: {problem}: {bar}")


def _checked_atr(atr: float, symbol: str, day: date) -> float:
    if not (math.isfinite(atr) and atr >= 0):
        raise ValueError(f"{symbol} {day}: the ATR is {atr}")
    return atr


def _check_decision(decision: Decision, positions: Mapping[str, Position], day: date) -> None:
    """Refuse what ``Decision`` rules out; it would corrupt the account in silence."""
    wanted: set[str] = set()
    for candidate in decision.buys:
        if candidate.symbol in positions or candidate.symbol in wanted:
            raise ValueError(f"{candidate.symbol} {day}: bought while held, or bought twice")
        wanted.add(candidate.symbol)
        _checked_atr(candidate.atr, candidate.symbol, day)
        if not (math.isfinite(candidate.close) and candidate.close > 0):
            raise ValueError(f"{candidate.symbol} {day}: the close is {candidate.close}")
    for symbol in decision.sells:
        if symbol not in positions:
            raise ValueError(f"{symbol} {day}: sold without being held")
