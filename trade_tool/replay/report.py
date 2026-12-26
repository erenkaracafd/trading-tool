"""Turn a replay into a report a person can judge (M1-7).

``summarize`` gives the figures of one run, ``keep_limits_met`` and ``decide``
hold them against the limits of DEC-1, ``best_of_round_1``, ``after_round_1`` and
``best_of_round_2`` apply its rules for the versions, and ``markdown`` writes it
all out. A trade belongs to the year and quarter of its exit. Its R is its
result divided by the amount times the distance from entry to first stop. Figures
are after costs unless their name says otherwise.
"""

from __future__ import annotations

import json
import math
import statistics
from datetime import date, datetime
from typing import Optional

from trade_tool.replay.runner import ReplayResult
from trade_tool.replay.versions import ROUND_2

# DEC-1: the two periods, UTC days, both ends included. The later one runs up to
# the end of the last full month.
FIRST_PERIOD = (date(2021, 1, 1), date(2024, 12, 31))
LATER_PERIOD_FIRST_DAY = date(2025, 1, 1)

# DEC-1: what each period needs for KEEP, and what one period needs for CHANGE.
KEEP_PROFIT_FACTOR = 1.15
KEEP_AVERAGE_R = 0.07
KEEP_MAX_DRAWDOWN_PCT = 25.0
CHANGE_PROFIT_FACTOR_BEFORE_COSTS = 1.05
CHANGE_PROFIT_FACTOR = 0.90
# DEC-1: without KEEP, round 2 needs the best version of round 1 to reach this.
ROUND_2_PROFIT_FACTOR_BEFORE_COSTS = 1.15
ENOUGH_TRADES = {  # closed trades KEEP needs, by the timeframe of the rules
    "1h": {"first": 400, "later": 200, "both": 1000},
    "4h": {"first": 300, "later": 150, "both": 500},
}
# DEC-3: the emergency limits, counted here over every window of closed trades.
WINDOW_TRADES = 40
WINDOW_MAX_DRAWDOWN_PCT = 22.0
WINDOW_MAX_LOSSES_IN_A_ROW = 20

FUNDING_PER_DAY = 0.00025  # of the position's value at entry, information only (DEC-1)
DAYS_PER_MONTH = 365.25 / 12
_ROUNDING = 1e-9  # a figure exactly on its limit meets it, despite float rounding
_LIMIT_NAMES = {  # the keys of keep_limits_met, as text
    "profit_factor": "profit factor",
    "average_r": "average R",
    "max_drawdown_pct": "maximum drawdown",
    "trades": "closed trades",
}


def summarize(result: ReplayResult) -> dict:
    """Every figure of one run as plain values, ready for ``json.dumps``."""
    trades = result.trades  # in the order in which they closed
    initial_cash = float(result.initial_cash)
    before_costs = [
        float(t.amount * (t.exit_price - t.entry_price)) * (-1 if t.side == "SHORT" else 1)
        for t in trades
    ]
    costs = [float(t.cost) for t in trades]
    risks = [float(t.amount * abs(t.entry_price - t.first_stop)) for t in trades]

    def results_at(share: float) -> list[float]:
        """The results of the same trades at a share of their costs."""
        return [gain - share * cost for gain, cost in zip(before_costs, costs)]

    results = results_at(1.0)
    after = _figures(results, risks, initial_cash)
    before = _figures(results_at(0.0), risks, initial_cash)
    r_multiples = [value / risk for value, risk in zip(results, risks)]
    funding = [
        FUNDING_PER_DAY * float(t.amount * t.entry_price)
        * (t.exit_time - t.entry_time).total_seconds() / 86400.0
        for t in trades
    ]
    settings = result.settings
    period = datetime.fromisoformat(settings["end"]) - datetime.fromisoformat(settings["start"])
    return {
        "trades": len(trades),
        "profit_factor": after["profit_factor"],
        "profit_factor_before_costs": before["profit_factor"],
        "average_r": after["average_r"],
        "average_r_before_costs": before["average_r"],
        "max_drawdown_pct": after["max_drawdown_pct"],
        "standard_error_r": (
            statistics.stdev(r_multiples) / math.sqrt(len(r_multiples))
            if len(r_multiples) > 1 else None
        ),
        "profit_factor_r": _profit_factor(r_multiples),
        "trades_per_month": len(trades) / (period.total_seconds() / 86400.0 / DAYS_PER_MONTH),
        "open_positions": len(result.open_positions),
        "skipped_below_minimum": int(result.skipped_below_minimum),
        "orders": (
            {"placed": result.orders_placed, "filled": result.orders_filled}
            if "limit_order_cost" in settings else None
        ),
        "by_year": _groups([str(t.exit_time.year) for t in trades], results, risks),
        "by_quarter": _groups(
            [f"{t.exit_time.year}-Q{(t.exit_time.month + 2) // 3}" for t in trades], results, risks
        ),
        "by_side": _groups([t.side for t in trades], results, risks),
        "by_pair": _groups([t.symbol for t in trades], results, risks),
        "half_cost": _figures(results_at(0.5), risks, initial_cash),
        "double_cost": _figures(results_at(2.0), risks, initial_cash),
        "funding": {
            "dollars": math.fsum(funding),
            "average_r": _mean([value / risk for value, risk in zip(funding, risks)]),
        },
        "windows": _windows(results, initial_cash),
        "first_stops": _first_stops(trades, settings["risk"]),
        "initial_cash": initial_cash,
        "final_cash": float(result.final_cash),
        "settings": settings,
        "fingerprint": result.fingerprint,
    }


