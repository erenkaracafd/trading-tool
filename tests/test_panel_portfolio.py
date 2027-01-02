"""The purchases entered by hand (#272): their file and what they have brought.  Made-up data."""

from __future__ import annotations

import json
import os
from dataclasses import astuple, replace
from datetime import date, datetime
from decimal import Decimal

import pandas as pd
import pytest

from trade_tool.panel.portfolio import calculate_portfolio, open_by_day
from trade_tool.panel.positions import MoreThanHeld, Position, PositionFile, PositionFileError


def held(instrument="EQUITY:XNAS:AAPL", quantity="1", price="100", day="2026-06-01", stop=None,
         sold=None, number="made-up"):
    """A made-up position; *sold* is its sale price and day."""
    sold_price, sold_day = sold or (None, None)
    return Position(
        number, instrument, Decimal(quantity), Decimal(price), date.fromisoformat(day),
        Decimal(stop) if stop else None, Decimal(sold_price) if sold else None,
        date.fromisoformat(sold_day) if sold else None,
    )


def series(values: dict) -> pd.Series:
    return pd.Series(list(values.values()), index=pd.to_datetime(list(values), utc=True),
                     dtype=float)


RATE = {"2026-06-01": 40, "2026-09-01": 45, "2026-12-31": 50}
SPY = {"2026-06-01": 600, "2026-09-01": 630, "2026-12-31": 660}
BIST = {"2026-06-01": 10_000, "2026-09-01": 12_000, "2026-12-31": 13_000}


def calculate(positions, closes, rate=RATE, spy=SPY, bist=BIST):
    return calculate_portfolio(
        positions,
        closes={name: series(values) for name, values in closes.items()},
        dollar_in_lira=series(rate),
        indexes={"SPY": (series(spy), "USD"), "BIST100": (series(bist), "TRY")},
    )


def close(expected):
    return pytest.approx(expected, abs=0.005)


# ---- the calculation ---------------------------------------------------------------------


def test_the_example_of_the_issue():
    positions = [
        held("EQUITY:XIST:THYAO", "100", "300", "2026-06-01"),
        held("EQUITY:XNAS:AAPL", "2", "200", "2026-09-01"),
    ]
    closes = {
        "EQUITY:XIST:THYAO": {"2026-06-01": 300, "2026-09-01": 300, "2026-12-31": 360},
        "EQUITY:XNAS:AAPL": {"2026-09-01": 200, "2026-12-31": 230},
    }

    result = calculate(positions, closes)

    thyao, aapl = result.positions
    assert (thyao.cost, thyao.cost_try, thyao.cost_usd) == (30_000, 30_000, 750)
    assert (thyao.value, thyao.value_try, thyao.value_usd) == (36_000, 36_000, 720)
    assert (thyao.gain_pct, thyao.gain_pct_try, thyao.gain_pct_usd) == (
        close(20), close(20), close(-4))
    assert (aapl.cost, aapl.cost_usd, aapl.cost_try) == (400, 400, 18_000)
    assert (aapl.value, aapl.value_usd, aapl.value_try) == (460, 460, 23_000)
    assert (aapl.gain_pct, aapl.gain_pct_usd, aapl.gain_pct_try) == (
        close(15), close(15), close(27.78))
    assert thyao.index_gain_pct == {"SPY": close(10), "BIST100": close(4)}
    assert aapl.index_gain_pct == {"SPY": close(4.76), "BIST100": close(-2.5)}

    both = result.open_totals
    assert (both.cost_usd, both.value_usd, both.gain_pct_usd) == (1150, 1180, close(2.61))
    assert (both.cost_try, both.value_try, both.gain_pct_try) == (48_000, 59_000, close(22.92))
    assert both.index_value_usd == {"SPY": close(1244.05), "BIST100": close(1170)}
    assert both.index_gain_pct == {"SPY": close(8.18), "BIST100": close(1.74)}
    assert (both.without_stop, thyao.waiting, thyao.fits_the_day) == (2, False, True)


