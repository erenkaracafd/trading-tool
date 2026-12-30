"""The US rules U1 to U6 and the US account of the engine (M10-2), on made-up data.

Alone, a bar is one single price. A purchase at 100 with an ATR of 3 and a first stop of
2 ATR has a distance of 6: 500 / 6 gives 83 shares and the stop is 94.
"""

from __future__ import annotations

from dataclasses import asdict, replace
from datetime import date, timedelta

import numpy as np
import pandas as pd
import pytest

from trade_tool.indicators import TechnicalIndicators
from trade_tool.stocks.engine import US_TERMS, Terms, run
from trade_tool.stocks.model import Bar, Candidate, Decision
from trade_tool.stocks.rules import US_VERSIONS, Version, us_round_2
from trade_tool.stocks.signals import RuleStrategy

DAYS = [date(2020, 1, 1) + timedelta(days=number) for number in range(10)]


def bar(open_, high=None, low=None, close=None, split=1.0, dividend=0.0):
    close = open_ if close is None else close
    high = max(open_, close) if high is None else high
    low = min(open_, close) if low is None else low
    return Bar(open_, high, low, close, split, dividend)


def stock(*bars):
    """A stock's bars from the first day on; None is a day on which it did not trade."""
    return {day: each for day, each in zip(DAYS, bars) if each is not None}


class Rules:
    """Decides what the test says for each day."""

    def __init__(self, decisions=None):
        self.decisions = decisions or {}

    def decide(self, day, held):
        return self.decisions.get(DAYS.index(day), Decision())

    def atr(self, day, symbol):
        return 3.0


def buy(*symbols, sells=()):
    return Decision(tuple(Candidate(symbol, 100.0, 3.0) for symbol in symbols), tuple(sells))


def simulate(rules, bars, **settings):
    """A run of a US account to the last day with a bar, a first stop of 2 ATR and no other."""
    length = 1 + max(DAYS.index(day) for series in bars.values() for day in series)
    settings = {"first_stop_atr": 2.0, "trailing_stop_atr": None, "terms": US_TERMS, **settings}
    return run(DAYS[:length], bars, rules, **settings)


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
    """The closes of the index on the trading days that end with *end*."""
    return pd.Series(np.asarray(values, float), index=[d.date() for d in pd.bdate_range(end=end, periods=len(values))])


def strategy(version, histories, *, calendar=None, index=None, first_day=None):
    calendar = calendar or days(max(len(h) for h in histories.values()))
    if index is None:  # rising, so always above its average
        index = index_closes(np.arange(len(calendar) + 250) + 100.0, calendar[-1])
    return RuleStrategy(version, histories, index, calendar, first_day or calendar[0])


def wanted(version, histories, **given):
    """The purchases at the close of the last day."""
    calendar = given.get("calendar") or days(max(len(h) for h in histories.values()))
    return [c.symbol for c in strategy(version, histories, **given).decide(calendar[-1], ()).buys]


def dipped(*moves, count=260):
    """A rise of 0.1 a day, then the last days move by *moves*.

    After one fall of d, RSI(2) is 100 x 0.1 / (0.1 + d) and RSI(5) is 100 x 0.4 / (0.4 + d).
    """
    rise = 100 + 0.1 * np.arange(count - len(moves))
    return history(np.r_[rise, rise[-1] + np.cumsum(moves)])


def zigzag(count, drift=0.002, swing=0.01):
    """Closes whose returns are drift + swing and drift - swing in turn."""
    returns = drift + swing * (-1.0) ** np.arange(count - 1)
    return 100 * np.r_[1.0, np.cumprod(1 + returns)]


def trending(count=25, rows=260):
    """S01 to S25; the higher the number, the higher the drift and the rank."""
    return {f"S{n:02d}": history(zigzag(rows, 0.001 + 0.0001 * n)) for n in range(1, count + 1)}


def bars_of(histories):
    return {
        symbol: {
            row.Index: Bar(row.open, row.high, row.low, row.close, row.split, row.dividend)
            for row in frame.itertuples()
        }
        for symbol, frame in histories.items()
    }


# The terms of the US market.


