"""The data of the US test, built from made-up stored prices (M10-3, #259)."""

from __future__ import annotations

import json
from collections import defaultdict

import pandas as pd
import pytest

from trade_tool.market_data import us_history
from trade_tool.stocks import data, us_prepare

DAYS = [f"{day:%Y-%m-%d}" for day in pd.bdate_range("2022-10-03", periods=120)]
AUCTIONS = "2023-01-24"
END = ""  # a stay that goes on


def bar(price, volume=1000.0, **values) -> dict:
    return {"open": price, "high": price, "low": price, "close": price, "volume": volume,
            "average": price, **values}


def series(base, days=DAYS) -> dict:
    """Bars of one company: each day another close and volume, unlike those of another base."""
    return {day: bar(round(base + DAYS.index(day) / 100, 2), base * 1000 + DAYS.index(day))
            for day in days}


def flat(price, days=DAYS) -> dict:
    """Bars at one price; the volume tells the companies and the days apart."""
    return {day: bar(price, price * 1000 + DAYS.index(day)) for day in days}


def table(path, rows) -> None:
    lines = ["day,open,high,low,close,volume,trades,average"]
    names = ("open", "high", "low", "close", "volume")
    lines += [",".join([day, *(str(r[name]) for name in names), "9", str(r["average"])])
              for day, r in rows.items()]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


class Source:
    """What ``us_history`` stores, made up."""

    def __init__(self, folder):
        self.folder = folder
        self.stays, self.new, self.minutes, self.events = {}, {}, {}, []
        self.actions = defaultdict(list)
        self.spy = series(300)

    def stay(self, ticker, rows, start="2016-01-01", end=END):
        self.stays[ticker, start] = end, rows
        return rows

    def event(self, day, kind, ticker, other="", ratio=""):
        self.events.append(f"{day},{kind},{ticker},{other},{ratio},https://example.org,")

    def dividend(self, ticker, day, rate, **fields):
        self.actions["cash_dividends"].append(
            {"symbol": ticker, "ex_date": day, "rate": rate, **fields})

    def split(self, ticker, day, new, old=1):
        kind = "forward_splits" if new > old else "reverse_splits"
        self.actions[kind].append(
            {"symbol": ticker, "ex_date": day, "new_rate": new, "old_rate": old})

    def merger(self, ticker, day, rate):
        self.actions["cash_mergers"].append(
            {"acquiree_symbol": ticker, "effective_date": day, "rate": rate})

    def write(self):
        for name in ("bars", "new", "minutes"):
            (self.folder / name).mkdir(parents=True, exist_ok=True)
        members = [f"{ticker},x,{start},{end}" for (ticker, start), (end, _) in self.stays.items()]
        (self.folder / "members.csv").write_text(
            "\n".join(["ticker,company,start_date,end_date", *members]) + "\n", encoding="utf-8")
        table(self.folder / "bars" / "SPY.csv", self.spy)
        for (ticker, start), (_, rows) in self.stays.items():
            table(self.folder / "bars" / f"{ticker}_{start}.csv", rows)
        for (ticker, day), rows in self.new.items():
            table(self.folder / "new" / f"{ticker}_{day}.csv", rows)
        for (ticker, day), rows in self.minutes.items():
            lines = ["time,high,low,average"]
            lines += [f"{9 + (30 + n) // 60:02}:{(30 + n) % 60:02},{high},{low},{average}"
                      for n, (high, low, average) in enumerate(rows)]
            (self.folder / "minutes" / f"{ticker}_{day}.csv").write_text(
                "\n".join(lines) + "\n", encoding="utf-8")
        (self.folder / "actions.json").write_text(json.dumps(self.actions), encoding="utf-8")
        (self.folder / "fetch.json").write_text("{}\n", encoding="utf-8")
        us_history.EVENTS.write_text(
            "\n".join(["day,kind,ticker,other,ratio,source,note", *self.events]) + "\n",
            encoding="utf-8")


@pytest.fixture
def source(tmp_path, monkeypatch):
    monkeypatch.setattr(us_history, "EVENTS", tmp_path / "us_events.csv")
    return Source(tmp_path / "us")


def run(source, output="out") -> int:
    target = source.folder.parent / output
    return us_prepare.main(["--source", str(source.folder), "--output", str(target)])


def build(source):
    """The market of the built folder, and its check."""
    source.write()
    assert run(source) == 0
    out = source.folder.parent / "out"
    check = json.loads((out / "check.json").read_text(encoding="utf-8"))
    return data.read(out, data.US_MARKET_COLUMNS), check


def failed(source, capsys) -> str:
    source.write()
    capsys.readouterr()
    assert run(source) == 1
    shown = capsys.readouterr()
    assert shown.out == "" and shown.err.startswith("FAILED: ") and shown.err.count("\n") == 1
    assert not (source.folder.parent / "out").exists()
    return shown.err


def column(market, code, name) -> dict:
    frame = market.stocks[code]
    return dict(zip((f"{day:%Y-%m-%d}" for day in frame.index), frame[name].tolist()))


# One history per company


