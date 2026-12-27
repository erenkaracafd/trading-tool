"""The official data as the folder that ``trade_tool/stocks/data.py`` describes (M5-9).

    python -m trade_tool.stocks.prepare --source <folder of the lists>

Reads the price histories of ``trade_tool.market_data.bist_files`` (``storage/history/bist/``)
and, from the folder, the exchange's lists of capital increases and valuation ratios and the
table of the central bank. Writes ``storage/history/bist_test/`` with a check, ``check.json``
and ``check.md``. The rules are in docs/BIST_OFFICIAL_DATA.md. The same input gives the same
bytes, and nothing is written when a list is missing.

No message and no file of the check holds a price, an amount or a volume: names, dates, counts
and relative sizes only.
"""

from __future__ import annotations

import argparse
import calendar
import hashlib
import json
import math
import os
import sys
import tempfile
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path
from statistics import median
from typing import Optional

import pandas as pd

from trade_tool.market_data import bist_lists
from trade_tool.market_data.bist_files import HISTORY_DIR, BistFileError, Day, _within_limit
from trade_tool.stocks import data

DATA_DIR = Path("storage") / "history" / "bist_test"  # where ``python -m trade_tool.stocks`` reads
MEMBERS_FROM = date(2010, 1, 1)
FIRST_CAPITAL_YEAR = 2009
PRICES_TO = date(2018, 5, 31)  # up to here the price files give the adjusted base
STEP = 0.006  # the old form: a base this far below its value without a dividend holds one
STEP_WITH_EVENT = 0.01
TICK = 0.01
UNCHANGED = 0.001  # the new form: a base this close to its value without a dividend misses it
ROW_DAYS = 10  # an event without a row of the share within this many trading days is listed
LARGE_STEP = 0.2
NEAR = 0.01  # a base this close to the theoretical price agrees with it
UNIT_GAP = 0.05  # market values this close to the capital, in TRY or thousand TRY, are in that unit
_COLUMNS = "day,open,high,low,close,volume,value,bist100,bist30,ex_codes,base,wap,open_marked"
_LISTS = (
    "dividends_missing", "dividends_in_equal_parts", "beyond_limit", "base_differs", "events_without_a_row",
    "codes_without_an_event", "openings_without_a_base", "old_steps_without_an_event", "demergers",
    "share_counts_differ", "shares_without_a_trade_name",
)


class _Report:
    """The check as it is put together: counts per year and lists of single days."""

    def __init__(self) -> None:
        self.years = defaultdict(lambda: {"splits": Counter(), "dividends": Counter()})
        self.lists = {name: [] for name in _LISTS}
        self.counts = Counter()
        self.needed = set()  # the years with a dividend that the ratio list has to size

    def add(self, name: str, code: str, day: date, **more) -> None:
        self.lists[name].append({"code": code, "day": day.isoformat(), **more})


def tax_rate(year: int, name: str) -> float:
    """The tax withheld from a dividend of *year* by a company of this trade name."""
    if bist_lists.key(name).replace(".", "").endswith(bist_lists.key("YATIRIM ORTAKLIĞI AŞ")):
        return 0.0
    return 0.10 if 2022 <= year <= 2024 else 0.15  # decrees 4936 of 2021-12-22 and 9286 of 2024-12-22


def adjustment(events: list, value: float) -> tuple[float, float, list[str]]:
    """``(k, m, kinds)`` of the events of one day for a share worth *value* after its dividend: the
    theoretical price of the exchange is ``(value + k) / m``.

    Rights that cost no less than a share without them are worth nothing. The decreases of *events*
    are those that count (``_counted``).
    """
    k, m, kinds = 0.0, 1.0, []
    for event in events:
        rights, left = event.rights, 1 - event.decrease
        if rights and event.price >= (value + k) / m / (left * (1 + event.bonus)):
            rights = 0.0
            kinds.append("rights worth nothing")
        k += left * rights * event.price * m
        m *= left * (1 + rights + event.bonus)
        sizes = (("bonus", event.bonus), ("rights", rights), ("decrease", event.decrease))
        kinds += [name for name, size in sizes if size]
    return k, m, kinds


def _counted(before: Day, row: Day, events: list) -> list:
    """The events of a row with the decreases that count. A decrease counts with a rights issue. Alone,
    without rights and without a bonus, it counts only when the opening is nearer to the last close
    / (1 - a) than to the last close: cancelled own shares leave the price where it is, a decrease
    that covers losses raises it. With a bonus and no rights it does not count."""
    if any(event.rights for event in events):
        return events
    left = math.prod(1 - event.decrease for event in events)
    shown = left > 0 and abs(row.open - before.close / left) < abs(row.open - before.close)
    if shown and not any(event.bonus for event in events):
        return events
    return [event._replace(decrease=0.0) for event in events]


