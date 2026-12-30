"""Judge the US runs of the stock engine by the limits of DEC-11 (M10-4).

``figures`` holds what one run made, against SPY with its dividends. ``keep_limits`` says
which limits it meets; they are the same in both periods. ``after_round_1``,
``after_round_2`` and ``after_exam`` say what follows from the figures, without any further
choice, and ``markdown`` writes the report. Everything is plain values ready for JSON;
nothing here reads data or writes files. What both stock reports count in the same way comes
from ``report``.
"""

from __future__ import annotations

import json
import math
import statistics
from datetime import date
from typing import Mapping, Optional, Sequence

from trade_tool.stocks.engine import RunResult
from trade_tool.stocks.report import (
    BEST_TRADES,
    _ROUNDING,
    _calendar_years,
    _change_pct,
    _factor,
    _factor_reaches,
    _groups,
    _mark,
    _max_drawdown_pct,
    _pct,
    _r,
    _ratios,
    _results,
    _table,
    _value,
)

# The limits of DEC-11, the same in both periods.
TRADES_BY_RISK = 300  # closed trades of U1, U2 and what comes from them
TRADES_BY_WEIGHT = 75  # of U3, U4 and what comes from them
KEEP_PROFIT_FACTOR = 1.25
KEEP_AVERAGE_R = 0.07
KEEP_MAX_DRAWDOWN_PCT = 25.0
CHANGE_PROFIT_FACTOR = 1.15

_DATA = "daily bars of Alpaca, members of the S&P 500 from an open list"
_FOR_GOOD = "This ends the US attempts for good."
_LIMIT_NAMES = {  # the keys of keep_limits, as text
    "trades": "closed trades",
    "profit_factor": "profit factor",
    "average_r": "average R",
    "max_drawdown": "maximum drawdown",
    "gain": "gain",
    "beats_spy": "yearly gain per drawdown against SPY",
}


def figures(result: RunResult, spy_return: Mapping[date, float]) -> dict:
    """Every figure of one run as plain values, ready for ``json.dumps``.

    ``spy_return`` is the value of SPY with its dividends by day; a trading day of the run
    without one raises ``ValueError``. The equity is taken at the closes. SPY is bought at
    the first of them, which holds the starting cash because nothing is bought on the first
    day, and held to the last. A ``_pct`` figure is in percent.
    """
    days = [end.day for end in result.days]
    equity = [end.equity for end in result.days]
    spy = [_value(spy_return, day, "SPY value") for day in days]
    trades = result.trades
    position_of = {day: number for number, day in enumerate(days)}
    held = [position_of[t.exit_day] - position_of[t.entry_day] + 1 for t in trades]
    gains = sorted((t.result for t in trades if t.result > 0), reverse=True)
    multiples = [t.r for t in trades]
    return {
        "first_day": days[0].isoformat(),
        "last_day": days[-1].isoformat(),
        **_results(trades),
        "standard_error_r": (
            statistics.stdev(multiples) / math.sqrt(len(multiples))
            if len(multiples) > 1 else None
        ),
        "equity": _growth(equity, days),
        "spy": _growth(spy, days),
        "by_exit_year": _groups(trades, lambda t: str(t.exit_day.year)),
        "by_calendar_year": {
            year: {"equity_pct": change["equity_usd_pct"], "spy_pct": change["bist100_usd_pct"]}
            for year, change in _calendar_years(days, equity, spy).items()
        },
        "by_reason": _groups(trades, lambda t: t.reason),
        "average_days_held": statistics.fmean(held) if held else None,  # the first day is 1
        "average_in_stocks_pct": statistics.fmean(
            (end.equity - end.cash) / end.equity * 100.0 for end in result.days
        ),
        "skipped": dict(result.skipped),
        "open_positions": len(result.positions),
        "half_cost": _ratios(trades, cost_share=0.5),
        "double_cost": _ratios(trades, cost_share=2.0),
        "best_trades_share_pct": (
            sum(gains[:BEST_TRADES]) / sum(gains) * 100.0 if gains else None
        ),
        "settings": dict(result.settings),
    }


def keep_limits(figures: dict) -> dict[str, bool]:
    """Which limits of DEC-11 a run meets; they are the same in both periods.

    A run that buys by a weight, as its settings say, needs fewer closed trades than one
    that sizes by the risk.
    """
    trades, average_r, equity = figures["trades"], figures["average_r"], figures["equity"]
    needed = TRADES_BY_RISK if figures["settings"]["weight"] is None else TRADES_BY_WEIGHT
    return {
        "trades": trades >= needed,
        "profit_factor": _factor_reaches(figures, KEEP_PROFIT_FACTOR),
        "average_r": average_r is not None and average_r >= KEEP_AVERAGE_R - _ROUNDING,
        "max_drawdown": equity["max_drawdown_pct"] <= KEEP_MAX_DRAWDOWN_PCT + _ROUNDING,
        "gain": equity["gain_pct"] > _ROUNDING,
        "beats_spy": trades > 0 and _higher(equity, figures["spy"]),
    }