def test_more_than_21_days_without_a_row_cut_a_history(source):
    source.stay("AAA", series(10, DAYS[:30] + DAYS[52:]))  # 22 days are missing
    source.stay("BBB", series(20, DAYS[:30] + DAYS[51:]))  # 21
    source.stay("CCC", series(30, DAYS[:30] + DAYS[60:]), start=DAYS[60])  # the first part is out
    source.stay("DDD", series(40, DAYS) | {day: bar(1, 0) for day in DAYS[30:60]})  # without volume

    market, _ = build(source)

    assert sorted(market.stocks) == ["AAA", "AAA-2022", "BBB", "CCC", "DDD", "DDD-2022"]
    assert list(column(market, "AAA-2022", "close")) == DAYS[:30]
    assert list(column(market, "CCC", "close")) == DAYS[60:]


def test_a_new_company_under_the_same_ticker_cuts_a_history_without_a_pause(source):
    source.stay("FOXA", series(10, DAYS[:40]) | series(20, DAYS[40:]))
    source.event(DAYS[40], "new_company", "FOXA")

    market, _ = build(source)

    assert sorted(market.stocks) == ["FOXA", "FOXA-2022"]
    assert list(column(market, "FOXA-2022", "close")) == DAYS[:40]
    assert list(column(market, "FOXA", "close")) == DAYS[40:]
    assert set(column(market, "FOXA-2022", "member").values()) == {1}


@pytest.mark.parametrize(("shared", "unlike", "companies"), [
    (20, 0, 1), (19, 0, 2), (40, 2, 1), (50, 3, 2),
])
def test_equal_closes_and_volumes_make_one_company(source, shared, unlike, companies):
    rows = series(10, DAYS[:shared])
    source.stay("FB", rows, end=DAYS[10])
    source.stay("META", {day: dict(row) for day, row in rows.items()}, start=DAYS[10])
    for number, day in enumerate(DAYS[:unlike]):
        other = source.stays["META", DAYS[10]][1][day]
        for name in ("volume",) if number % 2 else ("close", "high"):
            other[name] += 1

    market, check = build(source)

    assert len(market.stocks) == companies
    if companies == 1:
        assert list(market.stocks) == ["META"]
        assert check["lists"]["companies_with_several_tickers"] == [
            {"code": "META", "tickers": ["FB", "META"]}]


def test_the_parts_at_a_change_of_ticker_are_one_company(source):
    # IR became TT on day 40, and IR went to another company; the stay of TT begins a day later.
    source.stay("IR", series(10, DAYS[:40]) | series(50, DAYS[40:]), end=DAYS[40])
    source.stay("TT", series(20, DAYS[40:]), start=DAYS[41])
    source.event(DAYS[40], "ticker_change", "IR", "TT", 0.5)
    source.dividend("TT", DAYS[40], 1.0)  # a change begins the stay of the new ticker on its day

    market, check = build(source)

    assert list(market.stocks) == ["TT"]
    assert list(column(market, "TT", "close")) == DAYS
    member = column(market, "TT", "member")
    assert member[DAYS[40]] == 0 and sum(member.values()) == len(DAYS) - 1
    assert column(market, "TT", "split")[DAYS[40]] == 0.5
    assert column(market, "TT", "dividend")[DAYS[40]] == 0.5  # for a share of the day before
    assert check["lists"]["companies_with_several_tickers"] == [
        {"code": "TT", "tickers": ["IR", "TT"]}]


def test_two_changes_on_one_day_sort_out_two_classes(source):
    a, c = series(10), series(20)
    before, after = DAYS[:40], DAYS[40:]
    source.stay("UA", {day: a[day] for day in before} | {day: c[day] for day in after})
    source.stay("UAA", {day: c[day] for day in before} | {day: a[day] for day in after})
    source.stay("UA.C", {day: dict(c[day]) for day in before}, end=DAYS[40])
    source.event(DAYS[40], "ticker_change", "UA", "UAA", 1)
    source.event(DAYS[40], "ticker_change", "UA.C", "UA", 1)

    market, _ = build(source)

    assert sorted(market.stocks) == ["UA", "UAA"]
    for code, rows in (("UAA", a), ("UA", c)):
        assert column(market, code, "close") == {day: row["close"] for day, row in rows.items()}


def test_a_change_joins_a_part_that_begins_near_its_day(source, capsys):
    source.stay("OLD", series(10, DAYS[:40]), end=DAYS[40])
    source.stay("NEW", series(20, DAYS[62:]), start=DAYS[62])  # 22 days after the change
    source.event(DAYS[40], "ticker_change", "OLD", "NEW", 1)

    assert f"{DAYS[40]} ticker_change OLD changes nothing" in failed(source, capsys)

    source.stays.pop(("NEW", DAYS[62]))
    source.stay("NEW", series(20, DAYS[61:]), start=DAYS[61])
    market, _ = build(source)
    assert list(market.stocks) == ["NEW"]


def test_a_change_does_not_join_a_part_that_ended_long_before(source, capsys):
    source.stay("OLD", series(10, DAYS[:18]), end=DAYS[18])  # 22 days before the change
    source.stay("NEW", series(20, DAYS[40:]), start=DAYS[40])
    source.event(DAYS[40], "ticker_change", "OLD", "NEW", 1)

    assert f"{DAYS[40]} ticker_change OLD changes nothing" in failed(source, capsys)


def test_a_stock_is_a_member_from_the_first_day_of_its_stay_to_the_day_before_its_end(source):
    source.stay("AAA", series(10), start=DAYS[10], end=DAYS[60])

    market, _ = build(source)

    member = column(market, "AAA", "member")
    assert [day for day, value in member.items() if value] == DAYS[10:60]
    assert list(member) == DAYS  # the history before and after stays