def test_us_terms_charge_0_10_percent_on_each_purchase_and_sale():
    bars = {"X": stock(bar(100), bar(100), bar(110))}
    result = simulate(Rules({0: buy("X"), 1: Decision(sells=("X",))}), bars)

    (trade,) = result.trades
    assert (trade.shares, trade.exit_price) == (83, 110)
    assert trade.costs == pytest.approx(0.001 * (83 * 100 + 83 * 110))
    assert result.days[-1].cash == pytest.approx(100_000 - 83 * 100 * 1.001 + 83 * 110 * 0.999)


def test_a_us_purchase_is_limited_by_the_cash_with_0_10_percent():
    six = [f"S{number}" for number in range(6)]
    # Six take 15% each. 9,910 are left: 99 shares at 100.10, but only 98 at 100.15.
    candidates = tuple(Candidate(symbol, 100.0, 1.0) for symbol in (*six, "K"))
    bars = {symbol: stock(bar(100), bar(100)) for symbol in (*six, "K")}
    result = simulate(Rules({0: Decision(candidates)}), bars)

    assert [p.shares for p in result.positions] == [150] * 6 + [99]


def test_us_terms_pay_80_percent_of_a_dividend_and_lower_the_stop_by_all_of_it():
    bars = {"X": stock(bar(100), bar(100), bar(98, dividend=2.0))}
    (position,) = simulate(Rules({0: buy("X")}), bars).positions

    assert position.dividends == pytest.approx(83 * 2 * 0.8)
    assert position.stop == 92


@pytest.mark.parametrize("terms, exits", [(US_TERMS, [(96, "sell")]), (Terms(), [])])
def test_without_price_limits_a_day_at_one_price_below_the_last_close_sells(terms, exits):
    bars = {"X": stock(bar(100), bar(100), bar(96))}
    result = simulate(Rules({0: buy("X"), 1: Decision(sells=("X",))}), bars, terms=terms)
    assert [(t.exit_price, t.reason) for t in result.trades] == exits


def test_the_terms_say_how_many_positions_there_are():
    # X has no bar when it is to be sold, so the purchase that counted on its place lapses.
    bars = {"X": stock(bar(100), bar(100), None, bar(100))}
    bars.update({symbol: stock(*[bar(100)] * 4) for symbol in ("K", "L")})
    rules = Rules({0: buy("X", "L"), 1: buy("K", sells=("X",))})
    result = simulate(rules, bars, terms=replace(US_TERMS, max_positions=1))

    assert [t.symbol for t in result.trades] == ["X"]  # L was not even ordered
    assert result.skipped == {"full": 1} and not result.positions
    assert result.settings["max_positions"] == 1


def test_the_settings_of_a_us_run_name_its_terms():
    settings = simulate(Rules(), {"X": stock(bar(100), bar(100))}).settings

    assert (settings["cost_share"], settings["dividend_tax"], settings["max_positions"]) == (0.001, 0.2, 10)
    assert settings["price_limits"] is False and settings["trailing_stop_atr"] is None
    assert "currency" not in settings  # "USD" there means the dollar account of DEC-16


# No trailing stop.


def test_without_a_trailing_stop_a_rise_leaves_the_stop_where_it_was():
    bars = {"X": stock(bar(100), bar(100), bar(150), bar(149, low=95))}
    (position,) = simulate(Rules({0: buy("X")}), bars).positions
    assert (position.stop, position.highest) == (94, 150)


def test_without_a_trailing_stop_a_split_and_a_dividend_still_move_it():
    bars = {"X": stock(bar(100), bar(100), bar(98, dividend=2.0), bar(49, split=2.0))}
    (position,) = simulate(Rules({0: buy("X")}), bars).positions
    assert (position.stop, position.shares) == (46, 166)


# The price of a stock that ends.


@pytest.mark.parametrize("final_prices, price", [
    ({"X": 120.0}, 120.0),  # a takeover above the last close
    ({"X": 63.0}, 63.0),  # a failure below it
    ({"X": 0.0}, 0.0),  # nothing is left
    ({"Y": 1.0}, 95.0),  # no entry: the last close
])
def test_a_position_whose_bars_end_closes_at_its_final_price(final_prices, price):
    bars = {"X": stock(bar(100), bar(100), bar(96, close=95)), "Y": stock(*[bar(100)] * 5)}
    result = simulate(Rules({0: buy("X")}), bars, final_prices=final_prices)

    (trade,) = result.trades
    assert (trade.exit_day, trade.exit_price, trade.reason) == (DAYS[2], price, "bars_end")
    assert result.days[-1].cash == pytest.approx(100_000 - 83 * 100 * 1.001 + 83 * price * 0.999)


