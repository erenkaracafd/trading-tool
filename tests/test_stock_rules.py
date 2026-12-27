"""The BIST rules B1 to B6 and the daily choice of stocks (M5-6), on made-up histories."""

from __future__ import annotations

from dataclasses import asdict, replace
from datetime import date

import numpy as np
import pandas as pd
import pytest

from trade_tool.indicators import TechnicalIndicators
from trade_tool.stocks import signals
from trade_tool.stocks.model import Candidate, Decision
from trade_tool.stocks.rules import VERSIONS, Version, round_2
from trade_tool.stocks.signals import RuleStrategy

# No condition: every stock of the day with its 14 rows is wanted, the lowest RSI(5) first.
ANY = Version(2.0, 2.5)


def days(count, start=date(2020, 1, 1)):
    return [day.date() for day in pd.bdate_range(start, periods=count)]


def history(close, *, open_=None, high=None, low=None, volume=1000.0, value=1000.0, split=1.0,
            member=True, index=None):
    close = np.asarray(close, float)
    return pd.DataFrame(
        {
            "open": close if open_ is None else open_,
            "high": close if high is None else high,
            "low": close if low is None else low,
            "close": close,
            "volume": volume,
            "value": value,
            "split": split,
            "dividend": 0.0,
            "member": member,
        },
        index=days(len(close)) if index is None else index,
    )


def index_closes(values, end):
    """The closes of the BIST 100 on the trading days that end with *end*."""
    return pd.Series(np.asarray(values, float), index=[d.date() for d in pd.bdate_range(end=end, periods=len(values))])


def strategy(version, histories, *, calendar=None, index=None, first_day=None):
    calendar = calendar or days(max(len(h) for h in histories.values()))
    if index is None:  # rising, so always above its average
        index = index_closes(np.arange(len(calendar) + 250) + 100.0, calendar[-1])
    return RuleStrategy(version, histories, index, calendar, first_day or calendar[0])


def wanted(version, histories, held=(), **given):
    """The purchases at the close of the last day."""
    calendar = given.get("calendar") or days(max(len(h) for h in histories.values()))
    return [c.symbol for c in strategy(version, histories, **given).decide(calendar[-1], held).buys]


def rising(count, jump=2.0, volume_today=2000.0, **given):
    """A steady rise by 0.1 a day, then a day up by *jump* on twice the volume."""
    close = 50 + 0.1 * np.arange(count)
    close[-1] = close[-2] + jump
    volume = np.full(count, 1000.0)
    volume[-1] = volume_today
    return history(close, high=close + 0.5, low=close - 0.5, volume=volume, **given)


def pullback(count):
    """A long rise, four falls and a green day: above the EMA200, EMA50 above it, RSI(5) low."""
    rise = 100 + 0.5 * np.arange(count - 5)
    falls = rise[-1] - np.array([2.0, 4.0, 6.0, 8.0])
    close = np.r_[rise, falls, falls[-1] + 0.2]
    open_ = close.copy()
    open_[-1] -= 0.1
    return history(close, open_=open_, high=close + 0.5, low=open_ - 0.5)


def broke_out(above, spread=1.0, **given):
    """39 days between 10 - spread/2 and 10 + spread/2, then a close of *above* over that high."""
    high = 10 + spread / 2
    return history(
        [10.0] * 39 + [high + above],
        high=[high] * 39 + [high + above],
        low=[10 - spread / 2] * 39 + [10.0],
        **given,
    )


def zigzag(count, drift=0.002, swing=0.01):
    """Closes whose returns are drift + swing and drift - swing in turn.

    With the same swing every stock has the same deviation, so the rank follows the drift.
    """
    returns = drift + swing * (-1.0) ** np.arange(count - 1)
    return 100 * np.r_[1.0, np.cumprod(1 + returns)]


def ranked(count=20, **given):
    """S01 to S20 of 120 days; the higher the number, the higher the drift and the rank."""
    return {f"S{n:02d}": history(zigzag(120, 0.001 + 0.0001 * n), **given) for n in range(1, count + 1)}


# The versions as data.