def test_an_entry_belongs_to_the_ticker_of_its_day(source):
    rows = series(10)
    source.stay("FB", rows, start=DAYS[5], end=DAYS[50])
    source.stay("META", {day: dict(row) for day, row in rows.items()}, start=DAYS[50])
    source.stay("LATE", series(20), start=DAYS[30])
    source.dividend("FB", DAYS[2], 0.05)  # before the first stay it is the first ticker
    source.dividend("FB", "2030-01-02", 0.9)  # after the data
    source.dividend("FB", DAYS[10], 0.1)
    source.dividend("META", DAYS[20], 0.2)  # it was FB then
    source.dividend("META", DAYS[60], 0.3)
    source.dividend("FB", DAYS[70], 0.4)  # it is META by then
    source.dividend("LATE", DAYS[5], 0.5)  # before its first stay

    market, check = build(source)

    paid = column(market, "META", "dividend")
    assert {day: value for day, value in paid.items() if value} == {
        DAYS[2]: 0.05, DAYS[10]: 0.1, DAYS[60]: 0.3}
    assert column(market, "LATE", "dividend")[DAYS[5]] == 0.5
    assert [(item["ticker"], item["day"]) for item in check["lists"]["entries_without_a_company"]
            ] == [("FB", DAYS[70]), ("META", DAYS[20])]


@pytest.mark.parametrize("day", [10, 45])
def test_a_ticker_that_two_could_claim_goes_to_the_one_that_had_it_by_then(source, day):
    # XYZ left the index on day 40; another XYZ, with a history of its own, joins on day 60.
    source.stay("XYZ", series(10, DAYS[:50]), end=DAYS[40])
    source.stay("XYZ", series(20), start=DAYS[60])
    source.split("XYZ", DAYS[day], 2)

    market, _ = build(source)

    assert column(market, "XYZ-2022", "split")[DAYS[day]] == 2.0
    assert set(column(market, "XYZ", "split").values()) == {1.0}


def test_of_two_that_had_a_ticker_the_member_takes_the_entry(source):
    source.stay("XYZ", series(10), end=DAYS[20])  # out of the index, its rows go on
    source.stay("XYZ", series(20, DAYS[30:50]), start=DAYS[30], end=DAYS[50])
    source.split("XYZ", DAYS[40], 2)

    market, _ = build(source)

    assert column(market, "XYZ-2022", "split")[DAYS[40]] == 2.0
    assert set(column(market, "XYZ", "split").values()) == {1.0}


def test_a_dividend_under_a_later_ticker_is_found_by_its_cusip(source):
    source.stay("ANTM", series(10), start=DAYS[20])
    source.stay("CTL", series(20), start=DAYS[20])
    source.dividend("ANTM", DAYS[30], 0.1, cusip="111")
    source.dividend("ELV", DAYS[40], 0.2, cusip="111")
    source.dividend("CTL", DAYS[10], 0.3, cusip="222")  # not a day of the index
    source.dividend("LUMN", DAYS[40], 0.4, cusip="222")

    market, check = build(source)

    assert column(market, "ANTM", "dividend")[DAYS[40]] == 0.2
    assert column(market, "CTL", "dividend")[DAYS[40]] == 0.0
    assert check["lists"]["entries_without_a_company"] == []  # ELV and LUMN are not of the list


def test_the_same_amount_or_factor_twice_on_a_day_counts_once(source):
    source.stay("F", series(10))
    source.dividend("F", DAYS[10], 0.15, cusip="1", special=False)
    source.dividend("F", DAYS[10], 0.15, cusip="2", special=True)
    source.dividend("F", DAYS[20], 0.15)
    source.dividend("F", DAYS[20], 0.25)
    source.dividend("F", DAYS[30], 0.15)
    source.event(DAYS[30], "dividend", "F", ratio=0.15)  # a second payment, by the events
    source.split("F", DAYS[50], 2)
    source.split("F", DAYS[50], 2)

    market, _ = build(source)

    paid = column(market, "F", "dividend")
    assert [paid[DAYS[n]] for n in (10, 20, 30)] == pytest.approx([0.15, 0.40, 0.30])
    assert column(market, "F", "split")[DAYS[50]] == 2.0


def test_the_amount_of_the_source_is_per_share_after_a_split_of_the_day(source):
    source.stay("AAA", series(10))
    source.split("AAA", DAYS[10], 4)
    source.dividend("AAA", DAYS[10], 0.5)

    market, _ = build(source)

    assert column(market, "AAA", "dividend")[DAYS[10]] == 2.0


def test_the_first_row_of_a_company_has_no_split_and_no_dividend(source):
    source.stay("AAA", series(10))
    source.split("AAA", DAYS[0], 4)
    source.dividend("AAA", DAYS[0], 0.5)
    source.actions["stock_dividends"].append({"symbol": "AAA", "ex_date": DAYS[0], "rate": 0.1})

    market, _ = build(source)

    assert column(market, "AAA", "split")[DAYS[0]] == 1.0
    assert column(market, "AAA", "dividend")[DAYS[0]] == 0.0


def test_value_is_volume_times_the_average_price(source):
    source.stay("AAA", {day: bar(10.0, 100.0, average=9.5) for day in DAYS})

    market, _ = build(source)

    assert set(column(market, "AAA", "value").values()) == {950.0}