@pytest.mark.parametrize("price", [-1.0, float("nan"), float("inf")])
def test_a_final_price_that_cannot_be_true_is_refused(price):
    with pytest.raises(ValueError, match="X: the final price"):
        simulate(Rules(), {"X": stock(bar(100), bar(100))}, final_prices={"X": price})


# The versions as data.


def test_u1_to_u4_are_the_rows_of_the_table_of_dec_11():
    us = {"trend_sma": 200, "stocks_per_day": None, "volume_breaks_ties": False}
    assert US_VERSIONS == {
        "U1": Version(3.0, None, max_rsi=10, rsi_days=2, exit_sma=5, max_days=10, **us),
        "U2": Version(2.5, None, max_rsi=30, rsi_days=5, ema_pair=(50, 200), exit_sma=5, max_days=10, **us),
        "U3": Version(3.0, 4.0, rebalance_days=21, weight=0.10, return_days=252, skip_days=21,
                      deviation_days=60, kept_ranks=20, **us),
        "U4": Version(3.0, 3.5, rebalance_days=21, weight=0.10, return_days=126, skip_days=21,
                      deviation_days=60, kept_ranks=20, **us),
    }
    assert {(v.index_days, v.max_positions) for v in US_VERSIONS.values()} == {(200, 10)}


@pytest.mark.parametrize("name, u6", [
    ("U1", {"exit_sma": 10}),
    ("U2", {"exit_sma": 10}),
    ("U3", {"max_positions": 15, "weight": 1 / 15, "kept_ranks": 30}),
    ("U4", {"max_positions": 15, "weight": 1 / 15, "kept_ranks": 30}),
])
def test_u5_and_u6_differ_from_the_best_version_only_in_what_dec_11_names(name, u6):
    best = US_VERSIONS[name]
    made = us_round_2(best)

    assert list(made) == ["U5", "U6"]
    for version, changes in ((made["U5"], {"index_days": 150}), (made["U6"], u6)):
        assert {k: v for k, v in asdict(version).items() if v != asdict(best)[k]} == changes


# The purchases of U1 and U2.


@pytest.mark.parametrize("name, fall, bought", [
    ("U1", 0.92, ["A"]),  # RSI(2) 9.8
    ("U1", 0.88, []),  # RSI(2) 10.2
    ("U2", 0.94, ["A"]),  # RSI(5) 29.9
    ("U2", 0.92, []),  # RSI(5) 30.3
])
def test_u1_buys_an_rsi2_below_10_and_u2_an_rsi5_below_30(name, fall, bought):
    assert wanted(US_VERSIONS[name], {"A": dipped(-fall)}) == bought


@pytest.mark.parametrize("older, bought", [(98.0, []), (97.99, ["A"])])
def test_u1_needs_a_close_above_its_sma200(older, bought):
    # The last close is 99. With the first 100 closes at 98, the 200 closes average 99.
    close = np.r_[np.full(100, older), np.full(99, 100.0), 99.0]
    close[150] = 101.0
    assert wanted(US_VERSIONS["U1"], {"A": history(close)}) == bought


def test_u1_needs_the_200_rows_of_its_average():
    assert wanted(US_VERSIONS["U1"], {"A": dipped(-3.0, count=199)}) == []
    assert wanted(US_VERSIONS["U1"], {"A": dipped(-3.0, count=200)}) == ["A"]


def test_u2_compares_the_close_with_neither_of_its_emas():
    fallen = dipped(-9.5)  # below the EMA50 and the EMA200, still above the SMA200
    for period in (50, 200):
        assert fallen["close"].iloc[-1] < TechnicalIndicators.ema(fallen, period).iloc[-1]
    assert wanted(US_VERSIONS["U2"], {"A": fallen}) == ["A"]


