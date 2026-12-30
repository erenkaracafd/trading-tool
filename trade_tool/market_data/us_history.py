"""Everything the US stock test needs from the free plan of Alpaca, stored once as it came (#257).

    python -m trade_tool.market_data.us_history

The keys ``APCA_API_KEY_ID`` and ``APCA_API_SECRET_KEY`` come from the process environment and go
only into the headers of requests to ``https://data.alpaca.markets``. No other address of that
service is called, so no order can be sent. ``--output`` (default ``storage/history/us``) gets the
index members, daily bars, first days of spun-off companies, corporate actions and minutes of days
with a far low or high. A file gets its name when it is complete and is not fetched again, so an
interrupted run goes on. ``fetch.json`` is written last.
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import os
import sys
import time
from datetime import date, datetime, timedelta, timezone
from datetime import time as clock
from pathlib import Path
from zoneinfo import ZoneInfo

import requests

from trade_tool.market_data import us_events
from trade_tool.market_data.provider import InvalidResponseError, MarketDataError, NetworkError

OUTPUT = Path("storage") / "history" / "us"
EVENTS = Path(__file__).with_name("us_events.csv")
DATA_URL = "https://data.alpaca.markets"
LIST_COMMIT = "6dbde3d1160add8a45ce407d226929854229f8c9"
LIST_URL = (
    f"https://raw.githubusercontent.com/fja05680/sp500/{LIST_COMMIT}/"
    "S%26P%20500%20Ticker%20Intervals.csv"
)
KEYS = ("APCA_API_KEY_ID", "APCA_API_SECRET_KEY")
FIRST_DAY = "2016-01-01"
AUCTIONS_FAILED = "2023-01-24"  # the opening auctions of the New York Stock Exchange
ACTION_TYPES = ("cash_dividend", "forward_split", "reverse_split", "stock_dividend", "spin_off",
                "cash_merger", "stock_merger", "stock_and_cash_merger", "redemption",
                "worthless_removal", "name_change")

_DAILY = "day,open,high,low,close,volume,trades,average"
_MINUTE = "time,high,low,average"
_NEW_YORK = ZoneInfo("America/New_York")
_OPEN, _LAST_MINUTE, _CLOSE = clock(9, 30), clock(15, 59), clock(16, 0)
_RETRIES = 5
_FEW_CALLS_LEFT = 5
_TOGETHER = 40  # tickers that share one call for daily bars
_ENOUGH = 95  # percent of the trading days of a spell
_FAR = 0.07
_DAYS_AFTER = 60


def _get(session, url: str, sleep, **options):
    """A GET; a network error is tried again up to five times, with growing pauses."""
    for attempt in range(_RETRIES + 1):
        try:
            return session.get(url, timeout=60, **options)
        except requests.RequestException:
            if attempt == _RETRIES:
                raise NetworkError(f"no answer from {url} after {_RETRIES} more tries") from None
            sleep(2 ** (attempt + 1))


def _pause(headers, now) -> float:
    """Seconds until the limit of calls is new again, at most about a minute."""
    try:
        wait = float(headers["X-Ratelimit-Reset"]) - now().timestamp()
    except (KeyError, ValueError):
        wait = 60
    return min(max(wait, 0), 60) + 1


def _caller(session, keys: list[str], now, sleep):
    """``call(path, params)`` of the data address, which waits for the limit of calls."""
    headers = {"APCA-API-KEY-ID": keys[0], "APCA-API-SECRET-KEY": keys[1]}

    def call(path: str, params: dict) -> dict:
        for attempt in range(_RETRIES + 1):
            response = _get(session, DATA_URL + path, sleep, params=params, headers=headers,
                            allow_redirects=False)
            if response.status_code != 429 or attempt == _RETRIES:
                break
            sleep(_pause(response.headers, now))
        if response.status_code != 200:
            try:
                said = str(response.json()["message"])
            except (KeyError, TypeError, ValueError):
                said = ""
            for key in keys:
                said = said.replace(key, "***")
            status = response.status_code
            raise MarketDataError(f"Alpaca answered HTTP {status} for {path} {said[:200]}".strip())
        left = response.headers.get("X-Ratelimit-Remaining")
        if left is not None and int(left) <= _FEW_CALLS_LEFT:
            sleep(_pause(response.headers, now))
        try:
            return dict(response.json())
        except (TypeError, ValueError):
            raise InvalidResponseError(f"the answer for {path} is not a JSON object") from None

    return call


def _pages(call, path: str, params: dict, field: str):
    """*field* of every page of an answer."""
    token = None
    while True:
        payload = call(path, {**params, "page_token": token} if token else params)
        yield payload.get(field) or {}
        token = payload.get("next_page_token")
        if not token:
            return


def _bars(call, tickers: list[str], timeframe: str, start: str, end: str, asof: str | None) -> dict:
    """The bars of the tickers from all pages; a ticker without any is missing."""
    params = {"symbols": ",".join(tickers), "timeframe": timeframe, "start": start, "end": end,
              "feed": "sip", "adjustment": "raw", "limit": 10000}
    if asof:
        params["asof"] = asof
    found: dict = {}
    for page in _pages(call, "/v2/stocks/bars", params, "bars"):
        for ticker, bars in page.items():
            found.setdefault(ticker, []).extend(bars)
    return found


def _write(path: Path, data: bytes) -> None:
    """Write under another name; the file gets its own when it is complete."""
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_name(path.name + ".part")
    try:
        part.write_bytes(data)
        os.replace(part, path)
    finally:
        part.unlink(missing_ok=True)


def _store(path: Path, columns: str, rows: list[tuple]) -> None:
    lines = [columns, *(",".join(map(str, row)) for row in rows)]
    _write(path, ("\n".join(lines) + "\n").encode("utf-8"))


def _rows(path: Path) -> list[dict]:
    with path.open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


def _daily_rows(bars: list[dict]) -> list[tuple]:
    try:
        return [(b["t"][:10], b["o"], b["h"], b["l"], b["c"], b["v"], b["n"], b["vw"])
                for b in bars]
    except (KeyError, TypeError):
        raise InvalidResponseError("a daily bar lacks a field") from None


def _minute_rows(bars: list[dict]) -> list[tuple]:
    """The bars of the regular session, with the time of New York."""
    try:
        timed = [(datetime.fromisoformat(b["t"]).astimezone(_NEW_YORK), b) for b in bars]
        return [(at.strftime("%H:%M"), b["h"], b["l"], b["vw"])
                for at, b in timed if _OPEN <= at.time() < _CLOSE]
    except (KeyError, TypeError, ValueError):
        raise InvalidResponseError("a minute bar lacks a field") from None


def _spells(data: bytes) -> list[tuple]:
    """(ticker, first day from 2016 on, first day out of the index, asof) of every spell."""
    spells = []
    rows = csv.DictReader(io.StringIO(data.decode("utf-8-sig"), newline=""))
    for number, row in enumerate(rows, 2):
        try:
            ticker, start, end = (row[n].strip() for n in ("ticker", "start_date", "end_date"))
            out = date.fromisoformat(end) if end else None
            if out and out.isoformat() <= FIRST_DAY:
                continue
            start = max(date.fromisoformat(start).isoformat(), FIRST_DAY)
        except (AttributeError, KeyError, ValueError):
            raise InvalidResponseError(f"line {number} of the list cannot be read") from None
        if not us_events.TICKER.fullmatch(ticker):
            raise InvalidResponseError(f"line {number} of the list: {ticker!r} is not a ticker")
        asof = out and (out - timedelta(days=1)).isoformat()  # its last day as a member
        spells.append((ticker, start, out and out.isoformat(), asof))
    if not spells:
        raise InvalidResponseError("the list of members has no spell since 2016")
    return spells


def _daily(call, folder: Path, spells: list[tuple], yesterday: date) -> list[str]:
    """The bars of SPY, then of every spell; returns the trading days, which are those of SPY.

    A ticker that lacks days of its spell went to another company: it is asked as it traded.
    """
    spy = folder / "SPY.csv"
    if not spy.exists():
        end = f"{yesterday}T23:59:59Z"
        rows = _daily_rows(_bars(call, ["SPY"], "1Day", FIRST_DAY, end, None).get("SPY", []))
        if not rows:
            raise InvalidResponseError("no daily bar of SPY")
        _store(spy, _DAILY, rows)
    days = [row["day"] for row in _rows(spy)]
    end = f"{days[-1]}T23:59:59Z"
    waiting: dict = {}
    for ticker, start, until, asof in spells:
        if not (folder / f"{ticker}_{start}.csv").exists():
            waiting.setdefault(asof, []).append((ticker, start, until))
    for asof, group in waiting.items():
        for batch in (group[i : i + _TOGETHER] for i in range(0, len(group), _TOGETHER)):
            found = _bars(call, [spell[0] for spell in batch], "1Day", FIRST_DAY, end, asof)
            for ticker, start, until in batch:
                bars = found.get(ticker, [])
                if not bars and len(batch) > 1:
                    bars = _bars(call, [ticker], "1Day", FIRST_DAY, end, asof).get(ticker, [])
                rows = _daily_rows(bars)
                inside = {day for day in days if start <= day and (not until or day < until)}
                if 100 * len(inside & {row[0] for row in rows}) < _ENOUGH * len(inside):
                    bars = _bars(call, [ticker], "1Day", FIRST_DAY, end, "-").get(ticker, [])
                    rows = _daily_rows(bars)
                    _write(folder / f"{ticker}_{start}.asof-off", b"")  # for a later run
                _store(folder / f"{ticker}_{start}.csv", _DAILY, rows)
    return days


def _new_companies(call, folder: Path, events: tuple, last: str, end: str) -> None:
    """The first five days of each company that a spin-off created; no bar is not an error."""
    for event in (event for event in events if event.kind == "spin_off"):
        day = event.day.isoformat()
        path = folder / f"{event.other}_{day}.csv"
        if path.exists():
            continue
        bars = []
        if day <= last:
            bars = _bars(call, [event.other], "1Day", day, end, day).get(event.other, [])
        _store(path, _DAILY, _daily_rows(bars[:5]))


def _action_order(entry: dict) -> tuple:
    names = (("ex_date", "effective_date", "process_date"),
             ("symbol", "source_symbol", "acquiree_symbol", "old_symbol"), ("id",))
    return tuple(next((str(entry[n]) for n in group if entry.get(n)), "") for group in names)


def _actions(call, path: Path, tickers: list[str], end: str) -> None:
    """The corporate actions of the tickers by type, in the fields of the source."""
    found: dict = {}
    for i in range(0, len(tickers), 100):
        params = {"symbols": ",".join(tickers[i : i + 100]), "types": ",".join(ACTION_TYPES),
                  "start": FIRST_DAY, "end": end, "limit": 1000}
        for page in _pages(call, "/v1/corporate-actions", params, "corporate_actions"):
            for kind, entries in page.items():
                for entry in entries:
                    if not entry.get("id"):
                        raise InvalidResponseError("a corporate action has no id")
                    found.setdefault(kind, {})[entry["id"]] = entry
    actions = {kind: sorted(found[kind].values(), key=_action_order) for kind in sorted(found)}
    _write(path, (json.dumps(actions, indent=1) + "\n").encode("utf-8"))


def _far(row: dict) -> bool:
    """A low more than 7% below, or a high more than 7% above, both the opening and the close."""
    opening, high, low, close = (float(row[name]) for name in ("open", "high", "low", "close"))
    return low < min(opening, close) * (1 - _FAR) or high > max(opening, close) * (1 + _FAR)


def _minute_days(folder: Path, spells: list[tuple], days: list[str]) -> dict:
    """(ticker, day) -> asof of every day whose minutes are needed."""
    inside: dict = {}
    after: dict = {}
    for ticker, start, end, asof in spells:
        if (folder / f"{ticker}_{start}.asof-off").exists():
            asof = "-"
        later = set([day for day in days if end and day >= end][:_DAYS_AFTER])
        for row in _rows(folder / f"{ticker}_{start}.csv"):
            day = row["day"]
            if day >= start and float(row["volume"]) and _far(row):
                if not end or day < end:
                    inside[ticker, day] = asof
                elif day in later:
                    after[ticker, day] = asof
        if start <= AUCTIONS_FAILED <= days[-1] and (not end or AUCTIONS_FAILED < end):
            inside[ticker, AUCTIONS_FAILED] = asof
    return {**after, **inside}  # a day inside the index goes before one after another spell


def _minutes(call, folder: Path, wanted: dict) -> None:
    for (ticker, day), asof in sorted(wanted.items()):
        path = folder / f"{ticker}_{day}.csv"
        if path.exists():
            continue
        start, end = (datetime.combine(date.fromisoformat(day), at, _NEW_YORK).isoformat()
                      for at in (_OPEN, _LAST_MINUTE))
        bars = _bars(call, [ticker], "1Min", start, end, asof).get(ticker, [])
        _store(path, _MINUTE, _minute_rows(bars))


def _count(files) -> dict:
    lines = [len(path.read_bytes().splitlines()) for path in files]
    return {"files": len(lines), "rows": sum(lines) - len(lines)}


def _summary(output: Path, days: list[str], now) -> dict:
    files = {step: sorted((output / step).glob("*.csv")) for step in ("bars", "new", "minutes")}
    actions = json.loads((output / "actions.json").read_text(encoding="utf-8"))
    return {
        "list_commit": LIST_COMMIT,
        "first_day": days[0],
        "last_day": days[-1],
        "fetched_at": now().astimezone(timezone.utc).isoformat(timespec="seconds"),
        "steps": {
            "members": _count([output / "members.csv"]),
            **{step: _count(paths) for step, paths in files.items()},
            "actions": {"files": 1, "rows": sum(map(len, actions.values()))},
        },
        "asof_off": sorted(path.stem for path in (output / "bars").glob("*.asof-off")),
        "new_companies_without_bars": [p.stem for p in files["new"] if _count([p])["rows"] == 0],
    }


def _fetch(output: Path, session, keys: list[str], events: tuple, now, sleep) -> dict:
    """Fetch what is not there yet, in the order of the issue, and write ``fetch.json`` last."""
    members = output / "members.csv"
    if not members.exists():
        response = _get(session, LIST_URL, sleep)
        if response.status_code != 200:
            raise MarketDataError(f"the list of members: HTTP {response.status_code}")
        _spells(response.content)  # a list that cannot be read is not stored
        _write(members, response.content)
    spells = _spells(members.read_bytes())
    call = _caller(session, keys, now, sleep)
    today = now().astimezone(_NEW_YORK).date()
    print(f"{len(spells)} spells: daily bars", flush=True)
    days = _daily(call, output / "bars", spells, today - timedelta(days=1))
    _new_companies(call, output / "new", events, days[-1], f"{days[-1]}T23:59:59Z")
    if not (output / "actions.json").exists():
        tickers = sorted({spell[0] for spell in spells} | {"SPY"})
        # The interval of the source seems to be one of the days it processes actions, which for a
        # dividend may be the day of payment, so the end lies a year ahead.
        ahead = (today + timedelta(days=366)).isoformat()
        _actions(call, output / "actions.json", tickers, ahead)
    wanted = _minute_days(output / "bars", spells, days)
    print(f"minutes of {len(wanted)} days", flush=True)
    _minutes(call, output / "minutes", wanted)
    summary = _summary(output, days, now)
    _write(output / "fetch.json", (json.dumps(summary, indent=1) + "\n").encode("utf-8"))
    return summary


def main(argv=None, *, session=None, environ=None, now=None, sleep=time.sleep) -> int:
    parser = argparse.ArgumentParser(prog="python -m trade_tool.market_data.us_history",
                                     description="Store the free US prices for the US stock test.")
    parser.add_argument("--output", type=Path, default=OUTPUT, help=f"folder (default: {OUTPUT})")
    output = parser.parse_args(argv).output
    if (output / "fetch.json").exists():
        print(f"The fetch in {output} is complete. Nothing is fetched.")
        return 0
    environ = os.environ if environ is None else environ
    keys = [environ.get(name, "").strip() for name in KEYS]
    if not all(keys):
        missing = " and ".join(name for name, key in zip(KEYS, keys) if not key)
        print(f"Set {missing} in the environment.", file=sys.stderr)
        return 2
    if not EVENTS.exists():
        print(f"The events file is missing: {EVENTS}", file=sys.stderr)
        return 1
    now = now or (lambda: datetime.now(timezone.utc))
    try:
        events = us_events.read(EVENTS)
        summary = _fetch(output, session or requests.Session(), keys, events, now, sleep)
    except (MarketDataError, us_events.EventsError, OSError) as error:
        print(f"Stopped: {error}", file=sys.stderr)
        return 1
    print(f"Complete: {json.dumps(summary['steps'])}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
