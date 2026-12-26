"""The versions of round 1 as data and the command that runs them (issue #183).

The figures are calculated by hand. ``--round-1`` runs with a stand-in for the
runner, apart from one run of the real one on made-up candles.
"""

import json
import math
from dataclasses import asdict, replace
from datetime import date, datetime, timedelta, timezone

import numpy as np
import pandas as pd
import pytest

import trade_tool.replay.__main__ as command
from tests.test_candle_history import START, FakeExchange, hours, source_for
from tests.test_replay_report import _result, _summary, _trade
from trade_tool.config import TREND_BREAKOUT, WATCHLIST, TrendBreakoutConfig
from trade_tool.market_data.history import HistoryDataError, update_history
from trade_tool.replay import report
from trade_tool.replay.runner import ReplayTrade, load_candles
from trade_tool.replay.versions import VERSIONS
from trade_tool.risk import RiskConfig
from trade_tool.signals import TrendBreakoutSignalGenerator

BTC, ETH = "BTC/USDT", "ETH/USDT"

# Small windows, so that twenty candles of a steady trend give an entry.
SMALL = TrendBreakoutConfig(
    breakout_lookback=3, trend_ema_period=5, adx_period=3, adx_threshold=1.0,
    regime_fast_ema=2, regime_slow_ema=4,
)


@pytest.fixture(autouse=True)
def _empty_working_directory(tmp_path, monkeypatch):
    """Every default path is relative to the working directory: keep the repo out of reach."""
    monkeypatch.chdir(tmp_path)


# ---------------------------------------------------------------------------
# The versions
# ---------------------------------------------------------------------------

_V1_RULES = {
    "timeframe": "4h", "regime_fast_ema": 25, "regime_slow_ema": 100, "trend_ema_period": 50,
    "breakout_lookback": 20, "max_entry_delay_minutes": 15,
}


@pytest.mark.parametrize("name, rules, risk", [
    ("V1", _V1_RULES, {}),
    ("V2", {"timeframe": "1h", "breakout_lookback": 48, "trailing_atr_multiplier": 3.5},
     {"atr_stop_multiplier": 2.5}),
    ("V3", {"timeframe": "1h", "min_volume_ratio": 1.2, "min_atr_pct": 1.2}, {}),
    ("V4", {**_V1_RULES, "trailing_atr_multiplier": 3.5}, {"atr_stop_multiplier": 2.5}),
])
def test_each_version_is_its_row_of_dec_1_and_the_apps_settings_for_the_rest(name, rules, risk):
    assert list(VERSIONS) == ["V1", "V2", "V3", "V4"]
    # 0.5% risk per trade and the 35% rule come with the app's settings.
    app_risk = RiskConfig(max_risk_per_trade_pct=0.5, min_planned_risk_share=0.35)

    assert asdict(VERSIONS[name].rules) == {**asdict(TREND_BREAKOUT), **rules}
    assert asdict(VERSIONS[name].risk) == {**asdict(app_risk), **risk}


# ---------------------------------------------------------------------------
# The two entry conditions
# ---------------------------------------------------------------------------

def _enters(side, rules, *, last_close=100.0, volume=1000.0, average=10.0, atr=50.0) -> bool:
    """Whether the last candle of a steady trend towards ``side`` is an entry."""
    step = 1.0 if side == "LONG" else -1.0
    close = last_close - step * np.arange(19.0, -1.0, -1.0)
    frame = pd.DataFrame(
        {"high": close + 0.5, "low": close - 0.5, "close": close,
         "volume": volume, "vol_sma20": average, "atr": atr},
        index=pd.date_range("2024-01-01", periods=20, freq="1h", tz="UTC"),
    )
    out = TrendBreakoutSignalGenerator(rules).generate(frame, "BULL" if side == "LONG" else "BEAR")
    return bool(out["long_entry" if side == "LONG" else "short_entry"].iloc[-1])


@pytest.mark.parametrize("side", ["LONG", "SHORT"])
def test_the_entry_conditions_are_off_unless_set(side):
    assert TREND_BREAKOUT.min_volume_ratio is None and TREND_BREAKOUT.min_atr_pct is None
    # Without them, neither the volume nor the range of a candle matters, not even a missing one.
    for volume, average, atr in ((0.0, 10.0, 0.0), (math.nan, math.nan, math.nan)):
        assert _enters(side, SMALL, volume=volume, average=average, atr=atr)