def test_the_versions_are_the_rows_of_the_table():
    assert VERSIONS == {
        "B1": Version(2.0, 2.5, breakout_days=10, trend_ema=50, min_adx=18, min_volume_ratio=1.0),
        "B2": Version(2.5, 3.5, breakout_days=20, trend_ema=100, min_adx=18),
        "B3": Version(2.0, 2.5, trend_ema=200, fast_ema=50, max_rsi=35, close_above_open=True, max_days=20),
        "B4": Version(2.5, 3.0, trend_sma=100, rebalance_days=10, weight=0.10),
    }
    assert {v.index_days for v in VERSIONS.values()} == {200}


@pytest.mark.parametrize("name", ["B1", "B2", "B3", "B4"])
def test_round_2_differs_from_the_best_version_only_in_what_dec_8_names(name):
    best = VERSIONS[name]
    made = round_2(best)
    other = {"rebalance_days": 20} if name == "B4" else {
        "first_stop_atr": best.first_stop_atr + 0.5, "trailing_stop_atr": best.trailing_stop_atr + 0.5,
    }
    for version, changes in ((made["B5"], {"index_days": 100}), (made["B6"], other)):
        differences = {k: v for k, v in asdict(version).items() if v != asdict(best)[k]}
        assert differences == changes


# Each condition of a purchase, alone or in a real version.


def test_each_real_version_wants_a_stock_that_meets_all_its_conditions():
    assert wanted(VERSIONS["B1"], {"A": rising(120)}) == ["A"]
    assert wanted(VERSIONS["B2"], {"A": rising(120)}) == ["A"]
    assert wanted(VERSIONS["B3"], {"A": pullback(220)}) == ["A"]
    assert wanted(VERSIONS["B4"], {"A": history(zigzag(121))}) == ["A"]


def test_a_close_equal_to_the_broken_high_is_no_breakout_and_the_high_of_the_day_never_counts():
    version = Version(2.0, 2.5, breakout_days=10)
    assert wanted(version, {"A": rising(40, jump=0.5)}) == []  # equal to the high of the day before
    assert wanted(version, {"A": rising(40, jump=0.51)}) == ["A"]
    tall_today = rising(40, jump=0.51)
    tall_today.iloc[-1, tall_today.columns.get_loc("high")] = 100.0
    assert wanted(version, {"A": tall_today}) == ["A"]


def test_the_breakout_looks_over_the_days_of_its_version():
    closes = [10.0] * 30 + [12.0] + [10.0] * 14 + [11.0]  # the high of 12 is 15 days back
    assert wanted(Version(2.0, 2.5, breakout_days=10), {"A": history(closes)}) == ["A"]
    assert wanted(Version(2.0, 2.5, breakout_days=20), {"A": history(closes)}) == []


@pytest.mark.parametrize("field", ["trend_ema", "trend_sma"])
def test_the_close_has_to_be_above_the_average(field):
    version = Version(2.0, 2.5, **{field: 30})
    assert wanted(version, {"A": rising(60)}) == ["A"]
    assert wanted(version, {"A": history(50 - 0.1 * np.arange(60))}) == []  # below
    assert wanted(version, {"A": history([50.0] * 60)}) == []  # equal is not above


def test_the_fast_average_has_to_be_above_the_trend_average():
    version = Version(2.0, 2.5, trend_ema=200, fast_ema=50)
    fallen = [100.0] * 200 + [50.0] * 60 + [150.0]  # close above its EMA200, the EMA50 below it
    assert wanted(version, {"A": history(fallen)}) == []
    assert wanted(replace(version, fast_ema=None), {"A": history(fallen)}) == ["A"]
    assert wanted(version, {"A": rising(261)}) == ["A"]


def test_the_adx_has_to_be_above_its_limit():
    stock = rising(60)
    adx = TechnicalIndicators.adx(stock).iloc[-1]
    assert adx > 90  # a steady rise is a pure trend
    assert wanted(Version(2.0, 2.5, min_adx=adx - 1e-6), {"A": stock}) == ["A"]
    assert wanted(Version(2.0, 2.5, min_adx=adx), {"A": stock}) == []
    assert wanted(Version(2.0, 2.5, min_adx=18), {"A": history([10.0] * 60)}) == []  # no trend


