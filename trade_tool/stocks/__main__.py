"""``python -m trade_tool.stocks``: the rounds and the last exam of DEC-8 and DEC-16.

``--round-1`` runs B1 to B4 on the first period. ``--round-2`` runs B5 and B6 after a round 1
that says CHANGE. ``--last-round`` runs B1 and B2 once more on the first period with the idle
money in dollars (DEC-16). ``--exam`` runs the best version once on the last exam after a
report that says EXAM: that of the last round when there is one, with its account. A step
writes its report once, when all its runs are done; round 2 and the exam first repeat the run
of the best version, on the same data.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from dataclasses import asdict, fields
from datetime import date, timedelta
from pathlib import Path
from typing import Callable, Optional, Sequence

import pandas as pd

from trade_tool.stocks.data import Market, read
from trade_tool.stocks.engine import RunResult, Trade, run
from trade_tool.stocks.report import (
    after_exam,
    after_last_round,
    after_round_1,
    after_round_2,
    figures,
    markdown,
)
from trade_tool.stocks.rules import VERSIONS, Version, round_2
from trade_tool.stocks.signals import RuleStrategy

DATA_DIR = Path("storage/history/bist_test")
OUTPUT_DIR = Path("storage/replay/bist")
FIRST_YEARS = (2010, 2016)  # DEC-8: the first period starts in one of them
FIRST_PERIOD_END = date(2022, 12, 31)
EXAM_PERIOD = (date(2023, 1, 1), date(2026, 11, 30))
# The trading days before a period: the longest average of the index that a version asks for.
DAYS_BEFORE = max(version.index_days for version in VERSIONS.values())
SOURCE = "official"
# DEC-16: the last round runs these two, their rules unchanged, on 2010 to 2022 with an account
# in dollars; each change of money costs this share.
LAST_VERSIONS = {name: VERSIONS[name] for name in ("B1", "B2")}
LAST_FIRST_YEAR = 2010
CONVERSION_COST = 0.0025

_CODE_DIR = Path(__file__).resolve().parents[1]
_TITLES = {
    "round1": "round 1", "round2": "round 2", "last_round": "the last round", "exam": "the exam",
}
_STAGES = {"last_round": "last round", "exam": "exam"}  # as in a report, where it differs
_REPORT_KEYS = ("stage", "first_year", "data_sha256", "best", "next", "runs")

Period = tuple[date, date]
Simulation = Callable[[Version, Period], tuple[RunResult, dict]]


class Refused(Exception):
    """A step that may not run."""


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m trade_tool.stocks",
        description="Run a round of the BIST versions of DEC-8 or DEC-16, or the last exam.",
    )
    step = parser.add_mutually_exclusive_group(required=True)
    step.add_argument("--round-1", dest="step", action="store_const", const="round1",
                      help="B1 to B4 on the first period")
    step.add_argument("--round-2", dest="step", action="store_const", const="round2",
                      help="B5 and B6 after a round 1 that says CHANGE")
    step.add_argument("--last-round", dest="step", action="store_const", const="last_round",
                      help="B1 and B2 once more, the idle money in dollars (DEC-16)")
    step.add_argument("--exam", dest="step", action="store_const", const="exam",
                      help="the best version, once, on the last exam")
    parser.add_argument("--first-year", type=int, choices=FIRST_YEARS,
                        help="with --round-1: the first year of the first period (default 2010)")
    parser.add_argument("--data", type=Path, default=DATA_DIR, help="the prepared data")
    parser.add_argument("--output", type=Path, default=OUTPUT_DIR, help="where the reports are")
    args = parser.parse_args(argv)
    if args.first_year and args.step != "round1":
        parser.error("--first-year belongs to --round-1")

    try:
        _not_run_yet(args.output, args.step)
        if args.step == "round1":
            first_year = args.first_year or FIRST_YEARS[0]
            _first_period(args.data, args.output, "round1", first_year, VERSIONS, after_round_1)
        elif args.step == "last_round":
            _first_period(
                args.data, args.output, "last_round", LAST_FIRST_YEAR, LAST_VERSIONS,
                after_last_round, dollars=True,
            )
        elif args.step == "round2":
            _round_2(args.data, args.output)
        else:
            _exam(args.data, args.output)
    except (Refused, ValueError, OSError) as exc:
        print(f"FAILED: {' '.join(str(exc).split())}", file=sys.stderr)
        return 1
    return 0


def _first_period(
    data: Path,
    output: Path,
    stem: str,
    first_year: int,
    versions: dict[str, Version],
    decide: Callable[[dict, str], dict],
    *,
    dollars: bool = False,
) -> None:
    """Round 1 or the last round: run *versions* on the first period and *decide* what follows."""
    market = read(data)
    period = (date(first_year, 1, 1), FIRST_PERIOD_END)
    _covered(market, period)
    commit = _commit()
    simulate = _simulation(market, dollars=dollars)
    runs = {name: simulate(version, period) for name, version in versions.items()}
    follows = decide({name: numbers for name, (_, numbers) in runs.items()}, SOURCE)
    _write(output, stem, market, first_year, versions, runs, follows, commit)


def _round_2(data: Path, output: Path) -> None:
    before = _earlier_report(output, "round1", "CHANGE")
    market = _same_data(data, before)
    period = (date(before["first_year"], 1, 1), FIRST_PERIOD_END)
    _covered(market, period)
    commit = _commit()
    simulate = _simulation(market)
    base, best = before["best"], _best_version(before)
    _repeat(simulate, base, best, period, before)
    versions = round_2(best)
    runs = {name: simulate(version, period) for name, version in versions.items()}
    follows = after_round_2({name: numbers for name, (_, numbers) in runs.items()}, SOURCE)
    _write(output, "round2", market, before["first_year"], versions, runs, follows, commit, base)


def _exam(data: Path, output: Path) -> None:
    reports = ("last_round", "round2")  # the latest step that there is; else round 1
    stem = next((name for name in reports if (output / f"{name}.json").exists()), "round1")
    before = _earlier_report(output, stem, "EXAM")
    market = _same_data(data, before)
    first_period = (date(before["first_year"], 1, 1), FIRST_PERIOD_END)
    _covered(market, first_period)
    _covered(market, EXAM_PERIOD)
    name, base, version = before["best"], before.get("base"), _best_version(before)
    commit = _commit()
    simulate = _simulation(market, dollars=stem == "last_round")
    _repeat(simulate, name, version, first_period, before)
    runs = {name: simulate(version, EXAM_PERIOD)}
    follows = {"best": name, "next": after_exam(runs[name][1], SOURCE)}
    versions = {name: version}
    _write(output, "exam", market, before["first_year"], versions, runs, follows, commit, base)


def _simulation(market: Market, *, dollars: bool = False) -> Simulation:
    """A function that runs one version on one period of *market*, with a new account.

    The account is in TRY, or with ``dollars`` in US dollars at ``CONVERSION_COST`` (DEC-16).
    """
    bars = market.bars()  # all of them: only they tell an ended stock from a suspended one
    days = market.days
    returns, rates = market.by_day("bist100_return"), market.by_day("usd_try")
    account = {"usd_try": rates, "conversion_cost": CONVERSION_COST} if dollars else {}

    def simulate(version: Version, period: Period) -> tuple[RunResult, dict]:
        first, last = period
        until = pd.Timestamp(last)  # the strategy gets nothing later than its period
        strategy = RuleStrategy(
            version,
            {
                code: frame.loc[:until]
                for code, frame in market.stocks.items() if frame.index[0] <= until
            },
            market.index["bist100"].loc[:until],
            [day for day in days if day <= last],
            next(day for day in days if day >= first),
        )
        result = run(
            [day for day in days if first <= day <= last],
            bars,
            strategy,
            first_stop_atr=version.first_stop_atr,
            trailing_stop_atr=version.trailing_stop_atr,
            max_days=version.max_days,
            weight=version.weight,
            **account,
        )
        return result, figures(result, returns, rates)

    return simulate


def _not_run_yet(output: Path, stem: str) -> None:
    if any((output / f"{stem}{ending}").exists() for ending in (".json", ".md")):
        raise Refused(f"the report of {_TITLES[stem]} is already in {output.as_posix()}")


def _earlier_report(output: Path, stem: str, needed: str) -> dict:
    """The report of an earlier step, which has to say *needed*."""
    path = output / f"{stem}.json"
    if not path.exists():
        raise Refused(f"there is no report of {_TITLES[stem]} in {output.as_posix()}")
    document = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(document, dict) or not all(key in document for key in _REPORT_KEYS):
        raise Refused(f"the report of {_TITLES[stem]} cannot be read")
    if document["next"] != needed:
        raise Refused(f"the report of {_TITLES[stem]} says {document['next']}, not {needed}")
    return document


def _best_version(report: dict) -> Version:
    """The rules of the best version of a report; B5 and B6 come from its "base"."""
    versions = dict(VERSIONS)
    if report.get("base") in VERSIONS:
        versions.update(round_2(VERSIONS[report["base"]]))
    if report["best"] not in versions:
        raise Refused(f"the report of {_step(report)} names no version that can run")
    return versions[report["best"]]


def _same_data(folder: Path, before: dict) -> Market:
    market = read(folder)
    if market.sha256 != before["data_sha256"]:
        raise Refused(f"the data differ from those of the report of {_step(before)}")
    return market


def _step(report: dict) -> str:
    """The step of a report, as the messages name it."""
    return "the last round" if report["stage"] == "last round" else report["stage"]


def _covered(market: Market, period: Period) -> None:
    """Refuse a period that the trading days of *market* do not cover."""
    first, last = period
    last_weekday = last - timedelta(days=max(last.weekday() - 4, 0))
    days = market.days
    if days[-1] < last_weekday:
        raise Refused(f"market.csv ends on {days[-1]}, before the period ends on {last}")
    before = sum(day < first for day in days)
    if before < DAYS_BEFORE:
        raise Refused(
            f"market.csv has {before} trading days before {first}, {DAYS_BEFORE} are needed"
        )


def _repeat(
    simulate: Simulation, name: str, version: Version, period: Period, before: dict
) -> None:
    """Run *name* again on the first period; every figure has to be that of the report."""
    _, numbers = simulate(version, period)
    if json.loads(json.dumps(numbers)) != before["runs"].get(name):
        raise Refused(f"the figures of {name} in the report of {_step(before)} do not repeat")


def _write(
    output: Path,
    stem: str,
    market: Market,
    first_year: int,
    versions: dict[str, Version],
    runs: dict[str, tuple[RunResult, dict]],
    follows: dict,
    commit: dict,
    base: Optional[str] = None,
) -> None:
    """Write the report and the trades and days of each version, then show the result."""
    document = {
        "stage": _STAGES.get(stem, _TITLES[stem]),
        "source": SOURCE,
        "first_year": first_year,
        "best": follows["best"],
        "next": follows["next"],
        **({"base": base} if base else {}),  # the version of round 1 that B5 and B6 change
        "runs": {name: numbers for name, (_, numbers) in runs.items()},
        "rules": {name: asdict(version) for name, version in versions.items()},
        "data_sha256": market.sha256,
        "stocks": len(market.stocks),
        "trading_days": len(market.index),
        **commit,
    }
    report = _markdown(document)
    files = {}
    for name, (result, _) in runs.items():
        files[f"{stem}_{name}_trades.csv"] = pd.DataFrame(
            [asdict(trade) for trade in result.trades],
            columns=[field.name for field in fields(Trade)],
        ).to_csv(index=False, lineterminator="\n")
        files[f"{stem}_{name}_days.csv"] = pd.DataFrame(
            [asdict(end) for end in result.days]
        ).to_csv(index=False, lineterminator="\n")
    files[f"{stem}.json"] = json.dumps(document, indent=2, allow_nan=False) + "\n"
    files[f"{stem}.md"] = report
    output.mkdir(parents=True, exist_ok=True)
    for name, text in files.items():
        (output / name).write_text(text, encoding="utf-8")
    print(report.split("\n## ")[0])  # the title, what follows and the table of the versions
    print("Written to " + output.as_posix() + ": " + ", ".join(files))


def _markdown(document: dict) -> str:
    """The report of ``report.py``, followed by what the run used."""
    modified = {True: "code modified", False: "code not modified", None: "code not checked"}
    lines = [
        markdown(document).rstrip("\n"),
        "",
        "## Run",
        "",
        f"- Best version: {document['best'] or 'none'}; next: {document['next']}",
        f"- First year of the first period: {document['first_year']}",
        f"- Data: SHA-256 {document['data_sha256']}, {document['stocks']} stocks, "
        f"{document['trading_days']} trading days",
        f"- Commit: {document['commit']} ({modified[document['code_modified']]})",
    ]
    for name, rules in document["rules"].items():
        lines.append(f"- Rules of {name}: {json.dumps(rules)}")
    return "\n".join(lines) + "\n"


def _commit() -> dict:
    """The commit of the running code, and whether files under trade_tool/ differ from it."""
    commit = _git("rev-parse", "HEAD")
    changes = None if commit is None else _git(
        "status", "--porcelain", "--untracked-files=normal", "--", "."
    )
    return {
        "commit": commit or "unknown",
        "code_modified": None if changes is None else bool(changes),
    }


def _git(*arguments: str) -> Optional[str]:
    """Output of git run in the code's folder; None outside a checkout or without git."""
    try:
        done = subprocess.run(
            ["git", "--no-optional-locks", *arguments],
            cwd=_CODE_DIR,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            check=True,
        )
    except (OSError, subprocess.CalledProcessError):
        return None
    return done.stdout.strip()


if __name__ == "__main__":
    raise SystemExit(main())
