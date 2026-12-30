"""The figures and the judgement of the US runs (M10-4), with numbers calculated by hand."""

from __future__ import annotations

import json
from datetime import date

import pytest

from trade_tool.stocks import us_report
from trade_tool.stocks.engine import US_TERMS, DayEnd, Position, RunResult, Trade, run
from trade_tool.stocks.model import Bar, Candidate, Decision

# 911 days from the first to the last: two years and a half.
DAYS = (
    date(2017, 1, 3), date(2017, 12, 29), date(2018, 1, 2), date(2018, 12, 31), date(2019, 7, 3),
)
EQUITY = (100_000.0, 120_000.0, 96_000.0, 108_000.0, 121_000.0)
CASH = (100_000.0, 60_000.0, 96_000.0, 54_000.0, 121_000.0)  # in stocks: 0, 50, 0, 50, 0%
SPY = dict(zip(DAYS, (200.0, 240.0, 220.0, 200.0, 260.0)))


def yearly(ratio: float) -> float:
    """The yearly gain in percent of a value that grew by ``ratio`` in those 911 days."""
    return (ratio ** (365.25 / 911) - 1) * 100


def trade(entry: int, leave: int, result: float, *, risk=500.0, costs=100.0, reason="stop"):
    return Trade(
        "AAA", DAYS[entry], 10.0, DAYS[leave], 11.0, 100, 9.0, risk, costs, 0.0, result, reason
    )


TRADES = (
    trade(1, 1, -500.0, reason="sell"),
    trade(1, 2, 1000.0),
    trade(3, 4, 200.0, risk=400.0, costs=60.0),
)


def result_of(trades=TRADES, **changes) -> RunResult:
    fields = {
        "trades": trades,
        "days": tuple(DayEnd(*row) for row in zip(DAYS, CASH, EQUITY)),
        "positions": (),
        "skipped": {},
        "settings": {"weight": None, "cost_share": 0.001, "initial_cash": 100_000.0},
    }
    return RunResult(**{**fields, **changes})


FULL = us_report.figures(result_of(), SPY)


# The figures of a run


def test_profit_factor_average_r_and_its_standard_error():
    assert FULL["trades"] == 3
    assert FULL["profit_factor"] == pytest.approx(1200 / 500)
    assert FULL["average_r"] == pytest.approx((-1.0 + 2.0 + 0.5) / 3)
    assert FULL["standard_error_r"] == pytest.approx(1.5 / 3**0.5)


def test_gain_drawdown_and_yearly_gain_of_the_account_and_of_spy():
    assert (FULL["first_day"], FULL["last_day"]) == ("2017-01-03", "2019-07-03")
    assert FULL["equity"] == pytest.approx({
        "gain_pct": 21.0,
        "max_drawdown_pct": 20.0,  # 120000 to 96000
        "yearly_gain_pct": yearly(1.21),
        "yearly_gain_per_drawdown": yearly(1.21) / 20.0,
    })
    assert FULL["spy"] == pytest.approx({  # bought at 200 at the first close, held to 260
        "gain_pct": 30.0,
        "max_drawdown_pct": 100 / 6,  # 240 to 200
        "yearly_gain_pct": yearly(1.3),
        "yearly_gain_per_drawdown": yearly(1.3) / (100 / 6),
    })
    assert FULL["equity"]["yearly_gain_pct"] == pytest.approx(7.9422, abs=1e-4)


def test_a_value_that_never_falls_has_no_ratio():
    days = tuple(DayEnd(day, 100.0 + number, 100.0 + number) for number, day in enumerate(DAYS))

    figures = us_report.figures(result_of(days=days), dict.fromkeys(DAYS, 5.0))

    assert figures["equity"]["yearly_gain_per_drawdown"] is None
    assert figures["spy"] == {
        "gain_pct": 0.0, "max_drawdown_pct": 0.0, "yearly_gain_pct": 0.0,
        "yearly_gain_per_drawdown": None,
    }


