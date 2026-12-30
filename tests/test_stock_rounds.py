"""The rounds and the last exam on made-up data (M5-7), and the data folder behind them."""

from __future__ import annotations

import json
import shutil
from dataclasses import asdict
from datetime import date

import numpy as np
import pandas as pd
import pytest

from trade_tool.stocks import __main__ as rounds
from trade_tool.stocks import data, report
from trade_tool.stocks.engine import run
from trade_tool.stocks.model import Bar
from trade_tool.stocks.rules import VERSIONS, round_2
from trade_tool.stocks.signals import RuleStrategy

FIRST = (date(2016, 1, 1), date(2022, 12, 31))
EXAM = (date(2023, 1, 1), date(2026, 11, 30))


def _stock(rng, days: pd.DatetimeIndex) -> pd.DataFrame:
    """A rising stock with splits and dividends, in the prices of each day."""
    count = len(days)
    close = 40.0 * np.exp(np.cumsum(rng.normal(0.0012, 0.02, count)))
    opening = np.r_[close[0], close[:-1]] * np.exp(rng.normal(0.0, 0.005, count))
    high = np.maximum(opening, close) * (1 + rng.uniform(0.0, 0.015, count))
    low = np.minimum(opening, close) * (1 - rng.uniform(0.0, 0.015, count))
    split = np.where(np.arange(count) % 700 == 350, 2.0, 1.0)
    factor = np.cumprod(split)
    volume = np.round(rng.lognormal(12.0, 0.5, count) * factor)
    dividend = np.where(np.arange(count) % 250 == 125, np.round(0.02 * close / factor, 4), 0.0)
    prices = {
        name: np.round(values / factor, 4)
        for name, values in (("open", opening), ("high", high), ("low", low), ("close", close))
    }
    return pd.DataFrame(
        {**prices, "volume": volume, "value": np.round(volume * prices["close"]),
         "split": split, "dividend": dividend, "member": 1},
        index=days,
    )


def _market() -> data.Market:
    rng = np.random.default_rng(239)
    days = pd.bdate_range("2015-01-01", "2026-12-31", name="day")
    count = len(days)
    index = pd.DataFrame(
        {
            "bist100": 1000.0 * np.exp(np.cumsum(rng.normal(0.001, 0.005, count))),  # filter open
            "bist100_return": 2000.0 * np.exp(np.cumsum(rng.normal(-0.0002, 0.005, count))),
            "usd_try": 10.0 + 0.0001 * np.arange(count),
        },
        index=days,
    )
    stocks = {code: _stock(rng, days) for code in ("AAA", "BBB", "CCC", "DDD", "EEE")}
    stocks["GAP"] = _stock(rng, days[(days < "2022-12-12") | (days > "2023-01-13")])  # suspended
    stocks["LATE"] = _stock(rng, days[days >= "2022-12-29"])  # two rows before 2023
    stocks["NEW"] = _stock(rng, days[days >= "2023-06-01"])  # listed after the first period
    return data.Market(index, stocks)


def command(folder, output, *arguments) -> int:
    return rounds.main([*arguments, "--data", str(folder), "--output", str(output)])


def lenient(patch, *, average_r=-1000.0, trades=1):
    """Limits that a rising made-up market meets; a high ``average_r`` lets nothing pass."""
    patch.setattr(report, "KEEP_PROFIT_FACTOR", {"official": 0.0})
    patch.setattr(report, "KEEP_AVERAGE_R", {"official": average_r})
    patch.setattr(report, "KEEP_MAX_DRAWDOWN_PCT", 100.0)
    patch.setattr(report, "CHANGE_PROFIT_FACTOR", 0.0)
    patch.setattr(report, "ENOUGH_TRADES", {2016: trades})
    patch.setattr(report, "ENOUGH_EXAM_TRADES", trades)


def read_report(output, stem) -> dict:
    return json.loads((output / f"{stem}.json").read_text(encoding="utf-8"))


def written(output) -> dict:
    return {path.name: path.read_bytes() for path in output.iterdir()} if output.exists() else {}


