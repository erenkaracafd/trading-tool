"""The data of the US test, built from the stored prices of Alpaca (M10-3, #259).

    python -m trade_tool.stocks.us_prepare

Reads what ``trade_tool.market_data.us_history`` stored (``storage/history/us``) and
``us_events.csv``, without network, and writes ``storage/history/us_test/``, the folder that
``trade_tool/stocks/data.py`` describes: one history per company, SPY as the market,
``ends.csv`` and a check (``check.json`` and ``check.md``). The same input gives the same
bytes, and an earlier result stays when the build fails. No message and no file of the check
holds a price, an amount or a volume.

A stay is a row of the list of members from 2016 on, and a row a day on which a stock
traded; a day whose minutes hold the trades of two stocks is dropped first. The file of a
stay is cut into parts where its history changes, and parts that are one company make one
history.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import sys
import tempfile
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import Optional

import numpy as np
import pandas as pd

from trade_tool.market_data import us_events, us_history
from trade_tool.market_data.provider import MarketDataError as ListError
from trade_tool.stocks import data

DATA_DIR = Path("storage") / "history" / "us_test"
_PAUSE = 21  # more trading days than this without a row cut a history
_JUMP, _JUMPS = 0.04, 50  # more such jumps of the average in a day: it holds two stocks
_SHARED_DAYS, _EQUAL = 20, 95  # days, and the percent of them with equal bars: one company
_FAR, _REACH = 0.07, 0.03  # a far low or high; how far from its reference a minute counts
_AROUND = 11  # minutes of a reference
_OPENING_GAP = 0.02  # on the day of the failed auctions
_UNSURE = 0.15  # an opening this far from its average: a spin-off is priced by the averages
_FAILED = 0.7  # of the last close, what a position in a failed company closes at
_MERGER_DAYS, _MERGER_GAP = 15, 0.10
_LARGE_DIVIDEND, _LARGE_OPENING = 0.10, 0.25  # of the last close: named in the check
_COLUMNS = ("open", "high", "low", "close", "volume", "average")
_ENTRIES = ("cash_dividends", "forward_splits", "reverse_splits", "stock_dividends")
_LISTS = ("companies_with_several_tickers", "days_of_a_stay_without_a_row", "mixed_days_dropped",
          "spin_offs", "ends", "entries_without_a_company", "dividends_above_10_percent",
          "openings_far_from_the_last_close")


class PrepareError(ValueError):
    """The stored files or the events cannot be used."""


@dataclass(eq=False)
class Part:
    """The rows of a file of ``bars/`` between two cuts, and the stay of the file."""

    ticker: str
    start: str
    end: Optional[str]  # the first day out of the index
    rows: pd.DataFrame  # by day, with _COLUMNS

    def inside(self) -> np.ndarray:
        """Which rows are days of the stay."""
        return (self.rows.index >= self.start) & (self.rows.index < (self.end or "9999"))


class Company:
    """Parts that are one company: the days its tickers began, its one history and its code."""

    def __init__(self, parts: list[Part], changes: list[tuple[str, str]]) -> None:
        self.parts = parts
        self.begins = sorted({(part.start, part.ticker) for part in parts} | set(changes))
        self.rows = _history(parts, self.ticker)
        self.code = ""

    def ticker(self, day: str) -> str:
        """That of the stay that began last on or before the day, else of the first."""
        number = bisect_right(self.begins, (day, "~")) - 1  # "~" sorts after every ticker
        return self.begins[max(number, 0)][1]

    def has(self, day: str) -> bool:
        return self.rows.index[0] <= day <= self.rows.index[-1]

    def member(self, day: str) -> bool:
        """Whether its first row on or after the day is a day of the index."""
        return bool(self.rows["member"].iat[self.rows.index.searchsorted(day)])


class _Report:
    """The check as it is put together: counts per year and lists."""

    def __init__(self) -> None:
        self.years = defaultdict(Counter)
        self.lists = {name: [] for name in _LISTS}

    def add(self, name: str, **item) -> None:
        self.lists[name].append(item)


def _read_rows(path: Path) -> pd.DataFrame:
    """The days of a file of ``bars/`` or ``new/`` on which the stock traded."""
    rows = pd.read_csv(path, usecols=["day", *_COLUMNS], dtype={"day": str}, index_col="day",
                       float_precision="round_trip")
    return rows[rows["volume"] > 0].astype(float)


def _cuts(ticker: str, days: list[str], events: tuple, numbers: dict, used: set) -> list[int]:
    """Where a new part begins: after a long pause, and on the day from which an event says that
    the ticker's history is another one."""
    pauses = {at for at in range(1, len(days))
              if numbers[days[at]] - numbers[days[at - 1]] - 1 > _PAUSE}
    changes = set()
    for number, event in enumerate(events):
        if event.kind in ("new_company", "ticker_change") and ticker in (event.ticker, event.other):
            at = bisect_left(days, event.day.isoformat())  # the day itself begins the new part
            if 0 < at < len(days):
                changes.add(at)
                if at not in pauses:
                    used.add(number)
    return sorted(pauses | changes)