def test_the_volume_has_to_be_above_its_average_of_20_days_the_day_included():
    version = Version(2.0, 2.5, min_volume_ratio=1.0)
    assert wanted(version, {"A": rising(40, volume_today=1000.0)}) == []  # equal is not above
    assert wanted(version, {"A": rising(40, volume_today=1001.0)}) == ["A"]
    # 1520 is above 1.5 x 1000 of the days before, not above 1.5 x the average with today (1541).
    assert wanted(replace(version, min_volume_ratio=1.5), {"A": rising(40, volume_today=1520.0)}) == []
    assert wanted(replace(version, min_volume_ratio=1.5), {"A": rising(40, volume_today=1550.0)}) == ["A"]


def test_the_rsi_of_5_days_has_to_be_below_its_limit():
    version = Version(2.0, 2.5, max_rsi=35)
    falls_after_a_rise = history(np.r_[10 + np.arange(30.0), 39 - 2 * np.arange(1.0, 6)])
    assert wanted(version, {"A": falls_after_a_rise}) == ["A"]  # RSI(5) is low, RSI(14) is not
    assert wanted(version, {"A": rising(40)}) == []
    rsi = TechnicalIndicators.rsi(falls_after_a_rise, 5).iloc[-1]
    assert wanted(replace(version, max_rsi=rsi), {"A": falls_after_a_rise}) == []
    assert wanted(replace(version, max_rsi=rsi + 1e-6), {"A": falls_after_a_rise}) == ["A"]


def test_the_close_has_to_be_above_the_open():
    version = Version(2.0, 2.5, close_above_open=True)
    close = np.full(20, 10.0)
    assert wanted(version, {"A": history(close, open_=close - 0.1)}) == ["A"]
    assert wanted(version, {"A": history(close, open_=close)}) == []


# An indicator counts only with enough rows of the stock's own.


@pytest.mark.parametrize("name, stock, rows", [
    ("B1", rising, 50),  # EMA50
    ("B2", rising, 100),  # EMA100
    ("B3", pullback, 200),  # EMA200
    ("B4", lambda count: history(zigzag(count)), 100),  # SMA100
])
def test_a_stock_with_one_row_too_few_for_its_longest_indicator_is_not_wanted(name, stock, rows):
    # B4 decides on the first day of its run; the longer history gives the calendar its days.
    def bought(count):
        histories = {"A": stock(count)}
        calendar = days(count)
        return wanted(VERSIONS[name], histories, calendar=calendar, first_day=calendar[-1])

    assert bought(rows - 1) == []
    assert bought(rows) == ["A"]


@pytest.mark.parametrize("version, rows", [
    (ANY, 14),  # every candidate carries its ATR14
    (Version(2.0, 2.5, breakout_days=20), 21),  # 20 days before the day itself
    (Version(2.0, 2.5, min_adx=18), 28),
    (Version(2.0, 2.5, min_volume_ratio=1.0), 20),
    (Version(2.0, 2.5, trend_ema=30), 30),
    (Version(2.0, 2.5, trend_sma=30), 30),
])
def test_the_rows_each_indicator_needs(version, rows):
    assert wanted(version, {"A": rising(rows - 1)}) == []
    assert wanted(version, {"A": rising(rows)}) == ["A"]


@pytest.mark.parametrize("return_days, rows", [(60, 61), (5, 21)])
def test_the_rank_needs_61_rows_for_the_return_and_21_for_the_deviation(monkeypatch, return_days, rows):
    monkeypatch.setattr(signals, "RETURN_DAYS", return_days)
    version = replace(VERSIONS["B4"], trend_sma=10)

    def bought(count):
        calendar = days(count)
        return wanted(version, {"A": history(zigzag(count))}, calendar=calendar, first_day=calendar[-1])

    assert bought(rows - 1) == []
    assert bought(rows) == ["A"]


