"""The rounds and the last exam of the US versions on made-up data (M10-4)."""

from __future__ import annotations

import json
import shutil
from dataclasses import asdict, replace
from datetime import date

import numpy as np
import pandas as pd
import pytest

from trade_tool.stocks import data, us, us_report
from trade_tool.stocks.engine import US_TERMS, run
from trade_tool.stocks.rules import US_VERSIONS, us_round_2
from trade_tool.stocks.signals import RuleStrategy

FIRST = (date(2017, 1, 1), date(2021, 12, 31))
EXAM = (date(2022, 1, 1), date(2026, 11, 30))
COLUMNS = data.US_MARKET_COLUMNS
TAKEN_OVER = "QTKO"  # its rows end in 2019


def _stock(rng, days: pd.DatetimeIndex, drift=0.001, noise=0.015) -> pd.DataFrame:
    """A rising stock with a dividend each quarter."""
    count = len(days)
    close = 50.0 * np.exp(np.cumsum(rng.normal(drift, noise, count)))
    opening = np.r_[close[0], close[:-1]] * np.exp(rng.normal(0.0, 0.004, count))
    prices = {
        "open": opening,
        "high": np.maximum(opening, close) * (1 + rng.uniform(0.0, 0.01, count)),
        "low": np.minimum(opening, close) * (1 - rng.uniform(0.0, 0.01, count)),
        "close": close,
    }
    prices = {name: np.round(values, 4) for name, values in prices.items()}
    volume = np.round(rng.lognormal(12.0, 0.5, count))
    dividend = np.where(np.arange(count) % 63 == 30, np.round(0.005 * close, 4), 0.0)
    return pd.DataFrame(
        {**prices, "volume": volume, "value": np.round(volume * prices["close"]),
         "split": 1.0, "dividend": dividend, "member": 1},
        index=days,
    )


def _market() -> data.Market:
    rng = np.random.default_rng(260)
    days = pd.bdate_range("2016-01-01", "2026-11-30", name="day")
    count = len(days)
    index = pd.DataFrame(
        {
            "spy": 200.0 * np.exp(np.cumsum(rng.normal(0.001, 0.004, count))),  # filter open
            "spy_return": 200.0 * np.exp(np.cumsum(rng.normal(-0.0002, 0.004, count))),
        },
        index=days,
    )
    stocks = {f"Q{number:02d}": _stock(rng, days) for number in range(18)}
    stocks[TAKEN_OVER] = _stock(rng, days[days <= "2019-06-28"], drift=0.003, noise=0.01)
    stocks["QEND"] = _stock(rng, days[days <= "2023-03-31"])  # fails after the first period
    stocks["QNEW"] = _stock(rng, days[days >= "2021-06-01"])
    final = {
        TAKEN_OVER: float(round(stocks[TAKEN_OVER]["close"].iloc[-1] * 1.25, 2)),
        "QEND": float(round(stocks["QEND"]["close"].iloc[-1] * 0.7, 2)),
    }
    return data.Market(
        index, stocks, final_prices=final,
        end_reasons={TAKEN_OVER: "taken over", "QEND": "bankrupt"},
    )


def command(folder, output, step) -> int:
    return us.main([step, "--data", str(folder), "--output", str(output)])


def lenient(patch, *, average_r=-1000.0, trades=1):
    """Limits that a rising made-up market meets; a high ``average_r`` lets nothing pass."""
    patch.setattr(us_report, "TRADES_BY_RISK", trades)
    patch.setattr(us_report, "TRADES_BY_WEIGHT", trades)
    patch.setattr(us_report, "KEEP_PROFIT_FACTOR", 0.0)
    patch.setattr(us_report, "KEEP_AVERAGE_R", average_r)
    patch.setattr(us_report, "KEEP_MAX_DRAWDOWN_PCT", 100.0)
    patch.setattr(us_report, "CHANGE_PROFIT_FACTOR", 0.0)


def read_report(output, stem) -> dict:
    return json.loads((output / f"{stem}.json").read_text(encoding="utf-8"))


def written(output) -> dict:
    return {path.name: path.read_bytes() for path in output.iterdir()} if output.exists() else {}


def refused(capsys, folder, output, step) -> str:
    """The message of a step that has to be refused: one line, 1, and nothing written."""
    before = written(output)
    capsys.readouterr()
    assert command(folder, output, step) == 1
    shown = capsys.readouterr()
    assert shown.out == "" and shown.err.startswith("FAILED: ") and shown.err.count("\n") == 1
    assert written(output) == before
    return shown.err


def copy(output, target):
    shutil.copytree(output, target / "out")
    return target / "out"


