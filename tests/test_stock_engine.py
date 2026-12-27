"""The daily stock engine (M5-4): the rules of DEC-8 on made-up bars.

The numbers in the asserts are calculated by hand. A purchase at 100 with an ATR of
3 and a first stop of 2 ATR has a distance of 6: 500 / 6 gives 83 shares, so the
value is 8,300, the stop 94 and the risk 498.
"""

from __future__ import annotations

import random
from dataclasses import replace
from datetime import date, timedelta

import pytest

from trade_tool.stocks.engine import run
from trade_tool.stocks.model import Bar, Candidate, Decision

DAYS = [date(2020, 1, 1) + timedelta(days=number) for number in range(10)]
TEN = [f"S{number}" for number in range(10)]


def bar(open_, high=None, low=None, close=None, split=1.0, dividend=0.0):
    """A bar; with an opening price alone, a day at one single price."""
    close = open_ if close is None else close
    high = max(open_, close) if high is None else high
    low = min(open_, close) if low is None else low
    return Bar(open_, high, low, close, split, dividend)


def stock(*bars):
    """A stock's bars from the first day on; None is a day on which it did not trade."""
    return {day: each for day, each in zip(DAYS, bars) if each is not None}


def quiet(days, *symbols):
    """Stocks that stand at 100 for ``days`` days."""
    return {symbol: stock(*[bar(100)] * days) for symbol in symbols}


class Rules:
    """Decides what the test says for each day; one ATR unless the test names another."""

    def __init__(self, decisions=None, atr=3.0, atrs=None):
        self.decisions, self.default_atr, self.atrs = decisions or {}, atr, atrs or {}
        self.asked = []  # (number of the day, held)

    def decide(self, day, held):
        number = DAYS.index(day)
        self.asked.append((number, tuple(held)))
        return self.decisions.get(number, Decision())

    def atr(self, day, symbol):
        return self.atrs.get((symbol, DAYS.index(day)), self.default_atr)


def buy(*symbols, close=100.0, atr=3.0, sells=()):
    return Decision(tuple(Candidate(symbol, close, atr) for symbol in symbols), tuple(sells))


def simulate(rules, bars, length=None, **settings):
    """A run to the last day with a bar, both stops at 2 ATR unless named."""
    length = length or 1 + max(DAYS.index(day) for series in bars.values() for day in series)
    settings = {"first_stop_atr": 2.0, "trailing_stop_atr": 2.0, **settings}
    return run(DAYS[:length], bars, rules, **settings)


def held(result):
    return [position.symbol for position in result.positions]


def exits(result):
    return {t.symbol: (DAYS.index(t.exit_day), t.exit_price, t.reason) for t in result.trades}


# -- the two examples ----------------------------------------------------------


def test_a_purchase_and_a_stop_give_the_numbers_of_the_rules():
    bars = {"X": stock(bar(100), bar(101, low=100, close=100), bar(97, low=94, close=95))}
    result = simulate(Rules({0: buy("X")}), bars)

    (trade,) = result.trades
    assert (trade.symbol, trade.entry_day, trade.entry_price) == ("X", DAYS[1], 101)
    assert (trade.exit_day, trade.exit_price, trade.reason) == (DAYS[2], 95, "stop")
    assert (trade.shares, trade.first_stop, trade.risk, trade.dividends) == (83, 95, 498, 0)
    assert trade.costs == pytest.approx(12.5745 + 11.8275)
    assert trade.result == pytest.approx(7885 - 11.8275 - 8383 - 12.5745)
    assert trade.r == pytest.approx(-1.0490, abs=1e-4)
    paid = 8383 + 12.5745
    assert [day.cash for day in result.days] == pytest.approx(
        [100_000, 100_000 - paid, 100_000 - 522.402]
    )
    assert [day.equity for day in result.days] == pytest.approx(
        [100_000, 100_000 - paid + 8300, 100_000 - 522.402]
    )
    assert not result.positions and not result.skipped


def test_a_dividend_moves_the_stop_down_and_pays_85_percent_to_the_cash():
    bars = {"X": stock(bar(100), bar(101, low=100, close=100), bar(96, 97, 92, 95, dividend=4))}
    result = simulate(Rules({0: buy("X")}), bars)

    assert not result.trades  # the low of 92 misses the 91; the 95 of before was reached
    (position,) = result.positions
    assert (position.stop, position.highest, position.dividends) == pytest.approx((91, 97, 282.2))
    assert result.days[-1].cash == pytest.approx(100_000 - 8383 * 1.0015 + 282.2)


# -- 1. ex-dates ---------------------------------------------------------------