def _mixed(source: Path) -> list[tuple[str, str]]:
    """(ticker, day) of the minutes that hold the trades of two stocks: the average jumps to
    and fro between them."""
    found = []
    for path in (source / "minutes").glob("*.csv"):
        average = pd.read_csv(path, usecols=["average"], dtype=float,
                              float_precision="round_trip")["average"]
        if ((average / average.shift() - 1).abs() > _JUMP).sum() > _JUMPS:
            ticker, day = path.stem.rsplit("_", 1)
            found.append((ticker, day))
    return sorted(found)


def _files(source: Path, spells: list, report: _Report) -> list[tuple]:
    """(ticker, first day, end, rows) of the file of every stay, without the mixed days."""
    files = [(ticker, start, end, _read_rows(source / "bars" / f"{ticker}_{start}.csv"))
             for ticker, start, end, _ in spells]
    gone = set()  # (day, close, volume): another file of the company holds the same row
    for ticker, day in _mixed(source):
        found = [rows.loc[day] for name, _, _, rows in files
                 if name == ticker and day in rows.index]
        gone.update((day, row["close"], row["volume"]) for row in found)
        if found:
            report.add("mixed_days_dropped", ticker=ticker, day=day)
    kept = []
    for ticker, start, end, rows in files:
        keys = pd.MultiIndex.from_arrays([rows.index, rows["close"], rows["volume"]])
        kept.append((ticker, start, end, rows[~keys.isin(gone)]))
    return kept


def _parts(files: list, events: tuple, numbers: dict, used: set) -> list[Part]:
    """The parts of every stay; one without a row inside its stay is dropped."""
    parts = []
    for ticker, start, end, rows in files:
        days = rows.index.tolist()
        for day in days:
            if day not in numbers:
                raise PrepareError(f"bars/{ticker}_{start}.csv {day}: SPY has no row on this day")
        edges = [0, *_cuts(ticker, days, events, numbers, used), len(days)]
        for first, last in zip(edges, edges[1:]):
            part = Part(ticker, start, end, rows.iloc[first:last])
            if part.inside().any():
                parts.append(part)
    return parts


def _join(parts: list[Part], events: tuple, days: list[str], numbers: dict, used: set) -> list:
    """The companies: parts with equal bars are one, and the two parts at a change of ticker."""
    root = list(range(len(parts)))

    def find(number: int) -> int:
        while root[number] != number:
            number = root[number]
        return number

    def union(a: int, b: int) -> None:
        root[find(a)] = find(b)

    bars = pd.concat([part.rows[["close", "volume"]].assign(part=number)
                      for number, part in enumerate(parts)]).reset_index()
    equal = bars.merge(bars, on=["day", "close", "volume"])
    equal = equal[equal["part_x"] < equal["part_y"]]
    for (a, b), same in equal.groupby(["part_x", "part_y"]).size().items():
        shared = len(parts[a].rows.index.intersection(parts[b].rows.index))
        if shared >= _SHARED_DAYS and 100 * same >= _EQUAL * shared:
            union(a, b)

    begun = []  # (day, new ticker, a part of the company)
    for number, event in enumerate(events):
        if event.kind != "ticker_change":
            continue
        day = event.day.isoformat()
        at = bisect_left(days, day)
        old, new = {}, {}  # per file: the part that ends before the day, the one that begins on it
        for index, part in enumerate(parts):
            first, last = part.rows.index[0], part.rows.index[-1]
            if part.ticker == event.ticker and last < day and at - numbers[last] - 1 <= _PAUSE:
                old[part.start] = index
            if part.ticker == event.other and first >= day and numbers[first] - at <= _PAUSE:
                new.setdefault(part.start, index)
        for a in old.values():
            for b in new.values():
                union(a, b)
        if old and new:
            used.add(number)
            begun.append((day, event.other, min(new.values())))

    groups, changes = defaultdict(list), defaultdict(list)
    for number, part in enumerate(parts):
        groups[find(number)].append(part)
    for day, ticker, number in begun:
        changes[find(number)].append((day, ticker))
    return [Company(group, changes[key]) for key, group in groups.items()]