def refused(capsys, folder, output, *arguments) -> str:
    """The message of a step that has to be refused: one line, 1, and nothing written."""
    before = written(output)
    capsys.readouterr()
    assert command(folder, output, *arguments) == 1
    shown = capsys.readouterr()
    assert shown.out == "" and shown.err.startswith("FAILED: ") and shown.err.count("\n") == 1
    assert written(output) == before
    return shown.err


def copy(output, target):
    shutil.copytree(output, target / "out")
    return target / "out"


def direct(market, version, period, **account) -> dict:
    """The figures as direct calls of ``run`` and ``figures`` make them, as JSON values."""
    first, last = period
    days = list(market.index.index.date)
    until = pd.Timestamp(last)
    strategy = RuleStrategy(
        version,
        {code: rows.loc[:until] for code, rows in market.stocks.items() if rows.index[0] <= until},
        market.index["bist100"].loc[:until],
        [day for day in days if day <= last],
        next(day for day in days if day >= first),
    )
    bars = {
        code: {
            row.Index.date(): Bar(row.open, row.high, row.low, row.close, row.split, row.dividend)
            for row in rows.itertuples()
        }
        for code, rows in market.stocks.items()
    }
    result = run(
        [day for day in days if first <= day <= last], bars, strategy,
        first_stop_atr=version.first_stop_atr, trailing_stop_atr=version.trailing_stop_atr,
        max_days=version.max_days, weight=version.weight, **account,
    )
    figures = report.figures(
        result,
        dict(zip(days, market.index["bist100_return"])),
        dict(zip(days, market.index["usd_try"])),
    )
    return json.loads(json.dumps(figures))


@pytest.fixture(scope="module")
def market():
    return _market()


@pytest.fixture(scope="module")
def folder(market, tmp_path_factory):
    path = tmp_path_factory.mktemp("data")
    data.write(path, market)
    return path


def _after_round_1(folder, output, average_r):
    with pytest.MonkeyPatch.context() as patch:
        lenient(patch, average_r=average_r)
        assert command(folder, output, "--round-1", "--first-year", "2016") == 0
    return output


@pytest.fixture(scope="module")
def passed(folder, tmp_path_factory):
    """The output of a round 1 that says EXAM."""
    return _after_round_1(folder, tmp_path_factory.mktemp("passed"), -1000.0)


@pytest.fixture(scope="module")
def changed(folder, tmp_path_factory):
    """The output of a round 1 that says CHANGE."""
    return _after_round_1(folder, tmp_path_factory.mktemp("changed"), 1000.0)


# The data folder


def test_write_and_read_give_the_same_numbers(market, folder, tmp_path):
    loaded = data.read(folder)

    assert loaded.days == list(market.index.index.date)
    for name in data.MARKET_COLUMNS:
        assert loaded.index[name].tolist() == market.index[name].tolist()
    assert sorted(loaded.stocks) == sorted(market.stocks)
    for code, rows in market.stocks.items():
        assert loaded.stocks[code].index.equals(rows.index)
        for name in data.STOCK_COLUMNS:
            assert loaded.stocks[code][name].tolist() == rows[name].tolist()

    other = tmp_path / "other"
    shutil.copytree(folder, other)
    assert data.read(other).sha256 == loaded.sha256
    data.write(other, data.Market(market.index, {"AAA": market.stocks["AAA"]}))
    again = data.read(other)
    assert list(again.stocks) == ["AAA"] and again.sha256 != loaded.sha256


def _small() -> data.Market:
    days = pd.DatetimeIndex(["2020-01-02", "2020-01-03", "2020-01-06"], name="day")
    index = pd.DataFrame({"bist100": 100.0, "bist100_return": 200.0, "usd_try": 6.0}, index=days)
    rows = pd.DataFrame(
        {"open": 123.456, "high": 125.0, "low": 122.0, "close": 124.0, "volume": 1000.0,
         "value": 124000.0, "split": 1.0, "dividend": 0.0, "member": 1},
        index=days,
    )
    return data.Market(index, {"AAA": rows, "BBB": rows})


def _lines(name, change):
    def apply(folder):
        path = folder / name
        lines = change(path.read_text(encoding="utf-8").splitlines())
        path.write_text("".join(f"{line}\n" for line in lines), encoding="utf-8")

    return apply


