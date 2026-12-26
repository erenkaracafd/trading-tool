"""The replay report and its command (issue #161).

The figures are calculated by hand from small lists of trades. The command runs
with a stand-in for the runner, apart from one run of the real one on made-up
candles.
"""

import json
import math
import subprocess
from datetime import date, datetime, timedelta, timezone

import numpy as np
import pytest

import trade_tool.replay.__main__ as command
from tests.test_candle_history import START, FakeExchange, hours, source_for
from trade_tool.config import WATCHLIST
from trade_tool.market_data.history import HistoryDataError, update_history
from trade_tool.replay import report
from trade_tool.replay.runner import ReplayResult, ReplayTrade

BTC, ETH = "BTC/USDT", "ETH/USDT"


@pytest.fixture(autouse=True)
def _empty_working_directory(tmp_path, monkeypatch):
    """Every default path is relative to the working directory: keep the repo out of reach."""
    monkeypatch.chdir(tmp_path)


def _utc(text: str) -> datetime:
    return datetime.fromisoformat(text).replace(tzinfo=timezone.utc)


def _trade(symbol, side, amount, entered, entry, stop, exited, exit_, cost) -> ReplayTrade:
    return ReplayTrade(symbol, side, amount, _utc(entered), entry, stop, _utc(exited), exit_, cost)


def _result(trades, start=_utc("2021-01-01"), end=_utc("2025-01-01"), initial_cash=1000.0,
            open_positions=(), skipped=0) -> ReplayResult:
    return ReplayResult(
        trades=trades,
        open_positions=list(open_positions),
        skipped_below_minimum=skipped,
        initial_cash=initial_cash,
        final_cash=990.0,
        settings={
            "start": start.isoformat(), "end": end.isoformat(), "timeframe": "1h",
            "risk": {"min_stop_distance_pct": 0.5, "max_stop_distance_pct": 8.0},
        },
        fingerprint="abc123",
    )


def _of_net_results(values, initial_cash=1000.0) -> dict:
    """The summary of trades with exactly these results, in this order."""
    trades = [
        # A price step of exactly 1 up or down: the result is the amount, without rounding.
        _trade(BTC, "LONG", abs(value) or 1.0, "2021-02-01", 1000.0, 990.0, "2021-02-02",
               1000.0 + (value > 0) - (value < 0), 0.0)
        for value in values
    ]
    return report.summarize(_result(trades, initial_cash=initial_cash))


# Gross results 30, -10, 16, 5 and -20 with costs 1, 0.5, 2, 8 and 1; risks 10, 10, 8, 10 and 10.
SMALL_LIST = [
    _trade(BTC, "LONG", 2.0, "2021-03-30", 100.0, 95.0, "2021-03-31", 115.0, 1.0),
    _trade(ETH, "SHORT", 1.0, "2021-03-30", 200.0, 210.0, "2021-04-01", 210.0, 0.5),
    _trade(BTC, "SHORT", 4.0, "2021-06-29T12:00", 50.0, 52.0, "2021-06-30", 46.0, 2.0),
    # A gain before costs and a loss after them, entered in 2021 and closed in 2022.
    _trade(ETH, "LONG", 10.0, "2021-12-30", 30.0, 29.0, "2022-01-03", 30.5, 8.0),
    _trade(BTC, "LONG", 1.0, "2022-12-30", 100.0, 90.0, "2022-12-31", 80.0, 1.0),
]


def _group(trades, profit_factor, average_r):
    return pytest.approx({"trades": trades, "profit_factor": profit_factor, "average_r": average_r})


def _costs(profit_factor, average_r, max_drawdown_pct):
    return pytest.approx({
        "profit_factor": profit_factor,
        "average_r": average_r,
        "max_drawdown_pct": max_drawdown_pct,
    })