def test_two_earlier_companies_of_one_ticker_and_year_stop_the_build(source, capsys):
    source.stay("AAA", series(10, DAYS[:10] + DAYS[32:40] + DAYS[62:]))

    assert "two companies would have the code AAA-2022" in failed(source, capsys)


def test_of_two_rows_of_a_day_the_stay_counts_first_and_then_the_ticker(source):
    rows = series(10)
    source.stay("FB", rows, start=DAYS[20], end=DAYS[50])
    other = source.stay("META", {day: dict(row) for day, row in rows.items()},
                        start=DAYS[50], end=DAYS[80])
    for day in (DAYS[5], DAYS[30], DAYS[60]):
        other[day].update(close=99.0, high=99.0)

    market, _ = build(source)

    close = column(market, "META", "close")
    assert close[DAYS[5]] == rows[DAYS[5]]["close"]  # no stay: the file of the day's ticker, FB
    assert close[DAYS[30]] == rows[DAYS[30]]["close"]  # the stay of FB covers it
    assert close[DAYS[60]] == 99.0  # the stay of META


# Wrong prices


def minutes(*averages, low=None, high=None, at=None) -> list:
    """Minutes at their averages, one of them with another low or high."""
    rows = [[price + 0.5, price - 0.5, price] for price in averages]
    if low is not None:
        rows[at][1] = low
    if high is not None:
        rows[at][0] = high
    return rows


def repaired(source, day_bar, rows, day=DAYS[10]):
    """Open, high and low of a day with these minutes."""
    source.stay("AAA", {d: bar(100.0, 1000.0 + n) for n, d in enumerate(DAYS)} | {day: day_bar})
    source.minutes["AAA", day] = rows
    market, check = build(source)
    values = [column(market, "AAA", name)[day] for name in ("open", "high", "low")]
    return values, check["years"][day[:4]]["repaired_days"]


@pytest.mark.parametrize("low", [80.0, 92.5])
def test_a_low_that_no_trade_near_it_supports_is_repaired(source, low):
    values = repaired(source, bar(100.0, low=low, high=101.0),
                      minutes(*[100.0] * 30, low=low, at=15))

    # The high of 101, which no minute reaches, comes down to theirs.
    assert values == ([100.0, 100.5, 97.0], 1)


@pytest.mark.parametrize("high", [130.0, 107.5])
def test_a_high_that_no_trade_near_it_supports_is_repaired(source, high):
    values = repaired(source, bar(100.0, high=high, low=99.0),
                      minutes(*[100.0] * 30, high=high, at=15))

    assert values == ([100.0, 103.0, 99.5], 1)


def test_five_wrong_minutes_are_outweighed_and_a_crash_of_six_stays(source):
    crash = bar(100.0, low=79.5, high=100.5)
    wrong = repaired(source, crash, minutes(*[100.0] * 10, *[80.0] * 5, *[100.0] * 10))
    real = repaired(source, crash, minutes(*[100.0] * 10, *[80.0] * 6, *[100.0] * 10))

    assert wrong[0][2] == 97.0
    assert real == ([100.0, 100.5, 79.5], 0)


def test_the_first_minute_is_measured_against_those_after_it(source):
    values = repaired(source, bar(100.0, low=80.0, high=100.5),
                      minutes(80.0, *[100.0] * 30))

    assert values == ([100.0, 100.5, 97.0], 1)


@pytest.mark.parametrize("day_bar", [
    bar(100.0, close=86.0, low=85.0, high=100.0),  # near the close, far below the opening
    bar(100.0, close=114.0, low=100.0, high=115.0),
])
def test_far_is_measured_from_both_the_opening_and_the_close(source, day_bar):
    values = repaired(source, day_bar, minutes(*[100.0] * 30))

    assert values == ([day_bar[name] for name in ("open", "high", "low")], 0)


@pytest.mark.parametrize(("day_bar", "expected"), [
    (bar(100.0, close=96.0, low=80.0, high=104.0), [100.0, 100.5, 96.0]),
    (bar(100.0, close=104.0, low=99.0, high=130.0), [100.0, 104.0, 99.5]),
])
def test_the_opening_and_the_close_stay_inside_a_repaired_day(source, day_bar, expected):
    values = repaired(source, day_bar, minutes(*[100.0] * 30))

    assert values == (expected, 1)


def test_a_day_that_is_not_far_keeps_its_low(source):
    values = repaired(source, bar(100.0, low=93.5, high=100.0),
                      minutes(*[100.0] * 30, low=93.5, at=15))

    assert values == ([100.0, 100.0, 93.5], 0)


def test_a_repair_never_lowers_a_low_or_raises_a_high(source):
    # The minutes reach 99.5 and 100.5, further than the day.
    values = repaired(source, bar(100.0, low=99.7, high=100.2), minutes(*[100.0] * 30),
                      day=AUCTIONS)

    assert values == ([100.0, 100.2, 99.7], 0)


@pytest.mark.parametrize(("day", "opening", "low", "expected", "count"), [
    # far from the first minutes: replaced, then the low
    (AUCTIONS, 90.0, 90.0, [100.0, 100.5, 99.5], 1),
    (AUCTIONS, 98.5, 98.5, [98.5, 100.5, 98.5], 0),  # within 2%: kept
    (AUCTIONS, 97.5, 97.5, [100.0, 100.5, 99.5], 1),
    (DAYS[10], 90.0, 80.0, [90.0, 100.5, 90.0], 1),  # another day: only its far low is repaired
])
def test_an_opening_is_replaced_only_on_the_day_of_the_auctions(
    source, day, opening, low, expected, count
):
    day_bar = bar(opening, high=100.5, low=low, close=100.0)

    values = repaired(source, day_bar, minutes(*[100.0] * 30), day=day)

    assert values == (expected, count)


