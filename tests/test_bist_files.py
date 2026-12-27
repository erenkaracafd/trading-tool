"""The reader and the check of the official price files, on made-up rows with made-up codes."""

from __future__ import annotations

import csv
import hashlib
import json
import os
import zipfile
from datetime import date, timedelta
from pathlib import Path

import pytest

from trade_tool.market_data import bist_files

# The fields that are read and one that is not, in the order of neither form: they are found by name.
OLD_NAMES = ["SEANS NO", "TARIH", "PAZAR", "PAY KODU", "SERI KODU", "MIN FIYAT", "MAX FIYAT",
             "ONCEKI KAPANIS FIYAT", "KAPANIS FIYAT", "AOF", "ISLEM HACMI", "ISLEM MIKTARI", "BAZ FIYAT",
             "BSIT100 ENDEKS", "ACILIS SEANSI FIYAT"]
NEW_NAMES = ["TARIH", "ISLEM  KODU", "BULTEN ADI", "ENSTRUMAN TIPI", "BIST 100 ENDEKS", "BIST 30 ENDEKS",
             "OZSERMAYE HALI", "ONCEKI KAPANIS FIYATI", "ACILIS FIYATI", "ACILIS SEANSI FIYATI", "EN DUSUK FIYAT",
             "EN YUKSEK FIYAT", "KAPANIS FIYATI", "A.O.F", "TOPLAM ISLEM HACMI", "TOPLAM ISLEM ADEDI"]
BAD = "an unknown date, code, flag or number"


def old_row(day, session=1, code="AAAA", series="E", low="10", high="11", close="10.5", previous="10",
            wap="10.4", value="1040", volume="100", base="10", member="E", opening="10.2"):
    return {"TARIH": day, "SEANS NO": str(session), "PAZAR": "N", "PAY KODU": code, "SERI KODU": series,
            "MIN FIYAT": low, "MAX FIYAT": high, "ONCEKI KAPANIS FIYAT": previous, "KAPANIS FIYAT": close,
            "AOF": wap, "ISLEM HACMI": value, "ISLEM MIKTARI": volume, "BAZ FIYAT": base,
            "BSIT100 ENDEKS": member, "ACILIS SEANSI FIYAT": opening}


def untraded(day, session, code="AAAA", member="E"):
    return old_row(day, session, code, low="0", high="0", close="0", wap="0", value="0", volume="0", opening="0",
                   member=member)


def new_row(day, code="AAAA", kind="MSPOTEQT", member100="1", member30="0", ex="", previous="10", opening="10.2",
            low="10", high="11", close="10.5", wap="10.4", value="1040", volume="100", suffix=".E", session="10.3"):
    return {"TARIH": day, "ISLEM  KODU": code + suffix, "BULTEN ADI": "MADE UP", "ENSTRUMAN TIPI": kind,
            "BIST 100 ENDEKS": member100, "BIST 30 ENDEKS": member30, "OZSERMAYE HALI": ex,
            "ONCEKI KAPANIS FIYATI": previous, "ACILIS FIYATI": opening, "ACILIS SEANSI FIYATI": session,
            "EN DUSUK FIYAT": low, "EN YUKSEK FIYAT": high, "KAPANIS FIYATI": close, "A.O.F": wap,
            "TOPLAM ISLEM HACMI": value, "TOPLAM ISLEM ADEDI": volume}


def text(names, rows):
    lines = [";".join(names), ";".join(f"EN {name}" for name in names)]
    lines += [";".join(row[name] for name in names) for row in rows]
    return ("\n".join(lines) + "\n").encode("utf-8")


def month_file(tmp_path, month, rows, names=NEW_NAMES, suffix=""):
    folder = tmp_path / "source"
    folder.mkdir(exist_ok=True)
    path = folder / f"PP_GUNSONUFIYATHACIM.M.{month}{suffix}.csv"
    path.write_bytes(text(names, rows))
    return path


def zipped(tmp_path, month, members):
    folder = tmp_path / "source"
    folder.mkdir(exist_ok=True)
    with zipfile.ZipFile(folder / f"PP_GUNSONUFIYATHACIM.M.{month}.zip", "w") as archive:
        for name, content in members.items():
            archive.writestr(name, content)