def test_every_figure_of_a_small_list_of_trades():
    summary = report.summarize(_result(SMALL_LIST, open_positions=["held", "held"], skipped=3))

    # After costs: 29, -10.5, 14, -3, -21, so the account runs 1000, 1029, 1018.5,
    # 1032.5, 1029.5, 1008.5. In R: 2.9, -1.05, 1.75, -0.3, -2.1.
    assert summary["trades"] == 5
    assert summary["profit_factor"] == pytest.approx(43 / 34.5)
    assert summary["profit_factor_before_costs"] == pytest.approx(51 / 30)
    assert summary["average_r"] == pytest.approx(1.2 / 5)
    assert summary["average_r_before_costs"] == pytest.approx(2.5 / 5)
    assert summary["max_drawdown_pct"] == pytest.approx(24 / 1032.5 * 100)
    # The squared distances from the mean of 0.24 add up to 16.787.
    assert summary["standard_error_r"] == pytest.approx(math.sqrt(16.787 / 4 / 5))
    assert summary["profit_factor_r"] == pytest.approx(4.65 / 3.45)
    assert summary["trades_per_month"] == pytest.approx(5 / 48)  # 1,461 days
    assert summary["open_positions"] == 2
    assert summary["skipped_below_minimum"] == 3
    assert summary["by_year"] == {
        "2021": _group(3, 43 / 10.5, 3.6 / 3),
        "2022": _group(2, 0.0, -2.4 / 2),
    }
    assert summary["by_quarter"] == {
        "2021-Q1": _group(1, None, 2.9),
        "2021-Q2": _group(2, 14 / 10.5, 0.7 / 2),
        "2022-Q1": _group(1, 0.0, -0.3),
        "2022-Q4": _group(1, 0.0, -2.1),
    }
    assert summary["by_side"] == {
        "LONG": _group(3, 29 / 24, 0.5 / 3),
        "SHORT": _group(2, 14 / 10.5, 0.7 / 2),
    }
    assert summary["by_pair"] == {
        BTC: _group(3, 43 / 21, 2.55 / 3),
        ETH: _group(2, 0.0, -1.35 / 2),
    }
    # Half the cost: 29.5, -10.25, 15, 1, -20.5. Double: 28, -11, 12, -11, -22.
    assert summary["half_cost"] == _costs(45.5 / 30.75, 1.85 / 5, 20.5 / 1035.25 * 100)
    assert summary["double_cost"] == _costs(40 / 44, -0.1 / 5, 33 / 1029 * 100)
    # 0.025% a day on 200, 200, 200, 300 and 100 for 1, 2, 0.5, 4 and 1 days.
    assert summary["funding"] == pytest.approx({"dollars": 0.5, "average_r": 0.050625 / 5})
    assert summary["windows"] == {"count": 0, "drawdown": 0, "losses": 0, "either": 0}
    assert (summary["initial_cash"], summary["final_cash"], summary["fingerprint"]) == (
        1000.0, 990.0, "abc123",
    )
    assert summary["settings"]["timeframe"] == "1h"
    assert json.loads(json.dumps(summary, allow_nan=False)) == summary


def test_the_maximum_drawdown_is_the_deepest_fall_not_the_last_one():
    # From 1,000 down to 900 and back up to 950.
    assert _of_net_results([-100.0, 50.0])["max_drawdown_pct"] == pytest.approx(10.0)


def test_a_run_without_trades_has_no_figures_and_meets_no_limit_that_needs_one():
    summary = report.summarize(_result([]))

    for key in ("profit_factor", "profit_factor_before_costs", "average_r",
                "average_r_before_costs", "standard_error_r", "profit_factor_r"):
        assert summary[key] is None, key
    assert (summary["trades"], summary["max_drawdown_pct"], summary["by_year"]) == (0, 0.0, {})
    assert report.keep_limits_met(summary, "first") == {
        "profit_factor": False, "average_r": False, "max_drawdown_pct": True, "trades": False,
    }
    assert report.decide(summary, summary) == "RETIRE"


def test_a_window_breaks_only_beyond_20_losses_in_a_row():
    assert _of_net_results([-1.0] * 39)["windows"]["count"] == 0
    exactly_20 = _of_net_results([-1.0] * 20 + [0.0] * 20)["windows"]
    assert exactly_20 == {"count": 1, "drawdown": 0, "losses": 0, "either": 0}
    exactly_21 = _of_net_results([-1.0] * 21 + [0.0] * 19)["windows"]
    assert exactly_21 == {"count": 1, "drawdown": 0, "losses": 1, "either": 1}
    # A result of zero ends a run of losses, and so does a gain.
    broken = _of_net_results([-1.0] * 20 + [0.0] + [-1.0] * 19)["windows"]
    assert broken["losses"] == 0