def keep_limits_met(summary: dict, period: Optional[str] = None) -> dict[str, bool]:
    """Which KEEP limits of DEC-1 a run meets.

    ``period`` is "first" or "later" for a period of DEC-1. Only then is there a
    limit for the number of trades.
    """
    met = {
        "profit_factor": _factor_reaches(
            summary["profit_factor"], summary["trades"], KEEP_PROFIT_FACTOR
        ),
        "average_r": (
            summary["average_r"] is not None
            and summary["average_r"] >= KEEP_AVERAGE_R - _ROUNDING
        ),
        "max_drawdown_pct": summary["max_drawdown_pct"] <= KEEP_MAX_DRAWDOWN_PCT + _ROUNDING,
    }
    if period is not None:
        met["trades"] = summary["trades"] >= ENOUGH_TRADES[summary["settings"]["timeframe"]][period]
    return met


def enough_trades_together(first: dict, later: dict) -> bool:
    """Whether the two periods have the closed trades KEEP needs from both together."""
    needed = ENOUGH_TRADES[first["settings"]["timeframe"]]["both"]
    return first["trades"] + later["trades"] >= needed


def decide(first: dict, later: dict) -> str:
    """KEEP, CHANGE or RETIRE from the summaries of the two periods of DEC-1."""
    if (
        all(keep_limits_met(first, "first").values())
        and all(keep_limits_met(later, "later").values())
        and enough_trades_together(first, later)
    ):
        return "KEEP"
    for summary in (first, later):
        before = summary["profit_factor_before_costs"]
        if (
            _factor_reaches(before, summary["trades"], CHANGE_PROFIT_FACTOR_BEFORE_COSTS)
            or _factor_reaches(summary["profit_factor"], summary["trades"], CHANGE_PROFIT_FACTOR)
        ):
            return "CHANGE"
    return "RETIRE"


def best_of_round_1(summaries: dict[str, dict]) -> tuple[Optional[str], bool]:
    """The best version of round 1 in the first period, and whether it meets all limits.

    Best is the highest profit factor after costs among the versions that meet every
    KEEP limit there (DEC-1); if none does, among those with enough closed trades.
    Without any such version the answer is ``(None, False)``. Of two equal factors
    the first one wins.
    """
    met = {name: keep_limits_met(summary, "first") for name, summary in summaries.items()}
    meeting = [name for name in summaries if all(met[name].values())]
    candidates = meeting or [name for name in summaries if met[name]["trades"]]
    if not candidates:
        return None, False

    def factor(name: str) -> float:
        # Without a losing trade there is no factor: it ranks above every number.
        value = summaries[name]["profit_factor"]
        return math.inf if value is None else value

    return max(candidates, key=factor), bool(meeting)


def after_round_1(outcome: str, best: Optional[dict]) -> str:
    """What follows round 1 under DEC-1: "ADOPT", "ROUND 2" or "RETIRE".

    ``outcome`` is "KEEP" or "NOT KEEP", ``best`` the summary of the best version
    in the first period, or ``None``.
    """
    if outcome == "KEEP":
        return "ADOPT"
    if best is not None and _factor_reaches(
        best["profit_factor_before_costs"], best["trades"], ROUND_2_PROFIT_FACTOR_BEFORE_COSTS
    ):
        return "ROUND 2"
    return "RETIRE"