def test_a_split_and_a_dividend_convert_a_position_and_its_highest_price():
    bars = {"X": stock(
        bar(100),
        bar(100, 130, 99, 125),  # 50 shares at 100; the stop rises to 130 - 2 x 5 = 120
        bar(61, 62, 59, 60, split=2, dividend=4),  # stop (120 - 4) / 2 = 58, highest 63
        bar(60, 61, 59, 60),  # 63 - 2 x 2.5 = 58: the stop stays
        bar(62),
    )}
    rules = Rules(
        {0: buy("X", atr=5), 3: Decision(sells=("X",))},
        atrs={("X", 1): 5, ("X", 2): 2.5, ("X", 3): 2.5},
    )

    (position,) = simulate(rules, bars, length=4).positions
    assert (position.shares_bought, position.shares, position.dividends) == (50, 100, 170)
    assert (position.stop, position.highest) == (58, 63)

    (trade,) = simulate(rules, bars).trades
    assert (trade.shares, trade.first_stop, trade.risk) == (50, 90, 500)
    assert (trade.exit_price, trade.dividends) == (62, 170)
    assert trade.costs == pytest.approx(0.0015 * (5000 + 6200))  # 100 shares are sold
    assert trade.result == pytest.approx(6200 - 5000 - 16.8 + 170)


def test_a_waiting_purchase_is_converted_on_an_ex_date():
    bars = {"X": stock(bar(100), bar(50, split=2))}
    (position,) = simulate(Rules({0: buy("X")}), bars).positions

    # The ATR of 3 becomes 1.5: the distance is 3, and 500 / 3 gives 166 shares.
    assert (position.shares_bought, position.first_stop, position.risk) == (166, 47, 498)


# -- 2. sales at the opening ---------------------------------------------------


def test_the_opening_sells_what_was_ordered_and_what_opens_at_or_below_its_stop():
    bars = {
        "A": stock(bar(100), bar(100), bar(105)),
        "B": stock(bar(100), bar(100), bar(94, high=95)),
        "C": stock(bar(100), bar(100), bar(90, high=91)),
        "D": stock(bar(100), bar(100), bar(94.01, high=95)),
    }
    result = simulate(Rules({0: buy("A", "B", "C", "D"), 1: Decision(sells=("A",))}), bars)

    assert exits(result) == {"A": (2, 105, "sell"), "B": (2, 94, "stop"), "C": (2, 90, "stop")}
    assert held(result) == ["D"]


def test_a_sale_at_the_opening_frees_its_place_for_a_purchase_of_the_same_opening():
    result = simulate(Rules({0: buy(*TEN), 1: buy("K", sells=("S0",))}), quiet(3, *TEN, "K"))

    assert exits(result) == {"S0": (2, 100, "sell")}
    assert held(result) == [*TEN[1:], "K"]
    assert not result.skipped


def test_a_sale_at_the_opening_pays_for_a_purchase_of_the_same_opening():
    six = TEN[:6]  # six positions of 15% leave 9,865 in cash
    rules = Rules({0: buy(*six, atr=1), 1: buy("K", atr=1, sells=("S0",))}, atr=1)
    result = simulate(rules, quiet(3, *six, "K"))

    # The equity is 99,865: 0.5% of it buys 249 shares at a distance of 2, 15% of it 149.
    assert (result.positions[-1].symbol, result.positions[-1].shares_bought) == ("K", 149)


# -- 3. purchases --------------------------------------------------------------


@pytest.mark.parametrize(("ex", "opening", "bought"), [
    ({}, 103.0, True), ({}, 103.01, False),
    ({"dividend": 4}, 98.88, True), ({"dividend": 4}, 98.89, False),  # 3% above 96
    ({"split": 2}, 51.5, True), ({"split": 2}, 51.51, False),  # 3% above 50
    ({"split": 0.5}, 206.0, True), ({"split": 0.5}, 206.01, False),  # 3% above 200
    ({"split": 2, "dividend": 4}, 49.44, True), ({"split": 2, "dividend": 4}, 49.45, False),
])
def test_a_purchase_lapses_more_than_3_percent_above_the_reference_price(ex, opening, bought):
    result = simulate(Rules({0: buy("X")}), {"X": stock(bar(100), bar(opening, **ex))})

    assert held(result) == (["X"] if bought else [])
    assert result.skipped == ({} if bought else {"gap": 1})


def test_a_purchase_lapses_when_the_sale_it_counted_on_did_not_take_place():
    bars = {**quiet(3, *TEN, "K"), "S0": stock(bar(100), bar(100), bar(99))}  # locked
    result = simulate(Rules({0: buy(*TEN), 1: buy("K", sells=("S0",))}), bars)

    assert held(result) == TEN and result.skipped == {"full": 1}