def after_round_1(first: Mapping[str, dict]) -> dict:
    """What follows round 1, from the figures of its versions on the first period.

    ``first`` maps each version to its figures, in the order of the versions. The answer
    holds the "best" one, or None, and what is "next": "EXAM", "CHANGE" (U5 and U6 run)
    or "RETIRE".
    """
    met = {name: keep_limits(run) for name, run in first.items()}
    passing = [name for name in first if all(met[name].values())]
    if passing:
        return {"best": _best(passing, first), "next": "EXAM"}
    enough = [name for name in first if met[name]["trades"]]
    if not enough:
        return {"best": None, "next": "RETIRE"}
    best = _best(enough, first)
    change = _factor_reaches(first[best], CHANGE_PROFIT_FACTOR) and met[best]["gain"]
    return {"best": best, "next": "CHANGE" if change else "RETIRE"}


def after_round_2(first: Mapping[str, dict]) -> dict:
    """What follows round 2: "best" goes to the "EXAM", or without one "RETIRE"."""
    passing = [name for name, run in first.items() if all(keep_limits(run).values())]
    if not passing:
        return {"best": None, "next": "RETIRE"}
    return {"best": _best(passing, first), "next": "EXAM"}


def after_exam(figures: dict) -> str:
    """The answer is "KEEP" when every limit is met in the last exam, otherwise "RETIRE"."""
    return "KEEP" if all(keep_limits(figures).values()) else "RETIRE"


def markdown(document: dict) -> str:
    """The report of a round or of the last exam as Markdown in plain ASCII.

    ``document`` holds the "stage" ("round 1", "round 2" or "exam") and the "runs", which
    map each version to its figures.
    """
    stage, runs = document["stage"], document["runs"]
    if stage == "exam":
        ((name, run),) = runs.items()  # one version sits the exam
        outcome, why = after_exam(run), _exam_reason(name, run)
    elif stage in ("round 1", "round 2"):
        follows = (after_round_1 if stage == "round 1" else after_round_2)(runs)
        outcome, why = follows["next"], _round_reason(stage, follows)
    else:
        raise ValueError(f"unknown stage: {stage!r}")
    title = "last exam" if stage == "exam" else stage
    lines = [f"# US strategy, {title}: {outcome}", "", f"Data: {_DATA}.", "", why, ""]
    lines += _versions_table(runs)
    for name, run in runs.items():
        lines += _run_lines(name, run)
    return "\n".join(lines) + "\n"


def _round_reason(stage: str, follows: dict) -> str:
    """One or two sentences that say what follows a round and why."""
    best, outcome = follows["best"], follows["next"]
    if outcome == "EXAM":
        among = "of round 2 that" if stage == "round 2" else "that"
        return (
            f"{best} goes to the last exam: it has the highest yearly gain per drawdown among "
            f"the versions {among} meet every limit."
        )
    if stage == "round 2":
        return f"The strategy is retired: no version of round 2 meets every limit. {_FOR_GOOD}"
    if best is None:
        return f"The strategy is retired: no version has enough closed trades. {_FOR_GOOD}"
    lead = (
        f"No version meets every limit. Of those with enough closed trades, {best} has the "
        "highest yearly gain per drawdown"
    )
    factor = f"a profit factor of at least {CHANGE_PROFIT_FACTOR:.2f}"
    if outcome == "CHANGE":
        return f"{lead}; it has {factor} and a gain, so U5 and U6 run."
    return f"{lead}; it lacks {factor} or a gain, so the strategy is retired. {_FOR_GOOD}"


def _exam_reason(name: str, run: dict) -> str:
    missed = [_LIMIT_NAMES[key] for key, is_met in keep_limits(run).items() if not is_met]
    if missed:
        return (
            f"{name} misses these limits of the last exam: {', '.join(missed)}. "
            f"The strategy is retired. {_FOR_GOOD}"
        )
    return f"{name} meets every limit of the last exam and is kept."


