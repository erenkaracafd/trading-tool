"""Judge the runs of the stock engine by the limits of DEC-8 and DEC-16 (M5-7, M5-10).

``figures`` holds what one run made, against the BIST 100 return index, both in US
dollars. ``keep_limits`` says which limits it meets: those of DEC-16 for a run with an
account in dollars, otherwise those of DEC-8. ``after_round_1``, ``after_round_2``,
``after_last_round`` and ``after_exam`` say what follows from the figures, without any
further choice. Everything is plain values ready for JSON; nothing here reads data
or writes files.
"""

from __future__ import annotations

import json
import math
import statistics
from datetime import date
from typing import Callable, Mapping, Optional, Sequence

from trade_tool.stocks.engine import RunResult, Trade

# The limits of DEC-8. A profit factor and an average R depend on the source of the data.
KEEP_PROFIT_FACTOR = {"official": 1.20, "fallback": 1.25}
KEEP_AVERAGE_R = {"official": 0.10, "fallback": 0.12}
KEEP_MAX_DRAWDOWN_PCT = 20.0  # in TRY
CHANGE_PROFIT_FACTOR = 1.10
ENOUGH_TRADES = {2010: 450, 2016: 250}  # by the year in which the first period starts
ENOUGH_EXAM_TRADES = 120
# The limits of DEC-16, for an account in dollars on the official files. "first" is the
# last round, "exam" its exam; the drawdown is that of the equity in dollars.
DOLLAR_PROFIT_FACTOR = 1.20
DOLLAR_AVERAGE_R = 0.10
DOLLAR_MAX_DRAWDOWN_PCT = {"first": 35.0, "exam": 25.0}
DOLLAR_ENOUGH_TRADES = {"first": 450, "exam": 120}

BEST_TRADES = 10  # their share of the profit is information only
_ROUNDING = 1e-9  # a figure exactly on its limit meets it, despite float rounding
_FOR_GOOD = "This ends the BIST attempts for good."  # DEC-16
_SOURCES = {
    "official": "the official files",
    "fallback": "the fallback data (all listed stocks, from Yahoo Finance)",
}
_LIMIT_NAMES = {  # the keys of keep_limits, as text
    "trades": "closed trades",
    "profit_factor": "profit factor",
    "average_r": "average R",
    "max_drawdown_try": "maximum drawdown in TRY",
    "max_drawdown_usd": "maximum drawdown in dollars",
    "gain_usd": "gain in dollars",
    "beats_bist100": "gain per drawdown against the BIST 100",
}


def figures(
    result: RunResult, bist100: Mapping[date, float], usd_try: Mapping[date, float]
) -> dict:
    """Every figure of one run as plain values, ready for ``json.dumps``.

    ``bist100`` are the closes of the BIST 100 return index in TRY and ``usd_try``
    the TRY for one dollar, both by day. A trading day of the run without a value
    in one of them raises ``ValueError``. A ``_pct`` figure is in percent. A run with
    an account in dollars has its trades and equity in dollars already, and no
    drawdown in TRY.
    """
    days = [end.day for end in result.days]
    equity = [end.equity for end in result.days]  # in the money of the account
    rates = [_value(usd_try, day, "US dollar rate") for day in days]
    index_usd = [_value(bist100, day, "BIST 100 close") / rate for day, rate in zip(days, rates)]
    initial_cash = result.settings["initial_cash"]  # TRY, whatever the account is in
    if _in_dollars(result.settings):
        equity_usd = equity
        path_usd = [initial_cash / rates[0], *equity]  # the starting money is a value too
        last_try = equity[-1] * rates[-1]
        drawdown_try = {}
    else:
        equity_usd = [value / rate for value, rate in zip(equity, rates)]
        path_usd = equity_usd  # the first close holds the starting cash
        last_try = equity[-1]
        drawdown_try = {"max_drawdown_try_pct": _max_drawdown_pct([initial_cash, *equity])}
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
        **drawdown_try,
        "usd": _growth(path_usd),
        "bist100_usd": _growth(index_usd),  # bought at the first close and held
        "gain_try_pct": _change_pct(initial_cash, last_try),
        "by_exit_year": _groups(trades, lambda t: str(t.exit_day.year)),
        "by_calendar_year": _calendar_years(days, equity_usd, index_usd),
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