@pytest.mark.parametrize("side", ["LONG", "SHORT"])
@pytest.mark.parametrize("volume, average, enters", [
    (12.01, 10.0, True),
    (12.0, 10.0, False),  # exactly 1.2 times
    (3.6, 3.0, False),  # exactly 1.2 times, although 1.2 * 3.0 is below 3.6 as floats
    (1000.0, math.nan, False),  # no average
    (math.nan, 10.0, False),
])
def test_the_volume_has_to_be_above_its_average_times_the_ratio(side, volume, average, enters):
    rules = replace(SMALL, min_volume_ratio=1.2)

    assert _enters(side, rules, volume=volume, average=average) is enters


@pytest.mark.parametrize("side", ["LONG", "SHORT"])
@pytest.mark.parametrize("atr, enters", [
    (0.691, True),
    (0.69, True),  # exactly 1.2% of 57.5, although 1.2 / 100 * 57.5 is above 0.69 as floats
    (0.689, False),
    (math.nan, False),
])
def test_the_atr_has_to_reach_its_share_of_the_close(side, atr, enters):
    rules = replace(SMALL, min_atr_pct=1.2)

    assert _enters(side, rules, last_close=57.5, atr=atr) is enters


@pytest.mark.parametrize("side", ["LONG", "SHORT"])
def test_both_conditions_are_needed_when_both_are_set(side):
    rules = replace(SMALL, min_volume_ratio=1.2, min_atr_pct=1.2)

    assert _enters(side, rules)
    assert not _enters(side, rules, volume=10.0)
    assert not _enters(side, rules, atr=0.1)


@pytest.mark.parametrize("name", ["min_volume_ratio", "min_atr_pct"])
@pytest.mark.parametrize("value", [0.0, math.nan, True])
def test_a_set_entry_condition_is_a_positive_number(name, value):
    with pytest.raises(ValueError, match=name):
        TrendBreakoutConfig(**{name: value})


# ---------------------------------------------------------------------------
# History before the start
# ---------------------------------------------------------------------------

def test_load_candles_needs_five_times_the_longest_ema_of_the_rules_before_the_start(tmp_path):
    rules = VERSIONS["V1"].rules  # the longest EMA is 100 candles long
    candles = [[hours(4 * i), 100.0, 101.0, 99.0, 100.0, 10.0] for i in range(510)]
    for symbol in (BTC, ETH):
        exchange = FakeExchange(candles, now_ms=hours(4 * 510))
        update_history(source_for(exchange), symbol, "4h", START, exchange.now_ms, tmp_path)
    start = START + timedelta(hours=4 * 500)

    def load(start, params):
        return load_candles(
            start, start + timedelta(hours=4), symbols=[ETH], params=params, directory=tmp_path
        )

    assert list(load(start, rules)) == [ETH, BTC]
    with pytest.raises(HistoryDataError, match="499 candles before .* 500 are needed"):
        load(start - timedelta(hours=4), rules)
    with pytest.raises(HistoryDataError, match="600 are needed"):  # here the trend EMA is longest
        load(start, replace(rules, trend_ema_period=120))


# ---------------------------------------------------------------------------
# The best version and what follows
# ---------------------------------------------------------------------------

def _rows(**versions) -> dict:
    """Summaries of the first period: V1 and V4 on 4H candles, V2 and V3 on 1H candles."""
    return {
        name: _summary(timeframe=VERSIONS[name].rules.timeframe, **figures)
        for name, figures in versions.items()
    }