def test_a_window_measures_drawdown_from_the_account_before_its_first_trade():
    # 23% of the account before the window, right at its first trade.
    first = _of_net_results([-230.0] + [0.0] * 39)["windows"]
    assert first == {"count": 1, "drawdown": 1, "losses": 0, "either": 1}
    # The second window starts after the gain, with 2,000: a loss of 300 is 15% there.
    later = _of_net_results([1000.0, -300.0] + [0.0] * 39)["windows"]
    assert later == {"count": 2, "drawdown": 0, "losses": 0, "either": 0}
    # Exactly 22% breaks nothing, though the calculation leaves it a tiny bit above.
    on_limit = _of_net_results([-220.022] + [0.0] * 39, initial_cash=1000.1)["windows"]
    assert on_limit["drawdown"] == 0
    # A window that breaks both limits counts once in "either".
    both = _of_net_results([-15.0] * 21 + [0.0] * 19)["windows"]
    assert both == {"count": 1, "drawdown": 1, "losses": 1, "either": 1}


def _summary(trades=600, factor=1.3, before=1.5, average_r=0.1, drawdown=10.0, timeframe="1h"):
    return {
        "trades": trades,
        "profit_factor": factor,
        "profit_factor_before_costs": before,
        "average_r": average_r,
        "max_drawdown_pct": drawdown,
        "settings": {"timeframe": timeframe},
    }


@pytest.mark.parametrize("first, later, expected", [
    ({}, {"trades": 400}, "KEEP"),
    ({"factor": None}, {"trades": 400, "factor": None}, "KEEP"),  # no losing trade at all
    ({"factor": 1.149}, {}, "CHANGE"),
    ({}, {"average_r": 0.069}, "CHANGE"),
    ({"drawdown": 25.1}, {}, "CHANGE"),
    ({"factor": 0.5, "before": 0.6}, {"factor": 0.95, "before": 1.0}, "CHANGE"),
    ({"factor": 0.95, "before": 1.0}, {"factor": 0.5, "before": 0.6}, "CHANGE"),
    ({"factor": 0.5, "before": 1.05}, {"factor": 0.5, "before": 0.6}, "CHANGE"),
    ({"factor": 0.89, "before": 1.04}, {"factor": 0.89, "before": 1.04}, "RETIRE"),
])
def test_keep_needs_both_periods_and_change_one_of_them(first, later, expected):
    assert report.decide(_summary(**first), _summary(**later)) == expected


@pytest.mark.parametrize("first, later, expected", [
    ({"factor": 1.15 - 1e-12, "average_r": 0.07 - 1e-12, "drawdown": 25 + 1e-12}, {}, "KEEP"),
    ({}, {"factor": 1.15, "average_r": 0.07, "drawdown": 25.0}, "KEEP"),
    ({"factor": 0.5, "before": 1.05 - 1e-12}, {"factor": 0.5, "before": 0.6}, "CHANGE"),
    ({"factor": 0.90 - 1e-12, "before": 0.6}, {"factor": 0.5, "before": 0.6}, "CHANGE"),
])
def test_a_figure_exactly_on_its_limit_meets_it(first, later, expected):
    assert report.decide(_summary(**first), _summary(**later)) == expected


@pytest.mark.parametrize("timeframe, first, later, expected", [
    ("1h", 800, 200, "KEEP"),  # the later period and both together exactly on their numbers
    ("1h", 400, 600, "KEEP"),  # the first period exactly on its number
    ("1h", 399, 700, "CHANGE"),
    ("1h", 900, 199, "CHANGE"),
    ("1h", 400, 599, "CHANGE"),
    ("4h", 300, 200, "KEEP"),
    ("4h", 350, 150, "KEEP"),
    ("4h", 299, 250, "CHANGE"),
    ("4h", 400, 149, "CHANGE"),
    ("4h", 300, 199, "CHANGE"),
])
def test_keep_needs_enough_trades_in_each_period_and_in_both_together(timeframe, first, later, expected):
    assert report.decide(
        _summary(trades=first, timeframe=timeframe), _summary(trades=later, timeframe=timeframe)
    ) == expected