def _reopened(before: Day, row: Day) -> bool:
    """A row of the old form without a base that opens beyond the price limit: trading that starts
    again without one, or a demerger."""
    return row.bist30 is None and row.base is None and not _within_limit(row.open / before.close, row.day)


def _bare_step(before: Day, row: Day, events: list) -> bool:
    """A step of more than 20% in the old form on a day without an event: no dividend."""
    return (not events and row.bist30 is None and row.base is not None
            and abs(row.base / _base_of(before, row) - 1) > LARGE_STEP)


def _base_of(before: Day, row: Day) -> float:
    """The price that the base of *row* is measured from: the average price in the old form."""
    return before.wap if row.bist30 is None and before.wap else before.close


def _demerged(before: Day, row: Day, events: list) -> bool:
    return any(event.demerger for event in events) and not _within_limit(row.open / before.close, row.day)


def _by_list(row: Day) -> bool:
    """A day with a dividend whose size comes from the ratio list."""
    return "06" in row.ex_codes and (row.day > PRICES_TO or row.base is None)


def _from_base(before: Day, row: Day, events: list) -> Optional[float]:
    """The dividend that the base of *row* shows, or None."""
    last = _base_of(before, row)
    k, m, _ = adjustment(events, before.close)
    k, m, _ = adjustment(events, before.close - (last + k - row.base * m))  # the rights after the dividend
    amount, without = last + k - row.base * m, (last + k) / m
    if row.bist30 is not None:  # the new form says which day has a dividend; its base may miss it
        return amount if amount > UNCHANGED else None
    step = STEP_WITH_EVENT if events else STEP
    return amount if (without - row.base) / without > step and without - row.base >= TICK - 1e-9 else None


def read_histories(history: Path) -> tuple[dict, dict, list[date], dict]:
    """The rows of every share that was in the BIST 100 since 2010, the closes of every code, the
    trading days and the SHA-256 of the files."""
    shares, closes, days, files = {}, {}, set(), {}
    for path in sorted(history.glob("*.csv")):
        content = path.read_bytes()
        files[f"bist/{path.name}"] = hashlib.sha256(content).hexdigest()
        header, *lines = content.decode("ascii").splitlines()
        if header != _COLUMNS:
            raise BistFileError(f"{path.name}: not a file of the price reader; run it again")
        rows = [line.split(",") for line in lines]
        days.update(row[0] for row in rows)
        closes[path.stem] = [row[0] for row in rows], [row[4] for row in rows]
        if any(row[7] == "1" and row[0] >= MEMBERS_FROM.isoformat() for row in rows):
            shares[path.stem] = [Day(
                date.fromisoformat(r[0]), float(r[1]), float(r[2]), float(r[3]), float(r[4]), int(r[5]), float(r[6]),
                r[7] == "1", r[8] == "1" if r[8] else None, r[9], float(r[10]) if r[10] else None,
                float(r[11]) if r[11] else None, r[12] == "1", None,
            ) for r in rows]
    if not shares:
        raise BistFileError(f"{history}: no share of the BIST 100; run the price reader first")
    return shares, closes, sorted(map(date.fromisoformat, days)), files


def missing_lists(lists: bist_lists.Lists, last: date, years: set[int]) -> list[str]:
    """The lists that are needed and not there: a year counts when its list reaches its last month."""
    def covered(months, year: int) -> bool:
        return any(y == year and month >= (last.month if year == last.year else 12) for y, month in months)

    missing = [f"the capital increases of {year}" for year in range(FIRST_CAPITAL_YEAR, last.year + 1)
               if not covered(lists.capital_months, year)]
    return missing + [f"the valuation ratios of {year}" for year in sorted(years) if not covered(lists.ratios, year)]


def _assign(code: str, rows: list[Day], events: list, days: list[date], report: _Report) -> dict[int, list]:
    """``{row: events}``: each event on the first row of the share on or after its ex-day."""
    own = [row.day for row in rows]
    found = defaultdict(list)
    for event in events:
        if event.day > days[-1]:
            continue
        i = bisect_left(own, event.day)
        reached = bisect_left(days, own[i]) if i < len(rows) else len(days)
        if reached - bisect_left(days, event.day) >= ROW_DAYS:
            report.add("events_without_a_row", code, event.day)
        if 0 < i < len(rows):
            found[i].append(event)
    return found