@pytest.mark.parametrize("summaries, expected", [
    # Two versions meet all limits: the higher factor wins.
    (_rows(V1={"factor": 1.2}, V2={"factor": 1.4}, V3={"factor": 1.3}), ("V2", True)),
    # A higher factor does not help a version that breaks a limit.
    (_rows(V1={"factor": 1.2}, V2={"factor": 2.0, "drawdown": 26.0}), ("V1", True)),
    # None meets all: the highest factor among those with enough trades.
    (_rows(V1={"factor": 2.0, "trades": 299}, V2={"factor": 1.1}, V3={"factor": 1.05}),
     ("V2", False)),
    # None has enough trades (300 on 4H candles, 400 on 1H candles).
    (_rows(V1={"trades": 299}, V2={"trades": 399}), (None, False)),
    # Every figure exactly on its limit meets it.
    (_rows(V1={"factor": 1.15, "average_r": 0.07, "drawdown": 25.0, "trades": 300},
           V2={"factor": 3.0, "trades": 399}), ("V1", True)),
    # Without a losing trade there is no factor, and nothing beats that.
    (_rows(V1={"factor": 9.0}, V4={"factor": None}), ("V4", True)),
])
def test_the_best_version_of_round_1(summaries, expected):
    assert report.best_of_round_1(summaries) == expected


@pytest.mark.parametrize("outcome, best, expected", [
    ("KEEP", _summary(), "ADOPT"),
    ("NOT KEEP", _summary(factor=0.9, before=1.15), "ROUND 2"),  # exactly on the limit
    ("NOT KEEP", _summary(factor=None, before=None), "ROUND 2"),  # no losing trade
    ("NOT KEEP", _summary(factor=1.14, before=1.149), "RETIRE"),
    ("NOT KEEP", None, "RETIRE"),  # no version with enough trades
])
def test_what_follows_round_1(outcome, best, expected):
    assert report.after_round_1(outcome, best) == expected


# ---------------------------------------------------------------------------
# First stops on the limits of their distance
# ---------------------------------------------------------------------------

def test_the_report_counts_the_first_stops_on_the_limits_of_their_distance(monkeypatch):
    def trade(side, entry, stop):
        return _trade(BTC, side, 1.0, "2021-02-01", entry, stop, "2021-02-02", entry, 0.0)

    # The engine builds a stop on a limit like this, so that its share is rarely exact.
    trades = [
        trade("LONG", 0.0712, 0.0712 - 0.0712 * (0.5 / 100.0)),
        trade("SHORT", 0.5321, 0.5321 + 0.5321 * (0.5 / 100.0)),
        trade("LONG", 0.0712, 0.0712 - 0.0712 * (8.0 / 100.0)),
        trade("SHORT", 1.0, 1.0 + 1.0 * (8.0 / 100.0)),
        trade("LONG", 100.0, 92.0),
        trade("LONG", 100.0, 99.49),  # just beyond the lower limit
        trade("SHORT", 100.0, 107.99),  # just short of the upper one
    ]
    monkeypatch.setattr(command, "load_candles", lambda start, end: None)
    monkeypatch.setattr(
        command, "run_replay", lambda candles, start, end: _result(trades, start=start, end=end)
    )

    assert command.main(["--from", "2021-01-01", "--to", "2024-12-31"]) == 0

    stem = command.REPORT_DIR / "2021-01-01_2024-12-31"
    document = json.loads(stem.with_suffix(".json").read_text(encoding="utf-8"))
    assert document["summary"]["first_stops"] == {"at_lower_limit": 2, "at_upper_limit": 3}
    lines = stem.with_suffix(".md").read_text(encoding="utf-8").splitlines()
    assert "| First stops at the lower limit (0.5% of the price) | 2 |" in lines
    assert "| First stops at the upper limit (8% of the price) | 3 |" in lines


# ---------------------------------------------------------------------------
# The command --round-1
# ---------------------------------------------------------------------------

def _series(wins, losses, cost=0.0) -> tuple:
    """Numbers of gains and losses of 1 R each, and the cost of each trade."""
    return wins, losses, cost


STRONG = _series(420, 180)  # profit factor 2.333, average R +0.4
GOOD = _series(360, 240)  # 1.5 and +0.2
WEAK = _series(310, 290)  # 1.069 and +0.033
COSTLY = _series(330, 270, 0.06)  # 1.222 before costs, 1.084 after them
FEW = _series(90, 10)  # a factor of 9 from too few trades
FIRST_DAYS = (datetime(2021, 1, 1, tzinfo=timezone.utc), datetime(2025, 1, 1, tzinfo=timezone.utc))
LATER_DAYS = (FIRST_DAYS[1], datetime(2026, 12, 1, tzinfo=timezone.utc))


