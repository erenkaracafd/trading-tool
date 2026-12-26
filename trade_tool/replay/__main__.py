"""Replay the stored candles and report on the result (M1-7).

    python -m trade_tool.replay --from 2021-01-01 --to 2024-12-31
    python -m trade_tool.replay --evidence

Both dates are UTC days and the last one belongs to the run. ``--evidence`` runs
the two periods of DEC-1, the later one up to the end of the last full month, and
gives KEEP, CHANGE or RETIRE. The candles come from ``storage/history/`` (see
``trade_tool.market_data.history``), and one Markdown and one JSON file go to
``storage/replay/``, both under the working directory.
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

from trade_tool.market_data.history import HistoryDataError
from trade_tool.replay import report
from trade_tool.replay.runner import ReplayResult, ReplayTrade, load_candles, run_replay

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
    parser.add_argument(
        "--evidence", action="store_true", help="run both periods of DEC-1 and give the result"
    )
    args = parser.parse_args(argv)
    days = (args.first_day, args.last_day)
    if args.evidence:
        if any(days):
            parser.error("--evidence takes no --from or --to")
    elif not all(days):
        parser.error("give --from and --to, or --evidence")
    elif args.last_day < args.first_day:
        parser.error("--to is before --from")

    today = today or datetime.now(timezone.utc).date()
    last_full_month_end = today.replace(day=1) - timedelta(days=1)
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