def _history(parts: list[Part], ticker_of) -> pd.DataFrame:
    """One row per day: of the part whose stay covers it, else of the one with the day's ticker."""
    rows = pd.concat([
        part.rows.assign(ticker=part.ticker, start=part.start, covered=part.inside(),
                         own=[ticker_of(day) == part.ticker for day in part.rows.index])
        for part in parts
    ]).reset_index()
    rows["member"] = rows.groupby("day")["covered"].transform("max").astype(int)
    rows = rows.sort_values(["day", "covered", "own", "start", "ticker"])
    return rows.drop_duplicates("day", keep="last").set_index("day")


def _name(companies: list[Company]) -> None:
    """The code: the ticker of the last stay; of two with it, the earlier one adds its last year."""
    groups = defaultdict(list)
    for company in companies:
        groups[company.begins[-1][1]].append(company)
    for ticker, group in groups.items():
        latest = max(company.rows.index[-1] for company in group)
        for company in group:
            end = company.rows.index[-1]
            company.code = ticker if end == latest else f"{ticker}-{end[:4]}"
    code, count = Counter(company.code for company in companies).most_common(1)[0]
    if count > 1:
        raise PrepareError(f"two companies would have the code {code}")


def _minutes(source: Path, company: Company, day: str) -> Optional[pd.DataFrame]:
    """The minutes of the day, under the ticker of the row or of another part with that day."""
    others = [part.ticker for part in company.parts if day in part.rows.index]
    for ticker in (company.rows.at[day, "ticker"], *others):
        path = source / "minutes" / f"{ticker}_{day}.csv"
        if path.exists():
            minutes = pd.read_csv(path, float_precision="round_trip")
            if len(minutes):
                return minutes
    return None


def _repaired(day: str, row: pd.Series, minutes: pd.DataFrame) -> list[float]:
    """Open, high and low of the day as far as the minutes support them."""
    average = minutes["average"]
    opening, close = float(row["open"]), float(row["close"])
    if day == us_history.AUCTIONS_FAILED:
        first = float(average.head(_AROUND).median())
        if abs(opening / first - 1) > _OPENING_GAP:
            opening = first
    reference = average.rolling(_AROUND, center=True, min_periods=1).median()
    low = float(np.maximum(minutes["low"], reference * (1 - _REACH)).min())
    high = float(np.minimum(minutes["high"], reference * (1 + _REACH)).max())
    return [opening, min(max(high, opening, close), float(row["high"])),
            max(min(low, opening, close), float(row["low"]))]


def _repair(source: Path, company: Company, report: _Report) -> None:
    """Take out lows, highs and openings that no trade of the regular session supports."""
    rows = company.rows
    ends = rows[["open", "close"]]
    wanted = ((rows["low"] < ends.min(axis=1) * (1 - _FAR))
              | (rows["high"] > ends.max(axis=1) * (1 + _FAR))
              | (rows.index == us_history.AUCTIONS_FAILED))
    for day in rows.index[wanted]:
        minutes = _minutes(source, company, day)
        if minutes is None:
            continue
        columns = ["open", "high", "low"]
        repaired = _repaired(day, rows.loc[day], minutes)
        if repaired != rows.loc[day, columns].tolist():
            rows.loc[day, columns] = repaired
            report.years[day[:4]]["repaired_days"] += 1


def _by_ticker(companies: list[Company]) -> dict:
    found = defaultdict(list)
    for company in companies:
        for ticker in dict.fromkeys(ticker for _, ticker in company.begins):
            found[ticker].append(company)
    return found


def _had(company: Company, ticker: str, day: str) -> bool:
    """Whether a stay of the company under the ticker has begun by the day."""
    return any(start <= day and name == ticker for start, name in company.begins)