def test_u2_buys_nothing_while_the_ema50_is_not_above_the_ema200():
    # A long fall, a recovery and a dip: above the SMA200 again, the EMA50 not yet above.
    recovered = history(np.r_[np.linspace(200, 100, 230), np.linspace(101, 150, 40), 135.0])
    assert wanted(replace(US_VERSIONS["U2"], ema_pair=None), {"A": recovered}) == ["A"]
    assert wanted(US_VERSIONS["U2"], {"A": recovered}) == []


def test_the_pair_of_emas_needs_the_rows_of_the_longer_one():
    version = Version(2.0, None, ema_pair=(50, 200))
    assert wanted(version, {"A": dipped(count=199)}) == []
    assert wanted(version, {"A": dipped(count=200)}) == ["A"]


def test_u1_and_u2_want_the_lowest_rsi_of_their_own_days_first():
    # A fell by 1.0 today; B fell by 4.8 yesterday and rose by 0.2 today.
    # RSI(2): A 9.1, B 9.4. RSI(5): A 29, B 12.
    stocks = {"A": dipped(-1.0), "B": dipped(-4.8, 0.2)}
    assert wanted(US_VERSIONS["U1"], stocks) == ["A", "B"]
    assert wanted(US_VERSIONS["U2"], stocks) == ["B", "A"]


def test_every_member_of_the_day_can_be_wanted_not_only_30():
    stocks = {f"S{n:02d}": dipped(-3.0) for n in range(35)}
    stocks["OUT"] = dipped(-3.0).assign(member=False)
    assert wanted(US_VERSIONS["U1"], stocks) == [f"S{n:02d}" for n in range(35)]


@pytest.mark.parametrize("name", ["U1", "U3"])
def test_a_tie_goes_to_the_median_of_value_not_to_the_relative_volume(name):
    close = dipped(-3.0)["close"] if name == "U1" else zigzag(260)

    def alike(today=1000.0, value=1000.0):
        return history(close, volume=np.r_[np.full(259, 1000.0), today], value=value)

    stocks = {"BUSY": alike(today=3000.0), "DEAR": alike(value=2000.0)}
    calendar = days(260)
    assert wanted(US_VERSIONS[name], stocks, calendar=calendar, first_day=calendar[-1]) == ["DEAR", "BUSY"]


# The sales of U1 and U2.


@pytest.mark.parametrize("index", [np.arange(280) + 100.0, 400.0 - np.arange(280)], ids=["open", "shut"])
def test_a_close_above_the_sma5_sells_a_held_stock_also_while_the_filter_is_shut(index):
    # Yesterday 93 was below the average of its 5 closes; today 97 is above it.
    close = [100.0] * 21 + [98.0, 96.0, 94.0, 93.0, 97.0]
    calendar = days(26)
    made = strategy(US_VERSIONS["U1"], {"A": history(close)}, index=index_closes(index, calendar[-1]))

    assert made.decide(calendar[10], ["A"]).sells == ()  # equal to the average is not above it
    assert made.decide(calendar[-2], ["A"]).sells == ()
    assert made.decide(calendar[-1], ["A"]).sells == ("A",)


def test_the_sale_needs_the_5_rows_of_its_average():
    for rows, sells in ((4, ()), (5, ("A",))):
        made = strategy(US_VERSIONS["U1"], {"A": history(100.0 + np.arange(rows))})
        assert made.decide(days(rows)[-1], ["A"]).sells == sells


def test_a_held_stock_that_did_not_trade_is_not_sold():
    calendar = days(30)
    rising = history(100.0 + np.arange(29), index=calendar[:-1])
    made = strategy(US_VERSIONS["U1"], {"A": rising}, calendar=calendar)
    assert made.decide(calendar[-1], ["A"]).sells == ()