def best_of_round_2(first: dict[str, dict], later: dict[str, dict]) -> Optional[str]:
    """The version of round 2 to adopt, or None.

    DEC-1: V5 when it meets all KEEP limits in both periods, otherwise V6 when it
    does. ``first`` and ``later`` map a version to its summary, V5 before V6;
    ``later`` holds only the versions that ran on the later period.
    """
    return next(
        (
            name
            for name, summary in first.items()
            if name in later and decide(summary, later[name]) == "KEEP"
        ),
        None,
    )


def markdown(document: dict, *, full: bool = True) -> str:
    """One run, the evidence of both periods, or a round, as Markdown in plain ASCII.

    ``document`` is what the command writes as JSON. ``full=False`` stops after
    the figures of DEC-1, which is what the terminal shows.
    """
    commit = f"Commit: {document['commit']}"
    if document["code_modified"]:
        commit += " (files under trade_tool/ differ from this commit)"
    if "versions" in document:
        second = set(document["versions"]) <= set(ROUND_2)
        lines = [f"# Round {2 if second else 1} of the versions: {document['outcome']}", "", commit]
        if second:
            minutes = document["entry_minutes"]
            lines.append(
                f"Entry minutes: SHA-256 {minutes['sha256']}, {minutes['windows']} windows, "
                f"{minutes['empty_windows']} of them without a candle"
            )
        body = _round_2_lines if second else _round_1_lines
        return "\n".join(lines + body(document, full)) + "\n"

    evidence = "outcome" in document
    title = f"Replay evidence: {document['outcome']}" if evidence else (
        f"Replay report: {document['from']} to {document['to']}"
    )
    lines = [f"# {title}", "", commit]
    if not evidence:
        return "\n".join(lines + _run_lines(document, full)) + "\n"

    first, later = document["first"], document["later"]
    needed = ENOUGH_TRADES[first["summary"]["settings"]["timeframe"]]["both"]
    lines += [
        "",
        f"Result: {document['outcome']}",
        "",
        "KEEP needs every limit in both periods. Without KEEP, the result is CHANGE when at "
        "least one period has a profit factor of at least "
        f"{CHANGE_PROFIT_FACTOR_BEFORE_COSTS:.2f} before costs or {CHANGE_PROFIT_FACTOR:.2f} "
        "after costs, and RETIRE when none has.",
        "",
        f"Closed trades of both periods together: {document['trades_together']}. "
        f"KEEP needs at least {needed}: {_mark(document['enough_trades_together'])}.",
    ]
    for run in (first, later):
        lines += ["", f"## {run['from']} to {run['to']}"] + _run_lines(run, full)
    return "\n".join(lines) + "\n"


def _round_1_lines(document: dict, full: bool) -> list[str]:
    versions, later, best = document["versions"], document["later"], document["best"]
    first = next(iter(versions.values()))
    lines = [
        "",
        f"Result: {document['outcome']}",
        f"Best version: {best or 'none'}",
        f"Next: {document['next']}",
        "",
        f"Reason: {_round_1_reason(document)}",
        f"What follows: {_what_follows(document)}",
        "",
        f"## The versions on {first['from']} to {first['to']}",
        "",
        *_versions_table(versions, "first"),
    ]
    if later is not None:
        together = versions[best]["summary"]["trades"] + later["summary"]["trades"]
        needed = ENOUGH_TRADES[later["summary"]["settings"]["timeframe"]]["both"]
        enough = enough_trades_together(versions[best]["summary"], later["summary"])
        lines += [
            "",
            f"## {best} on {later['from']} to {later['to']}",
            "",
            *_versions_table({best: later}, "later"),
            "",
            f"Closed trades of the two periods together: {together}. "
            f"KEEP needs at least {needed}: {_mark(enough)}.",
        ]
    if full:
        reports = list(versions.items())
        if later is not None:
            reports.append((best, later))
        for name, run in reports:
            lines += ["", f"## Report of {name}: {run['from']} to {run['to']}"] + _run_lines(run, full)
    return lines