def test_the_atr_is_14_days_and_answers_in_the_prices_of_the_day():
    close = np.full(30, 20.0)
    plain = strategy(ANY, {"A": history(close, high=close + 1, low=close - 1)})
    split = np.where(np.arange(30) == 20, 2.0, 1.0)
    halved = np.where(np.arange(30) >= 20, close / 2, close)
    stock = history(halved, high=halved + np.where(halved < 20, 0.5, 1), low=halved - np.where(halved < 20, 0.5, 1),
                    split=split)
    after = strategy(ANY, {"A": stock})
    calendar = days(30)
    assert (plain.atr(calendar[-1], "A"), after.atr(calendar[-1], "A")) == (2.0, 1.0)
    assert after.atr(calendar[19], "A") == 2.0  # before the split
    assert after.decide(calendar[-1], ()).buys == (Candidate("A", 10.0, 1.0),)
    with pytest.raises(ValueError, match="no ATR14"):
        after.atr(calendar[12], "A")
    wider = np.where(np.arange(30) < 20, 1.0, 2.0)  # the range goes from 2 to 4 for 10 days
    widened = strategy(ANY, {"A": history(close, high=close + wider, low=close - wider)})
    assert widened.atr(calendar[-1], "A") == pytest.approx(4 - 2 * (13 / 14) ** 10)


# The stocks of a day.


def _values(*levels, count=80, **given):
    return {f"V{n:02d}": history([10.0] * count, value=float(level), **given) for n, level in enumerate(levels, 1)}


def test_the_stocks_of_a_day_are_the_30_members_with_the_highest_median_of_value():
    stocks = _values(*range(1, 32))  # V01 has the lowest value
    stocks["OUT"] = history([10.0] * 80, value=1e9, member=False)
    got = wanted(ANY, stocks)
    assert got == [f"V{n:02d}" for n in range(31, 1, -1)]  # by value: V01 and the non-member are not there


def test_a_tie_at_the_30th_place_goes_to_the_name():
    assert wanted(ANY, _values(*[5] * 31)) == [f"V{n:02d}" for n in range(1, 31)]


def test_the_median_is_not_the_mean():
    stocks = _values(*[1] * 30)
    value = np.full(80, 0.5)
    value[-5] = 1e9  # one day of huge value
    stocks["SPIKE"] = history([10.0] * 80, value=value)
    assert "SPIKE" not in wanted(ANY, stocks)


@pytest.mark.parametrize("traded, ranks_first", [(29, False), (31, True)])
def test_a_day_without_trading_counts_as_nothing_of_value(traded, ranks_first):
    stocks = _values(*[1] * 30)
    calendar = days(80)
    stocks["HALT"] = history([10.0] * traded, value=100.0, index=calendar[-traded:])  # also: listed late
    assert (wanted(ANY, stocks, calendar=calendar)[0] == "HALT") is ranks_first
    halted_in_between = calendar[:20] + calendar[-traded:]
    stocks["HALT"] = history([10.0] * len(halted_in_between), value=100.0, index=halted_in_between)
    assert (wanted(ANY, stocks, calendar=calendar)[0] == "HALT") is ranks_first


def test_the_median_is_over_60_days_not_59_or_61():
    stocks = _values(*[75] * 30)
    calendar = days(80)
    held_since = [calendar[-61], *calendar[-30:]]  # 30 of the last 60 days, 30 of 59, 31 of 61
    stocks["HALF"] = history([10.0] * 31, value=100.0, index=held_since)
    assert "HALF" not in wanted(ANY, stocks, calendar=calendar)  # its median is 50 of 60 days, else 100


def test_the_median_covers_the_last_60_trading_days():
    stocks = _values(*[1] * 30, count=160)
    stocks["OLD"] = history([10.0] * 160, value=np.r_[np.full(100, 100.0), np.full(60, 0.5)])
    assert "OLD" not in wanted(ANY, stocks)


def test_a_stock_that_leaves_the_index_and_comes_back():
    stocks = _values(*[1] * 29, count=200)
    member = np.ones(200, bool)
    member[80:120] = False
    stocks["BACK"] = history([10.0] * 200, value=100.0, member=member)
    calendar = days(200)
    made = strategy(ANY, stocks)
    assert "BACK" in [c.symbol for c in made.decide(calendar[79], ()).buys]
    assert "BACK" not in [c.symbol for c in made.decide(calendar[80], ()).buys]
    assert "BACK" not in [c.symbol for c in made.decide(calendar[119], ()).buys]
    assert "BACK" == made.decide(calendar[120], ()).buys[0].symbol  # its median counts all its days