def run(tmp_path, out="out"):
    return bist_files.main(["--source", str(tmp_path / "source")], directory=tmp_path / out)


def share(tmp_path, code, out="out"):
    with open(tmp_path / out / f"{code}.csv", newline="", encoding="ascii") as stream:
        return list(csv.DictReader(stream))


def checked(tmp_path, out="out"):
    return json.loads((tmp_path / out / "check.json").read_text(encoding="ascii"))


def weekdays(first, count):
    days, day = [], first
    while len(days) < count:
        if day.weekday() < 5:
            days.append(day.isoformat())
        day += timedelta(days=1)
    return days


def test_old_form_sessions_become_one_row(tmp_path):
    month_file(tmp_path, "201501", [  # a month with decimal commas
        old_row("02.01.2015", 1, low="9,5", high="10,5", close="10,0", wap="10,1", value="1000,5",
                volume="100", base="9,9", member="H", opening="10,2"),
        old_row("02.01.2015", 2, low="9,8", high="11,5", close="11,0", wap="10,9", value="2000",
                volume="200", base="10,1", member="E", opening="10,4"),
        old_row("02.01.2015", 1, series="V", code="AAAAW"),  # not the ordinary share
        untraded("05.01.2015", 1, member="H"),
        old_row("05.01.2015", 2, low="8", high="9", close="8.5", wap="8.2", member="H"),
        old_row("06.01.2015", 1, close="8.6", wap="8.3", base="8.7", member="H"),
        untraded("06.01.2015", 2, member="H"),
        old_row("07.01.2015", 2, member="H"),  # a day with one session
        untraded("08.01.2015", 1), untraded("08.01.2015", 2),  # no trade: no row
    ], OLD_NAMES)
    assert run(tmp_path) == 0
    report = checked(tmp_path)
    assert report["years"]["2015"]["bist100_members"] == [0, 1]  # a member by either session of 2 January
    assert report["days_with_volume_and_no_price"] == 0  # a day without trades is not one of them
    rows = share(tmp_path, "AAAA")
    assert [row["day"] for row in rows] == ["2015-01-02", "2015-01-05", "2015-01-06", "2015-01-07"]
    assert rows[0] == {
        "day": "2015-01-02", "open": "10.2", "high": "11.5", "low": "9.5", "close": "11.0", "volume": "300",
        "value": "3000.5", "bist100": "1", "bist30": "", "ex_codes": "", "base": "9.9", "wap": "10.9",
        "open_marked": "0",
    }
    assert rows[1] | {"low": "8.0", "close": "8.5", "open": "8.2", "open_marked": "1"} == rows[1]
    assert rows[2] | {"close": "8.6", "wap": "8.3", "volume": "100", "base": "8.7"} == rows[2]  # the file's base
    assert rows[3]["bist100"] == "0"
    assert not (tmp_path / "out" / "AAAAW.csv").exists()


def test_volume_without_a_price_counts_but_gives_no_price(tmp_path):
    month_file(tmp_path, "201501", [
        old_row("02.01.2015", 1, low="0", high="0", close="0", wap="0", opening="0", value="10", volume="5"),
        old_row("02.01.2015", 2, low="9", high="11", close="10", wap="10", value="1000", volume="100"),
        old_row("02.01.2015", 1, code="BBBB", low="0", high="0", close="0", wap="0", opening="0"),
    ], OLD_NAMES)
    assert run(tmp_path) == 0
    assert share(tmp_path, "AAAA")[0] | {"volume": "105", "value": "1010.0", "low": "9.0", "open": "10.0",
                                         "open_marked": "1"} == share(tmp_path, "AAAA")[0]
    assert not (tmp_path / "out" / "BBBB.csv").exists()
    assert checked(tmp_path)["days_with_volume_and_no_price"] == 1