class StandIn:
    """Takes the place of ``load_candles`` and ``run_replay`` in the command."""

    def __init__(self):
        self.calls = []
        self.trades_of = lambda start: []

    def load_candles(self, start, end):
        self.calls.append(("load", start, end))
        return start, end

    def run_replay(self, candles, start, end):
        assert candles == (start, end)
        self.calls.append(("run", start, end))
        return _result(self.trades_of(start), start=start, end=end)


@pytest.fixture
def stand_in(monkeypatch):
    fake = StandIn()
    monkeypatch.setattr(command, "load_candles", fake.load_candles)
    monkeypatch.setattr(command, "run_replay", fake.run_replay)
    return fake


def _written(stem: str):
    directory = command.REPORT_DIR
    assert sorted(path.name for path in directory.iterdir()) == [f"{stem}.json", f"{stem}.md"]
    text = (directory / f"{stem}.md").read_text(encoding="utf-8")
    return text, json.loads((directory / f"{stem}.json").read_text(encoding="utf-8"))


def test_the_report_shows_the_figures_of_dec_1_first_and_then_the_rest(stand_in, capsys):
    stand_in.trades_of = lambda start: SMALL_LIST

    assert command.main(["--from", "2021-01-01", "--to", "2024-12-31"], today=date(2026, 12, 26)) == 0

    text, document = _written("2021-01-01_2024-12-31")
    shown = capsys.readouterr().out
    lines = text.splitlines()
    assert lines[0] == "# Replay report: 2021-01-01 to 2024-12-31"
    for line in (
        "- Period: 2021-01-01 to 2024-12-31 (UTC days, both included)",
        "- Candles: SHA-256 abc123",
        '- Setting timeframe: "1h"',
        "| Figure | Before costs | After costs | KEEP limit | Limit is |",
        "| Closed trades | - | 5 | at least 400 | missed |",
        "| Profit factor | 1.700 | 1.246 | at least 1.15 | met |",
        "| Average R | +0.500 | +0.240 | at least +0.07 | met |",
        "| Maximum drawdown | - | 2.32% | at most 25% | met |",
        "| Standard error of the average R | 0.916 |",
        "| Profit factor in R | 1.348 |",
        "| Trades per month | 0.1 |",
        "| Funding estimate, sum in dollars | 0.50 |",
        "| Funding estimate, average R | +0.010 |",
        "| half the cost | 1.480 | +0.370 | 1.98% |",
        "| double the cost | 0.909 | -0.020 | 3.21% |",
        "| 0 | 0 | 0 | 0 |",
        "| 2021 | 3 | 4.095 | +1.200 |",
        "| 2021-Q1 | 1 | no losses | +2.900 |",
        "| SHORT | 2 | 1.333 | +0.350 |",
        "| ETH/USDT | 2 | 0.000 | -0.675 |",
    ):
        assert line in lines, line
    assert text.index("| Closed trades |") < text.index("| Standard error")
    # The terminal gets the header and the figures of DEC-1 only, in plain ASCII.
    assert '- Setting timeframe: "1h"' in shown.splitlines()
    assert "| Profit factor | 1.700 | 1.246 | at least 1.15 | met |" in shown.splitlines()
    assert "Standard error" not in shown
    assert shown.isascii() and text.isascii()
    assert "Written: storage/replay/2021-01-01_2024-12-31.md and storage/replay/2021-01-01_2024-12-31.json" in shown
    assert document["summary"]["trades"] == len(document["trades"]) == 5
    assert document["keep_limits_met"]["trades"] is False
    assert document["trades"][1] == {
        "symbol": ETH, "side": "SHORT", "amount": 1.0,
        "entry_time": "2021-03-30T00:00:00+00:00", "entry_price": 200.0, "first_stop": 210.0,
        "exit_time": "2021-04-01T00:00:00+00:00", "exit_price": 210.0, "cost": 0.5,
    }