def test_the_median_counts_the_days_outside_the_index():
    stocks = _values(*[1] * 30)
    member = np.r_[np.zeros(60, bool), np.ones(20, bool)]
    stocks["NEW"] = history([10.0] * 80, value=np.where(member, 100.0, 0.5), member=member)
    assert "NEW" not in wanted(ANY, stocks)  # over its member days it would lead


# The order of the purchases, and no purchase of a held stock.


def test_b1_and_b2_want_the_smallest_distance_above_the_high_first_measured_in_atr14():
    version = Version(2.0, 2.5, breakout_days=20)
    stocks = {"A": broke_out(2.0), "B": broke_out(0.5), "C": broke_out(1.0)}
    assert wanted(version, stocks) == ["B", "C", "A"]
    # WIDE is 1.0 above the high and NARROW 0.5, but in ATR14 WIDE is much closer to it.
    stocks = {"NARROW": broke_out(0.5, spread=0.4), "WIDE": broke_out(1.0, spread=4.0)}
    assert wanted(version, stocks) == ["WIDE", "NARROW"]


def test_b3_wants_the_lowest_rsi_first():
    version = Version(2.0, 2.5, max_rsi=101)
    falling = history(40 - 1.0 * np.arange(20))  # RSI 0
    mixed = history(np.r_[10 + np.arange(15.0), 24 - 1.0 * np.arange(1, 4), 22.0, 21.0])
    up = history(10 + 1.0 * np.arange(20))  # RSI 100
    assert wanted(version, {"UP": up, "MIXED": mixed, "DOWN": falling}) == ["DOWN", "MIXED", "UP"]


@pytest.mark.parametrize("version", [Version(2.0, 2.5, breakout_days=20), Version(2.0, 2.5, max_rsi=101)])
def test_ties_go_to_the_volume_then_the_median_of_value_then_the_name(version):
    def stock(today=2000.0, value=1000.0):
        volume = np.r_[np.full(39, 1000.0), today]
        return broke_out(0.5, volume=volume, value=value)

    stocks = {"D": stock(), "C": stock(), "B": stock(value=2000.0), "A": stock(today=3000.0, value=1.0)}
    assert wanted(version, stocks) == ["A", "B", "C", "D"]


def test_a_held_stock_is_never_proposed():
    stocks = {"A": rising(120), "B": rising(120, jump=3.0)}
    assert wanted(VERSIONS["B1"], stocks) == ["A", "B"]
    assert wanted(VERSIONS["B1"], stocks, held=["A"]) == ["B"]
    calendar = days(120)
    assert strategy(VERSIONS["B1"], stocks).decide(calendar[-1], ["A"]).sells == ()  # B1 sells nothing


# The filter by the index.


def test_purchases_only_while_the_index_closes_above_its_200_day_average():
    stocks = {"A": rising(120)}
    end = days(120)[-1]

    def bought(values, version=VERSIONS["B1"]):
        return wanted(version, stocks, index=index_closes(values, end)) == ["A"]

    assert bought(np.arange(200) + 100.0)
    assert not bought(np.arange(199) + 100.0)  # too few closes
    assert not bought(300.0 - np.arange(200))  # below
    assert not bought([100.0] * 250)  # equal is not above
    assert bought([100.0] * 249 + [101.0])
    no_close_today = index_closes(np.arange(250) + 100.0, end).iloc[:-1]
    assert wanted(VERSIONS["B1"], stocks, index=no_close_today) == []
    dip = [200.0] * 100 + [100.0] * 99 + [130.0]  # above the average of 100 days, below that of 200
    assert not bought(dip)
    assert bought(dip, round_2(VERSIONS["B1"])["B5"])


# B4: ranks and rebalancing.


