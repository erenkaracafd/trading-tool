"""Turn a replay into a report a person can judge (M1-7).

``summarize`` gives the figures of one run, ``keep_limits_met`` and ``decide``
hold them against the limits of DEC-1, and ``markdown`` writes them out. A trade
belongs to the year and quarter of its exit. Its R is its result divided by the
amount times the distance from entry to first stop. Figures are after costs
unless their name says otherwise.
"""

from __future__ import annotations

import json
import math
import statistics
from datetime import date, datetime
from typing import Optional

from trade_tool.replay.runner import ReplayResult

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


def markdown(document: dict, *, full: bool = True) -> str:
    """One run, or the evidence of both periods, as Markdown in plain ASCII.

    ``document`` is what the command writes as JSON. ``full=False`` stops after
    the figures of DEC-1, which is what the terminal shows.
    """
    evidence = "outcome" in document
    title = f"Replay evidence: {document['outcome']}" if evidence else (
        f"Replay report: {document['from']} to {document['to']}"
    )
    commit = f"Commit: {document['commit']}"
    if document["code_modified"]:
        commit += " (files under trade_tool/ differ from this commit)"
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


def _run_lines(run: dict, full: bool) -> list[str]:
    summary = run["summary"]
    met = run["keep_limits_met"]
    lines = [
        "",
        f"- Period: {run['from']} to {run['to']} (UTC days, both included)",
        f"- Candles: SHA-256 {summary['fingerprint']}",
    ]
    lines += [f"- Setting {key}: {json.dumps(value)}" for key, value in summary["settings"].items()]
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
    lines = ["", "Information only, without effect on the result. All after costs.", ""]
    lines += _table(
        ["Figure", "Value"],
        [
            ["Standard error of the average R", "n/a" if error is None else f"{error:.3f}"],
            ["Profit factor in R", _factor(summary["profit_factor_r"], trades)],
            ["Trades per month", f"{summary['trades_per_month']:.1f}"],
            ["Positions open at the end", str(summary["open_positions"])],
            ["Entries skipped by the minimum risk (DEC-4)", str(summary["skipped_below_minimum"])],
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