def _traded(series, start) -> list:
    """The trades of a series, gains and losses spread evenly."""
    wins, losses, cost = series
    total = wins + losses
    trades = []
    for i in range(total):
        entered = start + timedelta(hours=i)
        won = (i + 1) * wins // total > i * wins // total
        trades.append(ReplayTrade(
            BTC, "LONG", 1.0, entered, 100.0, 99.0, entered + timedelta(hours=1),
            101.0 if won else 99.0, cost,
        ))
    return trades


class RoundStandIn:
    """Takes the place of ``load_candles`` and ``run_replay`` in ``--round-1``."""

    def __init__(self, monkeypatch, first, later):
        self.first, self.later, self.calls = first, later, []
        monkeypatch.setattr(command, "load_candles", self.load_candles)
        monkeypatch.setattr(command, "run_replay", self.run_replay)

    def load_candles(self, start, end, params):
        self.calls.append(("load", _name_of(params), start, end))
        return params, start, end

    def run_replay(self, candles, start, end, params, risk_config):
        assert candles == (params, start, end)  # the history of this version and period
        name = _name_of(params)
        assert risk_config == VERSIONS[name].risk
        self.calls.append(("run", name, start, end))
        series = self.first[name] if start == FIRST_DAYS[0] else self.later
        result = _result(_traded(series, start), start=start, end=end)
        return replace(result, settings={**result.settings, "timeframe": params.timeframe})


def _name_of(rules) -> str:
    return next(name for name, version in VERSIONS.items() if version.rules == rules)


CHOSEN = (
    "has the highest profit factor after costs among the versions that meet all KEEP limits "
    "in the first period."
)
UNUSED = "No version meets all KEEP limits in the first period, so the later period stays unused."