def _cell(name, row, column, value):
    def change(lines):
        cells = lines[row].split(",")
        cells[lines[0].split(",").index(column)] = value
        return [*lines[:row], ",".join(cells), *lines[row + 1:]]

    return _lines(name, change)


@pytest.mark.parametrize(
    ("damage", "message"),
    [
        (lambda folder: (folder / "market.csv").unlink(), "market.csv: the file is missing"),
        (lambda folder: shutil.rmtree(folder / "stocks"), "no stock files"),
        (_lines("market.csv", lambda rows: rows[:1]), "market.csv: no rows"),
        (_lines("stocks/AAA.csv", lambda rows: [rows[0].replace("volume", "lots"), *rows[1:]]),
         "stocks/AAA.csv: the column volume is missing"),
        (_cell("stocks/AAA.csv", 2, "close", ""),
         "stocks/AAA.csv 2020-01-03: close is missing or not positive"),
        (_cell("stocks/BBB.csv", 3, "open", "x"),
         "stocks/BBB.csv 2020-01-06: open is missing or not positive"),
        (_cell("market.csv", 2, "usd_try", "0"),
         "market.csv 2020-01-03: usd_try is missing or not positive"),
        (_cell("stocks/AAA.csv", 1, "dividend", "-1"),
         "stocks/AAA.csv 2020-01-02: dividend is missing or negative"),
        (_cell("stocks/AAA.csv", 1, "member", "2"), "stocks/AAA.csv 2020-01-02: member is not 0"),
        (_cell("market.csv", 1, "day", "soon"), "market.csv row 2: the day is missing"),
        (_lines("stocks/AAA.csv", lambda rows: [rows[0], rows[2], rows[1], rows[3]]),
         "stocks/AAA.csv 2020-01-02: the days are not sorted"),
        (_lines("market.csv", lambda rows: [*rows[:3], rows[2], rows[3]]),
         "market.csv 2020-01-03: the days are not sorted, or one is there twice"),
        (_cell("stocks/AAA.csv", 2, "day", "2020-01-04"),
         "stocks/AAA.csv 2020-01-04: the day is not in market.csv"),
        (_cell("stocks/AAA.csv", 1, "high", "123"),
         "stocks/AAA.csv 2020-01-02: the high or the low is on the wrong side"),
    ],
)
def test_data_that_cannot_be_true_are_refused_without_a_price(damage, message, tmp_path):
    data.write(tmp_path, _small())
    damage(tmp_path)

    with pytest.raises(data.MarketDataError) as found:
        data.read(tmp_path)

    assert message in str(found.value) and "123.456" not in str(found.value)


# The US data folder


def test_the_sha_256_of_a_bist_folder_is_what_it_was(tmp_path):
    data.write(tmp_path, _small())
    assert not (tmp_path / "ends.csv").exists()
    (tmp_path / "ends.csv").write_text("not read for BIST\n", encoding="utf-8")

    read = data.read(tmp_path)

    assert read.sha256 == "979fb4aba84779af94c80816188a8026c770893f78ee917e7c772b63b59c4380"
    assert read.final_prices == {}


def _us() -> data.Market:
    days = pd.DatetimeIndex(["2020-01-02", "2020-01-03", "2020-01-06"], name="day")
    index = pd.DataFrame({"spy": 321.5, "spy_return": [1.0, 1.01, 0.99]}, index=days)
    rows = _small().stocks["AAA"]
    return data.Market(
        index, {"AAA": rows, "DD-2017": rows.iloc[:2]},
        final_prices={"DD-2017": 86.8}, end_reasons={"DD-2017": "failed"},
    )