def _first(companies: list[Company], day: str, ticker: str = "") -> Optional[Company]:
    """Of several companies: a member on the day, then one that had the ticker by then."""
    return min(companies, default=None, key=lambda company: (
        not company.member(day), not _had(company, ticker, day), company.code))


def _owner(by_ticker: dict, ticker: str, day: str, *, earlier: bool = False) -> Optional[Company]:
    """The company whose ticker on the day it is; ``earlier``: with a row before the day."""
    return _first([c for c in by_ticker.get(ticker, ())
                   if c.has(day) and c.ticker(day) == ticker
                   and not (earlier and day == c.rows.index[0])], day, ticker)


def _named(by_ticker: dict, days: list, ticker: str, day: str) -> Optional[Company]:
    """The company that a row of the events names, with a row before the day.

    By the ticker of the day. On the day of a change of ticker, which no stay covers, the list
    of members may still know the company by the old one: then by the ticker of the day before.
    """
    company = _owner(by_ticker, ticker, day, earlier=True)
    at = bisect_left(days, day)
    if company is None and at:
        company = _first([c for c in by_ticker.get(ticker, ())
                          if c.has(day) and c.rows.index[0] < day
                          and c.ticker(days[at - 1]) == ticker], day, ticker)
    return company


def _assign(companies: list, actions: dict, days: list, events: tuple, used: set) -> list:
    """``(kind, entry, company or None)`` of every dividend and split of the source that counts."""
    by_ticker = _by_ticker(companies)
    wrong = {(e.day.isoformat(), e.ticker): number
             for number, e in enumerate(events) if e.kind == "wrong_split"}
    found, waiting, cusips = [], [], defaultdict(list)
    for kind in _ENTRIES:
        for entry in actions.get(kind, []):
            day = entry["ex_date"]
            if not days[0] <= day <= days[-1]:
                continue
            company = _owner(by_ticker, entry["symbol"], day)
            if company is None:
                waiting.append((kind, entry))
                continue
            found.append((kind, entry, company))
            if kind == "cash_dividends" and entry.get("cusip") and company.member(day):
                cusips[entry["cusip"]].append(company)
    for kind, entry in waiting:  # by the CUSIP: a dividend under a later ticker of the company
        day = entry["ex_date"]
        company = _first([c for c in cusips.get(entry.get("cusip"), ()) if c.has(day)], day)
        found.append((kind, entry, company))

    kept = []
    for kind, entry, company in found:
        number = wrong.get((entry["ex_date"], entry["symbol"]))
        if kind == "cash_dividends" or number is None:
            kept.append((kind, entry, company))
        else:  # a wrong_split row takes it out
            used.add(number)
    return kept


def _spin_off(source: Path, rows: pd.DataFrame, at: int, events: list, split: float) -> tuple:
    """What the spin-offs of a day multiply the split with, and where each price comes from."""
    total, where = 1.0, []
    for event in events:
        name = f"{event.other}_{event.day}.csv"
        if not (source / "new" / name).exists():
            raise PrepareError(f"new/{name} is missing: delete fetch.json and fetch again")
        new = _read_rows(source / "new" / name)
        if new.empty or new.index[0] not in rows.index:  # no price of the new company
            gap = rows["close"].iat[at - 1] / (split * rows["open"].iat[at])
            return gap, ["last close"] * len(events)
        child, parent = new.iloc[0], rows.loc[new.index[0]]
        unsure = any(abs(row["open"] / row["average"] - 1) > _UNSURE for row in (child, parent))
        price = "average" if unsure else "open"
        total += event.ratio * child[price] / parent[price]
        where.append("averages" if unsure else "openings")
    return total, where