@pytest.mark.parametrize("closes, waiting, value", [
    # bought on a Saturday: until the close of Monday it is like a purchase of today
    ({"2026-06-05": 198}, True, 200),
    ({"2026-06-05": 198, "2026-06-08": 210}, False, 210),
])
def test_a_purchase_without_a_close_since_keeps_its_cost(closes, waiting, value):
    result = calculate([held(price="200", day="2026-06-06")], {"EQUITY:XNAS:AAPL": closes},
                       rate={"2026-06-05": 40}, spy={"2026-06-05": 600, "2026-06-08": 606})

    [one] = result.positions
    assert (one.waiting, one.value, one.value_try) == (waiting, value, value * 40)
    assert one.gain_pct == close((value / 200 - 1) * 100)
    assert one.fits_the_day  # against the close of Friday
    assert one.index_gain_pct["SPY"] == close(0 if waiting else 1)
    assert (result.open_totals.value_usd, result.worst_fall_pct) == (value, 0)


@pytest.mark.parametrize("first_close, fall", [("2026-06-15", close(20)), ("2026-06-16", None)])
def test_closes_that_begin_long_after_a_purchase_give_no_largest_fall(first_close, fall):
    result = calculate([held()], {"EQUITY:XNAS:AAPL": {first_close: 80}})

    [one] = result.positions
    assert (one.value, one.worst_fall_pct, result.worst_fall_pct) == (80, fall, fall)


@pytest.mark.parametrize("stop, closes, sold, at_stop", [
    (None, {"2026-06-01": 80}, None, False),
    ("90", {"2026-06-01": 90.01}, None, False),
    ("90", {"2026-06-01": 90}, None, True),
    ("90", {"2026-06-01": 80}, None, True),
    ("90", {"2026-06-01": 80, "2026-06-02": 95}, None, False),  # only the last close counts
    ("434.1", {"2026-06-01": 434.1000061}, None, True),  # 434,10 as Yahoo gives it
    ("90", {"2026-05-29": 80}, None, False),  # no close since the purchase: it waits
    ("90", None, None, False),  # no closes at all
    ("90", {"2026-06-01": 80}, ("80", "2026-09-01"), False),
], ids=["no-stop", "above", "at", "below", "back-above", "noise", "waiting", "no-closes", "sold"])
def test_whether_the_last_close_of_a_holding_is_at_its_stop(stop, closes, sold, at_stop):
    known = {} if closes is None else {"EQUITY:XNAS:AAPL": closes}

    [one] = calculate([held(stop=stop, sold=sold)], known).positions

    assert one.at_stop is at_stop


def test_an_instrument_without_prices_has_no_value_and_the_rest_is_calculated():
    positions = [held(), held("EQUITY:XNYS:KO", number="other", stop="90")]

    result = calculate(positions, {"EQUITY:XNAS:AAPL": {"2026-06-01": 110}})

    known, unknown = result.positions
    assert (unknown.value, unknown.value_try, unknown.gain_pct, unknown.worst_fall_pct) == (
        None, None, None, None)
    assert (unknown.cost_usd, unknown.index_gain_pct["SPY"], unknown.waiting) == (
        100, close(10), False)
    assert known.value == 110
    totals = result.open_totals
    assert (totals.cost_usd, totals.value_usd, totals.without_stop) == (100, 110, 1)
    assert totals.index_value_usd["SPY"] == close(110)
    assert totals.open_risk_usd == 0