def keep_limits(figures: dict, period: str, source: str) -> dict[str, bool]:
    """Which KEEP limits a run meets: of DEC-16 for an account in dollars, else of DEC-8.

    ``period`` is "first", a period in which the versions compete, or "exam", the
    last exam. ``source`` is "official" for the official files or "fallback".
    """
    if source not in _SOURCES:
        raise ValueError(f"unknown source of the data: {source!r}")
    trades, average_r = figures["trades"], figures["average_r"]
    needed, factor, least_r, most_drawdown = _asked(figures, period, source)
    if _in_dollars(figures["settings"]):
        drawdown, fall = "max_drawdown_usd", figures["usd"]["max_drawdown_pct"]
    else:
        drawdown, fall = "max_drawdown_try", figures["max_drawdown_try_pct"]
    return {
        "trades": trades >= needed,
        "profit_factor": _factor_reaches(figures, factor),
        "average_r": average_r is not None and average_r >= least_r - _ROUNDING,
        drawdown: fall <= most_drawdown + _ROUNDING,
        "gain_usd": figures["usd"]["gain_pct"] > _ROUNDING,
        "beats_bist100": trades > 0 and _higher(figures["usd"], figures["bist100_usd"]),
    }


def after_round_1(first: Mapping[str, dict], source: str) -> dict:
    """What follows round 1, from the figures of its versions on the first period.

    ``first`` maps each version to its figures, in the order of the versions. The
    answer holds the "best" one, or None, and what is "next": "EXAM", "CHANGE"
    (B5 and B6 run) or "RETIRE".
    """
    met = {name: keep_limits(run, "first", source) for name, run in first.items()}
    passing = [name for name in first if all(met[name].values())]
    if passing:
        return {"best": _best(passing, first), "next": "EXAM"}
    enough = [name for name in first if met[name]["trades"]]
    if not enough:
        return {"best": None, "next": "RETIRE"}
    best = _best(enough, first)
    change = _factor_reaches(first[best], CHANGE_PROFIT_FACTOR) and met[best]["gain_usd"]
    return {"best": best, "next": "CHANGE" if change else "RETIRE"}


def after_round_2(first: Mapping[str, dict], source: str) -> dict:
    """What follows round 2: "best" goes to the "EXAM", or without one "RETIRE"."""
    passing = [
        name for name, run in first.items() if all(keep_limits(run, "first", source).values())
    ]
    if not passing:
        return {"best": None, "next": "RETIRE"}
    return {"best": _best(passing, first), "next": "EXAM"}


def after_last_round(first: Mapping[str, dict], source: str) -> dict:
    """What follows the last round of DEC-16: as after round 2, by its own limits."""
    return after_round_2(first, source)


def after_exam(figures: dict, source: str) -> str:
    """The answer is "KEEP" when every limit of the last exam is met, otherwise "RETIRE"."""
    return "KEEP" if all(keep_limits(figures, "exam", source).values()) else "RETIRE"