def test_a_us_folder_holds_spy_and_the_ends_of_its_stocks(tmp_path):
    data.write(tmp_path, _us(), data.US_MARKET_COLUMNS)
    read = data.read(tmp_path, data.US_MARKET_COLUMNS)

    assert list(read.index.columns) == ["spy", "spy_return"]
    assert read.final_prices == {"DD-2017": 86.8} and read.end_reasons == {"DD-2017": "failed"}
    assert (tmp_path / "ends.csv").read_bytes() == b"code,day,price,why\nDD-2017,2020-01-03,86.8,failed\n"

    changed = data.Market(_us().index, _us().stocks, final_prices={"DD-2017": 86.9})
    data.write(tmp_path, changed, data.US_MARKET_COLUMNS)
    again = data.read(tmp_path, data.US_MARKET_COLUMNS)
    assert again.sha256 != read.sha256 and again.end_reasons == {"DD-2017": ""}

    data.write(tmp_path, data.Market(_us().index, _us().stocks), data.US_MARKET_COLUMNS)
    assert data.read(tmp_path, data.US_MARKET_COLUMNS).final_prices == {}


@pytest.mark.parametrize(
    ("damage", "message"),
    [
        (lambda folder: (folder / "ends.csv").unlink(), "ends.csv: the file is missing"),
        (_lines("ends.csv", lambda rows: []), "ends.csv: not a CSV file"),
        (_lines("ends.csv", lambda rows: ["code,day,price"]), "ends.csv: the column why is missing"),
        (_cell("ends.csv", 1, "code", "BBB"), "ends.csv row 2: no stock of the folder, or there twice"),
        (_lines("ends.csv", lambda rows: [*rows, rows[1]]),
         "ends.csv row 3: no stock of the folder, or there twice"),
        (_cell("ends.csv", 1, "day", "2020-01-02"), "ends.csv row 2: the day is not the last row"),
        (_lines("ends.csv", lambda rows: [rows[0], "AAA,2020-01-06,5,paid"]),
         "ends.csv row 2: the day is not the last row of a stock that ends before the data"),
        (_cell("ends.csv", 1, "price", "0"), "ends.csv row 2: price is missing or not positive"),
        (_cell("ends.csv", 1, "price", "x"), "ends.csv row 2: price is missing or not positive"),
        (_cell("market.csv", 1, "spy", "0"), "market.csv 2020-01-02: spy is missing or not positive"),
    ],
)
def test_a_us_folder_that_cannot_be_true_is_refused(damage, message, tmp_path):
    data.write(tmp_path, _us(), data.US_MARKET_COLUMNS)
    damage(tmp_path)

    with pytest.raises(data.MarketDataError) as found:
        data.read(tmp_path, data.US_MARKET_COLUMNS)

    assert message in str(found.value) and "86.8" not in str(found.value)


# The rounds


def test_round_1_reports_the_figures_of_direct_calls(market, folder, passed):
    report_1 = read_report(passed, "round1")

    assert (report_1["stage"], report_1["source"], report_1["first_year"]) == (
        "round 1", "official", 2016
    )
    assert report_1["next"] == "EXAM" and report_1["best"] in VERSIONS
    for name in {report_1["best"], "B3", "B4"}:  # B3 has a last day, B4 buys a share of equity
        assert report_1["runs"][name] == direct(market, VERSIONS[name], FIRST)
    assert report_1["rules"] == {name: asdict(rules) for name, rules in VERSIONS.items()}
    assert report_1["data_sha256"] == data.read(folder).sha256
    assert (report_1["stocks"], report_1["trading_days"]) == (8, len(market.index))
    assert report_1["commit"] and "code_modified" in report_1
    text = (passed / "round1.md").read_text(encoding="utf-8")
    assert text.startswith("# BIST strategy, round 1: EXAM")
    assert f"SHA-256 {report_1['data_sha256']}, 8 stocks" in text
    trades = pd.read_csv(passed / "round1_B1_trades.csv")
    assert len(trades) == report_1["runs"]["B1"]["trades"] > 0 and "entry_price" in trades
    days = pd.read_csv(passed / "round1_B1_days.csv")
    assert list(days.columns) == ["day", "cash", "equity"]
    assert days["day"].iloc[0] == report_1["runs"]["B1"]["first_day"]