def test_a_lapsed_purchase_leaves_its_place_empty():
    nine = TEN[:9]
    bars = {**quiet(4, *nine, "L"), "K": stock(bar(100), bar(100), bar(104), bar(100))}
    result = simulate(Rules({0: buy(*nine), 1: buy("K", "L")}), bars)

    assert held(result) == nine  # K lapses, L does not take its place, K is not tried again
    assert result.skipped == {"gap": 1}


def test_only_as_many_purchases_as_there_are_places_are_ordered_the_first_ones():
    symbols = [f"S{number:02d}" for number in range(12)]
    result = simulate(Rules({0: buy(*reversed(symbols))}), quiet(2, *symbols))

    assert held(result) == symbols[:1:-1] and not result.skipped


@pytest.mark.parametrize(("atr", "shares", "first_stop"), [
    (7.5, 33, 85.0),  # a distance of exactly 15%
    (0.5, 150, 98.0),  # 1% becomes 2%; 250 shares are cut to 15% of the equity
])
def test_the_first_stop_and_the_size_it_gives(atr, shares, first_stop):
    result = simulate(Rules({0: buy("X", atr=atr)}), {"X": stock(bar(100), bar(100))})

    (position,) = result.positions
    assert (position.shares_bought, position.first_stop) == (shares, first_stop)
    assert position.risk == shares * (100 - first_stop)


def test_a_stop_distance_above_15_percent_means_no_purchase():
    result = simulate(Rules({0: buy("X", atr=7.51)}), {"X": stock(bar(100), bar(100))})

    assert not result.positions and result.skipped == {"stop_too_wide": 1}


def test_a_purchase_is_never_larger_than_the_cash_pays_with_the_costs():
    six = TEN[:6]  # six positions of 15% leave 9,865 in cash
    bars = {**quiet(3, *six, "L"), "K": stock(*[bar(493.25)] * 3)}
    second = Decision((Candidate("K", 493.25, 1), Candidate("L", 100, 1)))
    result = simulate(Rules({0: buy(*six, atr=1), 1: second}, atr=1), bars)

    # 9,865 / 493.25 is 20 shares, but not with the cost of 0.15%: 19.
    assert (result.positions[-1].symbol, result.positions[-1].shares_bought) == ("K", 19)
    assert result.days[-1].cash == pytest.approx(9865 - 19 * 493.25 * 1.0015)
    assert result.skipped == {"too_small": 1}  # what is left pays 4 shares of L, a risk of 8


@pytest.mark.parametrize(("price", "bought"), [(8750, True), (8700, False)])
def test_no_purchase_below_35_percent_of_the_planned_risk(price, bought):
    # 15% of the equity pays one share; its risk at 2% is 175 or 174, and 35% of 500 is 175.
    rules = Rules({0: buy("X", close=price, atr=1)}, atr=1)
    result = simulate(rules, {"X": stock(bar(price), bar(price))})

    assert held(result) == (["X"] if bought else [])
    assert result.skipped == ({} if bought else {"too_small": 1})


def test_with_a_weight_the_size_is_that_share_of_the_equity():
    result = simulate(Rules({0: buy("X")}), {"X": stock(bar(100), bar(101))}, weight=0.1)

    (position,) = result.positions
    assert (position.shares_bought, position.risk) == (99, 99 * 6)  # 10,000 / 101


@pytest.mark.parametrize(("weight", "shares"), [(0.42, [150]), (0.43, [])])
def test_no_purchase_below_35_percent_of_the_planned_value(weight, shares):
    # The 15% limit leaves 15,000; 35% of 42,000 is 14,700 and of 43,000 it is 15,050.
    result = simulate(Rules({0: buy("X")}), quiet(2, "X"), weight=weight)

    assert [position.shares_bought for position in result.positions] == shares
    assert result.skipped == ({} if shares else {"too_small": 1})


def test_a_size_is_taken_from_the_equity_of_the_last_close():
    bars = {"X": stock(bar(100), bar(100, 200, 100, 200), bar(200)), **quiet(3, "K")}
    result = simulate(Rules({0: buy("X"), 1: buy("K")}), bars)

    # 0.5% of 91,687.55 cash + 83 x 200 is 541.44: 90 shares at a distance of 6.
    assert (result.positions[-1].symbol, result.positions[-1].shares_bought) == ("K", 90)


# -- 4. and 5. during the day and at the close ----------------------------------


@pytest.mark.parametrize(("low", "sold"), [(94.0, True), (94.01, False)])
def test_a_stop_reached_during_the_day_sells_at_the_stop_also_on_the_purchase_day(low, sold):
    result = simulate(Rules({0: buy("X")}), {"X": stock(bar(100), bar(100, 101, low, 99))})

    assert exits(result) == ({"X": (1, 94, "stop")} if sold else {})