def test_the_opening_price_and_its_replacement_in_both_forms(tmp_path):
    zipped(tmp_path, "201511", {
        "BISTECH_Oncesi_PP_GUNSONUFIYATHACIM.M.201511.csv": text(
            OLD_NAMES, [old_row("02.11.2015", 1, code="BBBB", opening="0", wap="10.3", member="H")]),
        "PP_GUNSONUFIYATHACIM.M.201511.csv": text(NEW_NAMES, [new_row("2015-11-30", opening="0", wap="10.4")])})
    month_file(tmp_path, "201512", [new_row("2015-12-01", opening="10.1", session="0"),  # the first price counts
                                    new_row("2015-12-02", opening="", wap="10.2")])
    assert run(tmp_path) == 0
    assert [(row["open"], row["open_marked"]) for row in share(tmp_path, "AAAA")] == [
        ("10.4", "1"), ("10.1", "0"), ("10.2", "1")]
    assert [(row["open"], row["open_marked"]) for row in share(tmp_path, "BBBB")] == [("10.3", "1")]
    year = checked(tmp_path)["years"]["2015"]
    assert (year["marked_openings"], year["marked_openings_bist100"]) == (3, 2)


def test_the_form_changes_inside_one_month_and_each_form_has_its_base(tmp_path):
    old = [old_row("27.11.2015", 1, base="9.5"), old_row("27.11.2015", 2, base="9.7"),
           old_row("27.11.2015", 1, code="BBBB", close="20")]
    new = [new_row("2015-11-30", previous="10.5", member30="1", ex="00"),  # the last close: no base; 00: no code
           new_row("2015-11-30", code="BBBB", previous="18", ex="03&06"),  # adjusted: a base
           new_row("2015-11-30", code="CCCC", previous=""),  # new on the exchange
           new_row("2015-11-30", code="DDDD", kind="MSPOTECW", suffix=".V") | {"BULTEN ADI": "MSPOTEQT"}]  # no share
    zipped(tmp_path, "201511", {"BISTECH_Oncesi_PP_GUNSONUFIYATHACIM.M.201511.csv": text(OLD_NAMES, old),
                                "PP_GUNSONUFIYATHACIM.M.201511.csv": text(NEW_NAMES, new)})
    assert run(tmp_path) == 0
    columns = ("day", "bist30", "ex_codes", "base")
    assert [tuple(row[c] for c in columns) for row in share(tmp_path, "AAAA")] == [
        ("2015-11-27", "", "", "9.5"), ("2015-11-30", "1", "", "")]
    assert tuple(share(tmp_path, "BBBB")[1][c] for c in columns) == ("2015-11-30", "0", "03&06", "18.0")
    assert share(tmp_path, "CCCC")[0]["base"] == ""
    assert not (tmp_path / "out" / "DDDD.csv").exists()


def test_a_renamed_code_is_joined_and_only_then(tmp_path):
    days = weekdays(date(2015, 12, 1), 14)
    rows = [new_row(day, code="FILL", close="100", previous="100") for day in days]

    def trade(code, numbers, close, previous="1"):
        rows.extend(new_row(days[n], code=code, close=close, previous=previous if i == 0 else close)
                    for i, n in enumerate(numbers))

    trade("AAAA", [0, 1], "4")
    trade("AAAA", [2], "5")  # its last close counts
    trade("BBBB", [8, 9], "5", previous="5")  # six trading days later: joined
    trade("CCCC", [0, 1, 2], "7")
    trade("DDDD", [9, 10], "7", previous="7")  # seven trading days later: not joined
    trade("EEEE", [0, 1, 2], "8")
    trade("FFFF", [3, 4], "8.1", previous="8.1")  # another price
    trade("GGGG", [0, 1, 2, 12], "9")  # trades again
    trade("HHHH", [3, 4], "9", previous="9")
    trade("IIII", [0, 1, 2], "3")
    trade("JJJJ", [0, 1, 2], "3")
    trade("KKKK", [3, 4], "3", previous="3")  # two candidates
    trade("LLLL", [0, 1], "2")
    trade("MMMM", [2, 3], "2.5", previous="2")
    trade("NNNN", [4, 5], "2.5", previous="2.5")  # a chain
    month_file(tmp_path, "201512", rows[::-1])  # the rows of a month are in no order
    assert run(tmp_path) == 0

    assert [row["day"] for row in share(tmp_path, "BBBB")] == [days[n] for n in (0, 1, 2, 8, 9)]
    assert len(share(tmp_path, "NNNN")) == 6
    assert {path.stem for path in (tmp_path / "out").glob("*.csv")} == {
        "FILL", "BBBB", "CCCC", "DDDD", "EEEE", "FFFF", "GGGG", "HHHH", "IIII", "JJJJ", "KKKK", "NNNN"}
    report = checked(tmp_path)
    assert [(j["old"], j["new"], j["kind"], j["trading_days"]) for j in report["joins"]] == [
        ("LLLL", "MMMM", "previous close", 1), ("MMMM", "NNNN", "previous close", 1),
        ("AAAA", "BBBB", "previous close", 6)]
    assert report["years"]["2015"]["joins"] == 3