def test_the_lists_for_information():
    positions = (Position("BBB", DAYS[3], 1.0, 1, 0.9, 0.1, 1.0, 0.9, 1.0, 1.0),)
    figures = us_report.figures(
        result_of(positions=positions, skipped={"gap": 2, "full": 1}), SPY
    )

    assert figures["average_days_held"] == pytest.approx(5 / 3)  # 1, 2 and 2 trading days
    assert figures["average_in_stocks_pct"] == pytest.approx(20.0)
    assert figures["skipped"] == {"gap": 2, "full": 1} and figures["open_positions"] == 1
    assert [*figures["by_exit_year"]] == ["2017", "2018", "2019"]
    assert figures["by_exit_year"]["2018"] == {
        "trades": 1, "profit_factor": None, "average_r": 2.0
    }
    assert figures["by_reason"]["sell"]["trades"] == 1
    assert figures["by_reason"]["stop"]["average_r"] == pytest.approx(1.25)
    assert figures["by_calendar_year"]["2017"] == pytest.approx(
        {"equity_pct": 20.0, "spy_pct": 20.0}
    )
    assert figures["by_calendar_year"]["2018"] == pytest.approx(
        {"equity_pct": -10.0, "spy_pct": -100 / 6}
    )
    assert figures["by_calendar_year"]["2019"] == pytest.approx(
        {"equity_pct": 100 * (121 / 108 - 1), "spy_pct": 30.0}
    )
    assert figures["settings"] == result_of().settings


def test_the_same_trades_at_half_and_at_double_the_cost():
    assert FULL["half_cost"]["profit_factor"] == pytest.approx(1280 / 450)
    assert FULL["half_cost"]["average_r"] == pytest.approx((-0.9 + 2.1 + 0.575) / 3)
    assert FULL["double_cost"]["profit_factor"] == pytest.approx(1040 / 600)
    assert FULL["double_cost"]["average_r"] == pytest.approx((-1.2 + 1.8 + 0.35) / 3)


def test_the_share_of_the_ten_best_trades():
    winners = tuple(trade(1, 2, 100.0 * number) for number in range(1, 13))

    figures = us_report.figures(result_of(trades=(*winners, trade(1, 2, -50.0))), SPY)

    assert figures["best_trades_share_pct"] == pytest.approx(7500 / 7800 * 100)


def test_a_day_without_a_value_of_spy_is_refused():
    with pytest.raises(ValueError, match="2018-01-02: no SPY value"):
        us_report.figures(result_of(), {day: v for day, v in SPY.items() if day != DAYS[2]})


def test_the_figures_of_a_run_of_the_engine_are_plain_values():
    bars = {
        "AAA": {day: Bar(10.0, 11.0 + rise, 9.5, 10.0 + rise) for rise, day in enumerate(DAYS)}
    }

    class BuyOnce:
        def decide(self, day, held):
            return Decision((Candidate("AAA", 10.0, 0.5),) if day == DAYS[0] else ())

        def atr(self, day, symbol):
            return 0.5

    result = run(DAYS, bars, BuyOnce(), first_stop_atr=3.0, trailing_stop_atr=None,
                 weight=0.10, terms=US_TERMS, final_prices={})
    figures = us_report.figures(result, SPY)

    assert json.loads(json.dumps(figures)) == figures
    assert figures["settings"]["weight"] == 0.10 and figures["open_positions"] == 1
    assert us_report.keep_limits(figures)["trades"] is False


# The limits of DEC-11


def judged(
    *, trades=300, weight=None, factor=1.5, r=0.2, drawdown=10.0, gain=30.0, ratio=2.0, spy=1.0
) -> dict:
    """Figures that meet every limit, with the given ones changed."""
    return {
        **FULL,
        "trades": trades,
        "profit_factor": factor,
        "average_r": r,
        "equity": {
            "gain_pct": gain, "max_drawdown_pct": drawdown, "yearly_gain_pct": 8.0,
            "yearly_gain_per_drawdown": ratio,
        },
        "spy": {
            "gain_pct": 20.0, "max_drawdown_pct": 30.0, "yearly_gain_pct": 6.0,
            "yearly_gain_per_drawdown": spy,
        },
        "settings": {**FULL["settings"], "weight": weight},
    }


