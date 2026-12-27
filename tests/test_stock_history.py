"""The stored daily candles of BIST stocks and their check (issue #208). Made-up candles, no network."""

import json
import math
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import Mock

import pandas as pd
import pytest
import requests

from trade_tool.market_data import stock_history
from trade_tool.market_data.calendar import day_kind
from trade_tool.market_data.stock_history import Row, StockDataError, main

D = date.fromisoformat
NOW = datetime(2024, 3, 30, 9, tzinfo=timezone.utc)  # a Saturday, also in Istanbul


def days(first: str, last: str) -> list[date]:
    """The trading days of Borsa Istanbul from *first* to *last*."""
    span = range((D(last) - D(first)).days + 1)
    return [day for day in (D(first) + timedelta(i) for i in span) if day_kind("XIST", day) != "closed"]


def bar(close=100.0, volume=1000.0, open=None, high=None, low=None):
    """Open, high, low, close, volume, dividend, split."""
    return [close if open is None else open, close + 1 if high is None else high,
            close - 1 if low is None else low, close, volume, 0.0, 0.0]


def flat(volume):
    return bar(volume=volume, open=100, high=100, low=100)


def clean(first="2024-03-01", last="2024-03-29", **values):
    return {day: bar(**values) for day in days(first, last)}


def frame(bars):
    order = sorted(bars)
    result = pd.DataFrame(
        [bars[day] for day in order],
        columns=["Open", "High", "Low", "Close", "Volume", "Dividends", "Stock Splits"],
        index=pd.DatetimeIndex([pd.Timestamp(day) for day in order], tz="Europe/Istanbul"),
    )
    result["Adj Close"] = 1.0
    return result


def yahoo(**answers):
    """A stand-in for ``yfinance.Ticker``: the frame, or the error, of each symbol."""
    def ticker(symbol):
        def history(**options):
            answer = answers[symbol.removesuffix(".IS")]
            if isinstance(answer, Exception):
                raise answer
            return answer
        return SimpleNamespace(history=history)
    return ticker


def run(directory, ticker, *symbols, now=NOW, offline=False):
    argv = ["--symbols", *symbols, *(["--offline"] if offline else [])]
    code = main(argv, ticker_factory=ticker, directory=directory, now=now)
    return code, json.loads((directory / "data_check.json").read_text(encoding="utf-8"))


def stock(directory, bars, now=NOW):
    code, report = run(directory, yahoo(AAA=frame(bars)), "AAA", now=now)
    assert code == 0, report["failed"]
    return report["stocks"]["AAA"]


def morning_after(day: str) -> datetime:
    return datetime.combine(D(day) + timedelta(1), datetime.min.time(), timezone.utc) + timedelta(hours=9)


def test_a_stock_without_a_problem(tmp_path):
    history = Mock(return_value=frame(clean()))
    code, report = run(tmp_path, Mock(return_value=SimpleNamespace(history=history)), "AAA")

    assert code == 0 and report["failed"] == {}
    result = report["stocks"]["AAA"]
    assert (result["first_row"], result["usable_from"], result["last_row"]) == ("2024-03-01", "2024-03-01", "2024-03-29")
    assert result["trading_days"] == result["counts"]["normal"] == 21
    assert result["longest_unusable_run"] == 0
    assert result["jumps"] == result["doubtful"] == result["contradictions"] == []
    assert result["days"] == {}
    options = history.call_args.kwargs
    assert (options["period"], options["interval"], options["actions"], options["auto_adjust"]) == ("max", "1d", True, False)