def test_a_sale():
    sold = held(sold=("80", "2026-09-01"))

    result = calculate([sold], {"EQUITY:XNAS:AAPL": {"2026-06-01": 120, "2026-12-31": 500}})

    [one] = result.positions
    assert (one.value, one.value_try, one.gain_pct) == (80, 80 * 45, close(-20))
    assert (one.gain_pct_try, one.waiting) == (close(-10), False)
    assert one.worst_fall_pct == close(100 * (1 - 80 / 120))  # down to the sale price
    assert one.index_gain_pct["SPY"] == close(5)  # 600 to 630, not to the end
    sums = result.sold_totals
    assert (sums.cost_usd, sums.value_usd, sums.cost_try, sums.value_try) == (100, 80, 4000, 3600)
    assert (result.open_totals.cost_usd, result.open_totals.gain_pct_usd) == (0, None)
    assert result.worst_fall_pct == close(100 * (1 - 80 / 120))


@pytest.mark.parametrize("stop, last, risk, without_stop", [
    ("120", 150, 60, 0),  # a raised stop, above the price paid
    ("90", 85, 0, 0),  # a broken stop
    (None, 150, 0, 1),
])
def test_the_open_risk_down_to_the_stops(stop, last, risk, without_stop):
    result = calculate([held(quantity="2", stop=stop)], {"EQUITY:XNAS:AAPL": {"2026-06-01": last}})

    totals = result.open_totals
    assert (totals.open_risk_usd, totals.open_risk_try, totals.without_stop) == (
        risk, risk * 50, without_stop)  # a dollar costs 50 lira at the end


def test_a_fall_is_not_hidden_by_a_later_purchase():
    positions = [held(), held("EQUITY:XNYS:KO", price="50", day="2026-06-03", number="other")]
    closes = {
        "EQUITY:XNAS:AAPL": {"2026-06-01": 100, "2026-06-02": 50, "2026-06-04": 25},
        "EQUITY:XNYS:KO": {"2026-06-03": 50, "2026-06-04": 25},
    }

    result = calculate(positions, closes)

    # a half on the first position, then a half on both; the money added hides neither
    assert result.worst_fall_pct == close(75)
    assert [one.worst_fall_pct for one in result.positions] == [close(75), close(50)]


def test_the_dollar_rate_moves_a_stock_in_lira():
    stock = held("EQUITY:XIST:THYAO", price="300")

    result = calculate([stock], {"EQUITY:XIST:THYAO": {"2026-06-01": 300}},
                       rate={"2026-06-01": 40, "2026-06-02": 50, "2026-06-03": 40})

    assert result.positions[0].worst_fall_pct == 0  # no fall in lira
    assert result.worst_fall_pct == close(20)  # 7.50 dollars were 6 dollars on the second day


@pytest.mark.parametrize("price, fits", [
    ("125", True), ("126", False), ("75", True), ("74", False), ("1000", False),
])
def test_a_price_far_from_the_close_of_its_day_is_asked_about(price, fits):
    result = calculate([held(price=price)], {"EQUITY:XNAS:AAPL": {"2026-06-01": 100}})

    assert result.positions[0].fits_the_day is fits


def test_a_missing_index_or_one_that_begins_later_gives_no_comparison():
    result = calculate_portfolio(
        [held()],
        closes={"EQUITY:XNAS:AAPL": series({"2026-06-01": 110})},
        dollar_in_lira=series(RATE),
        indexes={"SPY": (series({"2026-06-02": 600}), "USD"), "BIST100": (None, "TRY")},
    )

    assert result.positions[0].index_gain_pct == {"SPY": None, "BIST100": None}
    assert result.open_totals.index_value_usd == {"SPY": None, "BIST100": None}
    assert result.open_totals.index_gain_pct == {"SPY": None, "BIST100": None}
    assert result.open_totals.value_usd == 110


def test_without_a_dollar_rate_only_the_other_money_is_missing():
    result = calculate([held()], {"EQUITY:XNAS:AAPL": {"2026-06-01": 90}}, rate={})

    totals = result.open_totals
    assert (totals.cost_usd, totals.value_usd, totals.cost_try, totals.value_try) == (
        100, 90, None, None)
    assert result.worst_fall_pct == close(10)


