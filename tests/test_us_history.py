"""The fetch of the free US prices and the reader of the events file (#257).

The service and the clock are made up; nothing here goes to the network.
"""

from __future__ import annotations

import csv
import json
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
import requests
from requests.structures import CaseInsensitiveDict

from trade_tool.market_data import us_events, us_history

NEW_YORK = ZoneInfo("America/New_York")
NOW = datetime(2023, 2, 10, 15, 0, tzinfo=timezone.utc)  # a Friday, 10:00 in New York
SOON = str(int(NOW.timestamp()) + 30)
KEY, SECRET = "made-up-key-id", "made-up-secret"
KEYS = {"APCA_API_KEY_ID": KEY, "APCA_API_SECRET_KEY": SECRET}
# Every weekday from 1 November 2022 to today, whose bar is not complete yet.
DAYS = [day.isoformat() for day in (date(2022, 11, 1) + timedelta(days=i) for i in range(102))
        if day.weekday() < 5]
COMPLETE = DAYS[:-1]
HEADER = "ticker,company,start_date,end_date\n"
MEMBERS = HEADER + """AAA,"Alpha, Inc.",2010-01-04,
BBB,Beta,2015-05-01,2022-11-15
BBB,Beta,2022-12-01,
CCC,Gamma,2016-03-01,2022-11-08
DDD,Delta,2016-03-01,2022-11-08
EEE,Epsilon,2022-12-01,
OLD,Old,1999-01-01,2016-01-01
"""
EVENTS = """# made-up events
day,kind,ticker,other,ratio,source,note
2022-12-01,spin_off,AAA,NEW,0.5,made up,
2022-12-05,spin_off,BBB,GONE,1,made up,"no bars, never traded"
2023-03-01,spin_off,AAA,LATER,1,made up,after the last day
2022-12-06,split,AAA,,2,made up,
"""