def test_without_a_previous_close_the_next_day_and_the_price_limit_tell_a_rename(tmp_path):
    days = weekdays(date(2015, 12, 1), 6)
    rows = [new_row(day, code="FILL", close="100", previous="100") for day in days]

    def trade(code, numbers, price, previous=""):
        rows.extend(new_row(days[n], code=code, opening=price, low=price, high=price, close=price, wap=price,
                            previous=previous if i == 0 else price) for i, n in enumerate(numbers))

    trade("AAAA", [0, 1], "5")
    rows.append(new_row(days[2], code="BBBB", previous="", opening="5.9", low="5.9", high="6.2", close="6.2",
                        wap="6"))  # the next day, opening 18% above and closing 24% above: joined by the opening
    trade("CCCC", [0, 1], "10")
    trade("DDDD", [3, 4], "10")  # a day later
    trade("EEEE", [0, 1], "20")
    trade("FFFF", [2, 3], "24.2")  # 21% above: beyond the limit
    trade("GGGG", [0, 1], "40")
    trade("HHHH", [0, 1], "41")
    trade("IIII", [2, 3], "40.5")  # two old codes fit
    trade("JJJJ", [0, 1], "80")
    trade("KKKK", [2, 3], "80")
    trade("LLLL", [2, 3], "81")  # two new codes fit one old code
    trade("MMMM", [0, 1], "160")
    trade("NNNN", [2, 3], "160", previous="150")  # it has a previous close, another one
    trade("OOOO", [0, 1], "320")
    trade("PPPP", [2, 3], "320", previous="320")  # joined by its previous close,
    trade("QQQQ", [2, 3], "330")  # so the old code is taken
    month_file(tmp_path, "201512", rows)
    assert run(tmp_path) == 0
    assert [(j["old"], j["new"], j["kind"]) for j in checked(tmp_path)["joins"]] == [
        ("AAAA", "BBBB", "next day"), ("OOOO", "PPPP", "previous close")]


def test_a_renamed_code_of_the_old_form_is_joined_by_its_previous_close_only(tmp_path):
    month_file(tmp_path, "201501", [
        old_row("02.01.2015", 2, close="5"),
        old_row("05.01.2015", 1, code="BBBB", previous="5"),  # the first session tells the old name
        old_row("05.01.2015", 2, code="BBBB", previous="9"),
        old_row("02.01.2015", 2, code="CCCC", close="50"),
        old_row("05.01.2015", 1, code="DDDD", previous="0", opening="50", close="50", low="50", high="50"),  # new
    ], OLD_NAMES)
    assert run(tmp_path) == 0
    assert [row["day"] for row in share(tmp_path, "BBBB")] == ["2015-01-02", "2015-01-05"]
    assert [(j["old"], j["new"]) for j in checked(tmp_path)["joins"]] == [("AAAA", "BBBB")]


def test_a_code_that_comes_back_after_a_long_gap_is_reported(tmp_path, monkeypatch):
    monkeypatch.setattr(bist_files, "RETURN_DAYS", 3)
    days = weekdays(date(2015, 12, 1), 10)
    rows = [new_row(day, code="FILL") for day in days]
    rows += [new_row(days[n], code="AAAA") for n in (0, 4)]  # four trading days apart
    rows += [new_row(days[n], code="BBBB") for n in (0, 3)]  # three: not more than the limit
    month_file(tmp_path, "201512", rows)
    assert run(tmp_path) == 0
    assert checked(tmp_path)["returns"] == [
        {"code": "AAAA", "last_day": days[0], "first_day": days[4], "trading_days": 4}]