def _round_2_lines(document: dict, full: bool) -> list[str]:
    versions, later, best = document["versions"], document["later"], document["best"]
    first = next(iter(versions.values()))
    follows = (
        f"{best} becomes the app's rule set (M2-4)."
        if best
        else "the strategy is retired, because no version meets all KEEP limits of both periods."
    )
    lines = [
        "",
        f"Result: {document['outcome']}",
        f"Version to adopt: {best or 'none'}",
        f"Next: {document['next']}",
        "",
        f"Reason: {_round_2_reason(document)}",
        f"What follows: {follows}",
        "",
        f"## The versions on {first['from']} to {first['to']}",
        "",
        *_versions_table(versions, "first"),
    ]
    for name, run in later.items():
        together = versions[name]["summary"]["trades"] + run["summary"]["trades"]
        needed = ENOUGH_TRADES[run["summary"]["settings"]["timeframe"]]["both"]
        enough = enough_trades_together(versions[name]["summary"], run["summary"])
        lines += [
            "",
            f"## {name} on {run['from']} to {run['to']}",
            "",
            *_versions_table({name: run}, "later"),
            "",
            f"Closed trades of the two periods together: {together}. "
            f"KEEP needs at least {needed}: {_mark(enough)}.",
        ]
    if full:
        for name, run in [*versions.items(), *later.items()]:
            lines += ["", f"## Report of {name}: {run['from']} to {run['to']}"] + _run_lines(run, full)
    return lines


def _round_2_reason(document: dict) -> str:
    """One sentence for each version: where it stands against the KEEP limits."""
    sentences = []
    for name, run in document["versions"].items():
        later = document["later"].get(name)
        limits = (later or run)["keep_limits_met"]  # of the last period it ran on
        missed = [_LIMIT_NAMES[key] for key, met in limits.items() if not met]
        if later is None:
            sentences.append(
                f"{name} misses these limits in the first period: {', '.join(missed)}, "
                "so it does not run on the later period."
            )
        elif missed:
            sentences.append(f"{name} misses these limits in the later period: {', '.join(missed)}.")
        elif not enough_trades_together(run["summary"], later["summary"]):
            sentences.append(f"{name} has too few closed trades in the two periods together.")
        else:
            sentences.append(f"{name} meets all KEEP limits in both periods.")
    return " ".join(sentences)


def _versions_table(runs: dict[str, dict], period: str) -> list[str]:
    """The figures of DEC-1 for each run, one row each, under a row with the limits."""
    rows = [[
        "KEEP limit",
        "-",
        f"at least {ENOUGH_TRADES['1h'][period]} (1h), {ENOUGH_TRADES['4h'][period]} (4h)",
        "-",
        f"at least {KEEP_PROFIT_FACTOR:.2f}",
        "-",
        f"at least {KEEP_AVERAGE_R:+.2f}",
        f"at most {KEEP_MAX_DRAWDOWN_PCT:g}%",
        "-",
    ]]
    for name, run in runs.items():
        summary, met = run["summary"], run["keep_limits_met"]
        trades = summary["trades"]
        rows.append([
            name,
            summary["settings"]["timeframe"],
            f"{trades} ({_mark(met['trades'])})",
            _factor(summary["profit_factor_before_costs"], trades),
            f"{_factor(summary['profit_factor'], trades)} ({_mark(met['profit_factor'])})",
            _r(summary["average_r_before_costs"]),
            f"{_r(summary['average_r'])} ({_mark(met['average_r'])})",
            f"{summary['max_drawdown_pct']:.2f}% ({_mark(met['max_drawdown_pct'])})",
            _mark(all(met.values())),
        ])
    return _table(
        ["Version", "Candles", "Closed trades", "Profit factor before costs", "Profit factor",
         "Average R before costs", "Average R", "Maximum drawdown", "All limits"],
        rows,
    )


def _round_1_reason(document: dict) -> str:
    best, later = document["best"], document["later"]
    if best is None:
        return (
            "No version has enough closed trades in the first period, so there is no best "
            "version and the later period stays unused."
        )
    if later is None:
        return (
            "No version meets all KEEP limits in the first period, so the later period stays "
            f"unused. {best} has the highest profit factor after costs among the versions with "
            "enough closed trades."
        )
    chosen = (
        f"{best} has the highest profit factor after costs among the versions that meet all "
        "KEEP limits in the first period."
    )
    if document["outcome"] == "KEEP":
        return f"{chosen} It meets all of them in the later period too."
    sentences = [chosen]
    missed = [_LIMIT_NAMES[key] for key, met in later["keep_limits_met"].items() if not met]
    if missed:
        sentences.append(f"In the later period it misses these limits: {', '.join(missed)}.")
    if not enough_trades_together(document["versions"][best]["summary"], later["summary"]):
        sentences.append("The two periods together have too few closed trades.")
    return " ".join(sentences)