def markdown(document: dict) -> str:
    """The report of a round or of the last exam as Markdown in plain ASCII.

    ``document`` holds the "stage" ("round 1", "round 2", "last round" or "exam"), the
    "source" of the data and the "runs", which map each version to its figures.
    """
    stage, source, runs = document["stage"], document["source"], document["runs"]
    if stage == "exam":
        ((name, run),) = runs.items()  # one version sits the exam
        outcome, why = after_exam(run, source), _exam_reason(name, run, source)
    elif stage in ("round 1", "round 2", "last round"):
        decide = {
            "round 1": after_round_1, "round 2": after_round_2, "last round": after_last_round,
        }[stage]
        follows = decide(runs, source)
        outcome, why = follows["next"], _round_reason(stage, follows)
    else:
        raise ValueError(f"unknown stage: {stage!r}")
    title = "last exam" if stage == "exam" else stage
    period = "exam" if stage == "exam" else "first"
    lines = [f"# BIST strategy, {title}: {outcome}", "", f"Data: {_SOURCES[source]}.", ""]
    account = next(iter(runs.values()))["settings"]
    if _in_dollars(account):
        cost = f"{account['conversion_cost']:.2%}"
        lines += [f"Account: US dollars; each change of money costs {cost}.", ""]
    lines += [why, ""]
    lines += _versions_table(runs, period, source)
    for name, run in runs.items():
        lines += _run_lines(name, run)
    return "\n".join(lines) + "\n"


def _round_reason(stage: str, follows: dict) -> str:
    """One or two sentences that say what follows a round and why."""
    best, outcome = follows["best"], follows["next"]
    among = {"round 2": "of round 2 that", "last round": "of the last round that"}.get(stage, "that")
    if outcome == "EXAM":
        return (
            f"{best} goes to the last exam: it has the highest gain per drawdown in dollars "
            f"among the versions {among} meet every limit."
        )
    if stage == "round 2":
        return "The strategy is retired: no version of round 2 meets every limit."
    if stage == "last round":
        return f"The strategy is retired: no version of the last round meets every limit. {_FOR_GOOD}"
    if best is None:
        return "The strategy is retired: no version has enough closed trades."
    lead = (
        f"No version meets every limit. Of those with enough closed trades, {best} has the "
        "highest gain per drawdown in dollars"
    )
    factor = f"a profit factor of at least {CHANGE_PROFIT_FACTOR:.2f}"
    if outcome == "CHANGE":
        return f"{lead}; it has {factor} and a gain in dollars, so B5 and B6 run."
    return f"{lead}; it lacks {factor} or a gain in dollars, so the strategy is retired."


def _exam_reason(name: str, run: dict, source: str) -> str:
    met = keep_limits(run, "exam", source)
    missed = [_LIMIT_NAMES[key] for key, is_met in met.items() if not is_met]
    if missed:
        for_good = f" {_FOR_GOOD}" if _in_dollars(run["settings"]) else ""
        return (
            f"{name} misses these limits of the last exam: {', '.join(missed)}. "
            f"The strategy is retired.{for_good}"
        )
    return f"{name} meets every limit of the last exam and is kept."


def _versions_table(runs: Mapping[str, dict], period: str, source: str) -> list[str]:
    """The judged figures of each version under a row with the limits, then the BIST 100.

    The drawdown with a limit is that of the money of the account. A TRY account also
    shows the drawdown in dollars, a dollar account has no drawdown in TRY.
    """
    first_run = next(iter(runs.values()))
    dollars = _in_dollars(first_run["settings"])
    needed, factor, least_r, most_drawdown = _asked(first_run, period, source)
    rows = [[
        "KEEP limit",
        f"at least {needed}",
        f"at least {factor:.2f}",
        f"at least {least_r:+.2f}",
        f"at most {most_drawdown:g}%",
        "above 0%",
        *([] if dollars else ["-"]),
        "above the BIST 100",
        "-",
    ]]
    for name, run in runs.items():
        met = keep_limits(run, period, source)
        usd = run["usd"]
        if dollars:
            fall, limit = usd["max_drawdown_pct"], met["max_drawdown_usd"]
        else:
            fall, limit = run["max_drawdown_try_pct"], met["max_drawdown_try"]
        rows.append([
            name,
            f"{run['trades']} ({_mark(met['trades'])})",
            f"{_factor(run['profit_factor'], run['trades'])} ({_mark(met['profit_factor'])})",
            f"{_r(run['average_r'])} ({_mark(met['average_r'])})",
            f"{fall:.2f}% ({_mark(limit)})",
            f"{_pct(usd['gain_pct'])} ({_mark(met['gain_usd'])})",
            *([] if dollars else [f"{usd['max_drawdown_pct']:.2f}%"]),
            f"{_per_drawdown(usd['gain_per_drawdown'])} ({_mark(met['beats_bist100'])})",
            _mark(all(met.values())),
        ])
    index = first_run["bist100_usd"]
    index_fall = f"{index['max_drawdown_pct']:.2f}%"
    rows.append([
        "BIST 100, bought and held", "-", "-", "-",
        index_fall if dollars else "-",
        _pct(index["gain_pct"]),
        *([] if dollars else [index_fall]),
        _per_drawdown(index["gain_per_drawdown"]),
        "-",
    ])
    header = [
        "Version", "Closed trades", "Profit factor", "Average R",
        f"Maximum drawdown in {'USD' if dollars else 'TRY'}", "Gain in USD",
        *([] if dollars else ["Maximum drawdown in USD"]), "Gain per drawdown in USD", "All limits",
    ]
    return _table(header, rows)