def _ratio_of(code: str, year: int, lists: bist_lists.Lists, closes: dict) -> Optional[tuple]:
    """``(end of the month, shares then, net dividend in TRY)`` from the last list of *year* that
    holds *code*; None when it gives no amount. Both figures of a list are those of the code."""
    months = sorted(month for month, ratios in lists.ratios.items() if month[0] == year and code in ratios)
    if not months:
        return None
    ratio, month = lists.ratios[months[-1]][code], months[-1][1]
    end = date(year, month, calendar.monthrange(year, month)[1])
    price = _price_at(closes, code, end)
    if not price or not ratio.value or not ratio.dividend:
        return None
    return end, ratio.value / price, ratio.dividend


def _price_at(closes: dict, code: str, day: date) -> Optional[float]:
    """The last close of *code* on or before *day*."""
    days, prices = closes.get(code, ((), ()))
    i = bisect_right(days, day.isoformat()) - 1
    return float(prices[i]) if i >= 0 else None


def check_units(lists: bist_lists.Lists, closes: dict) -> None:
    """Refuse a list of valuation ratios whose market values are in neither TRY nor thousand TRY. A
    market value divided by the close is a capital, as a share is 1 TRY of it: it is compared with
    the capital of the lists of capital increases, in the middle of all codes that have both."""
    for (year, month), ratios in sorted(lists.ratios.items()):
        end = date(year, month, calendar.monthrange(year, month)[1])
        found = []
        for code, ratio in ratios.items():
            price, events = _price_at(closes, code, end), lists.events.get(code)
            if price and events and ratio.value:
                done = [event.capital for event in events if event.day <= end]
                found.append(ratio.value / price / (done[-1] if done else events[0].capital / events[0].shares))
        name = f"the valuation ratios of {year}-{month:02}"
        if not found:
            raise BistFileError(f"{name}: no code to compare the unit of the market value with")
        middle = median(found)
        if not any(abs(middle / unit - 1) <= UNIT_GAP for unit in (1.0, 0.001)):
            raise BistFileError(f"{name}: market value / close is {middle:.3g} times the capital, "
                                "neither TRY nor thousand TRY")


def _name_of(code: str, year: int, names: dict) -> str:
    """The trade name of *code* in the lists of *year*, else of the nearest year."""
    for other in sorted(names, key=lambda y: (abs(y - year), -y)):
        if code in names[other]:
            return names[other][code]
    return ""


def _from_lists(code, rows, dividend, source, wanted, lists, closes, report) -> None:
    """The dividends of the days of *wanted*, ``{year: [row, ...]}``, from the ratio lists."""
    events = lists.events.get(code, ())
    for year, indexes in sorted(wanted.items()):
        found, name = _ratio_of(code, year, lists, closes), _name_of(code, year, lists.names)
        why = None
        if found is None:
            why = "no list of the year gives an amount"
        else:
            end, total_shares, net = found

            def shares(day: date) -> float:  # on the eve of *day*
                return total_shares / math.prod(e.shares for e in events if day <= e.day <= end)

            known = sum(dividend[i] * shares(rows[i].day) for i in range(len(rows))
                        if rows[i].day.year == year and source[i] == "prices")
            remaining = net / (1 - tax_rate(year, name)) - known
            if not name:
                report.add("shares_without_a_trade_name", code, rows[indexes[0]].day)
            if remaining <= 0:
                why = "the days already known take the whole total"
        for i in indexes:
            if why:
                source[i] = "missing"
                report.add("dividends_missing", code, rows[i].day, why=why)
                continue
            dividend[i] = remaining / len(indexes) / shares(rows[i].day)
            source[i] = "equal parts" if len(indexes) > 1 else "list"
            if len(indexes) > 1:
                report.add("dividends_in_equal_parts", code, rows[i].day)