def test_the_opening_is_compared_with_the_first_eleven_minutes(source):
    values, _ = repaired(source, bar(100.0, high=120.0, low=100.0),
                         minutes(*[110.0] * 6, *[100.0] * 5, *[100.0] * 30), day=AUCTIONS)

    assert values[0] == 110.0


def test_the_minutes_of_another_ticker_of_the_company_repair_it_too(source):
    rows = {d: bar(100.0, 1000.0 + n) for n, d in enumerate(DAYS)} | {
        DAYS[10]: bar(100.0, 5000.0, low=80.0)}
    source.stay("FB", rows, end=DAYS[50])
    source.stay("META", {d: dict(r) for d, r in rows.items()}, start=DAYS[50])
    source.minutes["META", DAYS[10]] = minutes(*[100.0] * 30, low=80.0, at=15)

    market, _ = build(source)

    assert column(market, "META", "low")[DAYS[10]] == 97.0


# Mixed days


def to_and_fro(jumps, other=110.0) -> list:
    """Minutes whose average jumps between 100 and *other* that many times, then stays."""
    averages = [100.0 if n % 2 == 0 else other for n in range(jumps + 1)]
    return minutes(*averages, *[averages[-1]] * 10)


@pytest.mark.parametrize(("jumps", "other", "dropped"), [
    (51, 110.0, True),  # more than 50: the trades of two stocks
    (50, 110.0, False),
    (60, 104.3, True),  # more than 4% both ways
    (60, 103.9, False),
])
def test_a_day_whose_average_jumps_more_than_50_times_is_dropped(source, jumps, other, dropped):
    source.stay("AAA", {d: bar(100.0, 1000.0 + n) for n, d in enumerate(DAYS)})
    source.stay("BBB", series(20))
    source.minutes["AAA", DAYS[10]] = to_and_fro(jumps, other)
    source.minutes["BBB", DAYS[10]] = []  # the source gave none
    source.minutes["ZZZ", DAYS[10]] = to_and_fro(51)  # no file has this row: nothing to name

    market, check = build(source)

    assert DAYS[10] in column(market, "BBB", "close")
    assert (DAYS[10] not in column(market, "AAA", "close")) == dropped
    named = [{"ticker": "AAA", "day": DAYS[10]}] if dropped else []
    assert check["lists"]["mixed_days_dropped"] == named
    assert len(check["lists"]["days_of_a_stay_without_a_row"]) == len(named)


def test_what_happened_on_a_dropped_day_falls_on_the_next_row(source):
    rows = source.stay("AAA", flat(50.0))
    rows[DAYS[11]].update(open=40.0, low=40.0)
    source.minutes["AAA", DAYS[10]] = to_and_fro(51)
    source.split("AAA", DAYS[10], 2)
    source.dividend("AAA", DAYS[10], 1.0)
    source.new["CHD", DAYS[10]] = {DAYS[10]: bar(10.0)}
    source.event(DAYS[10], "spin_off", "AAA", "CHD", 0.5)

    market, _ = build(source)

    # The split of 2 and, without a price of the parent that day, the last close over the opening.
    assert column(market, "AAA", "split")[DAYS[11]] == pytest.approx(2 * 50 / (2 * 40))
    assert column(market, "AAA", "dividend")[DAYS[11]] == 2.0


def test_a_dropped_day_is_gone_from_every_file_of_the_company(source):
    rows = series(10)
    source.stay("FB", rows, end=DAYS[50])
    source.stay("META", {day: dict(row) for day, row in rows.items()}, start=DAYS[50])
    source.minutes["META", DAYS[10]] = to_and_fro(51)  # a day of the stay of FB

    market, check = build(source)

    assert list(column(market, "META", "close")) == DAYS[:10] + DAYS[11:]
    assert check["lists"]["mixed_days_dropped"] == [{"ticker": "META", "day": DAYS[10]}]


# Splits and spin-offs


def test_a_split_row_stands_in_place_of_the_source(source):
    source.stay("AAA", series(10))
    source.split("AAA", DAYS[10], 3)
    source.event(DAYS[10], "split", "AAA", ratio=2)
    source.event(DAYS[20], "split", "AAA", ratio=4)  # the source lists none
    source.split("AAA", DAYS[30], 1, 2)
    source.event(DAYS[30], "split", "AAA", ratio=0.5)  # what the source says: applied once

    market, _ = build(source)

    split = column(market, "AAA", "split")
    assert [split[DAYS[10]], split[DAYS[20]], split[DAYS[30]]] == [2.0, 4.0, 0.5]


def test_a_split_row_and_the_ratio_of_a_change_both_count(source):
    source.stay("OLD", series(10, DAYS[:40]), end=DAYS[40])
    source.stay("NEW", series(20, DAYS[40:]), start=DAYS[40])
    source.event(DAYS[40], "ticker_change", "OLD", "NEW", 0.5)
    source.event(DAYS[40], "split", "NEW", ratio=4)

    market, _ = build(source)

    assert column(market, "NEW", "split")[DAYS[40]] == 2.0