def test_the_exam_runs_the_best_version_once(market, folder, passed, tmp_path, monkeypatch, capsys):
    output = copy(passed, tmp_path)
    lenient(monkeypatch)
    capsys.readouterr()

    assert command(folder, output, "--exam") == 0

    shown = capsys.readouterr().out
    best = read_report(output, "round1")["best"]
    exam = read_report(output, "exam")
    assert (exam["stage"], exam["best"], exam["next"]) == ("exam", best, "KEEP")
    assert exam["runs"] == {best: direct(market, VERSIONS[best], EXAM)}
    assert shown.startswith("# BIST strategy, last exam: KEEP") and "| Version |" in shown
    assert "is kept." in shown and "exam.json" in shown and "## " not in shown
    assert not any(code in shown for code in market.stocks)  # no stock on the screen
    assert "the report of the exam is already" in refused(capsys, folder, output, "--exam")


def test_round_2_after_change_and_its_exam(market, folder, changed, tmp_path, monkeypatch):
    output = copy(changed, tmp_path)
    before = read_report(output, "round1")
    assert before["next"] == "CHANGE"
    lenient(monkeypatch)

    assert command(folder, output, "--round-2") == 0

    second = read_report(output, "round2")
    versions = round_2(VERSIONS[before["best"]])
    assert (second["stage"], second["base"], second["next"]) == ("round 2", before["best"], "EXAM")
    assert second["rules"] == {name: asdict(rules) for name, rules in versions.items()}
    assert second["runs"] == {
        name: direct(market, rules, FIRST) for name, rules in versions.items()
    }

    assert command(folder, output, "--exam") == 0

    exam = read_report(output, "exam")
    best = second["best"]
    assert (exam["best"], exam["base"], exam["next"]) == (best, before["best"], "KEEP")
    assert exam["runs"] == {best: direct(market, versions[best], EXAM)}


def test_retire_after_round_1_leaves_no_further_step(folder, tmp_path, monkeypatch, capsys):
    lenient(monkeypatch, trades=10**9)

    assert command(folder, tmp_path, "--round-1", "--first-year", "2016") == 0

    report_1 = read_report(tmp_path, "round1")
    assert (report_1["best"], report_1["next"]) == (None, "RETIRE")
    assert "says RETIRE, not CHANGE" in refused(capsys, folder, tmp_path, "--round-2")
    assert "says RETIRE, not EXAM" in refused(capsys, folder, tmp_path, "--exam")


def test_retire_after_round_2(folder, changed, tmp_path, monkeypatch, capsys):
    output = copy(changed, tmp_path)
    lenient(monkeypatch, average_r=1000.0)

    assert command(folder, output, "--round-2") == 0

    assert read_report(output, "round2")["next"] == "RETIRE"
    assert "round 2 says RETIRE, not EXAM" in refused(capsys, folder, output, "--exam")
    assert "round 2 is already" in refused(capsys, folder, output, "--round-2")


def test_round_2_and_the_exam_need_their_report(folder, passed, changed, tmp_path, capsys):
    nothing = tmp_path / "nothing"

    assert "no report of round 1" in refused(capsys, folder, nothing, "--round-2")
    assert "no report of round 1" in refused(capsys, folder, nothing, "--exam")
    output = copy(passed, tmp_path / "a")
    assert "says EXAM, not CHANGE" in refused(capsys, folder, output, "--round-2")
    output = copy(changed, tmp_path / "b")
    assert "says CHANGE, not EXAM" in refused(capsys, folder, output, "--exam")


@pytest.mark.parametrize("left", [".json", ".md"])
def test_a_step_whose_report_is_there_is_refused(left, folder, passed, tmp_path, capsys):
    output = copy(passed, tmp_path)
    for ending in {".json", ".md"} - {left}:  # either file of a report is enough
        (output / f"round1{ending}").unlink()

    message = refused(capsys, folder, output, "--round-1", "--first-year", "2016")

    assert "the report of round 1 is already in" in message


def test_other_data_are_refused(market, passed, changed, tmp_path, capsys):
    other = tmp_path / "data"
    index = market.index.assign(usd_try=market.index["usd_try"] * 1.01)
    data.write(other, data.Market(index, market.stocks))

    for step, output in (("--round-2", changed), ("--exam", passed)):
        message = refused(capsys, other, copy(output, tmp_path / step), step)
        assert "the data differ from those of the report of round 1" in message


