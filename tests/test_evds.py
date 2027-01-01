"""BIST 100 and the dollar rate from the central bank (issue #277). No test reaches the network."""

from __future__ import annotations

import traceback
from datetime import date, datetime, timedelta

import pytest
import requests

from trade_tool.market_data.evds import daily_series
from trade_tool.market_data.provider import (
    AuthenticationError,
    InstrumentNotFoundError,
    InvalidResponseError,
    NetworkError,
    ProviderUnavailableError,
    RateLimitError,
)
from trade_tool.panel.turkey import turkey

KEY = "made-up-key-123"
CODES = ("TP.MK.F.BILESIK", "TP.MK.G.BILESIK", "TP.DK.USD.A.YTL")
FIRST, LAST = date(2026, 12, 1), date(2026, 12, 31)


class Answer:
    def __init__(self, payload=None, status=200):
        self.payload, self.status_code = payload, status

    def json(self):
        if isinstance(self.payload, str):  # stands for a body that is no JSON
            raise requests.exceptions.JSONDecodeError("Expecting value", self.payload, 0)
        return self.payload


def asked(url):
    """The codes and the two days that an address asks for."""
    parts = dict(part.split("=") for part in url.rsplit("/", 1)[1].split("&"))
    days = [datetime.strptime(parts[name], "%d-%m-%Y").date() for name in ("startDate", "endDate")]
    return parts["series"].split("-"), *days


class Bank:
    """A made-up service.  *rows* is the values of each day, in the order of the codes."""

    def __init__(self, rows):
        self.rows, self.calls = rows, []

    def get(self, url, **sent):
        self.calls.append((url, sent))
        codes, first, last = asked(url)
        items = [
            {"Tarih": f"{day:%d-%m-%Y}",
             **{code.replace(".", "_"): value for code, value in zip(codes, values)}}
            for day, values in self.rows.items() if first <= day <= last
        ]
        return Answer({"totalCount": len(items), "items": items})


class Fixed:
    """A session that gives the same answer, or raises it."""

    def __init__(self, answer):
        self.answer = answer

    def get(self, url, **sent):
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


# -- the request -------------------------------------------------------------------


def test_the_address_and_the_header():
    bank = Bank({date(2026, 12, 28): ["1.5", "2.5", "3.5"]})

    daily_series(KEY, CODES, FIRST, LAST, session=bank)

    [(url, sent)] = bank.calls
    assert url == (
        "https://evds3.tcmb.gov.tr/igmevdsms-dis/"
        "series=TP.MK.F.BILESIK-TP.MK.G.BILESIK-TP.DK.USD.A.YTL"
        "&startDate=01-12-2026&endDate=31-12-2026&type=json"
    )
    assert requests.Request("GET", url).prepare().url == url  # requests leaves it as it is
    assert sent == {"headers": {"key": KEY}, "timeout": 10.0, "allow_redirects": False}


def test_a_long_range_is_asked_for_in_pieces_without_a_gap_or_a_day_twice():
    days = [date(2021, 1, 1) + timedelta(days=number) for number in range(2000)]
    bank = Bank({day: [number] for number, day in enumerate(days)})

    series = daily_series(KEY, ["TP.A"], days[0], days[-1], session=bank)

    pieces = [asked(url)[1:] for url, _ in bank.calls]
    assert [(end - start).days + 1 for start, end in pieces] == [900, 900, 200]
    assert (pieces[0][0], pieces[-1][1]) == (days[0], days[-1])
    assert [start for start, _ in pieces[1:]] == [end + timedelta(days=1) for _, end in pieces[:-1]]
    assert list(series["TP.A"]) == days


@pytest.mark.parametrize("key, codes, first, last", [
    ("", CODES, FIRST, LAST),
    ("  ", CODES, FIRST, LAST),
    ("made-up\n", CODES, FIRST, LAST),
    ("made\u200bup", CODES, FIRST, LAST),  # copied with an invisible space
    (KEY, [], FIRST, LAST),
    (KEY, ["TP.A&type=xml"], FIRST, LAST),
    (KEY, ["TP.A", "tp.b"], FIRST, LAST),
    (KEY, ["TP.A/.."], FIRST, LAST),
    (KEY, CODES, LAST, FIRST),
], ids=["no-key", "blank-key", "newline", "invisible", "no-code", "ampersand", "lower-case",
        "slash", "backwards"])
def test_bad_arguments_are_refused_before_anything_is_asked(key, codes, first, last):
    bank = Bank({})

    with pytest.raises(ValueError):
        daily_series(key, codes, first, last, session=bank)

    assert bank.calls == []


# -- the answer --------------------------------------------------------------------