def _what_follows(document: dict) -> str:
    best = document["best"]
    if document["next"] == "ADOPT":
        return f"{best} becomes the app's rule set (M2-4)."
    limit = f"{ROUND_2_PROFIT_FACTOR_BEFORE_COSTS:.2f} before costs in the first period"
    if document["next"] == "ROUND 2":
        return f"round 2 (M2-3), because {best} has a profit factor of at least {limit}."
    why = (
        "there is no best version" if best is None
        else f"{best} has a profit factor below {limit}"
    )
    return f"the strategy is retired, because {why}."


def _run_lines(run: dict, full: bool) -> list[str]:
    summary = run["summary"]
    met = run["keep_limits_met"]
    lines = [
        "",
        f"- Period: {run['from']} to {run['to']} (UTC days, both included)",
        f"- Candles: SHA-256 {summary['fingerprint']}",
    ]
    lines += [f"- Setting {key}: {json.dumps(value)}" for key, value in summary["settings"].items()]
    orders = summary.get("orders")
    if orders:
        lines.append(f"- Limit orders: {orders['placed']} placed, {orders['filled']} filled")
    if "trades" in met:
        needed = ENOUGH_TRADES[summary["settings"]["timeframe"]][run["period"]]
        trades_limit = [f"at least {needed}", _mark(met["trades"])]
    else:
        trades_limit = ["-", "-"]
    trades = summary["trades"]
    lines += [""] + _table(
        ["Figure", "Before costs", "After costs", "KEEP limit", "Limit is"],
        [
            ["Closed trades", "-", str(trades), *trades_limit],
            [
                "Profit factor",
                _factor(summary["profit_factor_before_costs"], trades),
                _factor(summary["profit_factor"], trades),
                f"at least {KEEP_PROFIT_FACTOR:.2f}",
                _mark(met["profit_factor"]),
            ],
            [
                "Average R",
                _r(summary["average_r_before_costs"]),
                _r(summary["average_r"]),
                f"at least {KEEP_AVERAGE_R:+.2f}",
                _mark(met["average_r"]),
            ],
            [
                "Maximum drawdown",
                "-",
                f"{summary['max_drawdown_pct']:.2f}%",
                f"at most {KEEP_MAX_DRAWDOWN_PCT:g}%",
                _mark(met["max_drawdown_pct"]),
            ],
        ],
    )
    return lines + _information_lines(summary) if full else lines


def _information_lines(summary: dict) -> list[str]:
    trades = summary["trades"]
    error = summary["standard_error_r"]
    funding = summary["funding"]
    windows = summary["windows"]
    risk = summary["settings"]["risk"]
    lines = ["", "Information only, without effect on the result. All after costs.", ""]
    lines += _table(
        ["Figure", "Value"],
        [
            ["Standard error of the average R", "n/a" if error is None else f"{error:.3f}"],
            ["Profit factor in R", _factor(summary["profit_factor_r"], trades)],
            ["Trades per month", f"{summary['trades_per_month']:.1f}"],
            ["Positions open at the end", str(summary["open_positions"])],
            ["Entries skipped by the minimum risk (DEC-4)", str(summary["skipped_below_minimum"])],
            *(
                [
                    f"First stops at the {side} limit ({risk[key]:g}% of the price)",
                    str(summary["first_stops"][f"at_{side}_limit"]),
                ]
                for side, key in (("lower", "min_stop_distance_pct"), ("upper", "max_stop_distance_pct"))
            ),
            ["Funding estimate, sum in dollars", f"{funding['dollars']:.2f}"],
            ["Funding estimate, average R", _r(funding["average_r"])],
            ["Starting cash", f"{summary['initial_cash']:.2f}"],
            ["Free cash at the end, without the margin of open positions", f"{summary['final_cash']:.2f}"],
        ],
    )
    lines += [""] + _table(
        ["The same trades at", "Profit factor", "Average R", "Maximum drawdown"],
        [
            [
                name,
                _factor(summary[key]["profit_factor"], trades),
                _r(summary[key]["average_r"]),
                f"{summary[key]['max_drawdown_pct']:.2f}%",
            ]
            for name, key in (("half the cost", "half_cost"), ("double the cost", "double_cost"))
        ],
    )
    lines += ["", f"Windows of {WINDOW_TRADES} trades in a row against the limits of DEC-3:", ""]
    lines += _table(
        [
            "Windows",
            f"Drawdown above {WINDOW_MAX_DRAWDOWN_PCT:g}%",
            f"More than {WINDOW_MAX_LOSSES_IN_A_ROW} losses in a row",
            "Either",
        ],
        [[str(windows[key]) for key in ("count", "drawdown", "losses", "either")]],
    )
    for heading, key in (
        ("Year", "by_year"), ("Quarter", "by_quarter"), ("Side", "by_side"), ("Pair", "by_pair")
    ):
        lines += [""] + _table(
            [heading, "Trades", "Profit factor", "Average R"],
            [
                [
                    name,
                    str(group["trades"]),
                    _factor(group["profit_factor"], group["trades"]),
                    _r(group["average_r"]),
                ]
                for name, group in summary[key].items()
            ],
        )
    return lines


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


