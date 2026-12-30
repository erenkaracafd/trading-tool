"""Spin-offs, new tickers and failures of S&P 500 members (issue #256). No network."""

import csv
from datetime import date
from pathlib import Path

import pytest

PATH = Path(__file__).resolve().parents[1] / "trade_tool" / "market_data" / "us_events.csv"
HEADER = ["day", "kind", "ticker", "other", "ratio", "source", "note"]
# For each kind: whether "other" and "ratio" are filled.
KINDS = {
    "spin_off": (True, True),
    "split": (False, True),
    "wrong_split": (False, False),
    "ticker_change": (True, True),
    "new_company": (False, False),
    "dividend": (False, True),
    "failure": (False, False),
}


def read() -> tuple[list[str], list[list[str]]]:
    lines = PATH.read_text(encoding="utf-8").splitlines()
    comments = [line for line in lines if line.startswith("#")]
    assert lines[:len(comments)] == comments
    return comments, list(csv.reader(lines[len(comments):]))


def rows() -> list[dict[str, str]]:
    return [dict(zip(HEADER, row)) for row in read()[1][1:]]


def test_the_file_is_comments_a_header_and_rows_of_seven_fields():
    comments, table = read()
    assert 2 <= len(comments) <= 3
    assert table[0] == HEADER
    assert all(len(row) == len(HEADER) for row in table[1:])


def test_every_row_has_a_known_kind_a_ticker_and_a_weekday():
    for row in rows():
        assert row["kind"] in KINDS, row
        assert row["ticker"], row
        assert date.fromisoformat(row["day"]).weekday() < 5, row


def test_the_rows_are_sorted_and_none_stands_twice():
    table = rows()
    order = [(row["day"], row["ticker"]) for row in table]
    assert order == sorted(order)
    keys = [(row["day"], row["kind"], row["ticker"], row["other"]) for row in table]
    assert len(keys) == len(set(keys))


def test_other_and_ratio_stand_exactly_where_the_kind_asks_for_them():
    for row in rows():
        wants_other, wants_ratio = KINDS[row["kind"]]
        assert bool(row["other"]) == wants_other, row
        assert bool(row["ratio"]) == wants_ratio, row
        if wants_ratio:
            assert float(row["ratio"]) > 0, row


def test_every_source_is_an_https_address():
    for row in rows():
        assert row["source"].startswith("https://"), row


@pytest.mark.parametrize("day, kind, ticker, other, ratio", [
    ("2020-03-02", "ticker_change", "IR", "TT", "1"),
    ("2021-11-04", "spin_off", "IBM", "KD", "0.2"),
    ("2022-04-11", "spin_off", "T", "WBD", "0.241917"),
    ("2023-03-10", "failure", "SIVB", "", ""),
    ("2024-04-01", "spin_off", "MMM", "SOLV", "0.25"),
])
def test_an_event_that_anyone_can_look_up(day, kind, ticker, other, ratio):
    found = [row["ratio"] for row in rows()
             if (row["day"], row["kind"], row["ticker"], row["other"]) == (day, kind, ticker, other)]
    assert found == [ratio]