def test_a_low_equal_to_the_stop_reaches_it_despite_floating_point():
    # 10 - 2 x 0.56 is 8.879999999999999 in floating point, and the low is 8.88.
    rules = Rules({0: buy("X", close=10, atr=0.56)})
    result = simulate(rules, {"X": stock(bar(10), bar(10, 10, 8.88, 9))})

    assert exits(result) == {"X": (1, pytest.approx(8.88), "stop")}


def test_max_days_sells_at_the_close_and_counts_the_days_of_the_exchange():
    bars = {"X": stock(bar(100), bar(100), None, bar(100, 103, 99, 102), bar(100)), **quiet(5, "Y")}
    result = simulate(Rules({0: buy("X")}), bars, max_days=3)

    assert exits(result) == {"X": (3, 102, "max_days")}  # the purchase day was day 1


def test_the_sale_of_max_days_on_a_locked_day_waits_for_the_next_opening():
    bars = {"X": stock(bar(100), bar(100), bar(99), bar(105, 106, 103, 104))}
    result = simulate(Rules({0: buy("X")}), bars, max_days=2)

    assert exits(result) == {"X": (3, 105, "max_days")}


# -- locked and missing days ----------------------------------------------------


def test_a_locked_stock_is_sold_at_the_first_opening_that_allows_it():
    bars = {"X": stock(
        bar(100),
        bar(100),
        bar(90),  # one price below 100: locked
        bar(81),  # locked again
        bar(99, 100, 98, 99),  # back above the stop of 94, and the sale is still due
    )}
    result = simulate(Rules({0: buy("X")}), bars)

    assert exits(result) == {"X": (4, 99, "stop")}
    assert result.days[3].equity == pytest.approx(100_000 - 8300 * 1.0015 + 83 * 81)


def test_an_opening_right_at_the_stop_is_a_sale_even_when_it_has_to_wait():
    bars = {"X": stock(bar(100), bar(100), bar(94), bar(99, 100, 98, 99))}  # locked at the stop
    result = simulate(Rules({0: buy("X")}), bars)

    assert exits(result) == {"X": (3, 99, "stop")}


@pytest.mark.parametrize(("third_day", "sold"), [
    (bar(99.99), False),  # one price below the reference price
    (bar(100), True),  # one price at it
    (bar(99, 99.5, 99, 99), True),  # below it, but not one price
    (bar(50, split=2), True),
    (bar(49.99, split=2), False),  # the reference price is 50, not the last close
    (bar(96, dividend=4), True),
    (bar(95.99, dividend=4), False),
])
def test_only_one_single_price_below_the_reference_price_locks_a_stock(third_day, sold):
    rules = Rules({0: buy("X"), 1: Decision(sells=("X",))})
    result = simulate(rules, {"X": stock(bar(100), bar(100), third_day)})

    assert bool(result.trades) is sold


def test_without_a_bar_a_sale_waits_and_a_purchase_lapses():
    bars = {
        "X": stock(bar(100), bar(100), None, bar(98, 99, 97, 98)),
        "Y": stock(bar(100), None, bar(100), bar(100)),
    }
    result = simulate(Rules({0: buy("X", "Y"), 1: Decision(sells=("X",))}), bars)

    assert exits(result) == {"X": (3, 98, "sell")}
    assert result.skipped == {"no_bar": 1} and not result.positions  # Y is not tried again


@pytest.mark.parametrize(("last_bar", "price"), [
    (bar(100, 100, 99, 99), 99),
    (bar(99), 99),  # locked, but no later opening will come
])
def test_a_stock_whose_bars_end_is_sold_at_its_last_close(last_bar, price):
    bars = {"X": stock(bar(100), bar(100), last_bar), **quiet(5, "Y")}
    rules = Rules({0: buy("X")})
    result = simulate(rules, bars)

    assert exits(result) == {"X": (2, price, "bars_end")}
    assert rules.asked[2] == (2, ())  # gone before the decision


# -- 6. and 7. equity and trailing stop -----------------------------------------


def test_the_equity_counts_a_stock_without_a_bar_at_its_last_close():
    bars = {"X": stock(bar(100), bar(100, 102, 100, 102), None, bar(102)), **quiet(4, "Y")}
    result = simulate(Rules({0: buy("X")}), bars)

    assert result.days[2].equity == pytest.approx(100_000 - 8300 * 1.0015 + 83 * 102)


def test_the_trailing_stop_takes_the_highest_price_and_holds_from_the_next_day():
    bars = {"X": stock(
        bar(100),
        bar(100, 101, 99, 100),  # 101 - 2 x 3 = 95
        bar(100, 112, 96, 111),  # 112 - 2 x 3 = 106, not for this day: 96 does not sell
        bar(108, 108, 105, 107),
    )}
    result = simulate(Rules({0: buy("X")}), bars)

    assert exits(result) == {"X": (3, 106, "stop")}