def test_values_as_text_or_numbers_oldest_first_and_days_without_one_left_out():
    items = [
        {"Tarih": "30-12-2026", "TP_A": "3.5", "UNIXTIME": {"$numberLong": "0"}},
        {"Tarih": "28-12-2026", "TP_A": 1},
        {"Tarih": "29-12-2026", "TP_A": None},
    ]

    series = daily_series(KEY, ["TP.A"], FIRST, LAST, session=Fixed(Answer({"items": items})))

    assert list(series["TP.A"].items()) == [(date(2026, 12, 28), 1.0), (date(2026, 12, 30), 3.5)]


def test_a_code_without_any_value_is_not_found():
    bank = Bank({date(2026, 12, 28): ["1", None]})

    with pytest.raises(InstrumentNotFoundError, match="TP.B"):
        daily_series(KEY, ["TP.A", "TP.B"], FIRST, LAST, session=bank)


@pytest.mark.parametrize("answer, expected", [
    (Answer(status=401), AuthenticationError),
    (Answer(status=403), AuthenticationError),
    (Answer(status=429), RateLimitError),
    (Answer(status=500), ProviderUnavailableError),
    (Answer(status=302), ProviderUnavailableError),
    (requests.ConnectionError(f"refused, header key: {KEY}"), NetworkError),
    (Answer(f"<html>{KEY}</html>"), InvalidResponseError),
    (Answer({"items": []}), InstrumentNotFoundError),
], ids=["401", "403", "429", "500", "redirect", "no-connection", "not-json", "no-value"])
def test_each_failure_is_an_error_of_the_data_layer_without_the_key(answer, expected):
    with pytest.raises(expected) as caught:
        daily_series(KEY, CODES, FIRST, LAST, session=Fixed(answer))

    assert KEY not in "".join(traceback.format_exception(caught.value))
    assert KEY not in repr(caught.value)


@pytest.mark.parametrize("payload, missing", [
    (["secret"], "items"),
    ({"totalCount": 0}, "items"),
    ({"items": ["secret"]}, "entry of 'items'"),
    ({"items": [{"TP_A": "1"}]}, "Tarih"),
    ({"items": [{"Tarih": "2026-12-28", "TP_A": "1"}]}, "Tarih"),
    ({"items": [{"Tarih": "28-12-2026", "TP.A": "1"}]}, "TP_A"),
    ({"items": [{"Tarih": "28-12-2026", "TP_A": "secret"}]}, "TP_A"),
    ({"items": [{"Tarih": "28-12-2026", "TP_A": "nan"}]}, "TP_A"),
    ({"items": [{"Tarih": "28-12-2026", "TP_A": True}]}, "TP_A"),
], ids=["a-list", "no-items", "entry", "no-day", "other-day", "no-field", "words", "nan", "true"])
def test_another_form_of_the_answer_names_what_is_missing_and_quotes_nothing(payload, missing):
    with pytest.raises(InvalidResponseError, match=missing) as caught:
        daily_series(KEY, ["TP.A"], FIRST, LAST, session=Fixed(Answer(payload)))

    assert "secret" not in "".join(traceback.format_exception(caught.value))


# -- the panel's series ------------------------------------------------------------


@pytest.mark.parametrize("last, days", [
    (date(2027, 1, 5), 8),  # over the new year
    (date(2026, 12, 31), 6),  # a past range, whose last day has its own rate, dated 4 January
], ids=["over-the-new-year", "a-past-range"])
def test_the_rate_stands_at_the_day_of_its_announcement(last, days):
    # The bank's own example: the rate dated 2027-01-04 was announced on 2026-12-31.
    dated = [date(2026, 12, day) for day in (24, 25, 28, 29, 30, 31)]
    dated += [date(2027, 1, day) for day in (4, 5, 6)]
    rows = {day: [100 + number, 200 + number, 41 + number] for number, day in enumerate(dated)}
    rows[date(2026, 12, 26)] = [None, None, None]  # a weekend day stands empty in the answer
    bank = Bank(dict(sorted(rows.items())))

    index, total, dollar = turkey(KEY, date(2026, 12, 26), last, session=bank)

    # Friday the 25th has the rate dated Monday, the last day of the year the one of 4 January.
    # Nothing later than the last day of the range stays, neither a close nor a rate.
    assert list(dollar.items()) == list(zip(dated, range(42, 50)))[:days]
    assert list(index.items()) == list(zip(dated, range(100, 109)))[:days]
    assert list(total.items()) == list(zip(dated, range(200, 209)))[:days]
    [(url, _)] = bank.calls  # all three in one request, 15 days more on both sides
    assert asked(url) == (list(CODES), date(2026, 12, 11), last + timedelta(days=15))