def direct(market, version, period) -> dict:
    """The figures as direct calls of ``run`` and ``figures`` make them, as JSON values."""
    first, last = period
    days = market.days
    until = pd.Timestamp(last)
    strategy = RuleStrategy(
        version,
        {code: rows.loc[:until] for code, rows in market.stocks.items() if rows.index[0] <= until},
        market.index["spy"].loc[:until],
        [day for day in days if day <= last],
        next(day for day in days if day >= first),
    )
    result = run(
        [day for day in days if first <= day <= last], market.bars(), strategy,
        first_stop_atr=version.first_stop_atr, trailing_stop_atr=version.trailing_stop_atr,
        max_days=version.max_days, weight=version.weight,
        terms=replace(US_TERMS, max_positions=version.max_positions),
        final_prices=market.final_prices,
    )
    return json.loads(json.dumps(us_report.figures(result, market.by_day("spy_return"))))


@pytest.fixture(scope="module")
def market():
    return _market()


@pytest.fixture(scope="module")
def folder(market, tmp_path_factory):
    path = tmp_path_factory.mktemp("data")
    data.write(path, market, COLUMNS)
    return path


def _after_round_1(folder, output, average_r):
    with pytest.MonkeyPatch.context() as patch:
        lenient(patch, average_r=average_r)
        assert command(folder, output, "--round-1") == 0
    return output


@pytest.fixture(scope="module")
def passed(folder, tmp_path_factory):
    """The output of a round 1 that says EXAM."""
    return _after_round_1(folder, tmp_path_factory.mktemp("passed"), -1000.0)


@pytest.fixture(scope="module")
def changed(folder, tmp_path_factory):
    """The output of a round 1 that says CHANGE."""
    return _after_round_1(folder, tmp_path_factory.mktemp("changed"), 1000.0)


@pytest.fixture(scope="module")
def simulate(folder):
    """The command's own way to run one version, on the folder as it reads it."""
    return us._simulation(data.read(folder, COLUMNS))


def most_held(result) -> int:
    """The most positions that the account held at a close."""
    spans = [(trade.entry_day, trade.exit_day) for trade in result.trades]
    spans += [(position.entry_day, date.max) for position in result.positions]
    return max(sum(entry <= end.day < leave for entry, leave in spans) for end in result.days)


# The rounds


def test_round_1_reports_the_figures_of_direct_calls(market, folder, passed):
    report = read_report(passed, "round1")

    assert (report["stage"], report["next"]) == ("round 1", "EXAM")
    assert report["runs"] == {
        name: direct(market, version, FIRST) for name, version in US_VERSIONS.items()
    }
    assert report["runs"]["U1"]["first_day"] == "2017-01-02"
    assert report["runs"]["U1"]["last_day"] == "2021-12-31"
    assert report["rules"] == json.loads(json.dumps(
        {name: asdict(version) for name, version in US_VERSIONS.items()}
    ))
    assert report["data_sha256"] == data.read(folder, COLUMNS).sha256
    assert (report["stocks"], report["trading_days"]) == (21, len(market.index))
    assert report["commit"] and "code_modified" in report

    text = (passed / "round1.md").read_text(encoding="utf-8")
    assert text.startswith("# US strategy, round 1: EXAM\n")
    assert f"SHA-256 {report['data_sha256']}, 21 stocks" in text
    assert f"- Commit: {report['commit']}" in text and "- Rules of U4: {" in text
    trades = pd.read_csv(passed / "round1_U1_trades.csv")
    assert len(trades) == report["runs"]["U1"]["trades"] > 0 and "entry_price" in trades
    days = pd.read_csv(passed / "round1_U1_days.csv")
    assert list(days.columns) == ["day", "cash", "equity"]


def test_the_same_input_gives_the_same_bytes_and_no_stock_on_the_screen(
    market, folder, passed, tmp_path, monkeypatch, capsys
):
    lenient(monkeypatch)

    assert command(folder, tmp_path, "--round-1") == 0

    assert written(tmp_path) == written(passed)
    shown = capsys.readouterr().out
    assert shown.startswith("# US strategy, round 1: EXAM") and "| Version |" in shown
    assert "round1.json" in shown and "## " not in shown
    assert not any(code in shown for code in market.stocks)


def test_the_exam_runs_the_best_version_once(market, folder, passed, tmp_path, monkeypatch, capsys):
    output = copy(passed, tmp_path)
    lenient(monkeypatch)

    assert command(folder, output, "--exam") == 0

    best = read_report(output, "round1")["best"]
    exam = read_report(output, "exam")
    assert (exam["stage"], exam["best"], exam["next"]) == ("exam", best, "KEEP")
    assert exam["runs"] == {best: direct(market, US_VERSIONS[best], EXAM)}
    assert exam["runs"][best]["first_day"] == "2022-01-03"
    assert (output / "exam.md").read_text(encoding="utf-8").startswith(
        "# US strategy, last exam: KEEP\n"
    )
    assert "the report of the exam is already" in refused(capsys, folder, output, "--exam")