def test_every_weekday_gets_its_kind(tmp_path):
    bars = clean("2024-01-02", "2024-02-16")
    bars[D("2024-01-01")] = bar()  # a holiday with volume and moving prices
    bars[D("2024-01-06")] = flat(0)  # a Saturday with the last close, as Yahoo sends it
    bars[D("2024-01-07")] = flat(1000)  # one price on a closed day is no contradiction
    bars[D("2024-01-13")] = bar()  # a Saturday with volume and moving prices
    del bars[D("2024-01-10")]
    bars[D("2024-01-11")] = flat(0)
    bars[D("2024-01-12")] = flat(1000)  # one price with volume: locked at a limit
    bars[D("2024-01-15")] = bar(close=math.nan, open=100, high=101, low=99)
    bars[D("2024-01-16")] = bar(low=0)
    bars[D("2024-01-17")] = bar(high=99.5)  # the close is above its high
    bars[D("2024-01-18")] = bar(volume=49)  # below 5% of the usual 1000
    bars[D("2024-01-19")] = bar(volume=0)
    bars[D("2024-01-22")] = bar(volume=50)
    bars[D("2024-01-20")] = bar(volume=0)  # a Saturday without volume is no contradiction
    bars[D("2024-01-23")] = flat(10)  # one single price does not save little volume
    bars[D("2024-01-24")] = bar(low=100.5)  # the close is below its low

    result = stock(tmp_path, bars, now=morning_after("2024-02-16"))

    assert result["days"] == {
        "2024-01-10": "no data", "2024-01-11": "no data", "2024-01-15": "impossible",
        "2024-01-16": "impossible", "2024-01-17": "impossible", "2024-01-18": "thin",
        "2024-01-19": "no volume", "2024-01-23": "thin", "2024-01-24": "impossible",
    }
    trading = len(days("2024-01-02", "2024-02-16"))
    assert result["trading_days"] == trading
    assert result["counts"] == {"closed": 1, "no data": 2, "impossible": 4, "thin": 2,
                                "doubtful": 0, "no volume": 1, "normal": trading - 9}
    assert result["longest_unusable_run"] == 4  # the no-volume day after them is used
    assert result["contradictions"] == ["2024-01-01", "2024-01-13"]
    assert "- AAA: 2024-01-01, 2024-01-13" in (tmp_path / "data_check.md").read_text(encoding="utf-8")


def test_a_holiday_neither_ends_nor_lengthens_a_run(tmp_path):
    bars = clean("2024-04-01", "2024-04-30")
    del bars[D("2024-04-09")], bars[D("2024-04-15")]  # the days around a religious feast

    result = stock(tmp_path, bars, now=morning_after("2024-04-30"))

    assert result["longest_unusable_run"] == 2
    assert result["counts"]["closed"] == 4  # 10, 11, 12 and 23 April


@pytest.mark.parametrize("volume, kind", [(250, "thin"), (260, "normal")])
def test_the_usual_volume_is_the_median_of_ten_trading_days_on_each_side(tmp_path, volume, kind):
    span = days("2024-03-01", "2024-04-30")
    bars = {day: bar(volume=100 if abs(i - 20) <= 5 else 10_000) for i, day in enumerate(span)}
    bars[span[20]] = bar(volume=volume)  # the usual volume there is 5,050

    result = stock(tmp_path, bars, now=morning_after("2024-04-30"))

    assert result["days"].get(span[20].isoformat(), "normal") == kind


def test_a_wrong_close_is_doubtful_and_a_moved_level_is_a_jump(tmp_path):
    bars = clean()
    bars[D("2024-03-06")] = bar(close=130)  # 100 the day before and the day after
    for day in days("2024-03-18", "2024-03-22"):
        bars[day] = bar(close=60)  # as after a capital increase that is not in the data
    for day in days("2024-03-25", "2024-03-29"):
        bars[day] = bar(close=30)  # and another one a week later

    result = stock(tmp_path, bars)

    assert result["doubtful"] == [{"day": "2024-03-06", "change": -0.2308}]
    assert result["jumps"] == [{"day": "2024-03-18", "change": -0.4}, {"day": "2024-03-25", "change": -0.5}]
    assert (result["first_row"], result["usable_from"]) == ("2024-03-01", "2024-03-25")
    assert result["trading_days"] == len(days("2024-03-25", "2024-03-29"))
    assert result["counts"]["doubtful"] == 0 and result["days"] == {"2024-03-06": "doubtful"}