def _factor_reaches(factor: Optional[float], trades: int, limit: float) -> bool:
    """A profit factor without a losing trade meets every limit once there is a trade."""
    return trades > 0 and (factor is None or factor >= limit - _ROUNDING)


def _first_stops(trades: list, risk: dict) -> dict[str, int]:
    """How many first stops lie on a limit of their distance, a share of the entry price."""
    distances = [abs(t.entry_price - t.first_stop) / t.entry_price * 100.0 for t in trades]
    return {
        name: sum(math.isclose(distance, risk[key], rel_tol=_ROUNDING) for distance in distances)
        for name, key in (
            ("at_lower_limit", "min_stop_distance_pct"),
            ("at_upper_limit", "max_stop_distance_pct"),
        )
    }


def _mean(values: list[float]) -> Optional[float]:
    return statistics.fmean(values) if values else None


def _profit_factor(results: list[float]) -> Optional[float]:
    """The sum of the gains over the sum of the losses; None without a losing trade."""
    lost = -sum(value for value in results if value < 0)
    return sum(value for value in results if value > 0) / lost if lost else None


def _max_drawdown_pct(results: list[float], account: float) -> float:
    """The largest fall of the account from its highest value so far, after each closed trade."""
    peak, worst = account, 0.0
    for value in results:
        account += value
        peak = max(peak, account)
        worst = max(worst, (peak - account) / peak * 100.0)
    return worst


def _longest_losing_run(results: list[float]) -> int:
    run = longest = 0
    for value in results:
        run = run + 1 if value < 0 else 0
        longest = max(longest, run)
    return longest


def _figures(results: list[float], risks: list[float], initial_cash: float) -> dict:
    return {
        "profit_factor": _profit_factor(results),
        "average_r": _mean([value / risk for value, risk in zip(results, risks)]),
        "max_drawdown_pct": _max_drawdown_pct(results, initial_cash),
    }


def _groups(keys: list[str], results: list[float], risks: list[float]) -> dict:
    """Trades, profit factor and average R of the trades that share a key."""
    grouped: dict[str, list[tuple[float, float]]] = {}
    for key, value, risk in zip(keys, results, risks):
        grouped.setdefault(key, []).append((value, risk))
    return {
        key: {
            "trades": len(rows),
            "profit_factor": _profit_factor([value for value, _ in rows]),
            "average_r": _mean([value / risk for value, risk in rows]),
        }
        for key, rows in sorted(grouped.items())
    }


def _windows(results: list[float], initial_cash: float) -> dict:
    """How many windows of 40 trades that closed in a row break the limits of DEC-3."""
    counts = dict.fromkeys(("count", "drawdown", "losses", "either"), 0)
    account = initial_cash  # before the first trade of the window
    for start in range(len(results) - WINDOW_TRADES + 1):
        window = results[start:start + WINDOW_TRADES]
        drawdown = _max_drawdown_pct(window, account) > WINDOW_MAX_DRAWDOWN_PCT + _ROUNDING
        losses = _longest_losing_run(window) > WINDOW_MAX_LOSSES_IN_A_ROW
        counts["count"] += 1
        counts["drawdown"] += drawdown
        counts["losses"] += losses
        counts["either"] += drawdown or losses
        account += results[start]
    return counts