def test_b4_ranks_by_the_return_of_60_days_over_the_deviation_of_20():
    b4 = VERSIONS["B4"]
    calm = history(zigzag(120, drift=0.001, swing=0.002))  # less gain, five times less deviation
    wild = history(zigzag(120, drift=0.002, swing=0.01))
    assert wanted(b4, {"WILD": wild, "CALM": calm}, calendar=days(120), first_day=days(120)[-1]) == ["CALM", "WILD"]
    calendar = days(161)

    def decided(histories):
        return wanted(b4, histories, calendar=calendar, first_day=calendar[-1])

    # The return is over 60 days: a jump 60 days back is in it, one 61 days back is not.
    steady = history(zigzag(161, drift=0.002))
    for back, order in ((60, ["JUMPED", "STEADY"]), (61, ["STEADY", "JUMPED"])):
        jumped = zigzag(161, drift=0.001)
        jumped[-back:] *= 1.5
        assert decided({"JUMPED": history(jumped), "STEADY": steady}) == order
    # Noise 40 to 55 days ago is inside the 60-day return but not among the last 20 returns.
    once_noisy = zigzag(161, drift=0.0021)
    once_noisy[-55:-40] *= 1 + 0.05 * (-1.0) ** np.arange(15)
    stocks = {"NOISY_ONCE": history(once_noisy), "ALWAYS_CALM": history(zigzag(161, drift=0.002))}
    assert decided(stocks) == ["NOISY_ONCE", "ALWAYS_CALM"]


def test_b4_rebalances_every_10th_trading_day_from_the_first_day_of_the_run():
    stocks = {name: history(zigzag(150, drift)) for name, drift in (("A", 0.002), ("B", 0.001))}
    calendar = days(150)
    made = strategy(VERSIONS["B4"], stocks, first_day=calendar[125])
    decided = [number for number, day in enumerate(calendar) if made.decide(day, ()).buys]
    assert decided == [125, 135, 145]  # not 100, 110 or 120, which count from the first day of the data
    slower = strategy(round_2(VERSIONS["B4"])["B6"], stocks, first_day=calendar[105])
    assert [n for n, day in enumerate(calendar) if slower.decide(day, ()).buys] == [105, 125, 145]


def test_b4_sells_a_held_stock_ranked_16th_and_keeps_the_15th():
    stocks = ranked()  # S20 is rank 1, S06 rank 15, S05 rank 16
    calendar = days(120)
    made = strategy(VERSIONS["B4"], stocks, first_day=calendar[-1])
    decision = made.decide(calendar[-1], ["S06", "S05"])
    assert decision.sells == ("S05",)
    assert [c.symbol for c in decision.buys] == [f"S{n:02d}" for n in range(20, 0, -1) if n not in (6, 5)]


def test_b4_ranks_a_held_stock_that_left_the_list_of_the_day_with_the_others():
    stocks = ranked()
    stocks["S06"] = history(zigzag(120, 0.0016), member=False)  # the drift of S06, now outside the index
    calendar = days(120)

    def sells(held, extra=None):
        made = strategy(VERSIONS["B4"], {**stocks, **(extra or {})}, first_day=calendar[-1])
        return made.decide(calendar[-1], held).sells

    assert sells(["S06"]) == ()  # rank 15: it stays, outside the list or not
    gone = history(zigzag(120, 0.0051), member=False)  # held and outside the index, rank 1
    assert sells(["S06", "TOP"], {"TOP": gone}) == ("S06",)  # pushed to rank 16
    assert sells(["LOW"], {"LOW": history(zigzag(120, 0.0005), member=False)}) == ("LOW",)


def test_b4_leaves_a_held_stock_alone_when_it_did_not_trade_and_sells_one_below_its_average():
    calendar = days(120)
    stocks = {
        "GONE": history(zigzag(119), index=calendar[:-1]),  # no row on the rebalancing day
        "BELOW": history(zigzag(120, -0.002)),
        "UP": history(zigzag(120)),
    }
    decision = strategy(VERSIONS["B4"], stocks, first_day=calendar[-1]).decide(calendar[-1], ["GONE", "BELOW"])
    assert decision.sells == ("BELOW",)
    assert [c.symbol for c in decision.buys] == ["UP"]


def test_b4_sells_while_the_index_is_closed_but_buys_nothing():
    calendar = days(120)
    stocks = {"BELOW": history(zigzag(120, -0.002)), "UP": history(zigzag(120))}
    closed = index_closes(400.0 - np.arange(250), calendar[-1])
    decision = strategy(VERSIONS["B4"], stocks, index=closed, first_day=calendar[-1]).decide(calendar[-1], ["BELOW"])
    assert decision == Decision(buys=(), sells=("BELOW",))