@pytest.mark.parametrize(("step", "earlier"), [("--round-2", "changed"), ("--exam", "passed")])
def test_a_report_whose_figures_do_not_repeat_is_refused(
    step, earlier, folder, tmp_path, request, capsys
):
    output = copy(request.getfixturevalue(earlier), tmp_path)
    report_1 = read_report(output, "round1")
    report_1["runs"][report_1["best"]]["average_r"] += 1e-9
    (output / "round1.json").write_text(json.dumps(report_1), encoding="utf-8")

    assert "of round 1 do not repeat" in refused(capsys, folder, output, step)


def test_a_period_that_the_data_do_not_cover_is_refused(
    market, folder, tmp_path, monkeypatch, capsys
):
    def cut(first=None, last=None):
        stocks = {code: rows.loc[first:last] for code, rows in market.stocks.items()}
        path = tmp_path / f"{first}_{last}"
        data.write(path, data.Market(
            market.index.loc[first:last], {c: r for c, r in stocks.items() if len(r)}
        ))
        return path

    nowhere = tmp_path / "nowhere"
    message = refused(capsys, folder, nowhere, "--round-1")  # the default is 2010
    assert "market.csv has 0 trading days before 2010-01-01, 200 are needed" in message
    started_late = cut(first="2015-06-01")
    message = refused(capsys, started_late, nowhere, "--round-1", "--first-year", "2016")
    assert "trading days before 2016-01-01, 200 are needed" in message
    ended_early = cut(last="2022-12-29")
    message = refused(capsys, ended_early, nowhere, "--round-1", "--first-year", "2016")
    assert "market.csv ends on 2022-12-29" in message

    lenient(monkeypatch)
    enough = cut(last="2022-12-30")  # the last trading day of 2022: round 1 is covered
    assert command(enough, tmp_path / "out", "--round-1", "--first-year", "2016") == 0
    assert "market.csv ends on 2022-12-30" in refused(capsys, enough, tmp_path / "out", "--exam")


def test_the_strategy_sees_nothing_after_its_period_and_the_engine_every_bar(
    folder, tmp_path, monkeypatch
):
    seen, engine_until = [], []

    def strategy(version, histories, index_closes, trading_days, first_day):
        last_rows = max(rows.index[-1] for rows in histories.values()).date()
        seen.append((last_rows, index_closes.index[-1].date(), trading_days[-1]))
        return RuleStrategy(version, histories, index_closes, trading_days, first_day)

    def engine(days, bars, *arguments, **options):
        engine_until.append(max(max(series) for series in bars.values()))
        return run(days, bars, *arguments, **options)

    monkeypatch.setattr(rounds, "RuleStrategy", strategy)
    monkeypatch.setattr(rounds, "run", engine)
    lenient(monkeypatch)

    assert command(folder, tmp_path, "--round-1", "--first-year", "2016") == 0
    assert command(folder, tmp_path, "--exam") == 0

    first_end, exam_end = date(2022, 12, 30), date(2026, 11, 30)
    assert seen == [(first_end,) * 3] * 5 + [(exam_end,) * 3]  # 4 versions, repeat, exam
    assert engine_until == [date(2026, 12, 31)] * 6


def test_prices_index_values_and_rates_after_2022_change_nothing_in_round_1(
    market, passed, tmp_path, monkeypatch
):
    index = market.index.copy()
    index.loc[index.index > "2022-12-31"] *= [0.5, 3.0, 2.0]
    stocks = {}
    for code, rows in market.stocks.items():
        rows = rows.copy()
        rows.loc[rows.index > "2022-12-31", ["open", "high", "low", "close"]] *= 1.7
        stocks[code] = rows
    other = tmp_path / "data"
    data.write(other, data.Market(index, stocks))
    lenient(monkeypatch)

    assert command(other, tmp_path / "out", "--round-1", "--first-year", "2016") == 0

    changed_data = read_report(tmp_path / "out", "round1")
    original = read_report(passed, "round1")
    assert changed_data["data_sha256"] != original["data_sha256"]
    assert changed_data["runs"] == original["runs"]


# The last round (DEC-16)