@pytest.mark.parametrize("row, why", [
    ({"KAPANIS FIYATI": "SECRET-777"}, BAD),
    ({"TOPLAM ISLEM ADEDI": "100.5"}, BAD),
    ({"EN DUSUK FIYAT": "-1"}, BAD),
    ({"TARIH": "SECRET-777"}, BAD),
    ({"TARIH": "2016-01-04"}, BAD),  # not of the month of the file
    ({"ISLEM  KODU": "secret.E"}, BAD),
    ({"OZSERMAYE HALI": "SECRET-777"}, BAD),
    ({"BIST 100 ENDEKS": "SECRET-777"}, BAD),
    ({"BULTEN ADI": "SECRET;777"}, "17 fields, not 16"),
])
def test_a_wrong_line_stops_the_command_without_its_content(tmp_path, capsys, row, why):
    month_file(tmp_path, "201512", [new_row("2015-12-01"), new_row("2015-12-02") | row])
    assert run(tmp_path) == 1
    error = capsys.readouterr().err
    assert f"PP_GUNSONUFIYATHACIM.M.201512.csv, line 4: {why}" in error
    assert "SECRET" not in error.upper()
    assert not (tmp_path / "out").exists()


@pytest.mark.parametrize("row, why", [
    (old_row("02.12.2015", 1, member="X"), BAD),
    (old_row("02.12.2015", 3), BAD),
    (old_row("02.12.2015", 1, code="../AA"), BAD),  # the code names a file of the result
    (old_row("01.12.2015", 1), "a second row for this share, day and session"),
])
def test_a_wrong_line_of_the_old_form(tmp_path, capsys, row, why):
    month_file(tmp_path, "201512", [old_row("01.12.2015", 1), row], OLD_NAMES)
    assert run(tmp_path) == 1
    assert f"line 4: {why}" in capsys.readouterr().err


def test_a_share_twice_on_one_day_stops(tmp_path, capsys):
    month_file(tmp_path, "201512", [new_row("2015-12-01"), new_row("2015-12-02"), new_row("2015-12-01")])
    assert run(tmp_path) == 1
    assert "AAAA: two rows for 2015-12-01" in capsys.readouterr().err


def test_a_header_that_lacks_a_field_or_the_english_line_stops(tmp_path, capsys):
    path = month_file(tmp_path, "201512", [new_row("2015-12-01")])
    path.write_bytes(path.read_bytes().replace(b";KAPANIS FIYATI;", b";KAPANIS;", 1))
    assert run(tmp_path) == 1
    assert "line 1: the header lacks KAPANIS FIYATI" in capsys.readouterr().err
    content = text(NEW_NAMES, [new_row("2015-12-01")]).split(b"\n")
    path.write_bytes(b"\n".join([content[0], content[2], b""]))
    assert run(tmp_path) == 1
    assert "line 2: the English header is missing" in capsys.readouterr().err


def test_no_file_a_missing_month_and_a_month_twice_stop(tmp_path, capsys):
    (tmp_path / "source").mkdir()
    assert run(tmp_path) == 1
    assert "no file named" in capsys.readouterr().err
    month_file(tmp_path, "201512", [new_row("2015-12-01")])
    month_file(tmp_path, "201602", [new_row("2016-02-01")])
    assert run(tmp_path) == 1
    assert "the file of 2016-01 is missing" in capsys.readouterr().err
    month_file(tmp_path, "201601", [new_row("2016-01-04")])
    zipped(tmp_path, "201512", {"PP_GUNSONUFIYATHACIM.M.201512.csv": text(NEW_NAMES, [new_row("2015-12-02")])})
    assert run(tmp_path) == 1
    assert "two files for 2015-12" in capsys.readouterr().err


