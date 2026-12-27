"""The figures and the judgement of the BIST runs (M5-7), with numbers calculated by hand."""

from __future__ import annotations

import json
import math
from datetime import date

import pytest

from trade_tool.stocks import report
from trade_tool.stocks.engine import DayEnd, Position, RunResult, Trade, run
from trade_tool.stocks.model import Bar, Candidate, Decision

DAYS = (
    date(2010, 12, 29), date(2010, 12, 30), date(2010, 12, 31), date(2011, 1, 3), date(2011, 1, 4),
)
RATES = dict(zip(DAYS, (10.0, 10.0, 11.0, 12.0, 12.0)))
INDEX = dict(zip(DAYS, (1000.0, 1250.0, 1100.0, 1440.0, 1380.0)))  # in dollars 100 125 100 120 115
EQUITY = (100_000.0, 110_000.0, 99_000.0, 132_000.0, 125_400.0)  # 10000 11000 9000 11000 10450
CASH = (100_000.0, 88_000.0, 99_000.0, 66_000.0, 125_400.0)


def trade(entry: int, leave: int, result: float, *, risk=500.0, costs=100.0, reason="stop"):
    return Trade(
        "AAA", DAYS[entry], 10.0, DAYS[leave], 11.0, 100, 9.0, risk, costs, 0.0, result, reason
    )


TRADES = (
    trade(1, 1, -500.0, reason="sell"),
    trade(1, 2, 1000.0),
    trade(3, 4, 200.0, risk=400.0, costs=60.0),
)


def result_of(trades=TRADES, equity=EQUITY, cash=CASH, **changes) -> RunResult:
    fields = {
        "trades": trades,
        "days": tuple(DayEnd(*row) for row in zip(DAYS, cash, equity)),
        "positions": (),
        "skipped": {},
        "settings": {"initial_cash": 100_000.0},
    }
    return RunResult(**{**fields, **changes})


def figures_of(result=None, index=INDEX, rates=RATES) -> dict:
    return report.figures(result or result_of(), index, rates)


FULL = figures_of()


def judged(
    per=2.0, *, trades=450, factor=1.5, r=0.2, drawdown=10.0, gain=30.0, index_per=1.0,
    first_day="2010-01-04",
) -> dict:
    """Figures that meet every limit of a first period, with the given ones changed."""
    return {
        **FULL,
        "first_day": first_day,
        "trades": trades,
        "profit_factor": factor,
        "average_r": r,
        "max_drawdown_try_pct": drawdown,
        "usd": {"gain_pct": gain, "max_drawdown_pct": 12.0, "gain_per_drawdown": per},
        "bist100_usd": {"gain_pct": 10.0, "max_drawdown_pct": 20.0, "gain_per_drawdown": index_per},
    }


# The figures of a run


def test_profit_factor_average_r_and_its_standard_error():
    assert FULL["trades"] == 3
    assert FULL["profit_factor"] == pytest.approx(1200 / 500)
    assert FULL["average_r"] == pytest.approx((-1.0 + 2.0 + 0.5) / 3)
    assert FULL["standard_error_r"] == pytest.approx(1.5 / math.sqrt(3))


def test_one_trade_has_no_standard_error_and_no_trade_no_figure_of_trades():
    one = figures_of(result_of(trades=TRADES[:1]))
    none = figures_of(result_of(trades=()))

    assert one["average_r"] == -1.0 and one["standard_error_r"] is None
    assert [none[key] for key in (
        "profit_factor", "average_r", "standard_error_r", "average_days_held",
        "best_trades_share_pct",
    )] == [None] * 5
    assert none["trades"] == 0 and none["by_exit_year"] == none["by_reason"] == {}


def test_drawdown_in_try_is_the_largest_fall_of_the_equity_at_a_close():
    assert FULL["max_drawdown_try_pct"] == pytest.approx(10.0)  # 110000 to 99000


def test_the_starting_cash_is_the_first_value_of_the_drawdown():
    below = (90_000.0,) * 5

    assert figures_of(result_of(equity=below, cash=below))["max_drawdown_try_pct"] == (
        pytest.approx(10.0)
    )


def test_gain_drawdown_and_their_ratio_in_dollars():
    assert FULL["usd"] == pytest.approx(
        {"gain_pct": 4.5, "max_drawdown_pct": 200 / 11, "gain_per_drawdown": 0.2475}
    )
    assert FULL["gain_try_pct"] == pytest.approx(25.4)