def test_nothing_entered():
    result = calculate([], {})

    assert result.positions == [] and result.worst_fall_pct is None
    assert (result.open_totals.cost_usd, result.open_totals.value_try) == (0, 0)
    assert (result.open_totals.gain_pct_usd, result.open_totals.open_risk_try) == (None, 0)
    assert (result.sold_totals.value_usd, result.sold_totals.gain_pct_try) == (0, None)


# ---- the open purchases by day (#290) ----------------------------------------------------


THE_TWO = [  # the purchases of the example, on different days: one in lira, one in dollars
    held("EQUITY:XIST:THYAO", "100", "300", "2026-06-01"),
    held("EQUITY:XNAS:AAPL", "2", "200", "2026-09-01"),
]
THEIR_CLOSES = {
    "EQUITY:XIST:THYAO": {"2026-06-01": 300, "2026-09-01": 300, "2026-12-31": 360},
    "EQUITY:XNAS:AAPL": {"2026-09-01": 200, "2026-12-31": 230},
}


def open_days(positions, closes, rate=RATE, spy=SPY, bist=BIST):
    """The figures of *positions*, and the open ones together by day."""
    given = {
        "closes": {name: series(values) for name, values in closes.items()},
        "dollar_in_lira": series(rate),
        "indexes": {"SPY": (series(spy), "USD"), "BIST100": (series(bist), "TRY")},
    }
    result = calculate_portfolio(positions, **given)
    return result, open_by_day(result, **given)


def test_the_open_purchases_by_day():
    # on 1 October there is only a dollar rate: the last closes count, changed at that rate
    _, days = open_days(THE_TWO, THEIR_CLOSES, rate={**RATE, "2026-10-01": 48})

    assert list(days.index) == [
        date(2026, 6, 1), date(2026, 9, 1), date(2026, 10, 1), date(2026, 12, 31)]
    assert days.to_dict("list") == {
        "cost": close([750, 1150, 1150, 1150]),
        "value": close([750, 1066.67, 1025, 1180]),
        "SPY": close([750, 1187.5, 1187.5, 1244.05]),
        "BIST100": close([750, 1200, 1125, 1170]),
    }


def test_the_last_point_of_each_line_is_the_figure_of_the_open_purchases():
    # each source ends on another day, SPY last of all, and what is sold does not count
    sold = held("EQUITY:XNAS:MSFT", "1", "50", "2026-05-01", sold=("80", "2026-07-01"))
    closes = {"EQUITY:XIST:THYAO": {"2026-06-01": 300, "2026-12-29": 330},
              "EQUITY:XNAS:AAPL": {"2026-09-01": 200, "2026-12-31": 230},
              "EQUITY:XNAS:MSFT": {"2026-05-01": 50, "2026-07-01": 80}}

    result, days = open_days([sold, *THE_TWO], closes,
                             rate={"2026-05-01": 39, "2026-06-01": 40, "2026-12-30": 50},
                             spy={**SPY, "2027-01-04": 700})

    assert (days.index[0], days.index[-1]) == (date(2026, 6, 1), date(2026, 12, 31))
    both = result.open_totals
    assert days.iloc[-1].to_dict() == pytest.approx(
        {"cost": both.cost_usd, "value": both.value_usd, **both.index_value_usd})


@pytest.mark.parametrize("series_of_index, columns", [
    ({"bist": {}}, ["cost", "value", "SPY"]),
    ({"spy": {"2026-09-01": 630, "2026-12-31": 660}}, ["cost", "value", "BIST100"]),
], ids=["no-bist", "spy-begins-after-a-purchase"])
def test_an_index_that_cannot_be_told_has_no_line(series_of_index, columns):
    _, days = open_days(THE_TWO, THEIR_CLOSES, **series_of_index)

    assert list(days.columns) == columns