def test_b4_neither_buys_nor_sells_a_stock_without_a_deviation():
    calendar = days(120)
    top = zigzag(90)
    flat = np.r_[top, np.full(30, top[-1])]  # above its SMA100, the last 30 closes alike
    # STEADY rises by the same share every day: no deviation but what rounding leaves.
    stocks = {"FLAT": history(flat), "STEADY": history(zigzag(120, swing=0.0)), "UP": history(zigzag(120))}
    decision = strategy(VERSIONS["B4"], stocks, first_day=calendar[-1]).decide(calendar[-1], ["FLAT"])
    assert decision.sells == ()
    assert wanted(VERSIONS["B4"], stocks, calendar=calendar, first_day=calendar[-1]) == ["UP"]


def test_b4_ties_go_to_the_volume_then_the_median_of_value_then_the_name():
    def stock(today=1000.0, value=1000.0):
        return history(zigzag(120), volume=np.r_[np.full(119, 1000.0), today], value=value)

    stocks = {"D": stock(), "C": stock(), "B": stock(value=2000.0), "A": stock(today=3000.0, value=1.0)}
    calendar = days(120)
    assert wanted(VERSIONS["B4"], stocks, calendar=calendar, first_day=calendar[-1]) == ["A", "B", "C", "D"]


# Splits, and nothing from after the day.


def random_history(seed, count, *, splits=(), skip=()):
    """A walk in ticks of 0.03, so that the price of a share after a 3 for 1 split is a tick too.

    On the days of *splits* (number, factor) one share becomes that many; the prices and the
    volume are then those of the new shares.
    """
    rng = np.random.default_rng(seed)
    ticks = np.maximum(np.round(1000 * np.cumprod(1 + rng.normal(0.002, 0.02, count))), 10)
    spread = rng.integers(1, 30, count)
    close = ticks * 0.03
    frame = history(
        close,
        open_=(ticks + rng.integers(-10, 11, count)) * 0.03,
        high=(ticks + spread + 10) * 0.03,
        low=(ticks - spread - 10) * 0.03,
        volume=rng.integers(500, 5000, count).astype(float),
        value=rng.integers(1, 1000, count).astype(float),
        member=np.r_[np.ones(count - 40, bool), np.ones(20, bool), np.zeros(20, bool)] if seed % 3 == 0 else True,
    )
    frame = frame.astype({"split": float})
    factor = 1.0
    for number, times in splits:
        frame.iloc[number, frame.columns.get_loc("split")] = times
        factor *= times
        for name in ("open", "high", "low", "close"):
            frame.iloc[number:, frame.columns.get_loc(name)] = frame[name].iloc[number:] / times
        frame.iloc[number:, frame.columns.get_loc("volume")] = frame["volume"].iloc[number:] * times
    return frame.drop(frame.index[list(skip)])


def decisions(version, histories, held_of, calendar, **given):
    made = strategy(version, histories, calendar=calendar, **given)
    return [made.decide(day, held_of(number)) for number, day in enumerate(calendar)]


def _held(number):
    return [f"R{n}" for n in range(number % 5, number % 5 + 3)]


def symbols(decided):
    return [([c.symbol for c in d.buys], d.sells) for d in decided]


@pytest.mark.parametrize("name", ["B1", "B2", "B3", "B4"])
def test_a_split_changes_no_decision(name):
    version = VERSIONS[name]
    count = 420
    plain = {f"R{n}": random_history(n, count) for n in range(12)}
    split = dict(plain)
    split["R1"] = random_history(1, count, splits=[(260, 3.0)])
    split["R2"] = random_history(2, count, splits=[(100, 3.0), (333, 3.0)])
    split["R3"] = random_history(3, count, splits=[(400, 1.5)])
    got = [decisions(version, stocks, _held, days(count)) for stocks in (plain, split)]
    assert sum(len(d.buys) for d in got[0]) > 10  # there is something to compare
    assert symbols(got[0]) == symbols(got[1])