def test_the_bist_100_is_bought_at_the_first_close_and_held_to_the_last():
    assert FULL["bist100_usd"] == pytest.approx(
        {"gain_pct": 15.0, "max_drawdown_pct": 20.0, "gain_per_drawdown": 0.75}
    )


def test_without_a_fall_there_is_no_ratio():
    rising = (100_000.0, 101_000.0, 101_000.0, 102_000.0, 103_000.0)

    usd = figures_of(result_of(equity=rising), rates=dict.fromkeys(DAYS, 10.0))["usd"]

    assert usd["max_drawdown_pct"] == 0.0 and usd["gain_per_drawdown"] is None


def test_a_calendar_year_runs_from_the_last_close_of_the_year_before():
    years = FULL["by_calendar_year"]

    assert list(years) == ["2010", "2011"]
    assert years["2010"] == pytest.approx({"equity_usd_pct": -10.0, "bist100_usd_pct": 0.0})
    assert years["2011"] == pytest.approx(
        {"equity_usd_pct": 1450 / 9000 * 100, "bist100_usd_pct": 15.0}
    )


def test_trades_by_the_year_of_their_exit_and_by_reason():
    assert FULL["by_exit_year"] == {
        "2010": {"trades": 2, "profit_factor": 2.0, "average_r": 0.5},
        "2011": {"trades": 1, "profit_factor": None, "average_r": 0.5},
    }
    assert FULL["by_reason"] == {
        "sell": {"trades": 1, "profit_factor": 0.0, "average_r": -1.0},
        "stop": {"trades": 2, "profit_factor": None, "average_r": 1.25},
    }


def test_days_held_count_the_first_day_and_the_share_in_stocks_every_day():
    assert FULL["average_days_held"] == pytest.approx((1 + 2 + 2) / 3)
    assert FULL["average_in_stocks_pct"] == pytest.approx((0 + 20 + 0 + 50 + 0) / 5)


def test_the_same_trades_at_half_and_at_double_costs():
    assert FULL["half_cost"] == pytest.approx(
        {"profit_factor": 1280 / 450, "average_r": (-0.9 + 2.1 + 0.575) / 3}
    )
    assert FULL["double_cost"] == pytest.approx(
        {"profit_factor": 1040 / 600, "average_r": (-1.2 + 1.8 + 0.35) / 3}
    )


def test_the_share_of_the_gains_that_the_ten_best_trades_made():
    winners = tuple(trade(1, 2, float(amount)) for amount in range(1, 12))  # 1 to 11 TRY
    result = result_of(trades=(*winners, trade(3, 4, -50.0)))

    assert figures_of(result)["best_trades_share_pct"] == pytest.approx((66 - 1) / 66 * 100)


def test_skipped_purchases_and_open_positions_are_counted():
    held = Position("AAA", DAYS[3], 10.0, 100, 9.0, 100.0, 100, 9.0, 10.0, 10.0)

    figures = figures_of(result_of(positions=(held,), skipped={"gap": 2}))

    assert figures["open_positions"] == 1 and figures["skipped"] == {"gap": 2}


@pytest.mark.parametrize("value", [None, 0.0, math.nan])
@pytest.mark.parametrize("which", ["index", "rates"])
def test_a_day_without_an_index_close_or_a_rate_is_refused(which, value):
    known = {"index": dict(INDEX), "rates": dict(RATES)}
    known[which][DAYS[2]] = value

    with pytest.raises(ValueError, match="2010-12-31"):
        figures_of(index=known["index"], rates=known["rates"])


def test_a_day_that_is_missing_is_refused():
    with pytest.raises(ValueError, match="2011-01-04"):
        figures_of(rates={day: RATES[day] for day in DAYS[:-1]})


class Script:
    """A strategy that decides what it is told to, with an ATR of 2."""

    def __init__(self, decisions):
        self.decisions = decisions

    def decide(self, day, held):
        return self.decisions.get(day, Decision())

    def atr(self, day, symbol):
        return 2.0