def _run_lines(name: str, run: dict) -> list[str]:
    """The settings of one version and its figures that are for information only."""
    error, held = run["standard_error_r"], run["average_days_held"]
    share = run["best_trades_share_pct"]
    skipped = ", ".join(f"{reason} {count}" for reason, count in sorted(run["skipped"].items()))
    lines = ["", f"## {name}", "", f"- Period: {run['first_day']} to {run['last_day']}"]
    lines += [f"- Setting {key}: {json.dumps(value)}" for key, value in run["settings"].items()]
    lines += ["", "Information only, without effect on the result. All after costs.", ""]
    lines += _table(
        ["Figure", "Value"],
        [
            ["Gain in TRY", _pct(run["gain_try_pct"])],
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
            [label, _factor(run[key]["profit_factor"], run["trades"]), _r(run[key]["average_r"])]
            for label, key in (("half the cost", "half_cost"), ("double the cost", "double_cost"))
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
        ["Calendar year", "Equity in USD", "BIST 100 in USD"],
        [
            [year, _pct(change["equity_usd_pct"]), _pct(change["bist100_usd_pct"])]
            for year, change in run["by_calendar_year"].items()
        ],
    )


def _table(header: list[str], rows: list[list[str]]) -> list[str]:
    return [
        "| " + " | ".join(header) + " |",
        "|" + " --- |" * len(header),
        *("| " + " | ".join(row) + " |" for row in rows),
    ]


def _mark(met: bool) -> str:
    return "met" if met else "missed"


def _factor(value: Optional[float], trades: int) -> str:
    if value is not None:
        return f"{value:.3f}"
    return "no losses" if trades else "n/a"


def _r(value: Optional[float]) -> str:
    return "n/a" if value is None else f"{value:+.3f}"


def _pct(value: float) -> str:
    return f"{value:+.2f}%"


def _per_drawdown(value: Optional[float]) -> str:
    return "no drawdown" if value is None else f"{value:.2f}"


def _value(values: Mapping[date, float], day: date, what: str) -> float:
    value = values.get(day)
    if value is None or not (math.isfinite(value) and value > 0):
        raise ValueError(f"{day}: no {what}")
    return value


def _needed_trades(figures: dict, period: str) -> int:
    if period == "exam":
        return ENOUGH_EXAM_TRADES
    if period != "first":
        raise ValueError(f"unknown period: {period!r}")
    year = date.fromisoformat(figures["first_day"]).year
    if year not in ENOUGH_TRADES:
        raise ValueError(f"no number of trades for a first period that starts in {year}")
    return ENOUGH_TRADES[year]


def _in_dollars(settings: Mapping) -> bool:
    """Whether the run of these settings had its account in dollars (DEC-16)."""
    return settings.get("currency") == "USD"


def _asked(figures: dict, period: str, source: str) -> tuple[int, float, float, float]:
    """The closed trades, profit factor, average R and maximum drawdown that a run has to meet."""
    if period not in ("first", "exam"):
        raise ValueError(f"unknown period: {period!r}")
    if not _in_dollars(figures["settings"]):
        return (_needed_trades(figures, period), KEEP_PROFIT_FACTOR[source],
                KEEP_AVERAGE_R[source], KEEP_MAX_DRAWDOWN_PCT)
    if source != "official":
        raise ValueError("DEC-16 sets no limits for the fallback data")
    return (DOLLAR_ENOUGH_TRADES[period], DOLLAR_PROFIT_FACTOR, DOLLAR_AVERAGE_R,
            DOLLAR_MAX_DRAWDOWN_PCT[period])


def _factor_reaches(figures: dict, limit: float) -> bool:
    """A profit factor without a losing trade reaches every limit once there is a trade."""
    factor = figures["profit_factor"]
    return figures["trades"] > 0 and (factor is None or factor >= limit - _ROUNDING)


def _higher(one: dict, other: dict) -> bool:
    """Whether a gain per drawdown is above another; without a drawdown it tops every number."""
    first, second = (
        math.inf if growth["gain_per_drawdown"] is None else growth["gain_per_drawdown"]
        for growth in (one, other)
    )
    return first > second + _ROUNDING


def _best(names: Sequence[str], runs: Mapping[str, dict]) -> str:
    """The highest gain per drawdown in dollars; of two equal ones the first wins."""
    best = names[0]
    for name in names[1:]:
        if _higher(runs[name]["usd"], runs[best]["usd"]):
            best = name
    return best


def _results(trades: Sequence[Trade]) -> dict:
    return {"trades": len(trades), **_ratios(trades)}


def _ratios(trades: Sequence[Trade], cost_share: float = 1.0) -> dict:
    """Profit factor and average R of the trades at a share of their costs."""
    results = [t.result + (1.0 - cost_share) * t.costs for t in trades]
    lost = -sum(value for value in results if value < 0)
    return {
        "profit_factor": sum(value for value in results if value > 0) / lost if lost else None,
        "average_r": (
            statistics.fmean(value / t.risk for value, t in zip(results, trades))
            if trades else None
        ),
    }


def _groups(trades: Sequence[Trade], key: Callable[[Trade], str]) -> dict:
    """Trades, profit factor and average R of the trades that share a key."""
    grouped: dict[str, list[Trade]] = {}
    for trade in trades:
        grouped.setdefault(key(trade), []).append(trade)
    return {name: _results(group) for name, group in sorted(grouped.items())}


def _change_pct(before: float, after: float) -> float:
    return (after / before - 1.0) * 100.0


def _max_drawdown_pct(values: Sequence[float]) -> float:
    """The largest fall from the highest value so far."""
    peak, worst = values[0], 0.0
    for value in values:
        peak = max(peak, value)
        worst = max(worst, (peak - value) / peak * 100.0)
    return worst


def _growth(values: Sequence[float]) -> dict:
    """Gain, largest fall and gain per fall of a value from its first day to its last."""
    gain, drawdown = _change_pct(values[0], values[-1]), _max_drawdown_pct(values)
    return {
        "gain_pct": gain,
        "max_drawdown_pct": drawdown,
        "gain_per_drawdown": gain / drawdown if drawdown > _ROUNDING else None,
    }


def _calendar_years(
    days: Sequence[date], equity: Sequence[float], index: Sequence[float]
) -> dict:
    """Each year's change in dollars from the last close before it; the first from the start."""
    years, start = {}, 0
    for number, day in enumerate(days):
        if number + 1 == len(days) or days[number + 1].year != day.year:
            years[str(day.year)] = {
                "equity_usd_pct": _change_pct(equity[start], equity[number]),
                "bist100_usd_pct": _change_pct(index[start], index[number]),
            }
            start = number
    return years