def _adjust(source: Path, companies: list, entries: list, days: list, events: tuple, used: set,
            report: _Report) -> None:
    """Give every history its ``split``, ``dividend`` and ``value``."""
    by_ticker = _by_ticker(companies)
    factors = defaultdict(dict)  # (code, day): the factors of the split, by their rounded value
    amounts = defaultdict(set)  # (code, day): the amounts of the source, each once
    added = defaultdict(list)  # (code, day): the amounts of the events
    spins = defaultdict(list)  # (code, day): the spin-off rows
    for kind, entry, company in entries:
        day = entry["ex_date"]
        if company is None:
            continue
        if kind == "cash_dividends":
            amounts[company.code, day].add(float(entry["rate"]))
        elif kind == "stock_dividends":
            if day > company.rows.index[0]:
                raise PrepareError(f"{company.code} {day}: a stock dividend that no wrong_split "
                                   "row names")
        else:
            factor = float(entry["new_rate"]) / float(entry["old_rate"])
            factors[company.code, day][round(factor, 6)] = factor

    # A split row first: it stands for the source, and a change of ticker may add to it.
    for number, event in sorted(enumerate(events), key=lambda item: item[1].kind != "split"):
        day = event.day.isoformat()
        ticker = event.other if event.kind == "ticker_change" else event.ticker
        company = _named(by_ticker, days, ticker, day)
        if company is None:
            continue
        key = company.code, day
        if event.kind == "split":  # also when it says what the source says
            factors[key] = {round(event.ratio, 6): event.ratio}
            used.add(number)
        elif event.kind == "ticker_change" and event.ratio != 1:
            factors[key][round(event.ratio, 6)] = event.ratio
            used.add(number)
        elif event.kind == "dividend":
            added[key].append(event.ratio)
            used.add(number)
        elif event.kind == "spin_off":
            spins[key].append(event)
            used.add(number)

    days_of = defaultdict(set)
    for code, day in (*factors, *amounts, *added, *spins):
        days_of[code].add(day)
    for company in companies:
        rows, code = company.rows, company.code
        split, amount, spun = np.ones(len(rows)), np.zeros(len(rows)), defaultdict(list)
        for day in sorted(days_of[code]):
            at = rows.index.searchsorted(day)  # without a row on the day: the next one
            split[at] *= math.prod(factors.get((code, day), {}).values())
            paid = sum(sorted(amounts.get((code, day), ()))) + sum(added.get((code, day), ()))
            amount[at] += paid
            if (code, day) in spins:
                spun[at] += spins[code, day]
        split[0], amount[0] = 1.0, 0.0  # the first row of a company
        dividend = amount * split  # for a share of the day before; the source has it per new share
        for at in np.flatnonzero(split != 1):
            report.years[rows.index[at][:4]]["splits"] += 1
        for at, rows_of_day in spun.items():
            factor, where = _spin_off(source, rows, at, rows_of_day, split[at])
            split[at] *= factor
            day = rows.index[at]
            report.years[day[:4]]["spin_offs"] += len(rows_of_day)
            for event, price in zip(rows_of_day, where):
                report.add("spin_offs", code=code, day=day, new=event.other,
                           factor=round(float(factor), 6), prices=price)
        rows["split"], rows["dividend"] = split, dividend
        rows["value"] = rows["volume"] * rows["average"]
        _check_prices(company, report)


def _check_prices(company: Company, report: _Report) -> None:
    """The dividends, and the large ones and the large openings for the check."""
    rows = company.rows
    before = rows["close"].shift()
    for day in rows.index[rows["dividend"] > 0]:
        report.years[day[:4]]["dividends"] += 1
    share = rows["dividend"] / before
    for day in rows.index[share > _LARGE_DIVIDEND]:
        report.add("dividends_above_10_percent", code=company.code, day=day,
                   share=round(float(share[day]), 4))
    gap = rows["open"] / ((before - rows["dividend"]) / rows["split"]) - 1
    for day in rows.index[(rows["member"] == 1) & (gap.abs() > _LARGE_OPENING)]:
        report.add("openings_far_from_the_last_close", code=company.code, day=day,
                   gap=round(float(gap[day]), 4))