def held(trades=75, **changes) -> dict:
    """``judged`` for a version that buys by a weight."""
    return judged(weight=0.10, trades=trades, **changes)


@pytest.mark.parametrize(("weight", "needed"), [(None, 300), (0.10, 75), (1 / 15, 75)])
@pytest.mark.parametrize(
    ("changes", "missed"),
    [
        ({}, None),
        ({"beyond": -1}, "trades"),
        ({"factor": 1.25}, None),
        ({"factor": 1.2499}, "profit_factor"),
        ({"factor": None}, None),  # no losing trade
        ({"r": 0.07}, None),
        ({"r": 0.0699}, "average_r"),
        ({"drawdown": 25.0}, None),
        ({"drawdown": 25.01}, "max_drawdown"),
        ({"gain": 0.01}, None),
        ({"gain": 0.0}, "gain"),
        ({"ratio": 1.001}, None),
        ({"ratio": 1.0}, "beats_spy"),
        ({"ratio": 0.999}, "beats_spy"),
        ({"ratio": None}, None),  # no drawdown
        ({"ratio": None, "spy": None}, "beats_spy"),
    ],
)
def test_each_limit_from_both_sides_and_on_it(weight, needed, changes, missed):
    changes = dict(changes)
    trades = needed + changes.pop("beyond", 0)

    met = us_report.keep_limits(judged(weight=weight, trades=trades, **changes))

    assert list(met) == [
        "trades", "profit_factor", "average_r", "max_drawdown", "gain", "beats_spy"
    ]
    assert [name for name, is_met in met.items() if not is_met] == ([missed] if missed else [])


def test_a_run_without_a_trade_meets_no_limit_that_counts_trades():
    met = us_report.keep_limits(judged(trades=0, factor=None, r=None, ratio=None))

    assert [name for name, is_met in met.items() if not is_met] == [
        "trades", "profit_factor", "average_r", "beats_spy"
    ]


# What follows each step


def test_round_1_sends_the_highest_yearly_gain_per_drawdown_to_the_exam():
    runs = {
        "U1": judged(ratio=1.5),
        "U2": judged(ratio=3.0, drawdown=26.0),  # higher, but it misses a limit
        "U3": held(ratio=2.0),
        "U4": held(ratio=1.8),
    }

    assert us_report.after_round_1(runs) == {"best": "U3", "next": "EXAM"}
    assert us_report.after_round_2(runs) == {"best": "U3", "next": "EXAM"}


def test_of_two_equal_versions_the_first_wins():
    runs = {"U1": judged(ratio=1.5), "U2": judged(ratio=2.0), "U3": held(ratio=2.0)}

    assert us_report.after_round_1(runs)["best"] == "U2"
    assert us_report.after_round_2(runs)["best"] == "U2"
    low = {name: {**run, "average_r": 0.0} for name, run in runs.items()}
    assert us_report.after_round_1(low) == {"best": "U2", "next": "CHANGE"}


@pytest.mark.parametrize(
    ("second", "follows"),
    [
        ({"factor": 1.15}, "CHANGE"),
        ({"factor": 1.1499}, "RETIRE"),
        ({"factor": 1.2, "gain": 0.0}, "RETIRE"),
    ],
)
def test_without_a_passing_version_the_best_with_enough_trades_decides(second, follows):
    runs = {
        "U1": judged(trades=299, ratio=9.0),  # too few trades: not looked at
        "U2": judged(ratio=1.5, **second),
        "U3": held(factor=2.0, drawdown=30.0, ratio=1.2),  # better factor, lower ratio
    }

    assert us_report.after_round_1(runs) == {"best": "U2", "next": follows}
    assert us_report.after_round_2(runs) == {"best": None, "next": "RETIRE"}


def test_without_a_version_with_enough_trades_round_1_retires():
    runs = {"U1": judged(trades=299), "U3": held(trades=74)}

    assert us_report.after_round_1(runs) == {"best": None, "next": "RETIRE"}