def share_rows(code: str, rows: list[Day], days: list[date], lists, closes: dict, report: _Report) -> pd.DataFrame:
    """The rows of one share with ``split`` and ``dividend``, and what the check says about them."""
    here = {i: _counted(rows[i - 1], rows[i], events)
            for i, events in _assign(code, rows, lists.events.get(code, []), days, report).items()}
    split, dividend, source = [1.0] * len(rows), [0.0] * len(rows), [""] * len(rows)
    wanted = defaultdict(list)
    for i in range(1, len(rows)):
        before, row, events = rows[i - 1], rows[i], here.get(i, [])
        if _reopened(before, row) or _bare_step(before, row, events):
            continue  # no dividend: the opening or the step gives the split
        if _by_list(row):
            wanted[row.day.year].append(i)
        elif row.day <= PRICES_TO and row.base is not None and (row.bist30 is None or "06" in row.ex_codes):
            demerger = _demerged(before, row, events)  # the step of a demerger is no dividend
            amount = None if demerger else _from_base(before, row, events)
            if amount is not None:
                dividend[i], source[i] = amount, "prices"
            elif "06" in row.ex_codes:  # the base is not adjusted for it
                wanted[row.day.year].append(i)
    report.needed |= set(wanted)
    _from_lists(code, rows, dividend, source, wanted, lists, closes, report)

    for i in range(1, len(rows)):
        before, row, events = rows[i - 1], rows[i], here.get(i, [])
        kinds = []
        value = before.close - dividend[i]
        if not value > 0:
            raise BistFileError(f"{code} {row.day}: a dividend that is not below the last close")
        if _reopened(before, row):
            split[i], kinds = value / row.open, ["opening"]
            report.add("openings_without_a_base", code, row.day, split=round(split[i], 4), listed=bool(events))
        elif _demerged(before, row, events):
            split[i], kinds = value / row.open, ["demerger"]
            report.add("demergers", code, row.day, split=round(split[i], 4))
        elif _bare_step(before, row, events):
            split[i], kinds = _base_of(before, row) / row.base, ["step"]
            report.add("old_steps_without_an_event", code, row.day, split=round(split[i], 4))
        elif events:
            k, m, kinds = adjustment(events, value)
            split[i] = value * m / (value + k)
        year = report.years[row.day.year]
        if kinds:
            year["splits"]["+".join(sorted(kinds))] += 1
        if source[i]:
            year["dividends"][source[i]] += 1
        _check_row(code, before, row, events, split[i], dividend[i], source[i], report)

    for events in here.values():
        for event in events:
            report.counts["shares_from_company_row" if event.company else "shares_from_share_row"] += 1
            if abs(event.shares / event.own_shares - 1) > 0.001:
                report.add("share_counts_differ", code, event.day, ratio=round(event.shares / event.own_shares, 4))
    return pd.DataFrame(
        {"open": [r.open for r in rows], "high": [r.high for r in rows], "low": [r.low for r in rows],
         "close": [r.close for r in rows], "volume": [r.volume for r in rows], "value": [r.value for r in rows],
         "split": split, "dividend": dividend, "member": [int(r.bist100) for r in rows]},
        index=pd.DatetimeIndex([r.day for r in rows], name="day"),
    )


def _check_row(code, before, row, events, split, dividend, source, report: _Report) -> None:
    theoretical = (before.close - dividend) / split
    if not _within_limit(row.close / theoretical, row.day):
        report.add("beyond_limit", code, row.day, move=round(row.close / theoretical - 1, 4), bist100=row.bist100)
    last = _base_of(before, row)
    if row.base is not None and (events or source in ("list", "equal parts")):
        if not _demerged(before, row, events):
            own = last - (dividend if source != "prices" else 0.0)  # never the dividend that the base gave
            k, m, _ = adjustment(events, own)
            theoretical = (own + k) / m
        gap = row.base / theoretical - 1
        if abs(gap) <= NEAR:
            report.counts["base_agrees"] += 1
        else:
            report.add("base_differs", code, row.day, gap=round(gap, 4), dividend_from_price=source == "prices")
    if not events and ("01" in row.ex_codes or "03" in row.ex_codes):
        report.add("codes_without_an_event", code, row.day, codes=row.ex_codes)


def market_frame(days: list[date], table: dict) -> pd.DataFrame:
    """``market.csv``: the indices of the day, and the dollar rate announced on its afternoon, which
    carries the date of the next business day."""
    rated = sorted(day for day, values in table.items() if values[2] is not None)
    rows = []
    for day in days:
        price, gross, _ = table.get(day, (None, None, None))
        if price is None or gross is None:
            raise BistFileError(f"{bist_lists.TABLE_NAME}: no index value on {day}")
        i = bisect_right(rated, day)
        if i == len(rated):
            raise BistFileError(f"{bist_lists.TABLE_NAME}: no dollar rate after {day}")
        rows.append((price, gross, table[rated[i]][2]))
    return pd.DataFrame(rows, index=pd.DatetimeIndex(days, name="day"), columns=list(data.MARKET_COLUMNS))