@pytest.mark.parametrize("first, later, best, outcome, next_step, reason, follows", [
    pytest.param(
        {"V1": GOOD, "V2": STRONG, "V3": FEW, "V4": WEAK}, GOOD, "V2", "KEEP", "ADOPT",
        f"V2 {CHOSEN} It meets all of them in the later period too.",
        "V2 becomes the app's rule set (M2-4).",
        id="keep",
    ),
    pytest.param(
        {"V1": GOOD, "V2": STRONG, "V3": FEW, "V4": WEAK}, WEAK, "V2", "NOT KEEP", "ROUND 2",
        f"V2 {CHOSEN} In the later period it misses these limits: profit factor, average R.",
        "round 2 (M2-3), because V2 has a profit factor of at least 1.15 before costs in the "
        "first period.",
        id="misses later",
    ),
    pytest.param(
        {"V1": WEAK, "V2": _series(240, 160), "V3": WEAK, "V4": WEAK}, _series(120, 80),
        "V2", "NOT KEEP", "ROUND 2",
        f"V2 {CHOSEN} The two periods together have too few closed trades.",
        "round 2 (M2-3), because V2 has a profit factor of at least 1.15 before costs in the "
        "first period.",
        id="too few together",
    ),
    pytest.param(
        {"V1": WEAK, "V2": COSTLY, "V3": FEW, "V4": WEAK}, None, "V2", "NOT KEEP", "ROUND 2",
        f"{UNUSED} V2 has the highest profit factor after costs among the versions with enough "
        "closed trades.",
        "round 2 (M2-3), because V2 has a profit factor of at least 1.15 before costs in the "
        "first period.",
        id="none meets all",
    ),
    pytest.param(
        {"V1": WEAK, "V2": WEAK, "V3": FEW, "V4": FEW}, None, "V1", "NOT KEEP", "RETIRE",
        f"{UNUSED} V1 has the highest profit factor after costs among the versions with enough "
        "closed trades.",
        "the strategy is retired, because V1 has a profit factor below 1.15 before costs in "
        "the first period.",
        id="weak before costs",
    ),
    pytest.param(
        {"V1": FEW, "V2": FEW, "V3": FEW, "V4": FEW}, None, None, "NOT KEEP", "RETIRE",
        "No version has enough closed trades in the first period, so there is no best version "
        "and the later period stays unused.",
        "the strategy is retired, because there is no best version.",
        id="no best version",
    ),
])
def test_round_1_tries_the_best_version_on_the_later_period_only_if_it_meets_all_limits(
    monkeypatch, capsys, first, later, best, outcome, next_step, reason, follows
):
    stand_in = RoundStandIn(monkeypatch, first, later)

    assert command.main(["--round-1"], today=date(2026, 12, 26)) == 0

    # Every history is read first, then V1 to V4 run on the first period, each with its own
    # rules, and at most the best one on the later period, which ends with the last full month.
    loads = [("load", name, *days) for days in (FIRST_DAYS, LATER_DAYS) for name in VERSIONS]
    runs = [("run", name, *FIRST_DAYS) for name in VERSIONS]
    if later is not None:
        runs.append(("run", best, *LATER_DAYS))
    assert stand_in.calls == loads + runs

    stem = "round1_2021-01-01_" + ("2024-12-31" if later is None else "2026-11-30")
    assert sorted(path.name for path in command.REPORT_DIR.iterdir()) == [f"{stem}.json", f"{stem}.md"]
    document = json.loads((command.REPORT_DIR / f"{stem}.json").read_text(encoding="utf-8"))
    assert sorted(document) == sorted(
        ["commit", "code_modified", "outcome", "best", "next", "versions", "later"]
    )
    assert (document["outcome"], document["best"], document["next"]) == (outcome, best, next_step)
    assert list(document["versions"]) == list(VERSIONS)
    keys = ["from", "to", "period", "keep_limits_met", "summary", "trades"]
    for run in document["versions"].values():
        assert list(run) == keys
        assert (run["from"], run["to"], run["period"]) == ("2021-01-01", "2024-12-31", "first")
    if later is None:
        assert document["later"] is None
    else:
        assert list(document["later"]) == keys and document["later"]["period"] == "later"
        assert document["later"]["to"] == "2026-11-30"

    text = (command.REPORT_DIR / f"{stem}.md").read_text(encoding="utf-8")
    shown = capsys.readouterr().out
    for output in (text, shown):
        lines = output.splitlines()
        for line in (
            f"# Round 1 of the versions: {outcome}",
            f"Result: {outcome}",
            f"Best version: {best or 'none'}",
            f"Next: {next_step}",
            f"Reason: {reason}",
            f"What follows: {follows}",
            "| KEEP limit | - | at least 400 (1h), 300 (4h) | - | at least 1.15 | - | "
            "at least +0.07 | at most 25% | - |",
        ):
            assert line in lines, line
        assert output.isascii()
    assert ("| KEEP limit | - | at least 200 (1h), 150 (4h) |" in text) == (later is not None)
    # The files hold the full report of every run; the terminal does not.
    reports = [line for line in text.splitlines() if line.startswith("## Report of ")]
    assert reports == [f"## Report of {name}: 2021-01-01 to 2024-12-31" for name in VERSIONS] + (
        [] if later is None else [f"## Report of {best}: 2025-01-01 to 2026-11-30"]
    )
    assert "## Report of " not in shown and "Standard error" not in shown


def test_round_1_shows_the_figures_of_every_version_next_to_the_limits(monkeypatch, capsys):
    RoundStandIn(monkeypatch, {"V1": COSTLY, "V2": STRONG, "V3": FEW, "V4": GOOD}, GOOD)

    assert command.main(["--round-1"], today=date(2026, 12, 26)) == 0

    lines = capsys.readouterr().out.splitlines()
    for line in (
        "| V1 | 4h | 600 (met) | 1.222 | 1.084 (missed) | +0.100 | +0.040 (missed) | "
        "0.15% (met) | missed |",
        "| V2 | 1h | 600 (met) | 2.333 | 2.333 (met) | +0.400 | +0.400 (met) | 0.10% (met) | met |",
        "| V3 | 1h | 100 (missed) | 9.000 | 9.000 (met) | +0.800 | +0.800 (met) | "
        "0.10% (met) | missed |",
        "| V2 | 1h | 600 (met) | 1.500 | 1.500 (met) | +0.200 | +0.200 (met) | 0.10% (met) | met |",
        "Closed trades of the two periods together: 1200. KEEP needs at least 1000: met.",
    ):
        assert line in lines, line
    # The later period stands under its own heading, after the four versions.
    assert lines.index("## V2 on 2025-01-01 to 2026-11-30") > lines.index(
        "## The versions on 2021-01-01 to 2024-12-31"
    )