def lenient_dollars(patch, *, trades=1):
    """Limits of DEC-16 that the made-up market meets, and a last round that starts in its data."""
    patch.setattr(rounds, "LAST_FIRST_YEAR", 2016)
    patch.setattr(report, "DOLLAR_PROFIT_FACTOR", 0.0)
    patch.setattr(report, "DOLLAR_AVERAGE_R", -1000.0)
    patch.setattr(report, "DOLLAR_MAX_DRAWDOWN_PCT", {"first": 100.0, "exam": 100.0})
    patch.setattr(report, "DOLLAR_ENOUGH_TRADES", {"first": trades, "exam": trades})


def in_dollars(market) -> dict:
    """The account that DEC-16 asks for, as ``run`` takes it."""
    rates = dict(zip(market.index.index.date, market.index["usd_try"]))
    return {"usd_try": rates, "conversion_cost": 0.0025}


@pytest.fixture(scope="module")
def last(folder, tmp_path_factory):
    """The output of a last round that says EXAM."""
    output = tmp_path_factory.mktemp("last")
    with pytest.MonkeyPatch.context() as patch:
        lenient_dollars(patch)
        assert command(folder, output, "--last-round") == 0
    return output


def test_the_last_round_runs_b1_and_b2_with_the_idle_money_in_dollars(market, last):
    report_last = read_report(last, "last_round")

    assert (report_last["stage"], report_last["first_year"], report_last["next"]) == (
        "last round", 2016, "EXAM"
    )
    assert report_last["runs"] == {
        name: direct(market, VERSIONS[name], FIRST, **in_dollars(market)) for name in ("B1", "B2")
    }
    assert report_last["rules"] == {name: asdict(VERSIONS[name]) for name in ("B1", "B2")}
    text = (last / "last_round.md").read_text(encoding="utf-8")
    assert text.startswith("# BIST strategy, last round: EXAM")
    assert "Account: US dollars; each change of money costs 0.25%." in text


def test_the_exam_follows_the_last_round_and_no_earlier_one(
    market, folder, passed, last, tmp_path, monkeypatch, capsys
):
    output = copy(passed, tmp_path)  # its round 1 says EXAM as well, and so does round 2 here
    shutil.copy(output / "round1.json", output / "round2.json")
    shutil.copy(last / "last_round.json", output)
    lenient_dollars(monkeypatch)

    assert command(folder, output, "--exam") == 0

    best = read_report(output, "last_round")["best"]
    exam = read_report(output, "exam")
    assert (exam["best"], exam["next"]) == (best, "KEEP")
    assert exam["runs"] == {best: direct(market, VERSIONS[best], EXAM, **in_dollars(market))}
    message = refused(capsys, folder, output, "--last-round")
    assert "the report of the last round is already in" in message


def test_retire_after_the_last_round_leaves_no_exam(
    folder, passed, tmp_path, monkeypatch, capsys
):
    output = copy(passed, tmp_path)
    lenient_dollars(monkeypatch, trades=10**9)

    assert command(folder, output, "--last-round") == 0

    assert read_report(output, "last_round")["next"] == "RETIRE"
    message = refused(capsys, folder, output, "--exam")
    assert "the report of the last round says RETIRE, not EXAM" in message


def test_the_last_round_starts_in_2010(folder, tmp_path, capsys):
    message = refused(capsys, folder, tmp_path / "nowhere", "--last-round")

    assert "market.csv has 0 trading days before 2010-01-01, 200 are needed" in message


def test_the_exam_after_the_last_round_needs_its_data_and_figures(
    market, folder, last, tmp_path, monkeypatch, capsys
):
    lenient_dollars(monkeypatch)
    other = tmp_path / "data"
    index = market.index.assign(usd_try=market.index["usd_try"] * 1.01)
    data.write(other, data.Market(index, market.stocks))
    output = copy(last, tmp_path)

    message = refused(capsys, other, output, "--exam")
    assert "the data differ from those of the report of the last round" in message

    report_last = read_report(output, "last_round")
    report_last["runs"][report_last["best"]]["average_r"] += 1e-9
    (output / "last_round.json").write_text(json.dumps(report_last), encoding="utf-8")
    assert "of the last round do not repeat" in refused(capsys, folder, output, "--exam")