def _markdown(report: dict) -> str:
    lines = ["# Check of the prepared data", "",
             f"{report['shares']} shares, {report['days']} trading days. SHA-256 of the result: "
             f"{report['data_sha256']}.", "",
             "| Year | Splits by kind | Dividends from prices | from the list | in equal parts | missing |",
             "| ---: | --- | ---: | ---: | ---: | ---: |"]
    for year, counts in report["years"].items():
        splits = ", ".join(f"{kind} {n}" for kind, n in counts["splits"].items()) or "-"
        amounts = [counts["dividends"].get(name, 0) for name in ("prices", "list", "equal parts", "missing")]
        lines.append(f"| {year} | {splits} | " + " | ".join(map(str, amounts)) + " |")
    lines += ["", "## Counts", ""] + [f"- {name}: {value}" for name, value in report["counts"].items()]
    for name, items in report["lists"].items():
        lines += ["", f"## {name.replace('_', ' ')} ({len(items)})", ""]
        lines += ["- " + ", ".join(f"{field} {value}" for field, value in item.items()) for item in items]
    lines += ["", "## Input files (SHA-256)", ""]
    lines += [f"- {name}: {digest}" for name, digest in report["files"].items() if not name.startswith("bist/")]
    lines += [f"- {sum(name.startswith('bist/') for name in report['files'])} files of the price histories, "
              "their SHA-256 in check.json"]
    return "\n".join(lines) + "\n"


def _write(target: Path, market: data.Market, report: dict) -> None:
    """Put the result into *target* in place of an earlier one, all of it or nothing."""
    target = Path(target)
    if target.exists() and {p.name for p in target.iterdir()} - {"market.csv", "stocks", "check.json", "check.md"}:
        raise BistFileError(f"{target} holds files that are not of an earlier result")
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target.parent, prefix=".bist-test-") as temporary:
        new, old = Path(temporary) / "new", Path(temporary) / "old"
        data.write(new, market)
        report["data_sha256"] = data.read(new).sha256  # refuses data that cannot be true
        (new / "check.json").write_bytes((json.dumps(report, indent=1, allow_nan=False) + "\n").encode("ascii"))
        (new / "check.md").write_bytes(_markdown(report).encode("utf-8"))
        if target.exists():
            os.replace(target, old)
        try:
            os.replace(new, target)
        except OSError:
            if old.exists():
                os.replace(old, target)
            raise


def prepare(source: Path, history: Path, target: Path) -> dict:
    """Write the data folder from the histories of *history* and the lists in *source*; the check."""
    source, history = Path(source), Path(history)
    shares, closes, days, files = read_histories(history)
    lists = bist_lists.read_lists(source, bist_lists.read_joins(history), set(shares))
    check_units(lists, closes)
    table = bist_lists.read_table(source / bist_lists.TABLE_NAME)
    needed = {row.day.year for rows in shares.values() for before, row in zip(rows, rows[1:])
              if _by_list(row) and not _reopened(before, row)}
    if missing := missing_lists(lists, days[-1], needed):
        raise BistFileError(f"missing lists: {', '.join(missing)}")

    report = _Report()
    frames = {code: share_rows(code, rows, days, lists, closes, report) for code, rows in sorted(shares.items())}
    if missing := missing_lists(lists, days[-1], needed | report.needed):  # a base that misses its dividend
        raise BistFileError(f"missing lists: {', '.join(missing)}")
    market = data.Market(market_frame(days, table), frames)
    files |= {f"source/{name}": digest for name, digest in lists.files.items()}
    files[f"source/{bist_lists.TABLE_NAME}"] = hashlib.sha256((source / bist_lists.TABLE_NAME).read_bytes()).hexdigest()
    files["bist/check.json"] = hashlib.sha256((history / "check.json").read_bytes()).hexdigest()
    result = {
        "format_version": 1,
        "shares": len(frames),
        "days": len(days),
        "years": {str(year): {name: dict(sorted(count.items())) for name, count in counts.items()}
                  for year, counts in sorted(report.years.items())},
        "counts": dict(sorted(report.counts.items())),
        "lists": {name: sorted(items, key=lambda item: (item["day"], item["code"]))
                  for name, items in report.lists.items()},
        "files": dict(sorted(files.items())),
    }
    _write(target, market, result)
    return result


def main(argv: Optional[list[str]] = None, *, history: Path = HISTORY_DIR, target: Path = DATA_DIR) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m trade_tool.stocks.prepare",
        description="Prepare the official data for the BIST rules.",
    )
    parser.add_argument("--source", type=Path, required=True, metavar="FOLDER", help="the folder of the lists")
    args = parser.parse_args(argv)
    try:
        report = prepare(args.source, history, target)
    except (BistFileError, data.MarketDataError, OSError) as exc:
        print(f"FAILED: {exc}", file=sys.stderr)
        return 1
    print(f"Written: {Path(target).resolve()}")
    print(f"{report['shares']} shares, {report['days']} trading days; "
          + ", ".join(f"{name} {len(items)}" for name, items in report["lists"].items()))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