def test_a_split_leaves_no_trace_in_the_relative_volume():
    split = np.where(np.arange(40) == 30, 1.1, 1.0)  # ten new shares for a hundred old ones
    after = np.arange(40) >= 30
    shares = history(np.where(after, 10.0, 11.0), volume=np.where(after, 1100.0, 1000.0), value=2000.0,
                     split=split)
    plain = history(np.full(40, 11.0), value=1000.0)
    # The same relative volume, so the higher value goes first; 1100 / 1.1 is not quite 1000.
    assert wanted(ANY, {"PLAIN": plain, "SPLIT": shares}) == ["SPLIT", "PLAIN"]
    three_for_one = np.where(np.arange(40) == 30, 3.0, 1.0)
    tripled = history(np.where(after, 3.0, 9.0), volume=np.where(after, 3000.0, 1000.0), split=three_for_one)
    # Three times the shares are no higher volume.
    assert wanted(Version(2.0, 2.5, min_volume_ratio=1.0), {"A": tripled}) == []


def test_equal_prices_stay_equal_across_a_split():
    # 1.1 x 3 is 3.3000000000000003: without care a share at its old high would break out.
    close = np.r_[np.full(30, 3.3), np.full(10, 1.1)]
    split = np.where(np.arange(40) == 30, 3.0, 1.0)
    stock = history(close, split=split)
    assert wanted(Version(2.0, 2.5, breakout_days=20), {"A": stock}) == []
    assert wanted(Version(2.0, 2.5, trend_sma=30), {"A": stock}) == []


ALL_VERSIONS = {**VERSIONS, "B5": round_2(VERSIONS["B1"])["B5"], "B6": round_2(VERSIONS["B4"])["B6"]}


@pytest.mark.parametrize("version", ALL_VERSIONS.values(), ids=ALL_VERSIONS)
def test_nothing_after_a_day_changes_its_decision(version):
    count, cut = 420, 350
    stocks = {f"R{n}": random_history(n, count, splits=[(380, 3.0)] if n % 2 else [], skip=[n, 300 + n])
              for n in range(12)}
    calendar = days(count)
    closes = 100 * np.cumprod(1 + np.random.default_rng(99).normal(0.001, 0.01, count + 250))
    closes = index_closes(closes, calendar[-1])
    before = {symbol: h[h.index <= calendar[cut - 1]] for symbol, h in stocks.items()}
    full = decisions(version, stocks, _held, calendar, index=closes)
    short = decisions(version, before, _held, calendar[:cut], index=closes[: calendar[cut - 1]])
    assert full[:cut] == short
    assert any(d.buys for d in short)


# What is refused.


def test_histories_that_are_not_sorted_or_hold_a_day_twice_are_refused():
    good = history([10.0] * 30)
    for bad in (good.iloc[::-1], good.iloc[[0, 0, *range(1, 30)]]):
        with pytest.raises(ValueError, match="A: "):
            strategy(ANY, {"A": bad}, calendar=days(30))
    calendar = days(30)
    with pytest.raises(ValueError, match="BIST 100"):
        strategy(ANY, {"A": good}, index=index_closes([1.0] * 250, calendar[-1]).iloc[::-1])
    for bad_days in (calendar[::-1], calendar + [calendar[-1]]):
        with pytest.raises(ValueError, match="trading days"):
            strategy(ANY, {"A": good}, calendar=bad_days)
    timed = good.set_axis(pd.to_datetime(good.index) + pd.Timedelta(hours=10))
    with pytest.raises(ValueError, match="days are needed"):
        strategy(ANY, {"A": timed}, calendar=calendar)


def test_a_day_that_is_no_trading_day_is_refused():
    calendar = days(30)
    with pytest.raises(ValueError, match="not a trading day"):
        strategy(ANY, {"A": history([10.0] * 30)}, first_day=date(2030, 1, 1))
    made = strategy(ANY, {"A": history([10.0] * 30)})
    with pytest.raises(ValueError, match="not a trading day"):
        made.decide(date(2020, 1, 4), ())
    with pytest.raises(ValueError, match="not a trading day"):
        made.atr(date(2020, 1, 4), "A")


def test_timestamps_at_midnight_are_days_too():
    stocks = {"A": rising(120)}
    stamped = {"A": rising(120).set_axis(pd.to_datetime(days(120)))}
    assert wanted(VERSIONS["B1"], stamped) == wanted(VERSIONS["B1"], stocks) == ["A"]