def test_u1_sells_at_the_opening_after_the_sma5_and_at_the_close_of_the_10th_day():
    # Both fall by 3 on day 219 and are bought at the next opening. A jumps above its average
    # on day 223; B only drifts down.
    rise = 100 + 0.1 * np.arange(219)
    dip = rise[-1] - 3.0
    closes = {
        "A": np.r_[rise, dip, dip - 0.1, dip - 0.2, dip - 0.3, dip + 4.0 + 0.1 * np.arange(7)],
        "B": np.r_[rise, dip, dip - 0.1 * np.arange(1, 12)],
    }
    histories = {}
    for symbol, close in closes.items():
        open_ = np.r_[close[0], close[:-1]]
        histories[symbol] = history(
            close, open_=open_, high=np.maximum(open_, close) + 0.5, low=np.minimum(open_, close) - 0.5
        )
    version, calendar = US_VERSIONS["U1"], days(231)
    result = run(
        calendar[219:230], bars_of(histories), strategy(version, histories), terms=US_TERMS,
        first_stop_atr=version.first_stop_atr, trailing_stop_atr=version.trailing_stop_atr,
        max_days=version.max_days,
    )

    assert {t.symbol: (t.entry_day, t.exit_day, t.reason) for t in result.trades} == {
        "A": (calendar[220], calendar[224], "sell"),
        "B": (calendar[220], calendar[229], "max_days"),
    }
    assert {t.symbol: t.exit_price for t in result.trades} == pytest.approx({"A": dip + 4.0, "B": dip - 1.0})


# U3 and U4: ranks and rebalancing.


def walk(seed, count=300):
    return 100 * np.cumprod(1 + np.random.default_rng(seed).normal(0.001, 0.01, count))


@pytest.mark.parametrize("name, back", [("U3", 252), ("U4", 126)])
def test_u3_and_u4_rank_by_the_return_without_the_last_21_days_over_the_deviation_of_60(name, back):
    closes = {f"R{n}": walk(n) for n in range(10)}
    closes["JUMP"] = walk(10)
    closes["JUMP"][-10:] *= 1.6  # among the last 21 days: in the deviation, not in the return

    def figure(close):  # by hand
        change = close[-22] / close[-1 - back] - 1
        return change / np.std(close[-60:] / close[-61:-1] - 1, ddof=1)

    above = [symbol for symbol, close in closes.items() if close[-1] > close[-200:].mean()]
    expected = sorted(above, key=lambda symbol: -figure(closes[symbol]))
    assert len(expected) > 5 and "JUMP" in expected
    stocks = {symbol: history(close) for symbol, close in closes.items()}
    calendar = days(300)
    assert wanted(US_VERSIONS[name], stocks, calendar=calendar, first_day=calendar[-1]) == expected


@pytest.mark.parametrize("version, rows", [
    (US_VERSIONS["U3"], 253),  # the return from 252 rows ago
    (US_VERSIONS["U4"], 200),  # the SMA200
    (replace(US_VERSIONS["U3"], return_days=30, trend_sma=20), 61),  # 60 daily returns
])
def test_a_stock_is_ranked_only_with_the_rows_for_return_deviation_and_average(version, rows):
    for count, bought in ((rows - 1, []), (rows, ["A"])):
        calendar = days(count)
        stocks = {"A": history(zigzag(count))}
        assert wanted(version, stocks, calendar=calendar, first_day=calendar[-1]) == bought


def test_u3_rebalances_on_the_first_day_of_the_run_and_every_21st_trading_day():
    calendar = days(330)
    made = strategy(US_VERSIONS["U3"], {"A": history(zigzag(330))}, first_day=calendar[260])
    assert [n for n, day in enumerate(calendar) if made.decide(day, ()).buys] == [260, 281, 302, 323]


def test_u3_keeps_rank_20_and_sells_rank_21():
    calendar = days(260)
    made = strategy(US_VERSIONS["U3"], trending(), first_day=calendar[-1])  # S06 is rank 20, S05 21
    decision = made.decide(calendar[-1], ["S06", "S05"])
    assert decision.sells == ("S05",)
    assert [c.symbol for c in decision.buys[:3]] == ["S25", "S24", "S23"]


def test_u3_ranks_a_held_stock_that_left_the_index_with_the_members():
    stocks = trending()
    stocks["S06"] = stocks["S06"].assign(member=False)  # rank 20, now outside the index
    calendar = days(260)

    def sells(held, **more):
        made = strategy(US_VERSIONS["U3"], {**stocks, **more}, first_day=calendar[-1])
        return made.decide(calendar[-1], held).sells

    assert sells(["S06"]) == ()
    top = history(zigzag(260, 0.005)).assign(member=False)  # held, outside the index, rank 1
    assert sells(["S06", "TOP"], TOP=top) == ("S06",)  # pushed to rank 21