def test_the_trailing_stop_only_rises():
    bars = {"X": stock(
        bar(100), bar(100, 110, 99, 105), bar(106, 108, 105, 106), bar(106, 107, 103, 105)
    )}
    # 110 - 2 x 3 = 104; with the ATR of 6 on the next day it would be 98, so it stays.
    result = simulate(Rules({0: buy("X")}, atrs={("X", 2): 6}), bars)

    assert exits(result) == {"X": (3, 104, "stop")}


# -- 8. decisions ---------------------------------------------------------------


def test_a_decision_is_filled_at_the_next_opening_and_none_is_made_on_the_last_day():
    rules = Rules({0: buy("X"), 1: Decision(sells=("X",))})
    bars = {"X": stock(bar(100), bar(100), bar(103, 104, 102, 102), bar(100))}
    result = simulate(rules, bars)

    assert exits(result) == {"X": (2, 103, "sell")}
    assert rules.asked == [(0, ()), (1, ("X",)), (2, ())]


def test_the_places_of_sales_that_are_still_due_are_counted_as_free():
    bars = {
        **quiet(4, *TEN, "K", "L"),
        "S0": stock(bar(100), bar(100), bar(99), bar(99, 100, 98, 99)),
    }
    rules = Rules({0: buy(*TEN), 1: Decision(sells=("S0",)), 2: buy("K", "L")})
    result = simulate(rules, bars)

    assert held(result) == [*TEN[1:], "K"]  # one place: K only
    assert not result.skipped


@pytest.mark.parametrize(("opening", "blocked"), [
    (66.93, False),  # a loss of 4,998; 5% of the 99,978 of the day before is 4,999
    (66.92, True),  # a loss of 5,000
])
def test_no_purchase_is_ordered_after_a_day_that_lost_5_percent(opening, blocked):
    crash = bar(opening, opening + 1, opening - 1, opening)
    bars = {**quiet(5, "K", "L"), "X": stock(bar(100), bar(100), crash, bar(70), bar(70))}
    result = simulate(Rules({0: buy("X", atr=1), 2: buy("K"), 3: buy("L")}, atr=1), bars)

    assert held(result) == (["L"] if blocked else ["K", "L"])  # the next day is free again
    assert result.skipped == ({"daily_loss": 1} if blocked else {})


@pytest.mark.parametrize(("x_opening", "y_days", "blocked"), [
    # Y triples: 5% of the day's own equity of 123,942 would allow the loss of 6,036.
    (60, (bar(100, 300, 100, 300), bar(300)), True),
    # Y is locked at half: 5% of the day's own 87,939 is less than the loss of 4,538.
    (70, (bar(50), bar(50)), False),
])
def test_the_loss_is_held_against_the_equity_of_the_day_before(x_opening, y_days, blocked):
    # 150 shares of X and of Y make 99,955 at the close before X is sold and Y moves.
    crash = bar(x_opening, x_opening + 1, x_opening - 1, x_opening)
    bars = {
        "X": stock(bar(100), bar(100), crash, bar(x_opening)),
        "Y": stock(bar(100), bar(100), *y_days),
        **quiet(4, "K"),
    }
    result = simulate(Rules({0: buy("X", "Y", atr=1), 2: buy("K")}, atr=1), bars)

    assert ("K" in held(result)) is not blocked
    assert result.skipped == ({"daily_loss": 1} if blocked else {})


def test_the_losses_of_a_day_are_taken_together_and_the_sales_are_still_ordered():
    crash = stock(bar(100), bar(100), bar(80, 81, 79, 80), bar(80))  # each loses 3,041
    bars = {**quiet(4, "Z", "K"), "X": crash, "Y": crash}
    rules = Rules({0: buy("X", "Y", "Z", atr=1), 2: buy("K", sells=("Z",))}, atr=1)
    result = simulate(rules, bars)

    assert result.skipped == {"daily_loss": 1} and not result.positions
    assert exits(result)["Z"] == (3, 100, "sell")


# -- what is refused, and what is reported ---------------------------------------


@pytest.mark.parametrize("wrong", [
    Bar(float("nan"), 101, 99, 100),
    Bar(100, float("inf"), 99, 100),
    Bar(100, 101, -1, 100),
    Bar(0, 101, 0, 100),
    Bar(100, 99, 99, 99),  # the high is below the opening
    Bar(100, 101, 100.5, 101),  # the low is above the opening
    Bar(100, 100, 100, 100, split=0),
    Bar(100, 100, 100, 100, dividend=-1),
])
def test_bars_that_cannot_be_true_are_refused(wrong):
    with pytest.raises(ValueError, match="X 2020-01-02"):
        simulate(Rules(), {"X": stock(bar(100), wrong)})