def test_the_figures_fit_a_run_of_the_engine_and_its_json_copy():
    days = tuple(date(2016, 1, number) for number in (4, 5, 6, 7))
    bars = {"AAA": dict(zip(days, (
        Bar(100, 101, 99, 100), Bar(100, 104, 99, 103), Bar(104, 106, 103, 105),
        Bar(106, 107, 105, 106),
    )))}
    strategy = Script({
        days[0]: Decision(buys=(Candidate("AAA", 100.0, 2.0),)),
        days[2]: Decision(sells=("AAA",)),
    })
    result = run(days, bars, strategy, first_stop_atr=2.5, trailing_stop_atr=3.5)
    # 100 shares bought at 100 and sold at 106, with 30.90 of costs and 500 at risk.

    figures = report.figures(result, dict.fromkeys(days, 100.0), dict.fromkeys(days, 10.0))

    assert (figures["first_day"], figures["last_day"]) == ("2016-01-04", "2016-01-07")
    assert figures["trades"] == 1 and figures["average_r"] == pytest.approx(569.1 / 500)
    assert figures["gain_try_pct"] == pytest.approx(0.5691)
    assert figures["usd"]["gain_pct"] == pytest.approx(0.5691)
    assert figures["average_days_held"] == 3 and list(figures["by_reason"]) == ["sell"]
    assert figures["settings"] == result.settings
    assert json.loads(json.dumps(figures)) == figures


# The limits


@pytest.mark.parametrize(
    ("limit", "changes", "source", "met"),
    [
        ("trades", {"trades": 449}, "official", False),
        ("trades", {"trades": 450}, "official", True),
        ("trades", {"trades": 451}, "official", True),
        ("trades", {"trades": 249, "first_day": "2016-01-04"}, "official", False),
        ("trades", {"trades": 250, "first_day": "2016-01-04"}, "official", True),
        ("trades", {"trades": 251, "first_day": "2016-01-04"}, "official", True),
        ("profit_factor", {"factor": 1.19}, "official", False),
        ("profit_factor", {"factor": 1.20}, "official", True),
        ("profit_factor", {"factor": math.nextafter(1.20, 0)}, "official", True),
        ("profit_factor", {"factor": 1.21}, "official", True),
        ("profit_factor", {"factor": None}, "official", True),  # no losing trade
        ("profit_factor", {"factor": 1.24}, "fallback", False),
        ("profit_factor", {"factor": math.nextafter(1.25, 0)}, "fallback", True),
        ("profit_factor", {"factor": 1.26}, "fallback", True),
        ("average_r", {"r": 0.09}, "official", False),
        ("average_r", {"r": 0.10}, "official", True),
        ("average_r", {"r": (0.3 - 0.1) / 2}, "official", True),  # 0.09999999999999999
        ("average_r", {"r": 0.11}, "official", True),
        ("average_r", {"r": 0.11}, "fallback", False),
        ("average_r", {"r": math.nextafter(0.12, 0)}, "fallback", True),
        ("average_r", {"r": 0.13}, "fallback", True),
        ("max_drawdown_try", {"drawdown": 19.99}, "official", True),
        ("max_drawdown_try", {"drawdown": 20.0}, "official", True),
        ("max_drawdown_try", {"drawdown": math.nextafter(20.0, 21)}, "official", True),
        ("max_drawdown_try", {"drawdown": 20.01}, "official", False),
        ("gain_usd", {"gain": -0.01}, "official", False),
        ("gain_usd", {"gain": 0.0}, "official", False),
        ("gain_usd", {"gain": 1e-12}, "official", False),  # nothing but rounding
        ("gain_usd", {"gain": 0.01}, "official", True),
        ("beats_bist100", {"per": 0.99}, "official", False),
        ("beats_bist100", {"per": 1.0}, "official", False),  # on it is not better
        ("beats_bist100", {"per": math.nextafter(1.0, 2)}, "official", False),
        ("beats_bist100", {"per": 1.01}, "official", True),
        ("beats_bist100", {"per": None}, "official", True),  # no drawdown
        ("beats_bist100", {"per": 9.0, "index_per": None}, "official", False),
        ("beats_bist100", {"per": None, "index_per": None}, "official", False),
    ],
)
def test_each_limit_from_both_sides_and_on_it(limit, changes, source, met):
    assert report.keep_limits(judged(**changes), "first", source)[limit] is met


@pytest.mark.parametrize(("trades", "met"), [(119, False), (120, True), (121, True)])
def test_the_exam_asks_for_120_trades(trades, met):
    figures = judged(trades=trades, first_day="2023-01-02")

    assert report.keep_limits(figures, "exam", "official")["trades"] is met


def test_without_a_trade_no_limit_on_a_ratio_is_met():
    idle = judged(None, trades=0, factor=None, r=None, drawdown=0.0, gain=0.0, index_per=-1.0)

    met = report.keep_limits(idle, "first", "official")

    assert [key for key, value in met.items() if value] == ["max_drawdown_try"]