def _ends(companies: list, actions: dict, events: tuple, last_day: str, used: set,
          report: _Report) -> tuple[dict, dict]:
    """What a position closes at, and why, when the rows of a company end before those of SPY."""
    ending = sorted((c for c in companies if c.rows.index[-1] < last_day), key=lambda c: c.code)
    failed = set()
    for number, event in enumerate(events):
        if event.kind != "failure":
            continue
        day = event.day.isoformat()
        found = [c for c in companies if c.rows.index[0] < day and c.ticker(day) == event.ticker]
        # Of an older company and a newer one with the ticker: one that had it by then, and of
        # those the one whose rows reach the day.
        gone = max(found, default=None, key=lambda c: (
            _had(c, event.ticker, day), min(c.rows.index[-1], day)))
        if gone in ending:
            failed.add(gone.code)
            used.add(number)
    prices, reasons = {}, {}
    for company in ending:
        day, close = company.rows.index[-1], float(company.rows["close"].iat[-1])
        latest = (date.fromisoformat(day) + timedelta(days=_MERGER_DAYS)).isoformat()
        rates = [float(merger["rate"]) for merger in actions.get("cash_mergers", [])
                 if merger["acquiree_symbol"] == company.ticker(day)
                 and day <= merger["effective_date"] <= latest]
        near = [rate for rate in rates if abs(rate / close - 1) <= _MERGER_GAP]
        why, extra = "last close", {}
        if company.code in failed:
            why, prices[company.code] = "failed", _FAILED * close
        elif near:
            why, prices[company.code] = "paid", near[0]
        if why != "last close":
            reasons[company.code] = why
        if rates:
            extra["rate_over_close"] = round((near or rates)[0] / close, 4)
        report.add("ends", code=company.code, day=day, why=why, **extra)
    return prices, reasons


def _market(spy: pd.DataFrame, actions: dict, events: tuple, used: set) -> pd.DataFrame:
    """The close of SPY and what it gave with its dividends."""
    days, close = spy.index.tolist(), spy["close"].tolist()
    amounts = defaultdict(set)
    for entry in actions.get("cash_dividends", []):
        if entry["symbol"] == "SPY":
            amounts[entry["ex_date"]].add(float(entry["rate"]))
    paid = [0.0] * len(days)
    for day in sorted(amounts):
        if days[0] < day <= days[-1]:
            paid[bisect_left(days, day)] += sum(sorted(amounts[day]))
    for number, event in enumerate(events):
        day = event.day.isoformat()
        if event.kind == "dividend" and event.ticker == "SPY" and days[0] < day <= days[-1]:
            paid[bisect_left(days, day)] += event.ratio
            used.add(number)
    returns = [1.0]
    for number in range(1, len(days)):
        returns.append(returns[-1] * (close[number] + paid[number]) / close[number - 1])
    return pd.DataFrame({"spy": close, "spy_return": returns},
                        index=pd.DatetimeIndex(days, name="day"))


def _check(report: _Report, companies: list, parts: list, spells: list, days: list,
           entries: list) -> dict:
    """Fill the lists that are left and return the counts per year."""
    for company in companies:
        tickers = list(dict.fromkeys(ticker for _, ticker in company.begins))
        if len(tickers) > 1:
            report.add("companies_with_several_tickers", code=company.code, tickers=tickers)
    covered = defaultdict(set)
    for part in parts:
        covered[part.ticker, part.start].update(part.rows.index)
    for ticker, start, end, _ in spells:
        for day in days:
            if start <= day and (not end or day < end) and day not in covered[ticker, start]:
                report.add("days_of_a_stay_without_a_row", ticker=ticker, stay=start, day=day)
    listed = {spell[0] for spell in spells}
    for kind, entry, company in entries:
        if company is None and entry["symbol"] in listed:
            report.add("entries_without_a_company", ticker=entry["symbol"], day=entry["ex_date"],
                       kind=kind)
    for name, items in report.lists.items():
        report.lists[name] = sorted(items, key=lambda item: [str(value) for value in item.values()])

    members = Counter(day for c in companies for day in c.rows.index[c.rows["member"] == 1])
    years = {}
    for year in sorted({day[:4] for day in days}):
        per_day = [members[day] for day in days if day.startswith(year)]
        years[year] = {"members_least": min(per_day), "members_most": max(per_day),
                       **{name: report.years[year][name]
                          for name in ("splits", "spin_offs", "dividends", "repaired_days")}}
    return years


def _markdown(report: dict) -> str:
    lines = ["# Check of the US test data", "",
             f"{report['companies']} companies from {report['stays']} stays, {report['days']} "
             f"trading days from {report['first_day']} to {report['last_day']}. SHA-256 of the "
             f"result: {report['data_sha256']}.", "",
             "| Year | Members per day | Splits | Spin-offs | Dividends | Repaired days |",
             "| ---: | --- | ---: | ---: | ---: | ---: |"]
    for year, counts in report["years"].items():
        lines.append(f"| {year} | {counts['members_least']} to {counts['members_most']} | "
                     f"{counts['splits']} | {counts['spin_offs']} | {counts['dividends']} | "
                     f"{counts['repaired_days']} |")
    for name, items in report["lists"].items():
        lines += ["", f"## {name.replace('_', ' ')} ({len(items)})", ""]
        lines += ["- " + ", ".join(
            f"{field} {' '.join(value) if isinstance(value, list) else value}"
            for field, value in item.items()) for item in items]
    return "\n".join(lines) + "\n"