@pytest.mark.parametrize("days", [[DAYS[1], DAYS[0]], [DAYS[0], DAYS[0]], []])
def test_days_out_of_order_or_none_are_refused(days):
    with pytest.raises(ValueError, match="2020-01-01|no trading days"):
        run(days, {}, Rules(), first_stop_atr=2, trailing_stop_atr=2)


@pytest.mark.parametrize("decision", [
    buy("X"),  # held
    buy("Y", "Y"),
    Decision(sells=("Y",)),
    buy("Y", close=float("nan")),
    buy("Y", atr=float("nan")),
])
def test_a_decision_that_cannot_be_true_is_refused(decision):
    with pytest.raises(ValueError, match="[XY] 2020-01-02"):
        simulate(Rules({0: buy("X"), 1: decision}), quiet(3, "X", "Y"))


def test_an_atr_that_cannot_be_true_is_refused():
    with pytest.raises(ValueError, match="X 2020-01-02"):
        simulate(Rules({0: buy("X")}, atr=float("nan")), quiet(2, "X"))


def test_the_answer_names_the_settings_of_the_run():
    result = simulate(Rules(), quiet(2, "X"), max_days=7, weight=0.1)

    assert result.settings == {
        "first_day": "2020-01-01", "last_day": "2020-01-02", "first_stop_atr": 2.0,
        "trailing_stop_atr": 2.0, "max_days": 7, "weight": 0.1, "initial_cash": 100_000.0,
        "risk_share": 0.005, "min_planned_share": 0.35, "max_positions": 10,
        "max_stock_share": 0.15, "min_stop_distance": 0.02, "max_stop_distance": 0.15,
        "max_opening_gap": 0.03, "daily_loss_limit": 0.05, "cost_share": 0.0015,
        "dividend_tax": 0.15,
    }


# -- long runs on made-up bars ----------------------------------------------------


def made_up_market(seed, length=260, stocks=30):
    """Bars with missing days, gaps, ex-dates, locked days and stocks that end early."""
    rng = random.Random(seed)
    days = [date(2015, 1, 1) + timedelta(days=number) for number in range(length)]
    bars = {}
    for number in range(stocks):
        close = rng.uniform(5, 500)
        series = bars[f"S{number:02d}"] = {}
        for day in days[: length if rng.random() < 0.6 else rng.randrange(20, length)]:
            if rng.random() < 0.04:
                continue
            split = rng.choice((0.5, 1.5, 2.0)) if rng.random() < 0.01 else 1.0
            dividend = round(close * rng.uniform(0.01, 0.06), 2) if rng.random() < 0.02 else 0.0
            reference = (close - dividend) / split
            if rng.random() < 0.04:  # locked at the lower limit
                close = round(reference * 0.9, 2)
                series[day] = Bar(close, close, close, close, split, dividend)
                continue
            opening = round(reference * (1 + rng.gauss(0, 0.02)), 2)
            close = round(opening * (1 + rng.gauss(0, 0.03)), 2)
            high = round(max(opening, close) * (1 + abs(rng.gauss(0, 0.02))), 2)
            low = round(min(opening, close) * (1 - abs(rng.gauss(0, 0.02))), 2)
            series[day] = Bar(opening, high, low, close, split, dividend)
    return days, bars


class ByChance:
    """Buys and sells by chance, the same on the same day."""

    def __init__(self, bars):
        self.bars = bars

    def decide(self, day, held):
        rng = random.Random(f"decide {day}")
        free = [s for s, series in self.bars.items() if s not in held and day in series]
        buys = tuple(
            Candidate(s, self.bars[s][day].close, self.atr(day, s))
            for s in rng.sample(free, min(len(free), rng.randrange(6)))
        )
        return Decision(buys, tuple(s for s in held if rng.random() < 0.04))

    def atr(self, day, symbol):
        # One level a stock, from under the 2% floor to over the 15% cap, and a little noise.
        level = random.Random(f"atr {symbol}").uniform(0.005, 0.09)
        noise = random.Random(f"atr {day} {symbol}").uniform(0.9, 1.1)
        return self.bars[symbol][day].close * level * noise


SETTINGS = {"first_stop_atr": 2.0, "trailing_stop_atr": 3.0, "max_days": 15}