def utc(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def bound(text: str, last: bool = False) -> datetime:
    if len(text) == 10:
        text += "T23:59:59Z" if last else "T00:00:00Z"
    return datetime.fromisoformat(text)


class Answer:
    def __init__(self, payload=None, status=200, content=b"", headers=None):
        self.payload, self.status_code, self.content = payload, status, content
        self.headers = CaseInsensitiveDict(headers or {})

    def json(self):
        if self.payload is None:
            raise ValueError("not JSON")
        return self.payload


class Service:
    """The list of members and the data address, made up; every request is kept."""

    def __init__(self, members: str = MEMBERS, *, page: int = 10_000):
        self.members, self.page = members, page
        self.requests: list = []  # (url, params, headers, redirects allowed)
        self.values: dict = {}  # (ticker, day) -> what differs from a flat bar at 100
        self.exists = {("GONE", "2022-12-05"): []}  # (ticker, asof) -> the days with a bar
        self.left_out: set = set()  # missing when other tickers are asked along
        self.actions: dict = {}  # type -> entries
        self.headers: dict = {}  # number of a request -> headers of its answer
        self.intercept = lambda number, url, params: None  # an answer or an error instead

    def get(self, url, params=None, headers=None, timeout=None, allow_redirects=True):
        number = len(self.requests)
        self.requests.append((url, dict(params or {}), dict(headers or {}), allow_redirects))
        instead = self.intercept(number, url, params)
        if isinstance(instead, BaseException):
            raise instead
        if instead is not None:
            return instead
        if url == us_history.LIST_URL:
            return Answer(content=self.members.encode())
        path = url.removeprefix("https://data.alpaca.markets")
        assert path in ("/v2/stocks/bars", "/v1/corporate-actions"), url
        answer = self._bars(params) if path.endswith("bars") else self._actions(params)
        answer.headers.update(self.headers.get(number, {}))
        return answer

    def _page(self, params, items):
        at = int(params.get("page_token", 0))
        found: dict = {}
        for name, item in items[at : at + self.page]:
            found.setdefault(name, []).append(item)
        return found, str(at + self.page) if at + self.page < len(items) else None

    def _bars(self, params):
        tickers = params["symbols"].split(",")
        items = []
        for ticker in sorted(tickers):
            if len(tickers) > 1 and ticker in self.left_out:
                continue
            if params["timeframe"] == "1Min":  # the whole day, whatever the bounds say
                day = params["start"][:10]
                for at in ("04:00", "09:29", "09:30", "12:00", "15:59", "16:00", "19:59"):
                    moment = datetime.fromisoformat(f"{day}T{at}").replace(tzinfo=NEW_YORK)
                    items.append((ticker, {"t": utc(moment), "h": 101, "l": 99, "vw": 100.25}))
                continue
            for day in self.exists.get((ticker, params.get("asof")), DAYS):
                midnight = datetime.fromisoformat(day).replace(tzinfo=NEW_YORK)
                if bound(params["start"]) <= midnight <= bound(params["end"], last=True):
                    flat = {"o": 100, "h": 100, "l": 100, "c": 100, "v": 1000, "n": 10}
                    bar = {"t": utc(midnight), **flat, "vw": 100.5}
                    items.append((ticker, {**bar, **self.values.get((ticker, day), {})}))
        found, token = self._page(params, items)
        return Answer({"bars": found, "next_page_token": token})

    def _actions(self, params):
        tickers = set(params["symbols"].split(","))
        names = ("symbol", "source_symbol", "acquiree_symbol", "old_symbol")
        items = [(kind, entry) for kind, entries in self.actions.items() for entry in entries
                 if tickers & {entry.get(name) for name in names}]
        found, token = self._page(params, items)
        return Answer({"corporate_actions": found, "next_page_token": token})


@pytest.fixture(autouse=True)
def events_file(tmp_path, monkeypatch):
    path = tmp_path / "events.csv"
    path.write_text(EVENTS, encoding="utf-8")
    monkeypatch.setattr(us_history, "EVENTS", path)
    return path


def fetch(folder: Path, service: Service, environ=KEYS, now: datetime = NOW):
    """Run the command into *folder*; the exit code and the pauses it made."""
    pauses: list = []
    code = us_history.main(["--output", str(folder)], session=service, environ=environ,
                           now=lambda: now, sleep=pauses.append)
    return code, pauses


def read(path: Path) -> list[dict]:
    with path.open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


def names(folder: Path) -> list[str]:
    return sorted(path.name for path in folder.glob("*"))


def contents(folder: Path) -> dict:
    return {path.relative_to(folder).as_posix(): path.read_bytes()
            for path in folder.rglob("*") if path.is_file()}


def summary(folder: Path) -> dict:
    return json.loads((folder / "fetch.json").read_text(encoding="utf-8"))


def daily_requests(service: Service) -> list[tuple]:
    """(tickers, asof) of every request for the daily bars of spells."""
    return [(params["symbols"], params.get("asof")) for _, params, *_ in service.requests
            if params.get("timeframe") == "1Day" and params["start"] == "2016-01-01"
            and params["symbols"] != "SPY"]


def minute_requests(service: Service) -> dict:
    return {(params["symbols"], params["start"][:10]): params.get("asof")
            for _, params, *_ in service.requests if params.get("timeframe") == "1Min"}


def test_the_files_of_a_small_fetch(tmp_path):
    output = tmp_path / "us"
    assert fetch(output, Service()) == (0, [])
    assert (output / "members.csv").read_bytes() == MEMBERS.encode()
    assert names(output / "bars") == [
        "AAA_2016-01-01.csv", "BBB_2016-01-01.csv", "BBB_2022-12-01.csv", "CCC_2016-03-01.csv",
        "DDD_2016-03-01.csv", "EEE_2022-12-01.csv", "SPY.csv"]
    lines = (output / "bars" / "AAA_2016-01-01.csv").read_text(encoding="utf-8").splitlines()
    assert lines[:2] == ["day,open,high,low,close,volume,trades,average",
                         "2022-11-01,100,100,100,100,1000,10,100.5"]
    assert [line[:10] for line in lines[1:]] == COMPLETE
    # Nothing is far from flat, so only the members of 24 January 2023 have minutes.
    assert names(output / "minutes") == [
        "AAA_2023-01-24.csv", "BBB_2023-01-24.csv", "EEE_2023-01-24.csv"]
    assert summary(output) == {
        "list_commit": "6dbde3d1160add8a45ce407d226929854229f8c9",
        "first_day": "2022-11-01",
        "last_day": "2023-02-09",
        "fetched_at": "2023-02-10T15:00:00+00:00",
        "steps": {
            "members": {"files": 1, "rows": 7},
            "bars": {"files": 7, "rows": 7 * len(COMPLETE)},
            "new": {"files": 3, "rows": 5},
            "minutes": {"files": 3, "rows": 9},
            "actions": {"files": 1, "rows": 0},
        },
        "asof_off": [],
        "new_companies_without_bars": ["GONE_2022-12-05", "LATER_2023-03-01"],
    }


def test_the_last_day_is_the_day_before_today_in_new_york(tmp_path):
    late = datetime(2023, 2, 10, 2, 0, tzinfo=timezone.utc)  # still 9 February in New York
    fetch(tmp_path / "us", Service(), now=late)
    assert summary(tmp_path / "us")["last_day"] == "2023-02-08"


def test_bars_are_asked_as_of_the_last_day_as_a_member_one_asof_to_a_call(tmp_path):
    service = Service()
    fetch(tmp_path / "us", service)
    assert daily_requests(service) == [
        ("AAA,BBB,EEE", None), ("BBB", "2022-11-14"), ("CCC,DDD", "2022-11-07")]
    _, spy, *_ = service.requests[1]
    assert spy == {"symbols": "SPY", "timeframe": "1Day", "start": "2016-01-01",
                   "end": "2023-02-09T23:59:59Z", "feed": "sip", "adjustment": "raw",
                   "limit": 10000}


def test_calls_are_shared_by_forty_tickers_for_bars_and_a_hundred_for_actions(tmp_path):
    service = Service(HEADER + "".join(f"T{i:03d},x,2016-01-01,\n" for i in range(101)))
    assert fetch(tmp_path / "us", service)[0] == 0
    assert [len(tickers.split(",")) for tickers, _ in daily_requests(service)] == [40, 40, 21]
    assert [len(params["symbols"].split(",")) for url, params, *_ in service.requests
            if url.endswith("corporate-actions")] == [100, 2]  # 101 tickers and SPY


def test_every_page_is_followed(tmp_path):
    fetch(tmp_path / "us", Service(page=7))
    for name in names(tmp_path / "us" / "bars"):
        assert [row["day"] for row in read(tmp_path / "us" / "bars" / name)] == COMPLETE, name


def test_a_ticker_missing_from_a_shared_call_is_asked_alone(tmp_path):
    service = Service()
    service.left_out = {"BBB"}
    fetch(tmp_path / "us", service)
    assert daily_requests(service)[:2] == [("AAA,BBB,EEE", None), ("BBB", None)]
    assert len(read(tmp_path / "us" / "bars" / "BBB_2022-12-01.csv")) == len(COMPLETE)


@pytest.mark.parametrize("missing, again", [(1, False), (2, True)])
def test_a_spell_that_lacks_days_is_asked_as_the_ticker_traded(tmp_path, missing, again):
    service = Service(HEADER + "FFF,x,2022-11-01,2022-11-29\n")
    inside = [day for day in DAYS if day < "2022-11-29"]  # twenty, so one is five percent
    # As of its last day as a member the ticker has no bar from the day it left.
    service.exists[("FFF", "2022-11-28")] = [d for d in inside if d not in inside[5 : 5 + missing]]
    fetch(tmp_path / "us", service)
    rows = read(tmp_path / "us" / "bars" / "FFF_2022-11-01.csv")
    assert len(rows) == (len(COMPLETE) if again else 20 - missing)
    assert (("FFF", "-") in daily_requests(service)) is again
    assert summary(tmp_path / "us")["asof_off"] == (["FFF_2022-11-01"] if again else [])


def test_minutes_are_fetched_for_days_with_a_far_low_or_high(tmp_path):
    service = Service()
    service.values = {
        ("AAA", "2022-11-03"): {"l": 92},  # 8% below the opening and the close
        ("AAA", "2022-11-04"): {"l": 93},  # 7% is not more than 7%
        ("AAA", "2022-11-07"): {"h": 108},
        ("AAA", "2022-11-08"): {"h": 107},
        ("AAA", "2022-11-09"): {"l": 92, "c": 98},  # far below the opening only
        ("AAA", "2022-11-10"): {"h": 108, "c": 102},  # far above the opening only
        ("AAA", "2022-11-11"): {"l": 50, "v": 0},  # no trade
    }
    fetch(tmp_path / "us", service)
    assert [day for ticker, day in minute_requests(service) if ticker == "AAA"] == [
        "2022-11-03", "2022-11-07", "2023-01-24"]


def test_days_after_the_index_count_for_sixty_trading_days(tmp_path):
    service = Service()
    after = [day for day in DAYS if day >= "2022-11-08"]  # CCC left on this day
    service.values = {("CCC", after[59]): {"l": 50}, ("CCC", after[60]): {"l": 50},
                      ("EEE", "2022-11-30"): {"l": 50}}  # the day before its spell
    fetch(tmp_path / "us", service)
    assert [key for key in minute_requests(service) if key[1] != "2023-01-24"] == [
        ("CCC", after[59])]


def test_only_the_members_of_24_january_2023_get_its_minutes(tmp_path):
    service = Service(HEADER + """AAA,x,2016-01-01,2023-01-24
BBB,x,2016-01-01,2023-01-25
CCC,x,2023-01-25,
DDD,x,2023-01-24,
""")
    fetch(tmp_path / "us", service)
    assert names(tmp_path / "us" / "minutes") == ["BBB_2023-01-24.csv", "DDD_2023-01-24.csv"]


def test_minutes_are_those_of_the_regular_session_in_new_york_time(tmp_path):
    service = Service()
    service.values = {("AAA", "2022-11-03"): {"l": 50}}  # still daylight saving time
    fetch(tmp_path / "us", service)
    for day, offset in (("2022-11-03", "-04:00"), ("2023-01-24", "-05:00")):
        asked = next(params for _, params, *_ in service.requests
                     if params.get("timeframe") == "1Min" and params["start"].startswith(day))
        assert (asked["start"], asked["end"]) == (
            f"{day}T09:30:00{offset}", f"{day}T15:59:00{offset}")
        stored = (tmp_path / "us" / "minutes" / f"AAA_{day}.csv").read_text(encoding="utf-8")
        assert stored.splitlines() == ["time,high,low,average", "09:30,101,99,100.25",
                                       "12:00,101,99,100.25", "15:59,101,99,100.25"]


def test_minutes_are_asked_as_the_bars_of_their_spell_were(tmp_path):
    service = Service()
    service.exists[("DDD", "2022-11-07")] = DAYS[40:]  # so DDD is asked as it traded
    service.values = {(ticker, day): {"l": 50} for ticker, day in (
        ("BBB", "2022-11-03"), ("BBB", "2022-12-02"), ("CCC", "2022-11-03"),
        ("DDD", "2022-11-03"))}
    fetch(tmp_path / "us", service)
    asked = minute_requests(service)
    assert asked["BBB", "2022-11-03"] == "2022-11-14"
    # A day after one spell and inside another is asked as the member's.
    assert asked["BBB", "2022-12-02"] is None
    assert asked["CCC", "2022-11-03"] == "2022-11-07"
    assert asked["DDD", "2022-11-03"] == "-"


def test_a_new_company_gets_its_first_five_days_as_of_the_spin_off(tmp_path):
    service = Service()
    fetch(tmp_path / "us", service)
    rows = read(tmp_path / "us" / "new" / "NEW_2022-12-01.csv")
    assert [row["day"] for row in rows] == [
        "2022-12-01", "2022-12-02", "2022-12-05", "2022-12-06", "2022-12-07"]
    assert [(params["symbols"], params["start"], params["asof"])
            for _, params, *_ in service.requests
            if params.get("symbols") in ("NEW", "GONE", "LATER")] == [
        ("NEW", "2022-12-01", "2022-12-01"), ("GONE", "2022-12-05", "2022-12-05")]


def test_corporate_actions_are_kept_by_type_sorted_and_without_doubles(tmp_path):
    late = {"id": "a", "symbol": "AAA", "ex_date": "2022-12-01", "rate": 0.5}
    early = {"id": "b", "symbol": "AAA", "ex_date": "2022-11-01", "rate": 0.4}
    renamed = {"id": "c", "old_symbol": "CCC", "new_symbol": "CCD", "process_date": "2022-11-09"}
    service = Service(page=1)
    service.actions = {"name_changes": [renamed], "cash_dividends": [late, early, dict(late)]}
    fetch(tmp_path / "us", service)
    stored = json.loads((tmp_path / "us" / "actions.json").read_text(encoding="utf-8"))
    assert list(stored.items()) == [("cash_dividends", [early, late]), ("name_changes", [renamed])]
    asked = next(params for url, params, *_ in service.requests if url.endswith("actions"))
    assert asked == {
        "symbols": "AAA,BBB,CCC,DDD,EEE,SPY", "start": "2016-01-01", "end": "2024-02-11",
        "limit": 1000,
        "types": "cash_dividend,forward_split,reverse_split,stock_dividend,spin_off,cash_merger,"
                 "stock_merger,stock_and_cash_merger,redemption,worthless_removal,name_change"}


def test_an_interrupted_run_goes_on_without_fetching_anything_twice(tmp_path):
    whole = Service()
    fetch(tmp_path / "whole", whole)
    for stop in range(len(whole.requests)):
        folder = tmp_path / f"stopped-{stop}"
        first = Service()
        first.intercept = lambda number, *_: KeyboardInterrupt() if number == stop else None
        with pytest.raises(KeyboardInterrupt):
            fetch(folder, first)
        assert not (folder / "fetch.json").exists()
        second = Service()
        assert fetch(folder, second)[0] == 0
        asked = first.requests[:-1] + second.requests
        assert [r[:2] for r in asked] == [r[:2] for r in whole.requests], stop
        assert contents(folder) == contents(tmp_path / "whole"), stop


def test_a_file_that_was_not_completed_leaves_nothing(tmp_path, monkeypatch):
    replace = us_history.os.replace

    def stop_at_one(part, path):
        if Path(path).name == "AAA_2016-01-01.csv":
            raise KeyboardInterrupt
        replace(part, path)

    monkeypatch.setattr(us_history.os, "replace", stop_at_one)
    with pytest.raises(KeyboardInterrupt):
        fetch(tmp_path / "us", Service())
    assert names(tmp_path / "us" / "bars") == ["SPY.csv"]


def test_a_complete_fetch_calls_nothing(tmp_path, capsys):
    fetch(tmp_path / "us", Service())
    service = Service()
    assert fetch(tmp_path / "us", service, environ={})[0] == 0
    assert service.requests == []
    assert "is complete" in capsys.readouterr().out


@pytest.mark.parametrize("left, pauses", [("6", []), ("5", [31.0])])
def test_it_waits_when_few_calls_are_left(tmp_path, left, pauses):
    service = Service()
    service.headers = {1: {"X-RateLimit-Remaining": left, "X-RateLimit-Reset": SOON}}
    assert fetch(tmp_path / "us", service) == (0, pauses)


def test_after_a_429_it_waits_and_asks_again(tmp_path, capsys):
    refused = Answer({"message": "slow down"}, status=429, headers={"X-RateLimit-Reset": SOON})
    service = Service()
    service.intercept = lambda number, *_: refused if number == 1 else None
    assert fetch(tmp_path / "once", service) == (0, [31.0])
    service = Service()
    service.intercept = lambda number, *_: refused if number else None
    assert fetch(tmp_path / "always", service) == (1, [31.0] * 5)
    assert "HTTP 429" in capsys.readouterr().err


@pytest.mark.parametrize("broken, code, pauses", [(2, 0, [2, 4]), (99, 1, [2, 4, 8, 16, 32])])
def test_a_network_error_is_tried_again_with_growing_pauses(tmp_path, capsys, broken, code,
                                                            pauses):
    service = Service()
    lost = requests.ConnectionError("lost")
    service.intercept = lambda number, *_: lost if 1 <= number <= broken else None
    assert fetch(tmp_path / "us", service) == (code, pauses)
    assert ("no answer" in capsys.readouterr().err) is bool(code)


def test_a_refusal_stops_with_a_plain_message(tmp_path, capsys):
    service = Service()
    forbidden = Answer({"message": "forbidden"}, status=403)
    service.intercept = lambda number, *_: forbidden if number == 1 else None
    assert fetch(tmp_path / "data", service) == (1, [])
    assert len(service.requests) == 2
    assert "HTTP 403 for /v2/stocks/bars forbidden" in capsys.readouterr().err
    service = Service()
    service.intercept = lambda number, *_: Answer(status=404)
    assert fetch(tmp_path / "list", service) == (1, [])
    assert "the list of members: HTTP 404" in capsys.readouterr().err


@pytest.mark.parametrize("answer, message", [
    (Answer({"bars": {"SPY": [{"t": "2022-11-01T04:00:00Z"}]}}), "a daily bar lacks a field"),
    (Answer(), "is not a JSON object"),
])
def test_an_answer_that_cannot_be_read_is_not_stored(tmp_path, capsys, answer, message):
    service = Service()
    service.intercept = lambda number, *_: answer if number == 1 else None
    assert fetch(tmp_path / "us", service)[0] == 1
    assert message in capsys.readouterr().err
    assert names(tmp_path / "us") == ["members.csv"]


def test_a_corporate_action_without_an_id_stops_the_fetch(tmp_path):
    service = Service()
    service.actions = {"cash_dividends": [{"symbol": "AAA", "ex_date": "2022-12-01"}]}
    assert fetch(tmp_path / "us", service)[0] == 1
    assert not (tmp_path / "us" / "actions.json").exists()


def test_without_bars_of_spy_nothing_is_stored_for_it(tmp_path):
    service = Service()
    service.exists[("SPY", None)] = []
    assert fetch(tmp_path / "us", service)[0] == 1
    assert names(tmp_path / "us") == ["members.csv"]


@pytest.mark.parametrize("row, message", [
    ("AAA,x,2016-01-01,soon", "line 2 of the list"),
    ("AAA,x,,", "line 2 of the list"),
    ("../x,x,2016-01-01,", "not a ticker"),
    ("AAA,x,1999-01-01,2000-01-01", "no spell since 2016"),
])
def test_a_list_that_cannot_be_read_is_not_stored(tmp_path, capsys, row, message):
    service = Service(HEADER + row + "\n")
    assert fetch(tmp_path / "us", service)[0] == 1
    assert message in capsys.readouterr().err
    assert not (tmp_path / "us").exists()
    assert len(service.requests) == 1


def test_the_keys_go_only_into_the_headers_of_the_data_address(tmp_path, capsys):
    service = Service()
    fetch(tmp_path / "us", service)
    (url, _, headers, _), *others = service.requests
    assert (url, headers) == (us_history.LIST_URL, {})
    for url, params, headers, redirects in others:
        assert url.startswith("https://data.alpaca.markets/")
        assert headers == {"APCA-API-KEY-ID": KEY, "APCA-API-SECRET-KEY": SECRET}
        assert not redirects  # a redirect would carry the keys elsewhere
        assert KEY not in url + str(params) and SECRET not in url + str(params)
    printed = capsys.readouterr()
    stored = b"".join(contents(tmp_path / "us").values()).decode()
    for text in (stored, printed.out, printed.err):
        assert KEY not in text and SECRET not in text


@pytest.mark.parametrize("instead", [
    Answer({"message": f"bad keys {KEY} {SECRET}"}, status=401),
    requests.exceptions.InvalidHeader(f"bad value {SECRET!r}"),
])
def test_no_message_repeats_a_key(tmp_path, capsys, instead):
    service = Service()
    service.intercept = lambda number, *_: instead if number else None
    assert fetch(tmp_path / "us", service)[0] == 1
    message = capsys.readouterr().err
    assert message.startswith("Stopped:")
    assert KEY not in message and SECRET not in message


@pytest.mark.parametrize("environ, named", [
    ({}, "Set APCA_API_KEY_ID and APCA_API_SECRET_KEY "),
    ({"APCA_API_KEY_ID": KEY}, "Set APCA_API_SECRET_KEY "),
    ({"APCA_API_KEY_ID": " ", "APCA_API_SECRET_KEY": SECRET}, "Set APCA_API_KEY_ID "),
])
def test_without_a_key_nothing_is_called(tmp_path, capsys, environ, named):
    service = Service()
    assert fetch(tmp_path / "us", service, environ)[0] == 2
    assert service.requests == []
    assert named in capsys.readouterr().err


@pytest.mark.parametrize("text, message", [(None, "The events file is missing"),
                                           ("day,kind\n", "line 1: the header")])
def test_a_missing_or_bad_events_file_stops_before_any_call(tmp_path, capsys, events_file, text,
                                                            message):
    if text is None:
        events_file.unlink()
    else:
        events_file.write_text(text, encoding="utf-8")
    service = Service()
    assert fetch(tmp_path / "us", service)[0] == 1
    assert service.requests == []
    assert message in capsys.readouterr().err


def test_a_good_events_file(tmp_path):
    path = tmp_path / "good.csv"
    path.write_text("""# a comment

day,kind,ticker,other,ratio,source,note
2019-03-19,spin_off,AAA,AAA,0.25,made up,"with, a comma"
2016-11-01,split,BBB,,0.5,made up,
2016-05-16,wrong_split,CCC,,,made up,
  # an indented comment
2020-03-02,ticker_change,DDD,EEE,1,made up,
2019-03-19,new_company,BRK.B,,,made up,
2018-06-15,dividend,SPY,,1.5,made up,
2023-03-09,failure,FFF,,,made up,
""", encoding="utf-8")
    events = us_events.read(path)
    assert [event.kind for event in events] == list(us_events.KINDS)
    assert events[0] == us_events.Event(
        date(2019, 3, 19), "spin_off", "AAA", "AAA", 0.25, "made up", "with, a comma")
    assert (events[2].other, events[2].ratio) == ("", None)


@pytest.mark.parametrize("line, problem", [
    ("2022-12-01,merger,AAA,,,s,", "unknown kind"),
    ("2022-13-01,failure,AAA,,,s,", "not a day"),
    ("2022-12-01,failure,,,,s,", "not a ticker"),
    ("2022-12-01,failure,a b,,,s,", "not a ticker"),
    ("2022-12-01,spin_off,AAA,,1,s,", "needs the other ticker"),
    ("2022-12-01,ticker_change,AAA,,1,s,", "needs the other ticker"),
    ("2022-12-01,split,AAA,BBB,2,s,", "has no other ticker"),
    ("2022-12-01,new_company,AAA,BBB,,s,", "has no other ticker"),
    ("2022-12-01,spin_off,AAA,BBB,,s,", "needs a ratio"),
    ("2022-12-01,split,AAA,,0,s,", "needs a ratio"),
    ("2022-12-01,ticker_change,AAA,BBB,-1,s,", "needs a ratio"),
    ("2022-12-01,dividend,AAA,,one,s,", "needs a ratio"),
    ("2022-12-01,dividend,AAA,,nan,s,", "needs a ratio"),
    ("2022-12-01,split,AAA,,inf,s,", "needs a ratio"),
    ("2022-12-01,failure,AAA,,1,s,", "has no ratio"),
    ("2022-12-01,wrong_split,AAA,,,s", "6 fields"),
])
def test_an_events_line_that_cannot_be_true_is_named(tmp_path, line, problem):
    path = tmp_path / "bad.csv"
    path.write_text(f"# c\nday,kind,ticker,other,ratio,source,note\n{line}\n", encoding="utf-8")
    with pytest.raises(us_events.EventsError, match=f"line 3: .*{problem}"):
        us_events.read(path)


@pytest.mark.parametrize("text, problem", [("# only a comment\n", "is missing"),
                                           ("2022-12-01,failure,AAA,,,s,\n", "line 1: the header")])
def test_an_events_file_needs_its_header(tmp_path, text, problem):
    path = tmp_path / "bad.csv"
    path.write_text(text, encoding="utf-8")
    with pytest.raises(us_events.EventsError, match=problem):
        us_events.read(path)