def test_a_failed_exam_retires_for_good(folder, passed, tmp_path, monkeypatch):
    output = copy(passed, tmp_path)
    lenient(monkeypatch, average_r=1000.0)  # the same figures, stricter limits

    assert command(folder, output, "--exam") == 0

    assert read_report(output, "exam")["next"] == "RETIRE"
    assert "for good" in (output / "exam.md").read_text(encoding="utf-8")


def test_round_2_after_change_and_its_exam(market, folder, changed, tmp_path, monkeypatch):
    output = copy(changed, tmp_path)
    before = read_report(output, "round1")
    assert before["next"] == "CHANGE"
    lenient(monkeypatch)

    assert command(folder, output, "--round-2") == 0

    second = read_report(output, "round2")
    versions = us_round_2(US_VERSIONS[before["best"]])
    assert (second["stage"], second["base"], second["next"]) == ("round 2", before["best"], "EXAM")
    assert second["runs"] == {
        name: direct(market, version, FIRST) for name, version in versions.items()
    }

    assert command(folder, output, "--exam") == 0

    exam = read_report(output, "exam")
    best = second["best"]
    assert (exam["best"], exam["base"], exam["next"]) == (best, before["best"], "KEEP")
    assert exam["runs"] == {best: direct(market, versions[best], EXAM)}
    assert exam["rules"] == json.loads(json.dumps({best: asdict(versions[best])}))


def test_retire_after_round_1_leaves_no_further_step(folder, tmp_path, monkeypatch, capsys):
    lenient(monkeypatch, trades=10**9)

    assert command(folder, tmp_path, "--round-1") == 0

    report = read_report(tmp_path, "round1")
    assert (report["best"], report["next"]) == (None, "RETIRE")
    assert "says RETIRE, not CHANGE" in refused(capsys, folder, tmp_path, "--round-2")
    assert "says RETIRE, not EXAM" in refused(capsys, folder, tmp_path, "--exam")


def test_retire_after_round_2(folder, changed, tmp_path, monkeypatch, capsys):
    output = copy(changed, tmp_path)
    lenient(monkeypatch, average_r=1000.0)

    assert command(folder, output, "--round-2") == 0

    assert read_report(output, "round2")["next"] == "RETIRE"
    assert "round 2 says RETIRE, not EXAM" in refused(capsys, folder, output, "--exam")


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

    message = refused(capsys, folder, output, "--round-1")

    assert "the report of round 1 is already in" in message


def test_other_data_are_refused(market, passed, changed, tmp_path, capsys):
    other = tmp_path / "data"  # only the price of the failed stock differs
    data.write(other, replace(market, final_prices={**market.final_prices, "QEND": 1.0}), COLUMNS)

    for step, output in (("--round-2", changed), ("--exam", passed)):
        message = refused(capsys, other, copy(output, tmp_path / step), step)
        assert "the data differ from those of the report of round 1" in message


@pytest.mark.parametrize(("step", "earlier"), [("--round-2", "changed"), ("--exam", "passed")])
def test_a_report_whose_figures_do_not_repeat_is_refused(
    step, earlier, folder, tmp_path, request, capsys
):
    output = copy(request.getfixturevalue(earlier), tmp_path)
    report = read_report(output, "round1")
    report["runs"][report["best"]]["average_r"] += 1e-9
    (output / "round1.json").write_text(json.dumps(report), encoding="utf-8")

    assert "of round 1 do not repeat" in refused(capsys, folder, output, step)


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (lambda report: report.pop("runs"), "the report of round 1 cannot be read"),
        (lambda report: report.update(best="U9"), "names no version that can run"),
    ],
)
def test_a_report_without_a_version_to_run_is_refused(
    change, message, folder, passed, tmp_path, capsys
):
    output = copy(passed, tmp_path)
    report = read_report(output, "round1")
    change(report)
    (output / "round1.json").write_text(json.dumps(report), encoding="utf-8")

    assert message in refused(capsys, folder, output, "--exam")


def test_nothing_is_written_when_a_run_fails(folder, tmp_path, monkeypatch, capsys):
    calls = []

    def figures(result, spy_return):
        if calls:
            raise ValueError("the second run fails")
        calls.append(result)
        return us_report.figures(result, spy_return)

    monkeypatch.setattr(us, "figures", figures)

    assert "the second run fails" in refused(capsys, folder, tmp_path / "out", "--round-1")
    assert not (tmp_path / "out").exists()