@pytest.mark.parametrize(
    ("changes", "period", "source", "message"),
    [
        ({}, "later", "official", "unknown period"),
        ({}, "first", "yahoo", "unknown source"),
        ({"first_day": "2013-01-02"}, "first", "official", "starts in 2013"),
    ],
)
def test_an_unknown_period_source_or_start_is_refused(changes, period, source, message):
    with pytest.raises(ValueError, match=message):
        report.keep_limits(judged(**changes), period, source)


# The rounds


def document(stage: str, runs: dict, source: str = "official") -> dict:
    return {"stage": stage, "source": source, "runs": runs}


@pytest.mark.parametrize(
    ("runs", "best", "following", "why"),
    [
        pytest.param(
            {"B1": judged(), "B2": judged(9.0, trades=449)},
            "B1", "EXAM", "B1 goes to the last exam", id="one version passes",
        ),
        pytest.param(
            {"B1": judged(2.0), "B2": judged(3.0), "B3": judged(9.0, drawdown=25.0)},
            "B2", "EXAM", "B2 goes to the last exam", id="the better of two that pass",
        ),
        pytest.param(
            {"B1": judged(2.0), "B2": judged(math.nextafter(2.0, 3))},
            "B1", "EXAM", "B1 goes to the last exam", id="of two equal ratios the first",
        ),
        pytest.param(
            {"B1": judged(99.0), "B2": judged(None)},
            "B2", "EXAM", "B2 goes to the last exam", id="no drawdown tops every number",
        ),
        pytest.param(
            {"B1": judged(trades=449), "B2": judged(trades=10)},
            None, "RETIRE", "no version has enough closed trades", id="none has enough trades",
        ),
        pytest.param(
            {
                "B1": judged(3.0, r=0.05, factor=math.nextafter(1.10, 0)),
                "B2": judged(1.5, r=0.05),
                "B3": judged(8.0, trades=449),
            },
            "B1", "CHANGE", "so B5 and B6 run", id="the best one is near enough",
        ),
        pytest.param(
            {"B1": judged(3.0, r=0.05, factor=None)},
            "B1", "CHANGE", "so B5 and B6 run", id="near enough without a losing trade",
        ),
        pytest.param(
            {"B1": judged(3.0, factor=1.09), "B2": judged(1.5, r=0.05)},
            "B1", "RETIRE", "the strategy is retired", id="the best one has too low a factor",
        ),
        pytest.param(
            {"B1": judged(-1.0, gain=-5.0), "B2": judged(-2.0, gain=-9.0)},
            "B1", "RETIRE", "the strategy is retired", id="the best one has no gain",
        ),
    ],
)
def test_what_follows_round_1(runs, best, following, why):
    assert report.after_round_1(runs, "official") == {"best": best, "next": following}

    text = report.markdown(document("round 1", runs))
    assert text.startswith(f"# BIST strategy, round 1: {following}\n")
    assert why in text


@pytest.mark.parametrize(
    ("runs", "best", "following", "why"),
    [
        pytest.param(
            {"B5": judged(1.5), "B6": judged(9.0, r=0.0)},
            "B5", "EXAM", "B5 goes to the last exam", id="B5 passes",
        ),
        pytest.param(
            {"B5": judged(9.0, drawdown=21.0), "B6": judged(1.5)},
            "B6", "EXAM", "B6 goes to the last exam", id="B6 passes",
        ),
        pytest.param(
            {"B5": judged(1.5), "B6": judged(2.5)},
            "B6", "EXAM", "of round 2 that meet every limit", id="both pass",
        ),
        pytest.param(
            {"B5": judged(2.5), "B6": judged(2.5)},
            "B5", "EXAM", "B5 goes to the last exam", id="both pass with equal ratios",
        ),
        pytest.param(
            {"B5": judged(r=0.0), "B6": judged(trades=449)},
            None, "RETIRE", "no version of round 2 meets every limit", id="neither passes",
        ),
    ],
)
def test_what_follows_round_2(runs, best, following, why):
    assert report.after_round_2(runs, "official") == {"best": best, "next": following}

    text = report.markdown(document("round 2", runs))
    assert text.startswith(f"# BIST strategy, round 2: {following}\n")
    assert why in text


def test_a_passed_exam_keeps_the_version():
    runs = {"B2": judged(trades=120, first_day="2023-01-02")}

    assert report.after_exam(runs["B2"], "official") == "KEEP"
    text = report.markdown(document("exam", runs))
    assert text.startswith("# BIST strategy, last exam: KEEP\n")
    assert "B2 meets every limit of the last exam and is kept." in text