def _versions_table(runs: Mapping[str, dict]) -> list[str]:
    """The judged figures of each version under a row with the limits, then SPY."""
    rows = [[
        "KEEP limit",
        f"at least {TRADES_BY_RISK}, by weight {TRADES_BY_WEIGHT}",
        f"at least {KEEP_PROFIT_FACTOR:.2f}",
        f"at least {KEEP_AVERAGE_R:+.2f}",
        f"at most {KEEP_MAX_DRAWDOWN_PCT:g}%",
        "above 0%",
        "-",
        "above SPY",
        "-",
    ]]
    for name, run in runs.items():
        met, equity = keep_limits(run), run["equity"]
        rows.append([
            name,
            f"{run['trades']} ({_mark(met['trades'])})",
            f"{_factor(run['profit_factor'], run['trades'])} ({_mark(met['profit_factor'])})",
            f"{_r(run['average_r'])} ({_mark(met['average_r'])})",
            f"{equity['max_drawdown_pct']:.2f}% ({_mark(met['max_drawdown'])})",
            f"{_pct(equity['gain_pct'])} ({_mark(met['gain'])})",
            _pct(equity["yearly_gain_pct"]),
            f"{_per_fall(equity)} ({_mark(met['beats_spy'])})",
            _mark(all(met.values())),
        ])
    spy = next(iter(runs.values()))["spy"]  # the same in every run of one period
    rows.append([
        "SPY, bought and held", "-", "-", "-", f"{spy['max_drawdown_pct']:.2f}%",
        _pct(spy["gain_pct"]), _pct(spy["yearly_gain_pct"]), _per_fall(spy), "-",
    ])
    header = [
        "Version", "Closed trades", "Profit factor", "Average R", "Maximum drawdown", "Gain",
        "Yearly gain", "Yearly gain per drawdown", "All limits",
    ]
    return _table(header, rows)


def _run_lines(name: str, run: dict) -> list[str]:
    """The settings of one version and its figures that are for information only."""
    error, held = run["standard_error_r"], run["average_days_held"]
    share = run["best_trades_share_pct"]
    skipped = ", ".join(f"{reason} {count}" for reason, count in sorted(run["skipped"].items()))
    cost = run["settings"]["cost_share"]
    lines = ["", f"## {name}", "", f"- Period: {run['first_day']} to {run['last_day']}"]
    lines += [f"- Setting {key}: {json.dumps(value)}" for key, value in run["settings"].items()]
    lines += ["", "Information only, without effect on the result. All after costs.", ""]
    lines += _table(
        ["Figure", "Value"],
        [
            ["Standard error of the average R", "n/a" if error is None else f"{error:.3f}"],
            ["Average trading days held", "n/a" if held is None else f"{held:.1f}"],
            ["Average share of the equity in stocks", f"{run['average_in_stocks_pct']:.1f}%"],
            ["Positions open at the end", str(run["open_positions"])],
            ["Skipped purchases", skipped or "none"],
            [
                f"Share of the profit from the {BEST_TRADES} best trades",
                "n/a" if share is None else f"{share:.1f}%",
            ],
        ],
    )
    lines += [""] + _table(
        ["The same trades at", "Profit factor", "Average R"],
        [
            [
                f"{label} ({cost * factor:.2%} for a purchase or a sale)",
                _factor(run[key]["profit_factor"], run["trades"]),
                _r(run[key]["average_r"]),
            ]
            for label, factor, key in (
                ("half the cost", 0.5, "half_cost"), ("double the cost", 2.0, "double_cost"),
            )
        ],
    )
    for heading, key in (("Year of the exit", "by_exit_year"), ("Reason of the exit", "by_reason")):
        lines += [""] + _table(
            [heading, "Trades", "Profit factor", "Average R"],
            [
                [
                    label,
                    str(group["trades"]),
                    _factor(group["profit_factor"], group["trades"]),
                    _r(group["average_r"]),
                ]
                for label, group in run[key].items()
            ],
        )
    return lines + [""] + _table(
        ["Calendar year", "Equity", "SPY"],
        [
            [year, _pct(change["equity_pct"]), _pct(change["spy_pct"])]
            for year, change in run["by_calendar_year"].items()
        ],
    )


def _growth(values: Sequence[float], days: Sequence[date]) -> dict:
    """Gain, largest fall, yearly gain and yearly gain per fall, first day to last."""
    drawdown = _max_drawdown_pct(values)
    yearly = ((values[-1] / values[0]) ** (365.25 / (days[-1] - days[0]).days) - 1.0) * 100.0
    return {
        "gain_pct": _change_pct(values[0], values[-1]),
        "max_drawdown_pct": drawdown,
        "yearly_gain_pct": yearly,
        "yearly_gain_per_drawdown": yearly / drawdown if drawdown > _ROUNDING else None,
    }


def _per_fall(growth: dict) -> str:
    value: Optional[float] = growth["yearly_gain_per_drawdown"]
    return "no drawdown" if value is None else f"{value:.3f}"


def _higher(one: dict, other: dict) -> bool:
    """Whether a yearly gain per drawdown is above another; without a drawdown it tops all."""
    first, second = (
        math.inf if growth["yearly_gain_per_drawdown"] is None
        else growth["yearly_gain_per_drawdown"]
        for growth in (one, other)
    )
    return first > second + _ROUNDING


def _best(names: Sequence[str], runs: Mapping[str, dict]) -> str:
    """The highest yearly gain per drawdown; of two equal ones the first wins."""
    best = names[0]
    for name in names[1:]:
        if _higher(runs[name]["equity"], runs[best]["equity"]):
            best = name
    return best