def test_a_doubtful_close_is_not_compared_with_again(tmp_path):
    closes = {"2024-03-04": 100, "2024-03-05": 130, "2024-03-06": 100, "2024-03-07": 140}

    result = stock(tmp_path, {D(day): bar(close=close) for day, close in closes.items()},
                   now=morning_after("2024-03-07"))

    assert [day["day"] for day in result["doubtful"]] == ["2024-03-05"]
    assert result["jumps"] == [{"day": "2024-03-07", "change": 0.4}]


def test_the_check_starts_in_2013_where_the_calendar_does(tmp_path):
    bars = {D(day): bar() for day in ("2012-12-28", "2013-01-02", "2013-01-03")}

    result = stock(tmp_path, bars, now=morning_after("2013-01-03"))

    assert (result["first_row"], result["usable_from"]) == ("2012-12-28", "2013-01-01")
    assert result["trading_days"] == 2 and result["counts"]["closed"] == 1


@pytest.mark.parametrize("ex_day, jumps", [
    ("2024-03-07", []),
    ("2024-03-06", []),  # on a day that is not used, between the two closes
    (None, [{"day": "2024-03-07", "change": -0.3}]),
])
def test_a_dividend_is_added_back(tmp_path, ex_day, jumps):
    bars = clean("2024-03-01", "2024-03-05")
    bars[D("2024-03-06")] = bar(close=70, volume=1)  # thin, so not used
    bars.update(clean("2024-03-07", "2024-03-12", close=70))
    if ex_day:
        bars[D(ex_day)][5] = 30.0

    assert stock(tmp_path, bars)["jumps"] == jumps


@pytest.mark.parametrize("first, last, close, jump", [
    ("2024-03-04", "2024-03-08", 145.0, False),  # four days of 10% allow +46% and 2 points
    ("2024-03-04", "2024-03-08", 150.0, True),
    ("2020-03-11", "2020-03-16", 147.0, False),  # one day of 20%, then two of 10%
    ("2020-03-11", "2020-03-16", 148.0, True),
])
def test_the_limits_of_the_days_in_between_multiply(tmp_path, first, last, close, jump):
    result = stock(tmp_path, {D(first): bar(), D(last): bar(close=close)}, now=morning_after(last))

    between = days(first, last)[1:-1]
    assert bool(result["jumps"]) == jump
    assert result["days"] == {day.isoformat(): "no data" for day in between}
    # after a jump the data count only from its day on
    assert result["longest_unusable_run"] == (0 if jump else len(between))


@pytest.mark.parametrize("before, day, highest, lowest", [
    ("2015-11-26", "2015-11-27", 123.0, 79.0),  # two sessions of 10% each
    ("2015-11-27", "2015-11-30", 122.0, 78.0),  # one session of 20%
    ("2020-03-11", "2020-03-12", 122.0, 78.0),
    ("2020-03-12", "2020-03-13", 112.0, 88.0),  # 10%
])
def test_the_largest_change_of_one_day(tmp_path, before, day, highest, lowest):
    for close, jump in [(highest, False), (highest + 0.1, True), (lowest, False), (lowest - 0.1, True)]:
        result = stock(tmp_path / str(close), {D(before): bar(), D(day): bar(close=close)}, now=morning_after(day))
        assert bool(result["jumps"]) == jump, close


def test_quiet_days_of_the_market_and_the_gaps_and_ranges_of_a_year(tmp_path):
    stocks = {name: clean(open=101) for name in ("AAA", "BBB", "CCC")}
    for bars in stocks.values():
        bars[D("2024-03-15")] = bar(volume=300, open=101)
        bars[D("2024-03-18")] = bar(volume=340, open=101)  # just above a third
        del bars[D("2024-03-22")]
    stocks["AAA"][D("2024-03-20")] = bar(volume=100, open=101)  # one stock only

    code, report = run(tmp_path, yahoo(**{name: frame(bars) for name, bars in stocks.items()}), *stocks)

    assert code == 0
    assert report["market"]["quiet_days"] == {"2024-03-15": 0.3, "2024-03-22": 0.0}
    assert report["market"]["years"] == {"2024": {"gap": 0.01, "range": 0.02}}
    text = (tmp_path / "data_check.md").read_text(encoding="utf-8")
    assert "| AAA | 2024-03-01 | 2024-03-01 | 21 | 1 |" in text and "| 2024-03-22 | 0% |" in text