@pytest.mark.parametrize("first_day, last_day, row", [
    ("2021-01-01", "2024-12-31", "| Closed trades | - | 0 | at least 400 | missed |"),
    ("2025-01-01", "2026-11-30", "| Closed trades | - | 0 | at least 200 | missed |"),
    ("2025-01-01", "2026-10-31", "| Closed trades | - | 0 | - | - |"),
    ("2021-01-01", "2023-12-31", "| Closed trades | - | 0 | - | - |"),
    ("2024-03-05", "2024-03-05", "| Closed trades | - | 0 | - | - |"),
])
def test_the_number_of_trades_is_marked_only_for_the_periods_of_dec_1(stand_in, first_day, last_day, row):
    assert command.main(["--from", first_day, "--to", last_day], today=date(2026, 12, 26)) == 0

    text, document = _written(f"{first_day}_{last_day}")
    assert row in text.splitlines()
    assert ("trades" in document["keep_limits_met"]) == (row.endswith("missed |"))
    assert stand_in.calls[1][2] == _utc(last_day) + timedelta(days=1)


def _winners(count: int, start: datetime) -> list:
    """Trades that all gain 1 R, an hour apart."""
    return [
        ReplayTrade(BTC, "LONG", 1.0, start + timedelta(hours=i), 100.0, 99.0,
                    start + timedelta(hours=i + 1), 101.0, 0.0)
        for i in range(count)
    ]


def test_evidence_runs_both_periods_gives_the_result_and_writes_one_pair_of_files(stand_in, capsys):
    stand_in.trades_of = lambda start: _winners(700 if start.year == 2021 else 300, start)

    assert command.main(["--evidence"], today=date(2026, 12, 26)) == 0

    periods = [
        (_utc("2021-01-01"), _utc("2025-01-01")),
        (_utc("2025-01-01"), _utc("2026-12-01")),
    ]
    assert stand_in.calls == (
        [("load", *period) for period in periods] + [("run", *period) for period in periods]
    )
    text, document = _written("evidence_2021-01-01_2026-11-30")
    assert document["outcome"] == "KEEP"
    assert (document["trades_together"], document["enough_trades_together"]) == (1000, True)
    assert [(run["from"], run["to"], run["summary"]["trades"], run["keep_limits_met"]["trades"])
            for run in (document["first"], document["later"])] == [
        ("2021-01-01", "2024-12-31", 700, True), ("2025-01-01", "2026-11-30", 300, True),
    ]
    assert text.startswith("# Replay evidence: KEEP\n")
    for output in (text, capsys.readouterr().out):
        assert "# Replay evidence: KEEP\n" in output
        lines = output.splitlines()
        assert lines[lines.index("Result: KEEP") + 2] == (
            "KEEP needs every limit in both periods. Without KEEP, the result is CHANGE when at "
            "least one period has a profit factor of at least 1.05 before costs or 0.90 after "
            "costs, and RETIRE when none has."
        )
        assert "Closed trades of both periods together: 1000. KEEP needs at least 1000: met." in output
        assert "## 2021-01-01 to 2024-12-31" in output and "## 2025-01-01 to 2026-11-30" in output


def test_the_later_period_ends_with_the_last_full_month(stand_in):
    assert command.main(["--evidence"], today=date(2027, 1, 1)) == 0

    assert stand_in.calls[-1] == ("run", _utc("2025-01-01"), _utc("2027-01-01"))
    _, document = _written("evidence_2021-01-01_2026-12-31")
    assert document["outcome"] == "RETIRE"


def test_every_history_is_read_before_the_first_run(stand_in, monkeypatch, tmp_path, capsys):
    def load(start, end):
        if start.year == 2025:
            raise HistoryDataError("the later history is missing")
        return stand_in.load_candles(start, end)

    monkeypatch.setattr(command, "load_candles", load)

    assert command.main(["--evidence"], today=date(2026, 12, 26)) == 1

    assert [call[0] for call in stand_in.calls] == ["load"]
    assert capsys.readouterr().err == "FAILED: the later history is missing\n"
    assert not (tmp_path / "storage").exists()


@pytest.mark.parametrize("argv", [
    [],
    ["--from", "2024-01-01"],
    ["--evidence", "--to", "2024-01-01"],
    ["--from", "2024-01-02", "--to", "2024-01-01"],
])
def test_the_command_refuses_unclear_dates(stand_in, argv):
    with pytest.raises(SystemExit) as stop:
        command.main(argv)

    assert stop.value.code == 2 and stand_in.calls == []