@pytest.mark.parametrize("weight", [None, 0.1, 0.15])  # 0.15: the cash runs short
def test_a_long_run_on_made_up_bars_adds_up(weight):
    days, bars = made_up_market(1)
    result = run(days, bars, ByChance(bars), weight=weight, **SETTINGS)

    assert {trade.reason for trade in result.trades} == {"sell", "stop", "max_days", "bars_end"}
    assert min(day.cash for day in result.days) >= 0
    equity_before = dict(zip(days[1:], (day.equity for day in result.days)))
    for trade in result.trades:
        series = bars[trade.symbol]
        assert series[trade.entry_day].open == trade.entry_price
        exit_bar = series[trade.exit_day]  # nothing is sold on a day without a bar
        assert exit_bar.low * (1 - 1e-9) <= trade.exit_price <= exit_bar.high * (1 + 1e-9)
        if trade.reason != "bars_end":
            last = series[max(day for day in series if day < trade.exit_day)].close
            reference = (last - exit_bar.dividend) / exit_bar.split
            assert not (exit_bar.high == exit_bar.low < reference - 1e-9)  # nor when locked

        distance = trade.entry_price - trade.first_stop
        assert 0.02 - 1e-9 <= distance / trade.entry_price <= 0.15 + 1e-9
        assert trade.risk == pytest.approx(trade.shares * distance)
        paid = trade.shares * trade.entry_price
        assert paid <= 0.15 * equity_before[trade.entry_day] * (1 + 1e-9)
        size, planned = (trade.risk, 0.005) if weight is None else (paid, weight)
        assert size >= 0.35 * planned * equity_before[trade.entry_day] * (1 - 1e-9)

        # The result once more, from the bars alone.
        shares, dividends = trade.shares, 0.0
        for day in days:
            if trade.entry_day < day <= trade.exit_day and day in series:
                dividends += shares * series[day].dividend * 0.85
                shares *= series[day].split
        value = shares * trade.exit_price
        assert trade.dividends == pytest.approx(dividends)
        assert trade.costs == pytest.approx(0.0015 * (paid + value))
        assert trade.result == pytest.approx(value - paid - trade.costs + dividends)

    # The starting cash plus all results is the cash plus the open positions.
    open_value = sum(p.shares * p.last_close for p in result.positions)
    open_results = sum(
        p.shares * p.last_close - p.shares_bought * p.entry_price * 1.0015 + p.dividends
        for p in result.positions
    )
    end = result.days[-1]
    results = sum(trade.result for trade in result.trades) + open_results
    assert 100_000 + results == pytest.approx(end.cash + open_value)
    assert end.equity == pytest.approx(end.cash + open_value)
    for day in days:
        closed = sum(t.entry_day <= day < t.exit_day for t in result.trades)
        assert closed + sum(p.entry_day <= day for p in result.positions) <= 10


def test_nothing_after_a_day_changes_what_happened_up_to_it():
    days, bars = made_up_market(2)
    full = run(days, bars, ByChance(bars), **SETTINGS)
    assert run(days, bars, ByChance(bars), **SETTINGS) == full  # same input, same answer

    cut = 130
    later = {
        symbol: {
            day: each if day < days[cut] else replace(
                each, open=each.open * 1.5, high=each.high * 1.5,
                low=each.low * 1.5, close=each.close * 1.5,
            )
            for day, each in series.items()
        }
        for symbol, series in bars.items()
    }
    other = run(days, later, ByChance(later), **SETTINGS)

    assert other.days != full.days
    assert other.days[:cut] == full.days[:cut]
    assert [t for t in other.trades if t.exit_day < days[cut]] == [
        t for t in full.trades if t.exit_day < days[cut]
    ]


# -- the account in dollars (DEC-16) --------------------------------------------


@pytest.mark.parametrize("weight", [None, 0.15])  # 0.15: the cash runs short
def test_dollars_at_a_rate_of_1_without_a_cost_are_the_lira(weight):
    days, bars = made_up_market(1)
    lira = run(days, bars, ByChance(bars), weight=weight, **SETTINGS)
    dollars = run(
        days, bars, ByChance(bars), weight=weight, usd_try=dict.fromkeys(days, 1.0),
        conversion_cost=0.0, **SETTINGS,
    )

    assert dollars.trades == lira.trades and dollars.days == lira.days
    assert dollars.positions == lira.positions and dollars.skipped == lira.skipped
    assert dollars.settings == {**lira.settings, "currency": "USD", "conversion_cost": 0.0}