def test_u6_made_from_u3_holds_15_stocks():
    version = us_round_2(US_VERSIONS["U3"])["U6"]
    histories = trending(rows=262)
    calendar = days(262)
    result = run(
        calendar[259:], bars_of(histories), strategy(version, histories, first_day=calendar[259]),
        first_stop_atr=version.first_stop_atr, trailing_stop_atr=version.trailing_stop_atr,
        weight=version.weight, terms=replace(US_TERMS, max_positions=version.max_positions),
    )

    assert sorted(p.symbol for p in result.positions) == [f"S{n:02d}" for n in range(11, 26)]
    target = result.days[0].equity / 15  # of the close before the purchases, in whole shares
    assert all(target - p.entry_price < p.shares * p.entry_price <= target for p in result.positions)


# Splits, and nothing from after the day.


def random_history(seed, count, *, splits=(), skip=()):
    """A walk in ticks of 0.03, so that the price of a share after a 3 for 1 split is a tick too."""
    rng = np.random.default_rng(seed)
    ticks = np.maximum(np.round(1000 * np.cumprod(1 + rng.normal(0.002, 0.02, count))), 10)
    spread = rng.integers(1, 30, count)
    frame = history(
        ticks * 0.03,
        open_=(ticks + rng.integers(-10, 11, count)) * 0.03,
        high=(ticks + spread + 10) * 0.03,
        low=(ticks - spread - 10) * 0.03,
        volume=rng.integers(500, 5000, count).astype(float),
        value=rng.integers(1, 1000, count).astype(float),
        member=np.r_[np.ones(count - 40, bool), np.ones(20, bool), np.zeros(20, bool)] if seed % 3 == 0 else True,
    )
    frame = frame.astype({"split": float})
    for number, times in splits:
        frame.iloc[number, frame.columns.get_loc("split")] = times
        for name in ("open", "high", "low", "close"):
            frame.iloc[number:, frame.columns.get_loc(name)] = frame[name].iloc[number:] / times
        frame.iloc[number:, frame.columns.get_loc("volume")] = frame["volume"].iloc[number:] * times
    return frame.drop(frame.index[list(skip)])


def decisions(version, histories, calendar, **given):
    """The decision at every close, with three held stocks that change from day to day."""
    made = strategy(version, histories, calendar=calendar, **given)
    return [
        made.decide(day, [f"R{n}" for n in range(number % 5, number % 5 + 3)])
        for number, day in enumerate(calendar)
    ]


@pytest.mark.parametrize("version", US_VERSIONS.values(), ids=US_VERSIONS)
def test_nothing_after_a_day_changes_its_decision(version):
    count, cut = 520, 450
    stocks = {f"R{n}": random_history(n, count, splits=[(480, 3.0)] if n % 2 else [], skip=[n, 300 + n])
              for n in range(12)}
    calendar = days(count)
    closes = 100 * np.cumprod(1 + np.random.default_rng(99).normal(0.001, 0.01, count + 250))
    closes = index_closes(closes, calendar[-1])
    before = {symbol: h[h.index <= calendar[cut - 1]] for symbol, h in stocks.items()}
    full = decisions(version, stocks, calendar, index=closes)
    short = decisions(version, before, calendar[:cut], index=closes[: calendar[cut - 1]])
    assert full[:cut] == short
    assert any(d.buys for d in short) and any(d.sells for d in short)


@pytest.mark.parametrize("version", US_VERSIONS.values(), ids=US_VERSIONS)
def test_a_split_changes_no_decision(version):
    count = 520
    plain = {f"R{n}": random_history(n, count) for n in range(12)}
    split = dict(plain)
    split["R1"] = random_history(1, count, splits=[(360, 3.0)])
    split["R2"] = random_history(2, count, splits=[(100, 3.0), (433, 3.0)])
    split["R3"] = random_history(3, count, splits=[(500, 1.5)])
    got = [
        [([c.symbol for c in d.buys], d.sells) for d in decisions(version, stocks, days(count))]
        for stocks in (plain, split)
    ]
    assert sum(len(buys) for buys, _ in got[0]) > 10  # there is something to compare
    assert got[0] == got[1]