def test_a_failed_exam_retires_even_a_version_that_round_2_would_take():
    runs = {"B2": judged(trades=119, factor=1.15, first_day="2023-01-02")}

    assert report.after_exam(runs["B2"], "official") == "RETIRE"
    assert (
        "B2 misses these limits of the last exam: closed trades, profit factor. "
        "The strategy is retired." in report.markdown(document("exam", runs))
    )


def test_the_fallback_data_asks_for_more():
    runs = {"B1": judged(factor=1.22)}

    assert report.after_round_1(runs, "official")["next"] == "EXAM"
    assert report.after_round_1(runs, "fallback")["next"] == "CHANGE"
    text = report.markdown(document("round 1", runs, "fallback"))
    assert "Data: the fallback data (all listed stocks, from Yahoo Finance)." in text
    assert "| KEEP limit | at least 450 | at least 1.25 | at least +0.12 |" in text


def test_the_report_holds_the_limits_the_versions_and_the_information():
    text = report.markdown(document("round 1", {"B1": judged()}))

    assert text.isascii()
    for line in (
        "Data: the official files.",
        "| KEEP limit | at least 450 | at least 1.20 | at least +0.10 | at most 20% | above 0% "
        "| - | above the BIST 100 | - |",
        "| B1 | 450 (met) | 1.500 (met) | +0.200 (met) | 10.00% (met) | +30.00% (met) | 12.00% "
        "| 2.00 (met) | met |",
        "| BIST 100, bought and held | - | - | - | - | +10.00% | 20.00% | 1.00 | - |",
        "## B1",
        "- Setting initial_cash: 100000.0",
        "| Gain in TRY | +25.40% |",
        "| Average trading days held | 1.7 |",
        "| Skipped purchases | none |",
        "| half the cost | 2.844 | +0.592 |",
        "| 2011 | 1 | no losses | +0.500 |",
        "| stop | 2 | no losses | +1.250 |",
        "| 2011 | +16.11% | +15.00% |",
    ):
        assert line in text.splitlines()


def test_the_report_of_a_run_without_a_trade_has_no_ratio():
    idle = figures_of(result_of(trades=()))

    text = report.markdown(document("round 1", {"B1": idle}))

    assert "| B1 | 0 (missed) | n/a (missed) | n/a (missed) |" in text
    assert "| Standard error of the average R | n/a |" in text


# DEC-16: the account in dollars

DOLLARS = {"initial_cash": 100_000.0, "currency": "USD", "conversion_cost": 0.0025}
DOLLAR_EQUITY = (10_000.0, 11_000.0, 9_000.0, 11_000.0, 10_450.0)  # EQUITY at RATES


def dollar_figures(equity=DOLLAR_EQUITY) -> dict:
    return figures_of(result_of(equity=equity, cash=equity, settings=DOLLARS))


def judged_usd(per=2.0, *, drawdown=10.0, gain=30.0, **changes) -> dict:
    """Figures of a dollar run that meet every limit of the last round, with changes."""
    figures = judged(per, gain=gain, **changes)
    del figures["max_drawdown_try_pct"]
    usd = {"gain_pct": gain, "max_drawdown_pct": drawdown, "gain_per_drawdown": per}
    return {**figures, "usd": usd, "settings": DOLLARS}


def test_a_run_in_dollars_has_its_equity_in_dollars_already():
    figures = dollar_figures()

    assert figures["usd"] == pytest.approx(FULL["usd"])  # the account of FULL, in dollars
    assert figures["by_calendar_year"]["2011"] == pytest.approx(FULL["by_calendar_year"]["2011"])
    assert figures["gain_try_pct"] == pytest.approx(25.4)  # 10,450 dollars at 12: 125,400 TRY
    assert "max_drawdown_try_pct" not in figures


def test_the_starting_money_is_the_first_value_of_the_drawdown_in_dollars():
    usd = dollar_figures((9_000.0,) * 5)["usd"]  # 100,000 TRY at a rate of 10 are 10,000

    assert usd["max_drawdown_pct"] == pytest.approx(10.0)
    assert usd["gain_pct"] == pytest.approx(-10.0)


@pytest.mark.parametrize("period", ["first", "exam"])
@pytest.mark.parametrize(
    ("limit", "changes", "met"),
    [
        ("profit_factor", {"factor": 1.19}, False),
        ("profit_factor", {"factor": 1.20}, True),
        ("average_r", {"r": 0.09}, False),
        ("average_r", {"r": 0.10}, True),
        ("gain_usd", {"gain": 0.0}, False),
        ("gain_usd", {"gain": 0.01}, True),
        ("beats_bist100", {"per": 1.0}, False),
        ("beats_bist100", {"per": 1.01}, True),
    ],
)
def test_each_limit_of_dec_16_that_both_periods_share(period, limit, changes, met):
    assert report.keep_limits(judged_usd(**changes), period, "official")[limit] is met


