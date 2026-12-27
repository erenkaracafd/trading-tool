"""Turn the decisions of a daily stock strategy into the trades of a TRY account.

The rules are the maintainer's (DEC-8). The engine knows no strategy and no data
source: ``run`` takes the trading days, the bars of each stock and an object that
decides at each close, so a replay and a paper account can use the same code. It
works with the real prices and shares of each day and writes nothing.
"""

from __future__ import annotations

import math
from collections import Counter
from dataclasses import dataclass
from datetime import date
from typing import Mapping, Optional, Sequence

from trade_tool.stocks.model import Bar, Decision, Strategy

# The numbers of DEC-8.
INITIAL_CASH = 100_000.0  # TRY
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
class Trade:
    """A closed trade, in TRY.

    ``shares`` are those bought; after a split another number is sold. ``risk`` is
    their number times the distance to the first stop, ``costs`` cover both fills,
    ``dividends`` are net of tax and ``result`` is everything. ``reason`` is
    "sell", "stop", "max_days" or "bars_end".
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

    ``entry_price``, ``shares_bought``, ``first_stop`` and ``risk`` are those of the
    purchase; ``shares``, ``stop``, ``highest`` and ``last_close`` follow the splits
    and dividends since.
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


@dataclass(frozen=True)
class DayEnd:
    """The account after a day: free cash, and cash plus each position at its last close."""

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
    trailing_stop_atr: float,
    max_days: Optional[int] = None,
    weight: Optional[float] = None,
    initial_cash: float = INITIAL_CASH,
) -> RunResult:
    """What ``strategy`` would have made on ``days``, by the rules of DEC-8.

    ``bars[symbol][day]`` is a stock's bar on a day on which it traded. ``weight``
    buys that share of the equity instead of sizing by the risk, and ``max_days``
    sells at the close of a position's last day. Days out of order, bars or an ATR
    that cannot be true and decisions that break ``Decision`` raise ``ValueError``.
    """
    days = list(days)
    _check(days, bars)
    ends = _ends(days, bars)
    cash = equity = float(initial_cash)  # the equity of the last close
    positions: dict[str, Position] = {}
    closes: dict[str, float] = {}  # each stock's last close, in the prices of its day
    orders = Decision()  # what the last close decided
    trades: list[Trade] = []
    day_ends: list[DayEnd] = []
    skipped: Counter[str] = Counter()

    def sell(symbol: str, day: date, price: float, reason: str) -> None:
        nonlocal cash
        position = positions.pop(symbol)
        value = position.shares * price
        cash += value * (1 - COST_SHARE)
        paid = position.shares_bought * position.entry_price
        costs = (paid + value) * COST_SHARE
        trades.append(Trade(
            symbol, position.entry_day, position.entry_price, day, price,
            position.shares_bought, position.first_stop, position.risk, costs,
            position.dividends, value - paid - costs + position.dividends, reason,
        ))

    for number, day in enumerate(days):
        today = {symbol: series[day] for symbol, series in bars.items() if day in series}
        closed_before = len(trades)
        start_equity = equity  # at the close of the day before

        # 1. Ex-date, before the opening.
        references = {
            symbol: (closes[symbol] - bar.dividend) / bar.split
            for symbol, bar in today.items()
            if symbol in closes
        }
        for symbol, position in positions.items():
            bar = today.get(symbol)
            if bar is not None:
                received = position.shares * bar.dividend * (1 - DIVIDEND_TAX)
                cash += received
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
            if len(positions) >= MAX_POSITIONS:
                skipped["full"] += 1
                continue
            distance = first_stop_atr * candidate.atr / bar.split
            if _above(distance, MAX_STOP_DISTANCE * bar.open):
                skipped["stop_too_wide"] += 1
                continue
            distance = max(distance, MIN_STOP_DISTANCE * bar.open)
            shares = _shares(bar.open, distance, equity, cash, weight)
            if not shares:
                skipped["too_small"] += 1
                continue
            cash -= shares * bar.open * (1 + COST_SHARE)
            stop = bar.open - distance
            positions[symbol] = Position(
                symbol, day, bar.open, shares, stop, shares * distance,
                shares=shares, stop=stop, highest=bar.open, last_close=bar.open,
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
            elif ends.get(symbol) == day:
                sell(symbol, day, bar.close, "bars_end")  # no opening will follow
            elif expired:
                position.due = position.due or "max_days"

        # 6. Equity.
        closes.update((symbol, bar.close) for symbol, bar in today.items())
        for position in positions.values():
            position.last_close = closes[position.symbol]
        equity = cash + sum(p.shares * p.last_close for p in positions.values())
        day_ends.append(DayEnd(day, cash, equity))

        # 7. Trailing stop; it holds from the next day on.
        for symbol, position in positions.items():
            bar = today.get(symbol)
            if bar is not None:
                position.highest = max(position.highest, bar.high)
                atr = _checked_atr(strategy.atr(day, symbol), symbol, day)
                position.stop = max(position.stop, position.highest - trailing_stop_atr * atr)

        # 8. Decision; nothing is decided on the last day.
        if number + 1 < len(days):
            decision = strategy.decide(day, tuple(positions))
            _check_decision(decision, positions, day)
            leaving = sum(1 for s, p in positions.items() if p.due or s in decision.sells)
            buys = decision.buys[:MAX_POSITIONS - len(positions) + leaving]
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
            "max_positions": MAX_POSITIONS,
            "max_stock_share": MAX_STOCK_SHARE,
            "min_stop_distance": MIN_STOP_DISTANCE,
            "max_stop_distance": MAX_STOP_DISTANCE,
            "max_opening_gap": MAX_OPENING_GAP,
            "daily_loss_limit": DAILY_LOSS_LIMIT,
            "cost_share": COST_SHARE,
            "dividend_tax": DIVIDEND_TAX,
        },
    )


def _shares(
    price: float, distance: float, equity: float, cash: float, weight: Optional[float]
) -> int:
    """Whole shares to buy at ``price``; 0 when too little is left (the 35% rule).

    The plan is an amount of risk, or with ``weight`` an amount of value.
    """
    if weight is None:
        planned, per_share = RISK_SHARE * equity, distance
    else:
        planned, per_share = weight * equity, price
    shares = math.floor(min(planned / per_share, MAX_STOCK_SHARE * equity / price) + _TOLERANCE)
    shares = min(shares, math.floor(cash / (price * (1 + COST_SHARE))))
    if shares * price * (1 + COST_SHARE) > cash:  # rounding: the cash never goes below zero
        shares -= 1
    if shares < 1 or shares * per_share < MIN_PLANNED_SHARE * planned * (1 - _TOLERANCE):
        return 0
    return shares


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


def _check(days: Sequence[date], bars: Mapping[str, Mapping[date, Bar]]) -> None:
    """Refuse an empty run, days out of order and bars that cannot be true."""
    if not days:
        raise ValueError("no trading days")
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