def test_missing_history_ends_with_its_message_and_writes_nothing(tmp_path, capsys):
    assert command.main(["--from", "2024-02-15", "--to", "2024-02-16"]) == 1

    assert capsys.readouterr().err.startswith("FAILED: BTC/USDT 1h: no history in")
    assert not (tmp_path / "storage").exists()


def test_the_command_runs_the_real_runner_up_to_the_end_of_the_last_day(tmp_path):
    # Every pair rises for 46 days and falls sharply at 06:00 on the last day of the run.
    # The hourly rise is larger than the 0.2 wick, so that the close breaks out.
    close = 100.0 + 0.5 * np.arange(1128)
    close[1110:] -= 60.0
    opened = np.concatenate([close[:1], close[:-1]])
    candles = [
        [hours(i), float(o), float(max(o, c)) + 0.2, float(min(o, c)) - 0.2, float(c), 10.0]
        for i, (o, c) in enumerate(zip(opened, close))
    ]
    for symbol in WATCHLIST:
        exchange = FakeExchange(candles, now_ms=hours(1128))
        update_history(source_for(exchange), symbol, "1h", START, exchange.now_ms,
                       tmp_path / "storage" / "history")

    assert command.main(["--from", "2024-02-15", "--to", "2024-02-16"]) == 0

    def refuse(constant):
        raise AssertionError(f"{constant} is not valid JSON")

    directory = tmp_path / "storage" / "replay"
    text = (directory / "2024-02-15_2024-02-16.json").read_text(encoding="utf-8")
    document = json.loads(text, parse_constant=refuse)
    assert (directory / "2024-02-15_2024-02-16.md").is_file()
    assert document["summary"]["settings"]["end"] == "2024-02-17T00:00:00+00:00"
    assert document["summary"]["trades"] == len(document["trades"]) > 0
    assert {trade["exit_time"][:10] for trade in document["trades"]} == {"2024-02-16"}


def _git_in(folder, *arguments) -> str:
    return subprocess.run(
        ["git", "-c", "user.name=test", "-c", "user.email=test@example.invalid",
         "-c", "commit.gpgsign=false", "-c", "core.autocrlf=false", *arguments],
        cwd=folder, check=True, capture_output=True, text=True,
    ).stdout.strip()


def test_the_header_names_the_commit_and_says_when_trade_tool_differs(tmp_path, monkeypatch, stand_in):
    checkout = tmp_path / "checkout"
    code = checkout / "trade_tool"
    code.mkdir(parents=True)
    (code / "rules.py").write_text("A = 1\n")
    (checkout / "notes.md").write_text("x\n")
    _git_in(checkout, "init", "-q")
    _git_in(checkout, "add", ".")
    _git_in(checkout, "commit", "-q", "-m", "one")
    commit = _git_in(checkout, "rev-parse", "HEAD")
    monkeypatch.setattr(command, "_CODE_DIR", code)

    def header() -> tuple:
        assert command.main(["--from", "2021-01-01", "--to", "2021-01-31"]) == 0
        text, document = _written("2021-01-01_2021-01-31")
        return document["commit"], document["code_modified"], text.splitlines()[2]

    clean = (commit, False, f"Commit: {commit}")
    changed = (commit, True, f"Commit: {commit} (files under trade_tool/ differ from this commit)")
    assert header() == clean
    (checkout / "notes.md").write_text("changed outside trade_tool/\n")
    assert header() == clean
    (code / "new.py").write_text("B = 2\n")  # not tracked yet
    assert header() == changed
    (code / "new.py").unlink()
    (code / "rules.py").write_text("A = 2\n")
    assert header() == changed

    # Without a checkout, or without git, the header says "unknown".
    plain = tmp_path / "plain"
    plain.mkdir()
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path))
    monkeypatch.setattr(command, "_CODE_DIR", plain)
    assert header() == ("unknown", None, "Commit: unknown")
    monkeypatch.setattr(command, "_CODE_DIR", code)
    monkeypatch.setenv("PATH", str(plain))
    assert header() == ("unknown", None, "Commit: unknown")