def test_a_wrong_split_row_takes_the_source_out(source):
    source.stay("AAA", series(10))
    source.split("AAA", DAYS[10], 1, 3)
    source.actions["stock_dividends"].append({"symbol": "AAA", "ex_date": DAYS[20], "rate": 0.1})
    source.event(DAYS[10], "wrong_split", "AAA")
    source.event(DAYS[20], "wrong_split", "AAA")
    source.dividend("AAA", DAYS[10], 0.2)

    market, check = build(source)

    assert set(column(market, "AAA", "split").values()) == {1.0}
    assert column(market, "AAA", "dividend")[DAYS[10]] == 0.2
    assert check["lists"]["entries_without_a_company"] == []


def test_a_stock_dividend_that_no_row_names_stops(source, capsys):
    source.stay("AAA", series(10))
    source.actions["stock_dividends"].append({"symbol": "AAA", "ex_date": DAYS[20], "rate": 0.1})

    assert f"AAA {DAYS[20]}: a stock dividend" in failed(source, capsys)


def parent_and_child(source, child=None, **parent):
    """A parent at 50 with a spin-off of half a share of CHD for each share on day 10."""
    rows = source.stay("PAR", flat(50.0))
    rows[DAYS[10]].update(parent)
    source.new["CHD", DAYS[10]] = {DAYS[10]: bar(10.0)} if child is None else child
    source.event(DAYS[10], "spin_off", "PAR", "CHD", 0.5)
    return rows


@pytest.mark.parametrize(("child", "parent", "factor", "prices"), [
    (bar(10.0), {}, 1.1, "openings"),
    (bar(10.0, open=11.5), {}, 1.115, "openings"),  # 15% from the average
    (bar(10.0, open=11.55), {}, 1.1, "averages"),
    (bar(10.0, open=20.0), {}, 1.1, "averages"),  # the first print twice too high
    (bar(10.0), {"average": 40.0}, 1.125, "averages"),  # the parent's opening is the far one
])
def test_a_spin_off_is_priced_by_openings_or_by_averages(source, child, parent, factor, prices):
    parent_and_child(source, {DAYS[10]: child}, **parent)

    market, check = build(source)

    assert column(market, "PAR", "split")[DAYS[10]] == pytest.approx(factor)
    assert check["lists"]["spin_offs"] == [
        {"code": "PAR", "day": DAYS[10], "new": "CHD", "factor": factor, "prices": prices}]


def test_a_new_company_that_trades_later_is_priced_on_its_first_day(source):
    rows = parent_and_child(source, {DAYS[27]: bar(10.0)})
    rows[DAYS[27]].update(open=40.0, low=40.0, average=40.0)

    market, _ = build(source)

    split = column(market, "PAR", "split")
    assert split[DAYS[10]] == pytest.approx(1.125) and split[DAYS[27]] == 1.0


@pytest.mark.parametrize(("new", "old"), [(1, 1), (1, 2)])
def test_without_a_price_of_the_new_company_the_parent_keeps_its_value(source, new, old):
    rows = parent_and_child(source, {})
    rows[DAYS[9]].update(close=60.0, high=60.0)
    if (new, old) != (1, 1):
        source.split("PAR", DAYS[10], new, old)

    market, check = build(source)

    # The last close over the opening, whatever a reverse split of the same morning did.
    assert column(market, "PAR", "split")[DAYS[10]] == pytest.approx(60 / 50)
    assert check["lists"]["spin_offs"][0]["prices"] == "last close"
    assert check["lists"]["spin_offs"][0]["factor"] == pytest.approx(60 / 50 * old / new)


def test_a_spin_off_comes_on_top_of_a_split_and_leaves_the_dividend(source):
    parent_and_child(source)
    source.split("PAR", DAYS[10], 1, 2)
    source.dividend("PAR", DAYS[10], 1.0)

    market, _ = build(source)

    assert column(market, "PAR", "split")[DAYS[10]] == pytest.approx(0.5 * 1.1)
    assert column(market, "PAR", "dividend")[DAYS[10]] == 0.5


def test_two_spin_offs_of_one_day_add_up(source):
    parent_and_child(source)
    source.new["KID", DAYS[10]] = {DAYS[10]: bar(5.0)}
    source.event(DAYS[10], "spin_off", "PAR", "KID", 1)

    market, check = build(source)

    assert column(market, "PAR", "split")[DAYS[10]] == pytest.approx(1.2)
    assert check["years"]["2022"]["spin_offs"] == len(check["lists"]["spin_offs"]) == 2
    assert check["years"]["2022"]["splits"] == 0


@pytest.mark.parametrize("named", ["IR", "TT"])
def test_on_the_day_of_a_change_an_event_may_name_either_ticker(source, named):
    # No stay covers the day: the company is TT by then, and the list may still have it as IR.
    source.stay("IR", flat(50.0, DAYS[:40]), end=DAYS[40])
    source.stay("TT", flat(50.0, DAYS[40:]), start=DAYS[41])
    source.new["NEW", DAYS[40]] = {DAYS[40]: bar(10.0)}
    source.event(DAYS[40], "ticker_change", "IR", "TT", 1)
    source.event(DAYS[40], "spin_off", named, "NEW", 0.5)

    market, _ = build(source)

    assert column(market, "TT", "split")[DAYS[40]] == pytest.approx(1.1)