def test_a_gap_is_counted_only_between_neighbouring_used_days(tmp_path):
    bars = {D("2024-03-01"): bar(), D("2024-03-04"): bar(open=99), D("2024-03-06"): bar(open=100.5)}

    _, report = run(tmp_path, yahoo(AAA=frame(bars)), "AAA")

    assert report["market"]["years"]["2024"]["gap"] == 0.01


@pytest.mark.parametrize("now, last, trading_days", [
    ("2024-03-29T20:59", "2024-03-28", 20),  # 23:59 in Istanbul: Friday is still today
    ("2024-03-29T21:00", "2024-03-29", 21),  # midnight there
])
def test_only_days_before_today_in_istanbul_are_stored(tmp_path, now, last, trading_days):
    result = stock(tmp_path, clean(), now=datetime.fromisoformat(now + "+00:00"))

    assert result["last_row"] == last and result["counts"]["no data"] == 0
    assert result["trading_days"] == trading_days


def test_the_days_after_the_last_row_up_to_the_download_have_no_data(tmp_path):
    result = stock(tmp_path, clean(last="2024-03-27"))

    assert result["days"] == {"2024-03-28": "no data", "2024-03-29": "no data"}


def test_a_download_replaces_the_whole_file(tmp_path):
    stock(tmp_path, clean())
    stock(tmp_path, clean("2024-03-04", close=50))  # after a split every earlier price changes

    rows, _ = stock_history.load(tmp_path, "AAA")

    assert rows[0].day == D("2024-03-04") and {row.close for row in rows} == {50.0}


def test_of_two_rows_of_a_day_the_last_counts(tmp_path):
    raw = frame(clean())
    raw = pd.concat([raw, raw.iloc[[0]].assign(Close=100.5)])

    stock(tmp_path, clean())  # the frame below replaces these files
    run(tmp_path, yahoo(AAA=raw), "AAA")
    rows, _ = stock_history.load(tmp_path, "AAA")

    assert len(rows) == 21 and rows[0].close == 100.5


def test_the_check_without_the_network_gives_the_same_result(tmp_path):
    bars = clean()
    bars[D("2024-03-20")] = bar(volume=0)
    bars[D("2024-03-06")] = bar(close=130)
    run(tmp_path, yahoo(AAA=frame(bars), BBB=frame(clean())), "AAA", "BBB")
    written = [(tmp_path / name).read_bytes() for name in ("data_check.json", "data_check.md")]

    def no_network(symbol):
        raise AssertionError("the network was used")

    code, _ = run(tmp_path, no_network, "BBB", "AAA", offline=True, now=NOW + timedelta(days=40))

    assert code == 0
    assert [(tmp_path / name).read_bytes() for name in ("data_check.json", "data_check.md")] == written


@pytest.mark.parametrize("answer, why", [
    (requests.exceptions.ConnectionError("down"), "request failed"),
    (frame(clean()).drop(columns="Dividends"), "missing or duplicate columns"),
    (frame({D("2024-04-01"): bar()}), "no rows before today"),
    (frame(clean()).assign(Close="abc"), "not numbers"),
    (frame(clean()).reset_index(drop=True), "invalid daily timestamps"),
], ids=["network", "columns", "only today", "text", "no dates"])
def test_a_failed_download_between_two_good_ones(tmp_path, capsys, answer, why):
    good = frame(clean())
    run(tmp_path, yahoo(AAA=good, BBB=good, CCC=good), "AAA", "BBB", "CCC")
    stored = (tmp_path / "BBB.csv").read_bytes()

    code, report = run(tmp_path, yahoo(AAA=good, BBB=answer, CCC=good), "AAA", "BBB", "CCC")

    assert code == 1
    assert list(report["stocks"]) == ["AAA", "CCC"] and why in report["failed"]["BBB"]
    assert "BBB: FAILED" in capsys.readouterr().err
    assert (tmp_path / "BBB.csv").read_bytes() == stored  # a failure changes no file
    assert "- BBB: " in (tmp_path / "data_check.md").read_text(encoding="utf-8")