def test_round_1_runs_nothing_unless_every_history_is_there(monkeypatch, tmp_path, capsys):
    stand_in = RoundStandIn(monkeypatch, {name: GOOD for name in VERSIONS}, GOOD)

    def load(start, end, params):
        if start == LATER_DAYS[0]:
            raise HistoryDataError("the later history is missing")
        return stand_in.load_candles(start, end, params)

    monkeypatch.setattr(command, "load_candles", load)

    assert command.main(["--round-1"], today=date(2026, 12, 26)) == 1

    assert {call[0] for call in stand_in.calls} == {"load"}
    assert capsys.readouterr().err == "FAILED: the later history is missing\n"
    assert not (tmp_path / "storage").exists()


@pytest.mark.parametrize("argv", [
    ["--round-1", "--evidence"],
    ["--round-1", "--from", "2024-01-01"],
    ["--round-1", "--to", "2024-01-01"],
])
def test_round_1_takes_no_dates_and_no_other_order(monkeypatch, argv):
    stand_in = RoundStandIn(monkeypatch, {}, None)

    with pytest.raises(SystemExit) as stop:
        command.main(argv)

    assert stop.value.code == 2 and stand_in.calls == []


def test_round_1_runs_from_start_to_end_with_the_real_runner_on_made_up_candles(
    tmp_path, monkeypatch
):
    # Stand-ins for the dates and for the numbers of trades only; rules and runner are real.
    monkeypatch.setattr(report, "FIRST_PERIOD", (date(2024, 2, 1), date(2024, 2, 15)))
    monkeypatch.setattr(report, "LATER_PERIOD_FIRST_DAY", date(2024, 2, 16))
    monkeypatch.setattr(report, "ENOUGH_TRADES", {
        "1h": {"first": 5, "later": 5, "both": 10},
        "4h": {"first": 1, "later": 1, "both": 2},
    })
    end = datetime(2024, 3, 1, tzinfo=timezone.utc)
    # 1H candles from 48 days before the first period, 4H candles from 92 days before it.
    for timeframe, length, first in (
        ("1h", 1, datetime(2023, 12, 15, tzinfo=timezone.utc)),
        ("4h", 4, datetime(2023, 11, 1, tzinfo=timezone.utc)),
    ):
        step = timedelta(hours=length)
        count = int((end - first) / step)
        # 40 candles that rise by 0.5%, then 4 that fall by 3%, over and over.
        close = 100.0 * np.cumprod(np.resize([1.005] * 40 + [0.97] * 4, count))
        opened = np.concatenate([[100.0], close[:-1]])
        candles = [
            [int((first + i * step).timestamp() * 1000), float(o), float(max(o, c)) * 1.005,
             float(min(o, c)) * 0.995, float(c), 30.0 if i % 3 == 0 else 10.0]
            for i, (o, c) in enumerate(zip(opened, close))
        ]
        for symbol in WATCHLIST:
            exchange = FakeExchange(candles, now_ms=int(end.timestamp() * 1000))
            update_history(source_for(exchange), symbol, timeframe, first, exchange.now_ms,
                           tmp_path / "storage" / "history")

    assert command.main(["--round-1"], today=date(2024, 3, 1)) == 0

    def refuse(constant):
        raise AssertionError(f"{constant} is not valid JSON")

    stem = command.REPORT_DIR / "round1_2024-02-01_2024-02-29"
    document = json.loads(stem.with_suffix(".json").read_text(encoding="utf-8"), parse_constant=refuse)
    assert stem.with_suffix(".md").read_text(encoding="utf-8").isascii()
    for name, run in document["versions"].items():
        version = VERSIONS[name]
        settings = run["summary"]["settings"]
        assert settings["timeframe"] == version.rules.timeframe
        assert settings["breakout"] == {
            **asdict(version.rules), "entry_priority": list(version.rules.entry_priority)
        }
        assert settings["risk"] == version.risk.to_dict()
        assert run["summary"]["trades"] == len(run["trades"]) > 0
    best = document["best"]
    assert (document["outcome"], document["next"]) == ("KEEP", "ADOPT")
    assert document["later"]["summary"]["settings"]["breakout"] == (
        document["versions"][best]["summary"]["settings"]["breakout"]
    )
    assert document["later"]["summary"]["trades"] > 0