def test_an_old_ticker_names_the_company_only_on_the_day_of_its_change(source, capsys):
    source.stay("IR", flat(50.0, DAYS[:40]), end=DAYS[40])
    source.stay("TT", flat(50.0, DAYS[40:]), start=DAYS[41])
    source.new["NEW", DAYS[42]] = {DAYS[42]: bar(10.0)}
    source.event(DAYS[40], "ticker_change", "IR", "TT", 1)
    source.event(DAYS[42], "spin_off", "IR", "NEW", 0.5)

    assert f"{DAYS[42]} spin_off IR changes nothing" in failed(source, capsys)


def test_a_spin_off_without_its_file_stops(source, capsys):
    source.stay("PAR", series(50))
    source.event(DAYS[10], "spin_off", "PAR", "CHD", 0.5)

    assert f"new/CHD_{DAYS[10]}.csv is missing" in failed(source, capsys)


# The ends and the market


def test_what_a_position_closes_at_when_the_rows_of_a_stock_end(source):
    days = DAYS[:60]
    for number, ticker in enumerate(("FAIL", "PAID", "NEAR", "FAR", "LATE", "GONE")):
        source.stay(ticker, {day: bar(50.0, 100 * number + n + 1) for n, day in enumerate(days)},
                    end=DAYS[60])
    source.stay("HERE", series(10))
    source.event(DAYS[60], "failure", "FAIL")
    source.merger("FAIL", days[-1], 50.0)
    last = pd.Timestamp(days[-1])
    after = {n: f"{last + pd.Timedelta(days=n):%Y-%m-%d}" for n in (0, 15, 16)}
    source.merger("PAID", after[0], 52.0)
    source.merger("NEAR", after[15], 45.5)
    source.merger("FAR", after[0], 55.5)  # more than 10% above the last close
    source.merger("LATE", after[16], 50.0)
    source.merger("HERE", DAYS[-1], 11.0)

    market, check = build(source)

    assert market.final_prices == pytest.approx({"FAIL": 35.0, "PAID": 52.0, "NEAR": 45.5})
    assert market.end_reasons == {"FAIL": "failed", "PAID": "paid", "NEAR": "paid"}
    ends = {item["code"]: (item["why"], item.get("rate_over_close"))
            for item in check["lists"]["ends"]}
    assert ends == {"FAIL": ("failed", 1.0), "PAID": ("paid", 1.04), "NEAR": ("paid", 0.91),
                    "FAR": ("last close", 1.11), "LATE": ("last close", None),
                    "GONE": ("last close", None)}


def test_a_failure_is_not_that_of_a_company_that_takes_the_ticker_later(source):
    rows = source.stay("FAIL", series(10, DAYS[:50]), end=DAYS[50])
    source.stay("FAIL", series(20), start=DAYS[80])  # with a history of its own before it joins
    source.event(DAYS[50], "failure", "FAIL")

    market, _ = build(source)

    assert market.final_prices == {"FAIL-2022": pytest.approx(0.7 * rows[DAYS[49]]["close"])}


def test_a_failure_is_that_of_the_company_whose_rows_reach_its_day(source, capsys):
    source.stay("AAA", series(10, DAYS[:30] + DAYS[60:]))  # an older company, then another
    source.event(DAYS[90], "failure", "AAA")

    assert f"{DAYS[90]} failure AAA changes nothing" in failed(source, capsys)


def test_the_market_is_spy_with_its_full_dividends(source):
    source.stay("AAA", series(10))
    source.dividend("SPY", DAYS[5], 1.5, cusip="1")
    source.dividend("SPY", DAYS[5], 1.5, cusip="2")
    source.event(DAYS[8], "dividend", "SPY", ratio=2.0)
    source.dividend("AAA", DAYS[5], 9.0)
    source.event(DAYS[12], "dividend", "AAA", ratio=3.0)

    market, _ = build(source)

    close = [row["close"] for row in source.spy.values()]
    assert market.index["spy"].tolist() == close
    paid = {5: 1.5, 8: 2.0}
    expected = [1.0]
    for n in range(1, len(close)):
        expected.append(expected[-1] * (close[n] + paid.get(n, 0.0)) / close[n - 1])
    assert market.index["spy_return"].tolist() == pytest.approx(expected, rel=1e-12)


# The events, the check and the folder


@pytest.mark.parametrize(("day", "kind", "ticker", "other", "ratio"), [
    (DAYS[10], "wrong_split", "AAA", "", ""),
    (DAYS[10], "split", "ZZZ", "", 2),
    (DAYS[10], "spin_off", "ZZZ", "CHD", 1),
    (DAYS[0], "spin_off", "AAA", "CHD", 1),  # no row before it
    (DAYS[10], "dividend", "ZZZ", "", 1),
    (DAYS[0], "dividend", "SPY", "", 1),
    (DAYS[60], "failure", "AAA", "", ""),  # its rows go on
    (DAYS[0], "new_company", "AAA", "", ""),
    (DAYS[10], "ticker_change", "ZZZ", "YYY", 1),
])
def test_an_event_that_changes_nothing_stops(source, capsys, day, kind, ticker, other, ratio):
    source.stay("AAA", series(10))
    source.split("AAA", DAYS[20], 2)  # on a day that no row here names
    source.event(day, kind, ticker, other, ratio)

    assert f"us_events.csv: {day} {kind} {ticker} changes nothing" in failed(source, capsys)