@pytest.mark.parametrize("member", ["PP_GUNSONUFIYATHACIM.M.201511.csv", "readme.txt"])
def test_a_zip_holds_only_files_of_its_month(tmp_path, capsys, member):
    zipped(tmp_path, "201512", {member: text(NEW_NAMES, [new_row("2015-12-01")])})
    assert run(tmp_path) == 1
    assert "not a file of 2015-12" in capsys.readouterr().err


def test_a_broken_zip_stops(tmp_path, capsys):
    (tmp_path / "source").mkdir()
    (tmp_path / "source" / "PP_GUNSONUFIYATHACIM.M.201512.zip").write_bytes(b"not a zip file")
    assert run(tmp_path) == 1
    assert "not a zip file that can be read" in capsys.readouterr().err


def test_a_file_with_another_name_is_named_and_ignored(tmp_path, capsys):
    path = month_file(tmp_path, "201512", [new_row("2015-12-01")])
    (tmp_path / "source" / "notes.txt").write_text("not data")
    month_file(tmp_path, "201512", [new_row("SECRET-777")], suffix=" (1)")  # a second download
    path.with_name(path.name + ".crdownload").write_text("half a download")
    assert run(tmp_path) == 0
    printed = capsys.readouterr().out
    assert "Ignored: notes.txt" in printed and "Ignored: PP_GUNSONUFIYATHACIM.M.201512 (1).csv" in printed
    assert "Ignored: PP_GUNSONUFIYATHACIM.M.201512.csv.crdownload" in printed
    assert len(share(tmp_path, "AAAA")) == 1


