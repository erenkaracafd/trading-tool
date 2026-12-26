"""Replay the stored candles and report on the result (M1-7, M2-1, M2-3).

    python -m trade_tool.replay --from 2021-01-01 --to 2024-12-31
    python -m trade_tool.replay --evidence
    python -m trade_tool.replay --round-1
    python -m trade_tool.replay --round-2

Both dates are UTC days and the last one belongs to the run. ``--evidence`` runs
the two periods of DEC-1, the later one up to the end of the last full month, and
gives KEEP, CHANGE or RETIRE. ``--round-1`` carries out round 1 of the versions
of DEC-1: V1 to V4 on the first period, then the best one, if it meets all KEEP
limits there, once on the later period. ``--round-2`` carries out round 2: V5 and
V6, which enter with limit orders, on the first period, then each that meets all
KEEP limits there once on the later period. The candles come from
``storage/history/`` (see ``trade_tool.market_data.history``), the minutes of
round 2 from the same folder (see ``trade_tool.replay.entry_minutes``), and one
Markdown and one JSON file go to ``storage/replay/``, all under the working
directory.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from dataclasses import asdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

from trade_tool.market_data.history import HISTORY_DIR, HistoryDataError
from trade_tool.replay import report
from trade_tool.replay.entry_minutes import read_entry_minutes
from trade_tool.replay.runner import LimitOrders, ReplayResult, ReplayTrade, load_candles, run_replay
from trade_tool.replay.versions import ROUND_2, VERSIONS

REPORT_DIR = Path("storage") / "replay"
_CODE_DIR = Path(__file__).resolve().parents[1]  # trade_tool/, wherever the command is run from


def main(argv: Optional[list[str]] = None, *, today: Optional[date] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m trade_tool.replay",
        description="Replay the crypto 1H rules over the stored candles and report on the result.",
    )
    parser.add_argument("--from", dest="first_day", type=_utc_day, metavar="YYYY-MM-DD")
    parser.add_argument(
        "--to", dest="last_day", type=_utc_day, metavar="YYYY-MM-DD", help="the last day of the run"
    )
    official = parser.add_mutually_exclusive_group()
    official.add_argument(
        "--evidence", action="store_true", help="run both periods of DEC-1 and give the result"
    )
    official.add_argument(
        "--round-1", action="store_true", help="run round 1 of the versions of DEC-1"
    )
    official.add_argument(
        "--round-2", action="store_true", help="run round 2 of the versions of DEC-1"
    )
    args = parser.parse_args(argv)
    days = (args.first_day, args.last_day)
    chosen = [
        option
        for option, given in (
            ("--evidence", args.evidence), ("--round-1", args.round_1), ("--round-2", args.round_2)
        )
        if given
    ]
    if chosen:
        if any(days):
            parser.error(f"{chosen[0]} takes no --from or --to")
    elif not all(days):
        parser.error("give --from and --to, --evidence, --round-1 or --round-2")
    elif args.last_day < args.first_day:
        parser.error("--to is before --from")

    today = today or datetime.now(timezone.utc).date()
    last_full_month_end = today.replace(day=1) - timedelta(days=1)
    if args.round_1:
        return _round_1(last_full_month_end)
    if args.round_2:
        return _round_2(last_full_month_end)
    dec1 = {
        "first": report.FIRST_PERIOD,
        "later": (report.LATER_PERIOD_FIRST_DAY, last_full_month_end),
    }
    if args.evidence:
        periods = [(name, *period) for name, period in dec1.items()]
    else:
        periods = [(next((name for name, period in dec1.items() if period == days), None), *days)]

    try:
        # Every history is read before the first run, so that a missing one shows at once.
        candles = [load_candles(*_bounds(first, last)) for _, first, last in periods]
    except HistoryDataError as exc:
        print(f"FAILED: {exc}", file=sys.stderr)
        return 1

    commit = _commit()
    runs = []
    for (name, first, last), frames in zip(periods, candles):
        print(f"Replaying {first} to {last} ...", flush=True)
        runs.append(_run(run_replay(frames, *_bounds(first, last)), name, first, last))

    stem = f"{periods[0][1]}_{periods[-1][2]}"
    if args.evidence:
        stem = f"evidence_{stem}"
        first, later = runs
        summaries = (first["summary"], later["summary"])
        document = {
            **commit,
            "outcome": report.decide(*summaries),
            "trades_together": sum(summary["trades"] for summary in summaries),
            "enough_trades_together": report.enough_trades_together(*summaries),
            "first": first,
            "later": later,
        }
    else:
        document = {**commit, **runs[0]}
    return _write(stem, document)


def _round_1(later_end: date) -> int:
    """Round 1 of DEC-1: V1 to V4 on the first period, then the best one once on the later."""
    first = report.FIRST_PERIOD
    later = (report.LATER_PERIOD_FIRST_DAY, later_end)
    try:
        # As above, every history is read before the first run, also that of the later period.
        candles = {
            (name, period): load_candles(*_bounds(*period), params=version.rules)
            for period in (first, later)
            for name, version in VERSIONS.items()
        }
    except HistoryDataError as exc:
        print(f"FAILED: {exc}", file=sys.stderr)
        return 1

    commit = _commit()

    def replay(name: str, period: str, days: tuple[date, date]) -> dict:
        print(f"Replaying {name}, {days[0]} to {days[1]} ...", flush=True)
        version = VERSIONS[name]
        result = run_replay(
            candles[name, days], *_bounds(*days), params=version.rules, risk_config=version.risk
        )
        return _run(result, period, *days)

    versions = {name: replay(name, "first", first) for name in VERSIONS}
    best, meets_all = report.best_of_round_1(
        {name: run["summary"] for name, run in versions.items()}
    )
    later_run = replay(best, "later", later) if meets_all else None
    keep = later_run is not None and report.decide(
        versions[best]["summary"], later_run["summary"]
    ) == "KEEP"
    outcome = "KEEP" if keep else "NOT KEEP"
    document = {
        **commit,
        "outcome": outcome,
        "best": best,
        "next": report.after_round_1(outcome, None if best is None else versions[best]["summary"]),
        "versions": versions,
        "later": later_run,
    }
    last_day = first[1].isoformat() if later_run is None else later_run["to"]
    return _write(f"round1_{first[0]}_{last_day}", document)


def _round_2(later_end: date) -> int:
    """Round 2 of DEC-1: V5 and V6 on the first period, then each that passes once on the later."""
    first = report.FIRST_PERIOD
    later = (report.LATER_PERIOD_FIRST_DAY, later_end)
    try:
        # As above, every history and every window is read before the first run.
        candles = {
            (name, period): load_candles(*_bounds(*period), params=version.rules)
            for period in (first, later)
            for name, version in ROUND_2.items()
        }
        # V6 enters as V5 does: one file of minutes serves both.
        windows, manifest = read_entry_minutes(
            HISTORY_DIR, ROUND_2["V5"].rules.max_entry_delay_minutes
        )
    except HistoryDataError as exc:
        print(f"FAILED: {exc}", file=sys.stderr)
        return 1

    commit = _commit()

    def replay(name: str, period: str, days: tuple[date, date]) -> dict:
        print(f"Replaying {name}, {days[0]} to {days[1]} ...", flush=True)
        version = ROUND_2[name]
        result = run_replay(
            candles[name, days], *_bounds(*days), params=version.rules, risk_config=version.risk,
            limit_orders=LimitOrders(windows, version.limit_order_cost),
        )
        return _run(result, period, *days)

    try:
        versions = {name: replay(name, "first", first) for name in ROUND_2}
        later_runs = {
            name: replay(name, "later", later)
            for name, run in versions.items()
            if all(run["keep_limits_met"].values())
        }
    except HistoryDataError as exc:  # a signal without its window
        print(f"FAILED: {exc}", file=sys.stderr)
        return 1
    best = report.best_of_round_2(
        {name: run["summary"] for name, run in versions.items()},
        {name: run["summary"] for name, run in later_runs.items()},
    )
    document = {
        **commit,
        # The fingerprint of a run covers its candles only; the orders depend on these too.
        "entry_minutes": {key: manifest[key] for key in ("sha256", "windows", "empty_windows")},
        "outcome": "NOT KEEP" if best is None else "KEEP",
        "best": best,
        "next": "RETIRE" if best is None else "ADOPT",
        "versions": versions,
        "later": later_runs,
    }
    last_day = later_end if later_runs else first[1]
    return _write(f"round2_{first[0]}_{last_day}", document)


def _write(stem: str, document: dict) -> int:
    """Write the Markdown and the JSON file and show the figures of DEC-1."""
    # Both texts are built before either file is written.
    files = {
        REPORT_DIR / f"{stem}.md": report.markdown(document),
        REPORT_DIR / f"{stem}.json": json.dumps(document, indent=2, allow_nan=False) + "\n",
    }
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    for path, text in files.items():
        path.write_text(text, encoding="utf-8")
    print(report.markdown(document, full=False))
    print("Written: " + " and ".join(path.as_posix() for path in files))
    return 0


def _utc_day(text: str) -> date:
    try:
        return date.fromisoformat(text)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"expected YYYY-MM-DD, got {text!r}") from exc


def _bounds(first_day: date, last_day: date) -> tuple[datetime, datetime]:
    """The run's start and end: the last day belongs to it, the end does not."""
    first, after_last = (
        datetime(day.year, day.month, day.day, tzinfo=timezone.utc)
        for day in (first_day, last_day + timedelta(days=1))
    )
    return first, after_last


def _run(result: ReplayResult, period: Optional[str], first: date, last: date) -> dict:
    summary = report.summarize(result)
    return {
        "from": first.isoformat(),
        "to": last.isoformat(),
        "period": period,
        "keep_limits_met": report.keep_limits_met(summary, period),
        "summary": summary,
        "trades": [_plain(trade) for trade in result.trades],
    }


def _plain(trade: ReplayTrade) -> dict:
    return {
        key: value.isoformat() if isinstance(value, datetime) else value
        for key, value in asdict(trade).items()
    }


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