def test_without_a_close_a_purchase_is_worth_what_it_cost_at_the_rate_of_the_day():
    # bought on a Saturday: the first close since is that of Monday
    one = held("EQUITY:XIST:THYAO", "1", "300", "2026-06-06")

    _, days = open_days([one], {"EQUITY:XIST:THYAO": {"2026-06-05": 290, "2026-06-08": 310}},
                        rate={"2026-06-05": 40, "2026-06-07": 50},
                        spy={"2026-06-05": 600}, bist={"2026-06-05": 10_000})

    assert list(days.index) == [date(2026, 6, 6), date(2026, 6, 7), date(2026, 6, 8)]
    assert list(days["cost"]) == close([7.5, 7.5, 7.5])
    assert list(days["value"]) == close([7.5, 6, 6.2])


# ---- the file ----------------------------------------------------------------------------


def entry(**changes):
    values = {"id": "one", "instrument": "EQUITY:XNAS:AAPL", "quantity": Decimal("1"),
              "price": Decimal("100"), "day": date(2026, 6, 1)}
    return Position(**{**values, **changes})


@pytest.mark.parametrize("changes", [
    {"quantity": Decimal("0")}, {"quantity": Decimal("-1")}, {"quantity": Decimal("NaN")},
    {"quantity": Decimal("Infinity")}, {"quantity": 1.5}, {"quantity": None},
    {"price": Decimal("0")}, {"price": Decimal("-1")}, {"price": Decimal("NaN")},
    {"stop": Decimal("0")}, {"stop": Decimal("-5")},
    {"day": datetime(2026, 6, 1)}, {"day": "2026-06-01"},
    {"sold_price": Decimal("90")}, {"sold_day": date(2026, 7, 1)},
    {"sold_price": Decimal("0"), "sold_day": date(2026, 7, 1)},
    {"sold_price": Decimal("90"), "sold_day": date(2026, 5, 31)},
    {"instrument": "AAPL"}, {"instrument": "EQUITY:XNAS:aapl"}, {"id": ""},
])
def test_refused_entries(changes):
    with pytest.raises(ValueError):
        entry(**changes)


def test_a_missing_file_is_empty_and_is_not_made(tmp_path):
    store = PositionFile(tmp_path / "panel" / "positions.json")

    assert store.load() == []
    assert list(tmp_path.iterdir()) == []


def test_the_file_keeps_every_digit_and_the_order(tmp_path):
    path = tmp_path / "panel" / "positions.json"
    first = PositionFile(path).add(
        instrument="CRYPTO:BINANCE:SPOT:BTC-USDT", quantity=Decimal("0.123456789012345678901"),
        price=Decimal("1E+5"), day=date(2026, 6, 1),
    )
    second = PositionFile(path).add(
        instrument="EQUITY:XIST:THYAO", quantity=Decimal("100"), price=Decimal("300.10"),
        day=date(2026, 6, 2), stop=Decimal("320"), sold_price=Decimal("330"),
        sold_day=date(2026, 6, 2),
    )

    loaded = PositionFile(path).load()

    assert loaded == [first, second] and first.id != second.id
    assert str(loaded[1].price) == "300.10"
    text = json.loads(path.read_text(encoding="utf-8"))
    assert text["version"] == 1
    assert text["positions"][0]["quantity"] == "0.123456789012345678901"


def test_replace_and_remove_and_the_copy_of_the_version_before(tmp_path):
    path = tmp_path / "positions.json"
    copy = tmp_path / "positions.previous.json"
    store = PositionFile(path)
    one = store.add(instrument="EQUITY:XNAS:AAPL", quantity=Decimal("1"), price=Decimal("100"),
                    day=date(2026, 6, 1))
    assert not copy.exists()  # there was no version before
    two = store.add(instrument="EQUITY:XNYS:KO", quantity=Decimal("2"), price=Decimal("50"),
                    day=date(2026, 6, 1))
    assert PositionFile(copy).load() == [one]

    raised = Position(one.id, one.instrument, one.quantity, one.price, one.day, Decimal("110"))
    store.replace(raised)
    assert store.load() == [raised, two]
    assert PositionFile(copy).load() == [one, two]

    store.remove(one.id)
    assert store.load() == [two]
    assert sorted(file.name for file in tmp_path.iterdir()) == [
        "positions.json", "positions.previous.json"]