def test_a_dollar_account_changes_every_sum_at_the_rate_of_its_day():
    # The lira falls at every step: 10 at the start, 12.5 at the purchase, 16 on the day of a
    # split and a dividend and 20 at the sale. Each change of money costs 0.25%.
    rates = dict(zip(DAYS, (10.0, 12.5, 16.0, 20.0)))
    bars = {"X": stock(bar(100), bar(100), bar(48, 49, 47, 48, split=2, dividend=4), bar(50))}
    rules = Rules({0: buy("X"), 2: Decision(sells=("X",))})
    result = simulate(rules, bars, usd_try=rates, conversion_cost=0.0025)

    # 10,000 dollars at the start, without a cost. 0.5% of them is a risk of 50; a share costs
    # 8 dollars and risks 0.48: 104 shares, and they take 104 x 8 x 1.0015 x 1.0025 = 835.33112.
    # The dividend is 104 x 4 x 0.85 / 16 = 22.10; 22.04475 of it arrive. 208 shares are sold
    # for 208 x 50 / 20 = 520 dollars, of which 520 x 0.9985 x 0.9975 = 517.92195 come back.
    assert [day.cash for day in result.days] == pytest.approx(
        [10_000, 9_164.66888, 9_186.71363, 9_704.63558], rel=1e-12
    )
    assert [day.equity for day in result.days] == pytest.approx(
        [10_000, 9_164.66888 + 104 * 8, 9_186.71363 + 208 * 3, 9_704.63558], rel=1e-12
    )
    (trade,) = result.trades
    assert (trade.entry_price, trade.exit_price, trade.shares, trade.first_stop) == (
        100, 50, 104, 94  # prices stay in TRY
    )
    assert trade.risk == pytest.approx(104 * 6 / 12.5)  # at the rate of the purchase
    assert trade.dividends == pytest.approx(22.1)
    # 0.15% of 832 and 520 dollars, and 0.25% of the changed 833.248, 519.22 and 22.10.
    assert trade.costs == pytest.approx(0.0015 * 1352 + 0.0025 * 1374.568, rel=1e-12)
    assert trade.result == pytest.approx(520 - 832 - trade.costs + 22.1, rel=1e-12)
    assert trade.result == pytest.approx(9_704.63558 - 10_000, rel=1e-9)
    assert trade.r == pytest.approx(-295.36442 / 49.92)
    assert result.settings["currency"] == "USD" and result.settings["conversion_cost"] == 0.0025
    assert result.settings["initial_cash"] == 100_000.0  # still TRY


@pytest.mark.parametrize(("rate", "blocked"), [
    (14.8, False),  # the 150 shares bring back 1,009.46 dollars: a loss of 496.54
    (14.9, True),  # 1,002.69: a loss of 503.32, and 5% of 9,993.99 is 499.70
])
def test_the_daily_loss_limit_counts_in_dollars(rate, blocked):
    # The price in TRY does not move, only the rate of the day of the sale does.
    rates = dict(zip(DAYS, (10.0, 10.0, rate, rate)))
    rules = Rules({0: buy("X", atr=1), 1: Decision(sells=("X",)), 2: buy("K", atr=1)}, atr=1)
    result = simulate(rules, quiet(4, "X", "K"), usd_try=rates, conversion_cost=0.0025)

    assert held(result) == ([] if blocked else ["K"])
    assert result.skipped == ({"daily_loss": 1} if blocked else {})


def test_a_purchase_in_dollars_is_never_larger_than_the_cash_pays_with_both_costs():
    six = TEN[:6]  # at a rate of 10 each takes 1,506.005625 of 10,000 dollars: 963.96625 stay
    bars = {**quiet(3, *six), "K": stock(*[bar(5)] * 3)}
    rules = Rules({0: buy(*six, atr=1), 1: Decision((Candidate("K", 5.0, 0.05),))}, atr=1)
    rates = dict(zip(DAYS, (10.0, 10.0, 12.5)))
    result = simulate(rules, bars, usd_try=rates, conversion_cost=0.0025)

    # At 12.5 a share of K takes 0.4 x 1.0015 x 1.0025 dollars: the cash pays 2,400 shares,
    # and 2,406 without the cost of changing money.
    assert (result.positions[-1].symbol, result.positions[-1].shares_bought) == ("K", 2400)
    assert result.days[-1].cash == pytest.approx(963.96625 - 2400 * 0.4 * 1.0015 * 1.0025)


@pytest.mark.parametrize(("settings", "message"), [
    ({"usd_try": {DAYS[0]: 10.0}}, "2020-01-02: no US dollar rate"),
    ({"usd_try": dict.fromkeys(DAYS, 0.0)}, "2020-01-01: no US dollar rate"),
    ({"usd_try": dict.fromkeys(DAYS, 10.0), "conversion_cost": -0.01}, "the conversion cost"),
    ({"usd_try": dict.fromkeys(DAYS, 10.0), "conversion_cost": 1.0}, "the conversion cost"),
    ({"conversion_cost": 0.0025}, "an account in dollars"),
])
def test_a_dollar_account_without_its_rates_or_with_an_impossible_cost_is_refused(
    settings, message
):
    with pytest.raises(ValueError, match=message):
        simulate(Rules(), quiet(2, "X"), **settings)