def _write(target: Path, market: data.Market, report: dict) -> None:
    """Put the result into *target* in place of an earlier one, all of it or nothing."""
    own = {"market.csv", "stocks", "ends.csv", "check.json", "check.md"}
    if target.exists() and {path.name for path in target.iterdir()} - own:
        raise PrepareError(f"{target} holds files that are not of an earlier result")
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target.parent, prefix=".us-test-") as temporary:
        new, old = Path(temporary) / "new", Path(temporary) / "old"
        data.write(new, market, data.US_MARKET_COLUMNS)
        report["data_sha256"] = data.read(new, data.US_MARKET_COLUMNS).sha256  # refuses bad data
        text = json.dumps(report, indent=1, allow_nan=False) + "\n"
        (new / "check.json").write_bytes(text.encode("ascii"))
        (new / "check.md").write_bytes(_markdown(report).encode("utf-8"))
        if target.exists():
            os.replace(target, old)
        try:
            os.replace(new, target)
        except OSError:
            if old.exists():
                os.replace(old, target)
            raise


def prepare(source: Path, target: Path, events_file: Path) -> dict:
    """Write the data folder from the stored prices and the events; returns the check."""
    source, target = Path(source), Path(target)
    if not (source / "fetch.json").exists():
        raise PrepareError(f"{source}: the fetch is not complete; run "
                           "python -m trade_tool.market_data.us_history first")
    events = us_events.read(events_file)
    spells = us_history._spells((source / "members.csv").read_bytes())
    actions = json.loads((source / "actions.json").read_text(encoding="utf-8"))
    spy = _read_rows(source / "bars" / "SPY.csv")
    days = spy.index.tolist()
    numbers = {day: number for number, day in enumerate(days)}
    used: set = set()  # the rows of the events that changed something
    report = _Report()

    parts = _parts(_files(source, spells, report), events, numbers, used)
    companies = _join(parts, events, days, numbers, used)
    _name(companies)
    for company in companies:
        _repair(source, company, report)
    entries = _assign(companies, actions, days, events, used)
    _adjust(source, companies, entries, days, events, used, report)
    prices, reasons = _ends(companies, actions, events, days[-1], used, report)
    market = _market(spy, actions, events, used)
    for number, event in enumerate(events):
        if number not in used:
            raise PrepareError(f"us_events.csv: {event.day} {event.kind} {event.ticker} "
                               "changes nothing")

    stocks = {}
    for company in sorted(companies, key=lambda c: c.code):
        frame = company.rows[list(data.STOCK_COLUMNS)]
        stocks[company.code] = frame.set_axis(pd.DatetimeIndex(frame.index, name="day"))
    years = _check(report, companies, parts, spells, days, entries)
    result = {"format_version": 1, "companies": len(companies), "stays": len(spells),
              "days": len(days), "first_day": days[0], "last_day": days[-1], "years": years,
              "lists": report.lists}
    _write(target, data.Market(market, stocks, final_prices=prices, end_reasons=reasons), result)
    return result


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m trade_tool.stocks.us_prepare",
                                     description="Build the data of the US test from the stored "
                                                 "prices.")
    parser.add_argument("--source", type=Path, default=us_history.OUTPUT,
                        help=f"folder of the stored prices (default: {us_history.OUTPUT})")
    parser.add_argument("--output", type=Path, default=DATA_DIR,
                        help=f"data folder (default: {DATA_DIR})")
    args = parser.parse_args(argv)
    try:
        report = prepare(args.source, args.output, us_history.EVENTS)
    except (PrepareError, us_events.EventsError, data.MarketDataError, ListError, OSError) as error:
        print(f"FAILED: {error}", file=sys.stderr)
        return 1
    print(f"Written: {args.output.resolve()}")
    print(f"{report['companies']} companies, {report['days']} trading days; "
          + ", ".join(f"{name} {len(items)}" for name, items in report["lists"].items()))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