def test_a_folder_without_ends_csv_is_refused(folder, tmp_path, capsys):
    other = tmp_path / "data"
    shutil.copytree(folder, other)
    (other / "ends.csv").unlink()

    assert "ends.csv: the file is missing" in refused(capsys, other, tmp_path / "out", "--round-1")


def test_a_period_that_the_data_do_not_cover_is_refused(market, tmp_path, request, capsys):
    def cut(first=None, last=None):
        stocks = {code: market.stocks[code].loc[first:last] for code in ("Q00", "Q01")}
        path = tmp_path / f"{first}_{last}"
        data.write(path, data.Market(market.index.loc[first:last], stocks), COLUMNS)
        return path

    nowhere = tmp_path / "nowhere"
    started_late = cut(first="2016-02-01")  # 241 weekdays of 2016 are left
    message = refused(capsys, started_late, nowhere, "--round-1")
    assert "market.csv has 240 trading days before 2017-01-01, 252 are needed" in message
    ended_early = cut(last="2021-12-30")
    message = refused(capsys, ended_early, nowhere, "--round-1")
    assert "market.csv ends on 2021-12-30" in message

    enough = cut(last="2026-11-27")  # round 1 is covered, the exam is not
    output = copy(request.getfixturevalue("passed"), tmp_path)
    report = read_report(output, "round1")
    report["data_sha256"] = data.read(enough, COLUMNS).sha256  # as if round 1 had run on it
    (output / "round1.json").write_text(json.dumps(report), encoding="utf-8")
    message = refused(capsys, enough, output, "--exam")
    assert "market.csv ends on 2026-11-27, before the period ends on 2026-11-30" in message


def test_the_strategy_sees_nothing_after_its_period_and_the_engine_every_bar(
    folder, passed, tmp_path, monkeypatch
):
    output = copy(passed, tmp_path)
    seen, engine_until = [], []

    def strategy(version, histories, index_closes, trading_days, first_day):
        last_row = max(rows.index[-1] for rows in histories.values()).date()
        seen.append((last_row, index_closes.index[-1].date(), trading_days[-1], first_day))
        return RuleStrategy(version, histories, index_closes, trading_days, first_day)

    def engine(days, bars, *arguments, **options):
        engine_until.append(max(max(series) for series in bars.values()))
        return run(days, bars, *arguments, **options)

    monkeypatch.setattr(us, "RuleStrategy", strategy)
    monkeypatch.setattr(us, "run", engine)
    lenient(monkeypatch)

    assert command(folder, output, "--exam") == 0  # repeats on the first period, then the exam

    first_end, exam_end = date(2021, 12, 31), date(2026, 11, 30)
    assert seen == [
        (first_end, first_end, first_end, date(2017, 1, 2)),
        (exam_end, exam_end, exam_end, date(2022, 1, 3)),
    ]
    assert engine_until == [exam_end] * 2


def test_prices_after_2021_change_nothing_in_round_1(market, passed, tmp_path):
    index = market.index.copy()
    index.loc[index.index > "2021-12-31"] *= [0.5, 3.0]
    stocks = {}
    for code, rows in market.stocks.items():
        rows = rows.copy()
        rows.loc[rows.index > "2021-12-31", ["open", "high", "low", "close"]] *= 1.7
        stocks[code] = rows
    other = tmp_path / "data"
    data.write(other, replace(
        market, index=index, stocks=stocks,
        final_prices={**market.final_prices, "QEND": 1.0},  # a stock that ends after 2021
    ), COLUMNS)

    simulate = us._simulation(data.read(other, COLUMNS))

    original = read_report(passed, "round1")["runs"]
    for name in ("U1", "U3"):  # one sized by the risk, one by a weight
        _, figures = simulate(US_VERSIONS[name], FIRST)
        assert json.loads(json.dumps(figures)) == original[name]


def test_u6_from_u3_holds_15_positions_and_u3_only_10(simulate):
    u3, _ = simulate(US_VERSIONS["U3"], FIRST)
    u6, figures = simulate(us_round_2(US_VERSIONS["U3"])["U6"], FIRST)

    assert (most_held(u3), most_held(u6)) == (10, 15)
    assert figures["settings"]["max_positions"] == 15


def test_a_stock_that_is_taken_over_closes_at_its_price_in_ends_csv(market, simulate):
    result, _ = simulate(US_VERSIONS["U3"], FIRST)

    ended = [trade for trade in result.trades if trade.reason == "bars_end"]

    assert [(trade.symbol, trade.exit_day, trade.exit_price) for trade in ended] == [
        (TAKEN_OVER, date(2019, 6, 28), market.final_prices[TAKEN_OVER])
    ]