@pytest.mark.parametrize(
    ("period", "limit", "changes", "met"),
    [
        ("first", "trades", {"trades": 449}, False),
        ("first", "trades", {"trades": 450}, True),
        ("exam", "trades", {"trades": 119}, False),
        ("exam", "trades", {"trades": 120}, True),
        ("first", "max_drawdown_usd", {"drawdown": 35.0}, True),
        ("first", "max_drawdown_usd", {"drawdown": 35.01}, False),
        ("exam", "max_drawdown_usd", {"drawdown": 25.0}, True),
        ("exam", "max_drawdown_usd", {"drawdown": 25.01}, False),
    ],
)
def test_each_limit_of_dec_16_that_differs_between_the_periods(period, limit, changes, met):
    assert report.keep_limits(judged_usd(**changes), period, "official")[limit] is met


def test_dec_16_has_no_limits_for_the_fallback_data():
    with pytest.raises(ValueError, match="no limits for the fallback data"):
        report.keep_limits(judged_usd(), "first", "fallback")


@pytest.mark.parametrize(
    ("runs", "best", "following", "why"),
    [
        pytest.param(
            {"B1": judged_usd(9.0, drawdown=36.0), "B2": judged_usd(1.5)},
            "B2", "EXAM", "B2 goes to the last exam", id="one version passes",
        ),
        pytest.param(
            {"B1": judged_usd(2.0), "B2": judged_usd(3.0)},
            "B2", "EXAM", "of the last round that meet every limit", id="the better of two",
        ),
        pytest.param(
            {"B1": judged_usd(trades=449), "B2": judged_usd(r=0.09)},
            None, "RETIRE",
            "no version of the last round meets every limit. This ends the BIST attempts for good.",
            id="neither passes",
        ),
    ],
)
def test_what_follows_the_last_round(runs, best, following, why):
    assert report.after_last_round(runs, "official") == {"best": best, "next": following}

    text = report.markdown(document("last round", runs))
    assert text.startswith(f"# BIST strategy, last round: {following}\n")
    assert why in text


@pytest.mark.parametrize(
    ("changes", "following", "why"),
    [
        pytest.param({}, "KEEP", "B2 meets every limit of the last exam and is kept.", id="kept"),
        pytest.param(
            {"drawdown": 25.01, "trades": 119}, "RETIRE",
            "B2 misses these limits of the last exam: closed trades, maximum drawdown in dollars. "
            "The strategy is retired. This ends the BIST attempts for good.",
            id="retired for good",
        ),
    ],
)
def test_what_follows_the_exam_in_dollars(changes, following, why):
    runs = {"B2": judged_usd(**{"trades": 120, "first_day": "2023-01-02", **changes})}

    assert report.after_exam(runs["B2"], "official") == following
    text = report.markdown(document("exam", runs))
    assert text.startswith(f"# BIST strategy, last exam: {following}\n")
    assert why in text and "| at most 25% |" in text


def test_the_report_of_a_dollar_run_names_its_account_and_limits_the_drawdown_in_dollars():
    text = report.markdown(document("last round", {"B1": judged_usd()}))

    assert text.isascii()
    for line in (
        "Account: US dollars; each change of money costs 0.25%.",
        "| Version | Closed trades | Profit factor | Average R | Maximum drawdown in USD "
        "| Gain in USD | Gain per drawdown in USD | All limits |",
        "| KEEP limit | at least 450 | at least 1.20 | at least +0.10 | at most 35% | above 0% "
        "| above the BIST 100 | - |",
        "| B1 | 450 (met) | 1.500 (met) | +0.200 (met) | 10.00% (met) | +30.00% (met) "
        "| 2.00 (met) | met |",
        "| BIST 100, bought and held | - | - | - | 20.00% | +10.00% | 1.00 | - |",
        '- Setting currency: "USD"',
        "| Gain in TRY | +25.40% |",
    ):
        assert line in text.splitlines()


def test_a_report_in_lira_names_no_account_and_ends_nothing_for_good():
    runs = {"B2": judged(trades=119, first_day="2023-01-02")}

    text = report.markdown(document("exam", runs))

    assert "Account:" not in text and "for good" not in text