@pytest.mark.parametrize("damage", [
    lambda csv, manifest: csv.write_bytes(csv.read_bytes().replace(b"101.0", b"102.0", 1)),
    lambda csv, manifest: csv.write_bytes(csv.read_bytes()[:-1]),
    lambda csv, manifest: csv.write_bytes(csv.read_bytes().split(b"\n")[0] + b"\n"),
    lambda csv, manifest: manifest.write_text(manifest.read_text().replace('"count": 21', '"count": 20')),
    lambda csv, manifest: manifest.write_text("[]"),
    lambda csv, manifest: manifest.write_text("{}"),
    lambda csv, manifest: manifest.unlink(),
], ids=["price", "cut", "no rows", "count", "a list", "no keys", "no manifest"])
def test_a_damaged_file_is_refused(tmp_path, damage):
    good = frame(clean())
    run(tmp_path, yahoo(AAA=good, BBB=good), "AAA", "BBB")
    damage(tmp_path / "AAA.csv", tmp_path / "AAA.manifest.json")

    code, report = run(tmp_path, None, "AAA", "BBB", offline=True)

    assert code == 1
    assert list(report["stocks"]) == ["BBB"] and "cannot be used" in report["failed"]["AAA"]


def test_a_file_that_cannot_be_written_fails_only_its_stock(tmp_path):
    (tmp_path / "AAA.csv").mkdir()
    good = frame(clean())

    code, report = run(tmp_path, yahoo(AAA=good, BBB=good), "AAA", "BBB")

    assert code == 1 and list(report["stocks"]) == ["BBB"]
    assert not list(tmp_path.glob(".stock-*"))  # the unfinished file is removed


def test_rows_out_of_order_are_refused_although_the_manifest_fits(tmp_path):
    rows = [Row(D(day), 100.0, 101.0, 99.0, 100.0, 1.0, 0.0, 0.0) for day in ("2024-03-05", "2024-03-04")]
    stock_history.store(tmp_path, "AAA", rows, NOW)

    with pytest.raises(StockDataError, match="out of order"):
        stock_history.load(tmp_path, "AAA")


def test_a_year_that_the_calendar_does_not_cover_is_not_guessed(tmp_path):
    good = frame(clean("2027-12-01", "2027-12-31"))

    code, report = run(tmp_path, yahoo(AAA=good), "AAA", now=morning_after("2028-01-05"))

    assert code == 1 and "does not cover 2028" in report["failed"]["AAA"]


def test_symbols_from_a_file_as_windows_writes_it(tmp_path):
    path = tmp_path / "symbols.txt"
    path.write_text("bbb\r\n\r\n AAA \r\nBBB\r\n", encoding="utf-8-sig")
    good = frame(clean())
    ticker = Mock(wraps=yahoo(AAA=good, BBB=good))

    code = main(["--symbols-file", str(path)], ticker_factory=ticker, directory=tmp_path, now=NOW)

    report = json.loads((tmp_path / "data_check.json").read_text(encoding="utf-8"))
    assert code == 0 and list(report["stocks"]) == ["AAA", "BBB"]
    assert [call.args for call in ticker.call_args_list] == [("AAA.IS",), ("BBB.IS",)]


@pytest.mark.parametrize("argv", [
    [], ["--symbols", "../AAA"], ["--symbols", "THYAO.IS"], ["--symbols", " "],
    ["--symbols-file", "no-such-file.txt"],
])
def test_a_wrong_command_is_refused(tmp_path, argv):
    with pytest.raises(SystemExit) as stop:
        main(argv, directory=tmp_path, ticker_factory=Mock(side_effect=AssertionError("called")))

    assert stop.value.code == 2
    assert list(tmp_path.iterdir()) == []
