"""The trading calendar of Borsa Istanbul (issue #203). No network."""

import csv
from datetime import date, datetime
from pathlib import Path

import pytest

from trade_tool.market_data import calendar as exchange
from trade_tool.market_data.calendar import CalendarError, day_kind, read_calendar


REAL = Path(exchange.__file__).parent / "calendars" / "xist.csv"


def lines() -> list[str]:
    return REAL.read_text(encoding="utf-8").splitlines()


def copy(tmp_path, rows: list[str]):
    path = tmp_path / "xist.csv"
    path.write_text("\n".join(rows) + "\n", encoding="utf-8")
    return path


def without(*days: str) -> list[str]:
    kept = [line for line in lines() if not line.startswith(days)]
    assert len(kept) == len(lines()) - len(days)
    return kept


@pytest.mark.parametrize("day, kind", [
    (date(2024, 3, 4), "full"),     # an ordinary Monday
    (date(2024, 3, 2), "closed"),   # a Saturday
    (date(2024, 4, 23), "closed"),  # a national holiday
    (date(2024, 4, 9), "half"),     # the eve of a religious feast
    (date(2024, 4, 10), "closed"),  # the feast
    (date(2016, 7, 15), "full"),    # not yet a holiday
    (date(2023, 2, 8), "closed"),   # trading stopped, the trades cancelled
    (date(2027, 5, 19), "closed"),  # a feast and a national holiday on one day
    (date(2012, 3, 5), "unknown"),  # before the file
    (date(2028, 3, 6), "unknown"),  # after it
    (date(2028, 3, 4), "closed"),   # a weekend is closed in any year
])
def test_the_kind_of_a_day_in_istanbul(day, kind):
    assert day_kind("XIST", day) == kind


def test_a_venue_without_a_calendar_is_unknown_also_at_weekends():
    assert day_kind("BINANCE", date(2024, 3, 2)) == "unknown"  # it trades then
    assert day_kind("XNAS", date(2024, 3, 4)) == "unknown"


def test_a_moment_is_not_taken_for_a_day():
    with pytest.raises(TypeError):
        day_kind("XIST", datetime(2024, 4, 23))  # it would find no row and say "full"
    with pytest.raises(TypeError):
        day_kind("XIST", "2024-04-23")


def test_the_file_covers_2013_to_2027_with_a_source_and_an_address_for_every_day():
    assert {day.year for day in read_calendar(REAL)} == set(range(2013, 2028))
    rows = csv.DictReader(line for line in lines() if not line.startswith("#"))
    assert all("https://" in row["source"] for row in rows)
    assert any(line.startswith("# Looked up on ") for line in lines())


def test_windows_line_ends_read_the_same(tmp_path):
    path = tmp_path / "xist.csv"
    path.write_bytes("\r\n".join(lines()).encode("utf-8") + b"\r\n")

    assert read_calendar(path) == read_calendar(REAL)


@pytest.mark.parametrize("day, new_row, message", [
    ("date,", "date,kind,name", "the first row must be"),
    ("2024-04-23", "2024-04-23,closed,Holiday", "expected 4 columns"),
    ("2024-04-23", "2024-04-31,closed,Holiday,Source", "range"),
    ("2024-04-23", "20240423,closed,Holiday,Source", "is not a date like"),
    ("2024-04-23", "2024-04-27,closed,Holiday,Source", "is a weekend"),
    ("2024-04-23", "2024-05-01,closed,Holiday,Source", "is there twice"),
    ("2024-04-23", "2024-04-23,open,Holiday,Source", "unknown kind"),
    ("2024-04-23", "2024-04-23,closed, ,Source", "a name and a source"),
    ("2024-04-23", "2024-04-23,closed,Holiday, ", "a name and a source"),
])
def test_a_broken_row_is_refused_with_its_line(tmp_path, day, new_row, message):
    rows = lines()
    number = next(i for i, line in enumerate(rows) if line.startswith(day))
    rows[number] = new_row

    with pytest.raises(CalendarError, match=message) as refused:
        read_calendar(copy(tmp_path, rows))

    if day != "date,":  # the header is named, not numbered
        # a second row of one day is found where it comes again
        assert f"line {number + 1 + (message == 'is there twice')}:" in str(refused.value)


@pytest.mark.parametrize("day", [
    "2024-01-01", "2024-04-23", "2024-05-01", "2023-05-19", "2024-07-15", "2024-08-30",
    "2024-10-28", "2024-10-29",
])
def test_a_year_without_one_of_its_fixed_holidays_is_refused(tmp_path, day):
    with pytest.raises(CalendarError, match=f"{day[:4]} is not complete, missing {day}"):
        read_calendar(copy(tmp_path, without(day)))


@pytest.mark.parametrize("days, feast", [
    (("2024-04-10", "2024-04-11", "2024-04-12"), "Ramadan Feast"),  # its eve stays
    (("2024-06-17", "2024-06-18", "2024-06-19"), "Eid Al-Adha"),
])
def test_a_year_without_a_religious_feast_is_refused(tmp_path, days, feast):
    with pytest.raises(CalendarError, match=f"2024 is not complete, missing {feast}"):
        read_calendar(copy(tmp_path, without(*days)))


def test_a_year_that_is_only_begun_is_refused(tmp_path):
    rows = lines() + ["2029-01-01,closed,New Year's Day,Source"]

    with pytest.raises(CalendarError, match="2029 is not complete"):
        read_calendar(copy(tmp_path, rows))


def test_a_file_with_only_comments_is_refused(tmp_path):
    with pytest.raises(CalendarError, match="the first row must be"):
        read_calendar(copy(tmp_path, ["# nothing yet"]))


@pytest.mark.parametrize("content", [None, b"date,kind,name,source\n\xff\n"],
                         ids=["no file", "not utf-8"])
def test_a_file_that_cannot_be_read_is_refused(tmp_path, content):
    path = tmp_path / "xist.csv"
    if content is not None:
        path.write_bytes(content)

    with pytest.raises(CalendarError, match="cannot be read"):
        read_calendar(path)