@pytest.mark.parametrize("call", [
    lambda store: store.remove("nobody"),
    lambda store: store.replace(entry(id="nobody")),
    lambda store: store.sell("nobody", Decimal("1"), Decimal("1"), date(2026, 6, 1)),
])
def test_an_unknown_id_changes_nothing(tmp_path, call):
    path = tmp_path / "positions.json"
    store = PositionFile(path)
    with pytest.raises(ValueError):
        call(store)
    assert not path.exists()
    store.add(instrument="EQUITY:XNAS:AAPL", quantity=Decimal("1"), price=Decimal("1"),
              day=date(2026, 6, 1))
    before = path.read_bytes()

    with pytest.raises(ValueError):
        call(store)

    assert path.read_bytes() == before


@pytest.mark.parametrize("step, calls_before_it_fails", [
    ("fsync", 0), ("replace", 0),  # the copy of the version before
    ("fsync", 1), ("replace", 1),  # the new version itself
])
def test_an_interrupted_write_leaves_the_version_before(
    tmp_path, monkeypatch, step, calls_before_it_fails
):
    path = tmp_path / "positions.json"
    store = PositionFile(path)
    for price in ("1", "2"):
        store.add(instrument="EQUITY:XNAS:AAPL", quantity=Decimal("1"), price=Decimal(price),
                  day=date(2026, 6, 1))
    before = store.load()
    real, left = getattr(os, step), [calls_before_it_fails]

    def broken(*args):
        if not left[0]:
            raise OSError("the power went out")
        left[0] -= 1
        return real(*args)

    monkeypatch.setattr(os, step, broken)
    with pytest.raises(PositionFileError):
        store.remove(before[0].id)
    monkeypatch.undo()

    assert store.load() == before
    assert sorted(file.name for file in tmp_path.iterdir()) == [
        "positions.json", "positions.previous.json"]


# ---- selling all or a part (#303) --------------------------------------------------------


def two_purchases(path):
    """120 shares of one stock, and another purchase before them."""
    store = PositionFile(path)
    return store, [
        store.add(instrument=instrument, quantity=Decimal(quantity), price=Decimal("12.345"),
                  day=date(2026, 6, 1), stop=Decimal("11"))
        for instrument, quantity in (("EQUITY:XNYS:KO", "2"), ("EQUITY:XNAS:AAPL", "120"))
    ]


def sold_on(store, one, quantity):
    store.sell(one.id, Decimal(quantity), Decimal("15"), date(2026, 9, 1))


def test_a_part_sold_stands_before_the_rest_which_keeps_the_id(tmp_path):
    store, (other, one) = two_purchases(tmp_path / "positions.json")

    sold_on(store, one, "40")

    kept, sold, rest = store.load()
    assert kept == other and rest == replace(one, quantity=Decimal("80"))
    assert sold == replace(one, id=sold.id, quantity=Decimal("40"), sold_price=Decimal("15"),
                           sold_day=date(2026, 9, 1))
    assert sold.id not in (one.id, other.id)
    # one write: the version before holds the whole purchase
    assert PositionFile(tmp_path / "positions.previous.json").load() == [other, one]

    sold_on(store, one, "30")  # of the rest

    assert [(each.quantity, each.sold_day is None) for each in store.load()] == [
        (2, True), (40, False), (30, False), (50, True)]
    assert store.load()[-1].id == one.id


def test_all_of_a_purchase_is_sold_in_its_place(tmp_path):
    store, (other, one) = two_purchases(tmp_path / "positions.json")

    sold_on(store, one, "120")

    assert store.load() == [
        other, replace(one, sold_price=Decimal("15"), sold_day=date(2026, 9, 1))]