def test_the_exam_keeps_or_retires():
    assert us_report.after_exam(held()) == "KEEP"
    assert us_report.after_exam(held(r=0.05)) == "RETIRE"


# The report


def document(stage, **runs) -> dict:
    return {"stage": stage, "runs": runs}


def test_the_report_shows_the_limits_the_versions_and_spy():
    text = us_report.markdown(document("round 1", U1=judged(), U3=held(ratio=0.5)))

    assert text.startswith("# US strategy, round 1: EXAM\n")
    assert "U1 goes to the last exam: it has the highest yearly gain per drawdown" in text
    assert (
        "| KEEP limit | at least 300, by weight 75 | at least 1.25 | at least +0.07 | "
        "at most 25% | above 0% | - | above SPY | - |"
    ) in text
    assert (
        "| U1 | 300 (met) | 1.500 (met) | +0.200 (met) | 10.00% (met) | +30.00% (met) | "
        "+8.00% | 2.000 (met) | met |"
    ) in text
    assert "| 0.500 (missed) | missed |" in text  # U3
    assert "| SPY, bought and held | - | - | - | 30.00% | +20.00% | +6.00% | 1.000 | - |" in text
    for wanted in (
        "Data: daily bars of Alpaca, members of the S&P 500 from an open list.",
        "## U1", "## U3", "- Period: 2017-01-03 to 2019-07-03", "- Setting weight: null",
        "| half the cost (0.05% for a purchase or a sale) | 2.844 |",
        "| double the cost (0.20% for a purchase or a sale) | 1.733 |",
        "| Year of the exit |", "| Reason of the exit |", "| Calendar year | Equity | SPY |",
        "| 2018 | -10.00% | -16.67% |",
        "| Share of the profit from the 10 best trades | 100.0% |",
    ):
        assert wanted in text
    assert "for good" not in text and text.isascii()


@pytest.mark.parametrize(
    ("stage", "runs", "title", "why"),
    [
        ("round 1", {"U1": judged(factor=1.2)}, "round 1: CHANGE",
         "it has a profit factor of at least 1.15 and a gain, so U5 and U6 run."),
        ("round 1", {"U1": judged(factor=1.1)}, "round 1: RETIRE",
         "it lacks a profit factor of at least 1.15 or a gain, so the strategy is retired. "
         "This ends the US attempts for good."),
        ("round 1", {"U1": judged(trades=1)}, "round 1: RETIRE",
         "no version has enough closed trades. This ends the US attempts for good."),
        ("round 2", {"U5": judged(), "U6": held()}, "round 2: EXAM",
         "among the versions of round 2 that meet every limit."),
        ("round 2", {"U5": judged(r=0.0)}, "round 2: RETIRE",
         "no version of round 2 meets every limit. This ends the US attempts for good."),
        ("exam", {"U6": held()}, "last exam: KEEP",
         "U6 meets every limit of the last exam and is kept."),
        ("exam", {"U6": held(gain=0.0, ratio=0.5)}, "last exam: RETIRE",
         "U6 misses these limits of the last exam: gain, yearly gain per drawdown against SPY. "
         "The strategy is retired. This ends the US attempts for good."),
    ],
)
def test_the_report_says_what_follows_and_why(stage, runs, title, why):
    text = us_report.markdown(document(stage, **runs))

    assert text.startswith(f"# US strategy, {title}\n")
    assert why in text
    assert ("for good" in text) == ("RETIRE" in title)


def test_the_same_input_gives_the_same_bytes():
    runs = document("round 1", U1=judged(), U3=held())
    again = json.loads(json.dumps(runs))

    assert us_report.markdown(runs).encode() == us_report.markdown(again).encode()
    assert json.dumps(us_report.figures(result_of(), SPY)) == json.dumps(FULL)


def test_an_unknown_stage_is_refused():
    with pytest.raises(ValueError, match="unknown stage"):
        us_report.markdown(document("last round", U1=judged()))