def test_the_same_input_gives_the_same_bytes_and_the_manifest_names_it(tmp_path):
    path = month_file(tmp_path, "201512", [new_row("2015-12-01"), new_row("2015-12-02", code="BBBB")])
    assert run(tmp_path, "one") == 0 and run(tmp_path, "two") == 0
    one, two = (sorted((tmp_path / name).iterdir()) for name in ("one", "two"))
    assert [p.name for p in one] == ["AAAA.csv", "BBBB.csv", "check.json", "check.md", "manifest.json"]
    assert [p.read_bytes() for p in one] == [p.read_bytes() for p in two]
    manifest = json.loads((tmp_path / "one" / "manifest.json").read_text(encoding="ascii"))
    assert manifest["files"] == [{"name": path.name, "size": path.stat().st_size,
                                  "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}]
    assert manifest["counts"]["new_share_rows"] == 2 and manifest["counts"]["shares"] == 2


def test_an_earlier_result_is_replaced_as_a_whole_or_not_at_all(tmp_path, monkeypatch):
    month_file(tmp_path, "201512", [new_row("2015-12-01", code="BBBB")])
    assert run(tmp_path) == 0
    month_file(tmp_path, "201512", [new_row("2015-12-01")])
    assert run(tmp_path) == 0
    before = {p.name: p.read_bytes() for p in (tmp_path / "out").iterdir()}
    assert sorted(before) == ["AAAA.csv", "check.json", "check.md", "manifest.json"]  # no BBBB.csv left

    month_file(tmp_path, "201601", [new_row("2016-01-04") | {"KAPANIS FIYATI": "x"}])
    assert run(tmp_path) == 1
    month_file(tmp_path, "201601", [new_row("2016-01-04")])
    real = os.replace

    def fail_to_put_the_new_result(source, target):
        if Path(source).name == "new":
            raise OSError("no space")
        real(source, target)

    def fail_to_check(*args):
        raise OSError("the check failed")

    for owner, name, broken in ((os, "replace", fail_to_put_the_new_result), (bist_files, "_markdown", fail_to_check)):
        monkeypatch.setattr(owner, name, broken)
        assert run(tmp_path) == 1
        assert {p.name: p.read_bytes() for p in (tmp_path / "out").iterdir()} == before


def test_a_folder_with_other_files_is_not_replaced(tmp_path, capsys):
    month_file(tmp_path, "201512", [new_row("2015-12-01")])
    (tmp_path / "out").mkdir()
    (tmp_path / "out" / "mine.txt").write_text("keep me")
    assert run(tmp_path) == 1
    assert "not of an earlier result" in capsys.readouterr().err
    assert [p.name for p in (tmp_path / "out").iterdir()] == ["mine.txt"]


def test_the_days_members_and_impossible_rows_of_the_check(tmp_path):
    month_file(tmp_path, "201512", [new_row("2015-12-29"), new_row("2015-12-31", code="BBBB", member30="1"),
                                    new_row("2015-12-31", code="CCCC", close="12")])
    month_file(tmp_path, "201601", [new_row("2016-01-01", code="BBBB"),  # the calendar closes it
                                    new_row("2016-01-04", volume="0"), new_row("2016-01-05")])
    assert run(tmp_path) == 0
    years = checked(tmp_path)["years"]
    assert years["2015"]["missing"] == ["2015-12-30"]
    assert years["2016"] | {"data_days": 2, "calendar_days": 2, "missing": ["2016-01-04"],
                            "extra": ["2016-01-01"], "days_with_rows_and_no_trade": 1} == years["2016"]
    assert years["2015"]["impossible"] == 1
    assert years["2015"]["bist100_members"] == [1, 2] and years["2015"]["bist30_members"] == [0, 1]
    assert years["2015"]["days_without_100_or_30_members"] == 2


def test_a_move_beyond_the_price_limit_is_listed_with_what_explains_it(tmp_path):
    month_file(tmp_path, "201512", [
        new_row("2015-12-01", code="AAAA", close="10"), new_row("2015-12-01", code="BBBB", close="10"),
        new_row("2015-12-01", code="CCCC", close="10"), new_row("2015-12-01", code="DDDD", close="10"),
        new_row("2015-12-02", code="AAAA", close="13", previous="10", ex="03", member100="0"),
        new_row("2015-12-02", code="BBBB", close="13", previous="11"),
        new_row("2015-12-02", code="CCCC", close="12.08", previous="10"),  # 20.8%: beyond 20% after 2015-11-30
        new_row("2015-12-02", code="DDDD", close="12.03", previous="10"),  # within the rounding
    ])
    assert run(tmp_path) == 0
    report = checked(tmp_path)
    assert [(m["code"], m["explained_by"], m["bist100"]) for m in report["moves"]] == [
        ("AAAA", "code", False), ("BBBB", "base", True), ("CCCC", "none", True)]
    year = report["years"]["2015"]
    assert year["moves"] == {"code": 1, "base": 1, "none": 1} and year["moves_bist100"] == {"base": 1, "none": 1}


def test_in_the_old_form_a_base_far_from_the_average_price_explains_a_move(tmp_path):
    month_file(tmp_path, "201501", [
        old_row("02.01.2015", 2, code="AAAA", close="10", wap="10"),
        old_row("02.01.2015", 2, code="BBBB", close="10", wap="10"),
        old_row("05.01.2015", 1, code="AAAA", close="7", low="7", base="7.5"),  # an ex-date
        old_row("05.01.2015", 1, code="BBBB", close="7", low="7", base="10.05"),  # 0.5% off: none
    ], OLD_NAMES)
    assert run(tmp_path) == 0
    assert [(m["code"], m["explained_by"]) for m in checked(tmp_path)["moves"]] == [
        ("AAAA", "base"), ("BBBB", "none")]


def test_before_2013_the_price_limits_of_2013_are_used_and_no_calendar(tmp_path):
    month_file(tmp_path, "201201", [old_row("02.01.2012", 2, close="10"),
                                    old_row("03.01.2012", 1, close="11.5", high="12")], OLD_NAMES)
    assert run(tmp_path) == 0
    assert checked(tmp_path)["moves"] == []
    year = checked(tmp_path)["years"]["2012"]
    assert (year["calendar_days"], year["missing"], year["extra"]) == (None, [], [])


def test_a_code_that_ends_is_listed(tmp_path):
    days = weekdays(date(2015, 12, 1), 9)
    rows = [new_row(day, code="FILL") for day in days]
    rows += [new_row(days[1], code="AAAA"), new_row(days[2], code="BBBB")]  # 7 and 6 days before the end
    month_file(tmp_path, "201512", rows)
    assert run(tmp_path) == 0
    report = checked(tmp_path)
    assert report["codes_that_end"] == ["AAAA"]
    assert report["years"]["2015"]["codes_that_end"] == 1