def test_the_check_names_what_to_look_at_without_a_price(source):
    days = DAYS[:20] + DAYS[22:29] + DAYS[31:]
    rows = source.stay("AAA", flat(1234.5, days), end=DAYS[30])
    rows[DAYS[25]].update(open=1600.0, high=1600.0)
    source.dividend("AAA", DAYS[40], 200.0)
    source.split("AAA", DAYS[70], 2)  # in 2023
    source.stay("BBB", series(10, DAYS[:60] + DAYS[61:]), start=DAYS[60])

    market, check = build(source)

    assert check["lists"]["days_of_a_stay_without_a_row"] == [
        *({"ticker": "AAA", "stay": "2016-01-01", "day": day} for day in
          (DAYS[20], DAYS[21], DAYS[29])),
        {"ticker": "BBB", "stay": DAYS[60], "day": DAYS[60]}]
    assert check["lists"]["openings_far_from_the_last_close"] == [
        {"code": "AAA", "day": DAYS[25], "gap": round(1600 / 1234.5 - 1, 4)}]
    assert check["lists"]["dividends_above_10_percent"] == [
        {"code": "AAA", "day": DAYS[40], "share": round(200 / 1234.5, 4)}]
    assert check["years"] == {
        "2022": {"members_least": 0, "members_most": 1, "splits": 0, "spin_offs": 0,
                 "dividends": 1, "repaired_days": 0},
        "2023": {"members_least": 1, "members_most": 1, "splits": 1, "spin_offs": 0,
                 "dividends": 0, "repaired_days": 0},
    }
    assert (check["companies"], check["stays"], check["days"]) == (2, 2, len(DAYS))
    out = source.folder.parent / "out"
    for name in ("check.json", "check.md"):
        text = (out / name).read_text(encoding="utf-8")
        assert "1234" not in text and "1600" not in text and "200.0" not in text
    assert check["data_sha256"] == market.sha256
    assert "## openings far from the last close (1)" in (out / "check.md").read_text("utf-8")


def test_an_opening_is_compared_with_the_last_close_after_split_and_dividend(source):
    rows = source.stay("AAA", flat(100.0))
    for first, price in ((10, 60.0), (20, 30.0)):
        for day in DAYS[first:]:
            rows[day].update(open=price, high=price, low=price, close=price, average=price)
    source.dividend("AAA", DAYS[10], 40.0)
    source.split("AAA", DAYS[20], 2)

    _, check = build(source)

    assert check["lists"]["openings_far_from_the_last_close"] == []
    assert check["lists"]["dividends_above_10_percent"] == [
        {"code": "AAA", "day": DAYS[10], "share": 0.4}]


def test_the_same_input_gives_the_same_bytes(source):
    source.stay("AAA", series(10))
    source.stay("BBB", series(20, DAYS[:60]), end=DAYS[60])
    source.merger("BBB", DAYS[60], 20.6)
    source.write()

    assert run(source, "first") == 0 and run(source, "second") == 0

    first, second = (source.folder.parent / name for name in ("first", "second"))
    names = sorted(path.relative_to(first) for path in first.rglob("*") if path.is_file())
    assert [str(name) for name in names] == sorted(
        str(path.relative_to(second)) for path in second.rglob("*") if path.is_file())
    assert all((first / name).read_bytes() == (second / name).read_bytes() for name in names)


def test_an_earlier_result_stays_when_the_build_fails(source):
    source.stay("AAA", series(10))
    build(source)
    out = source.folder.parent / "out"
    before = {path: path.read_bytes() for path in out.rglob("*") if path.is_file()}

    source.stays["AAA", "2016-01-01"][1][DAYS[10]]["high"] = 1.0  # refused when read back
    source.write()

    assert run(source) == 1
    assert {path: path.read_bytes() for path in out.rglob("*") if path.is_file()} == before
    assert [path.name for path in out.parent.iterdir() if path.name.startswith(".us-test-")] == []


def test_a_folder_with_other_files_is_not_replaced(source, capsys):
    source.stay("AAA", series(10))
    source.write()
    out = source.folder.parent / "out"
    out.mkdir()
    (out / "notes.txt").write_text("mine\n", encoding="utf-8")

    assert run(source) == 1
    assert "holds files that are not of an earlier result" in capsys.readouterr().err
    assert [path.name for path in out.iterdir()] == ["notes.txt"]


def test_without_a_complete_fetch_the_command_names_the_fetch(source, capsys):
    source.stay("AAA", series(10))
    source.write()
    (source.folder / "fetch.json").unlink()

    assert run(source) == 1
    assert "run python -m trade_tool.market_data.us_history first" in capsys.readouterr().err


def test_a_row_on_a_day_that_spy_lacks_stops(source, capsys):
    source.stay("AAA", series(10))
    del source.spy[DAYS[10]]

    assert f"bars/AAA_2016-01-01.csv {DAYS[10]}: SPY has no row" in failed(source, capsys)


def test_the_folders_are_those_of_the_stored_history_by_default(source, monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    source.folder = tmp_path / "storage" / "history" / "us"
    source.stay("AAA", series(10))
    source.write()

    assert us_prepare.main([]) == 0
    built = data.read(tmp_path / "storage" / "history" / "us_test", data.US_MARKET_COLUMNS)
    assert list(built.stocks) == ["AAA"]