@pytest.mark.parametrize("before, quantity, error", [
    ((), "120.001", MoreThanHeld),
    (("100",), "21", MoreThanHeld),  # what is held is what the file says
    (("120",), "1", ValueError),  # sold already
])
def test_more_than_is_held_is_not_sold(tmp_path, before, quantity, error):
    path = tmp_path / "positions.json"
    store, (_, one) = two_purchases(path)
    for each in before:
        sold_on(store, one, each)
    kept = path.read_bytes()

    with pytest.raises(error):
        sold_on(store, one, quantity)

    assert path.read_bytes() == kept


@pytest.mark.parametrize("step", ["fsync", "replace"])
def test_a_sale_that_cannot_be_written_leaves_the_purchase_whole(tmp_path, monkeypatch, step):
    store, (other, one) = two_purchases(tmp_path / "positions.json")
    real, calls = getattr(os, step), []

    def broken(*args):
        calls.append(args)
        if len(calls) == 2:  # the new version, after the copy of the one before
            raise OSError("the power went out")
        return real(*args)

    monkeypatch.setattr(os, step, broken)
    with pytest.raises(PositionFileError):
        sold_on(store, one, "40")
    monkeypatch.undo()

    assert store.load() == [other, one]


def test_a_purchase_sold_in_two_parts_gives_the_figures_of_one_sold_at_once(tmp_path):
    closes = {"EQUITY:XNAS:AAPL": {"2026-06-01": 120, "2026-09-01": 90, "2026-12-31": 500}}
    figures = []
    for number, parts in enumerate((("5",), ("2", "3"))):
        store = PositionFile(tmp_path / f"{number}.json")
        one = store.add(instrument="EQUITY:XNAS:AAPL", quantity=Decimal("5"),
                        price=Decimal("100"), day=date(2026, 6, 1))
        for quantity in parts:
            sold_on(store, one, quantity)
        figures.append(calculate(store.load(), closes))

    at_once, in_parts = figures
    assert astuple(in_parts.sold_totals) == pytest.approx(astuple(at_once.sold_totals))
    assert in_parts.worst_fall_pct == close(at_once.worst_fall_pct)


def stored(**changes) -> str:
    fields = {"id": "one", "instrument": "EQUITY:XNAS:AAPL", "quantity": "1", "price": "100",
              "day": "2026-06-01", "stop": None, "sold_price": None, "sold_day": None}
    return json.dumps({"version": 1, "positions": [{**fields, **changes}]})


@pytest.mark.parametrize("content", [
    "", "not JSON", "[]",
    '{"version": 2, "positions": []}',
    '{"version": 1, "positions": {}}',
    '{"version": 1, "positions": [], "version": 1}',
    stored(quantity=1.5),  # an amount that is not text
    stored(quantity="many"),
    stored(price="-1"),
    stored(note="hello"),
    json.dumps({"version": 1, "positions": 2 * json.loads(stored())["positions"]}),  # same id
])
def test_a_broken_file_is_never_overwritten(tmp_path, content):
    path = tmp_path / "positions.json"
    copy = tmp_path / "positions.previous.json"
    path.write_text(content, encoding="utf-8")
    copy.write_text(stored(), encoding="utf-8")
    store = PositionFile(path)

    with pytest.raises(PositionFileError):
        store.load()
    with pytest.raises(PositionFileError):
        store.add(instrument="EQUITY:XNAS:AAPL", quantity=Decimal("1"), price=Decimal("1"),
                  day=date(2026, 6, 1))

    assert path.read_text(encoding="utf-8") == content
    assert copy.read_text(encoding="utf-8") == stored()


def test_the_paper_ledger_is_refused(tmp_path):
    with pytest.raises(ValueError):
        PositionFile(tmp_path / "Trades.json")
