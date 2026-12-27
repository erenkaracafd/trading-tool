"""The prepared data of the official files, on made-up lists and prices with made-up codes.

One made-up market is put together once: seven shares with the events of the rules, and one that
is never in the BIST 100. Every price, volume and amount in it is 100 or more, so that none of them can
hide among the counts and relative sizes of the check.
"""

from __future__ import annotations

import io
import json
import re
import shutil
import struct
import sys
import zipfile
from datetime import date
from pathlib import Path

import openpyxl
import pytest

from trade_tool.market_data import bist_files, bist_lists
from trade_tool.market_data.bist_files import BistFileError, Day
from trade_tool.stocks import __main__ as rounds
from trade_tool.stocks import data, prepare

P = 100.0  # every made-up price is a multiple of this
CAPITAL = 77_000_000.0
K = 10_000  # the ratio lists count shares in these, and a share is 1 TL of the capital lists

# Trading days: the old form to November 2015, the new one after it, dividends from the list from June 2018.
D = [date(2010, 3, day) for day in (1, 2, 3, 4, 5)]
FILLER = [date(2011, 4, day) for day in (4, 5, 6, 7, 8, 11, 12, 13, 14, 15, 18, 19)]
E = [date(2015, 3, day) for day in (2, 3, 4, 5, 6)]
N = [date(2016, 3, day) for day in (1, 2, 3, 4)]
MAY = [date(2018, 5, 2), date(2018, 5, 3)]
L = [date(2018, 7, day) for day in (2, 3, 4, 5, 6)]
Z = [date(2019, 1, 7), date(2019, 1, 8)]
DAYS = D + E + N + MAY + L + Z

COLUMNS = [
    "Payın Kodu", "Ticaret Ünvanı", "Özellik", "Önceki Sermaye (TL)", "Sermaye Azaltımı (%)",
    "Birleşme, Devralma ve Bölünme Nedeniyle Sermaye Azaltımı (%)", "Rüçhan Hakkı Kullandırılarak (%)",
    "Pay Satış Fiyatı (TL)", "Hak Kullanım Başlangıç Tarihi", "İç Kaynaklardan (%)", "Kar Payından (%)",
    "Rüçhan Hakkı Kullandırılarak (TL)", "Rüçhan Hakkı Kullandırılmadan (TL)", "Birleşme ve Devralma (TL)",
    "İç Kaynaklardan (TL)", "Kar Payından (TL)", "Sermaye Azaltımı (TL)",
    "Birleşme, Devralma ve Bölünme Nedeniyle Sermaye Azaltımı (TL)",
    "Pay Satış Fiyatı (TL)",  # the second of this name belongs to other shares
]


# Files.

def xlsx(rows):
    book = openpyxl.Workbook()
    for row in rows:
        book.active.append(row)
    stream = io.BytesIO()
    book.save(stream)
    return stream.getvalue()


def xls(rows):
    """A BIFF2 sheet, the oldest .xls that xlrd reads: texts, numbers and date cells."""

    def record(kind, body):
        return struct.pack("<HH", kind, len(body)) + body

    out = record(0x0009, struct.pack("<HH", 2, 0x10)) + record(0x0042, struct.pack("<H", 1254))
    out += b"".join(record(0x001E, bytes([len(text)]) + text) for text in (b"General", b"DD.MM.YYYY"))
    for r, row in enumerate(rows):
        for c, cell in enumerate(row):
            at = struct.pack("<HH", r, c)
            if isinstance(cell, date):
                out += record(0x0003, at + bytes([0, 1, 0]) + struct.pack("<d", (cell - date(1899, 12, 30)).days))
            elif isinstance(cell, str):
                out += record(0x0004, at + bytes([0, 0, 0, len(cell)]) + cell.encode("cp1254"))
            elif cell is not None:
                out += record(0x0003, at + bytes([0, 0, 0]) + struct.pack("<d", cell))
    return out + record(0x000A, b"")


def zipped(folder, name, **members):
    with zipfile.ZipFile(folder / name, "w") as archive:
        for member, content in members.items():
            archive.writestr(member.replace("__", "."), content)


def title(code):
    return f"{code} SANAYİ A.Ş." if code != "YOAA" else "YOAA YATIRIM ORTAKLIĞI A.Ş."


def event(code, day, rights=0.0, price=0.0, bonus=0.0, decrease=0.0, merged=0.0, restricted=0.0, capital=CAPITAL):
    """The rows of one event, the company's and the listed share's; percentages in, amounts follow."""
    left = capital * (1 - decrease / 100)
    share = {
        "Payın Kodu": code, "Ticaret Ünvanı": title(code), "Özellik": "Eski", "Önceki Sermaye (TL)": capital,
        "Sermaye Azaltımı (%)": decrease, "Birleşme, Devralma ve Bölünme Nedeniyle Sermaye Azaltımı (%)": merged,
        "Rüçhan Hakkı Kullandırılarak (%)": rights, "Pay Satış Fiyatı (TL)": price * P or None,
        "Hak Kullanım Başlangıç Tarihi": f"{day:%d.%m.%Y}", "İç Kaynaklardan (%)": bonus,
        "Rüçhan Hakkı Kullandırılarak (TL)": left * rights / 100, "İç Kaynaklardan (TL)": left * bonus / 100,
        "Sermaye Azaltımı (TL)": capital * decrease / 100,
    }
    company = share | {"Payın Kodu": None, "Özellik": None, "Hak Kullanım Başlangıç Tarihi": None,
                       "Rüçhan Hakkı Kullandırılmadan (TL)": capital * restricted / 100}
    return [company, share]


def named(code):
    """A share with no event: its trade name is in the list all the same."""
    return [{"Payın Kodu": code, "Ticaret Ünvanı": title(code), "Özellik": "Eski", "Önceki Sermaye (TL)": CAPITAL}]


def capital_list(folder, month, rows=(), columns=COLUMNS):
    english = ["Equity Code" if name == "Payın Kodu" else "EN" for name in columns]
    table = [["SERMAYE ARTTIRIMI"], [], list(columns), english]
    for row in rows:
        table.append([row.get(name) if name not in columns[:i] else 7.0 for i, name in enumerate(columns)])
    zipped(folder, f"serart_M_{month}.zip", list__xlsx=xlsx(table))


def ratio_list(folder, month, ratios):
    """The layout to 2025: thousand TRY, the code in the first column, the header in row 6."""
    table = [["DEĞERLEME"]] + [[None]] * 4 + [["KOD", "UNVAN", "PİYASA DEĞERİ", "NAKİT NET TEMETTÜ"]]
    table.append(["TOPLAM BIST 100", None, 123.0, 456.0])
    table += [[code, title(code), value / 1000, "VY" if dividend is None else dividend / 1000]
              for code, (value, dividend) in ratios.items()]
    zipped(folder, f"degoran_M_{month}.zip", oran__xlsx=xlsx(table))


def newest_ratio_list(folder, month, ratios):
    """The layout from November 2026: TRY, a named column of codes, no Turkish letters, a readme."""
    table = [["TARIH", "PAY KODU", "PIYASA DEGERI", "NAKIT NET TEMETTU"], ["DATE", "EQUITY CODE", "MV", "DIV"]]
    table += [[date(2019, 1, 31), f"{code}.E", value, "VY" if dividend is None else dividend]
              for code, (value, dividend) in ratios.items()]
    zipped(folder, f"degoran_M_{month}.zip", oran__xlsx=xlsx(table), readme__txt=b"made up")


def price_history(folder, code, days, start, changes, member=True):
    """The file of the price reader for one share; a change holds from its day on."""
    rows, close, wap = [], start * P, start * P
    for number, day in enumerate(days):
        change = changes.get(day, {})
        before_close, before_wap = close, wap
        close = change["close"] * P if "close" in change else close
        wap = change["wap"] * P if "wap" in change else close
        old = day < date(2015, 11, 30)
        base = change.get("base", (before_wap if old else before_close) / P)
        base = None if base is None else base * P
        opening = change["open"] * P if "open" in change else close
        volume = 7_000_000 + number
        rows.append(Day(day, opening, max(opening, close), min(opening, close), close, volume, volume * close,
                        change.get("member", member), None if old else False, change.get("ex", ""),
                        base if day < date(2018, 6, 1) else None, wap, False, None))
    (folder / f"{code}.csv").write_bytes(bist_files._csv(rows))


def table_file(folder, rows):
    lines = ["Tarih;TP_MK_F_BILESIK;TP_MK_G_BILESIK;TP_DK_USD_A_YTL"]
    lines += [f"{day:%d-%m-%Y};{price};{gross};{dollar}" for day, price, gross, dollar in rows]
    (folder / bist_lists.TABLE_NAME).write_text("\n".join(lines) + "\n", encoding="utf-8")


def table_rows():
    days = sorted(set(DAYS + FILLER))
    rows = [(day, 100 + i, 200 + i, 100 + i) for i, day in enumerate(days)]
    return rows + [(date(2010, 3, 6), "", "", 999), (date(2019, 1, 9), "", "", 250)]  # dollar only


def make_market(folder):
    history, source = folder / "history", folder / "source"
    history.mkdir()
    source.mkdir()
    price_history(history, "AAAA", DAYS, 20, {
        D[2]: {"close": 10, "base": 10},                                  # bonus
        E[1]: {"wap": 9.8},
        E[2]: {"close": 6, "base": (9.8 - 1.5 + 0.5) / 1.5},              # rights with value and a dividend
        N[1]: {"base": 5.9},                                              # a base without the code of a dividend
        N[2]: {"close": 5.7, "base": 5.7, "ex": "06"},                    # a dividend of the new form
        MAY[1]: {"close": 5.6, "base": 5.6, "ex": "06"},
        L[1]: {"close": 5.35, "ex": "06"},                                # from the list
    })
    price_history(history, "BBBB", DAYS, 20, {
        D[2]: {"close": 14, "base": 14},                                  # a step of 30% with no event
        D[4]: {"close": 12.6, "base": 12.6},                              # one of 10% is a dividend
        E[0]: {"close": 20},                                              # and a move beyond the limit
        E[2]: {"close": 18, "base": 18},                                  # rights worth nothing, with a dividend
        E[4]: {"member": False},                                          # out of the index for a day
    })
    price_history(history, "CCCC", DAYS, 10, {
        E[2]: {"close": 10.5, "base": 10.5},                              # decrease and rights
        N[0]: {"ex": "01"},                                               # a code without an event
        N[3]: {"close": 10.35, "base": 10.5, "ex": "06"},                 # a base that misses its dividend
        L[1]: {"close": 10.15, "ex": "06"}, L[3]: {"close": 9.95, "ex": "06"},
        Z[1]: {"ex": "06"},                                               # no list gives an amount
    })
    price_history(history, "DDDD", D + E + N + MAY + L[:3], 10, {         # ends during 2018
        N[1]: {"open": 6, "close": 6.3, "base": 6},                       # demerger
        L[1]: {"close": 6.2, "ex": "06"},
    })
    price_history(history, "EEEE", DAYS, 30, {E[3]: {"close": 20, "base": 20}, Z[0]: {"ex": "06"}})  # was EOLD
    price_history(history, "YOAA", DAYS, 10, {L[2]: {"close": 9.5, "ex": "06"}})
    price_history(history, "GGGG", DAYS, 20, {
        D[1]: {"open": 10, "close": 10, "base": None, "ex": "06"},        # opens without a base and a limit
        D[3]: {"open": 9, "close": 9, "base": None, "wap": 8.8},          # no base, within the limit
        D[4]: {"close": 6, "base": 6},                                    # a step of a third with no event
        E[3]: {"open": 10, "close": 10, "base": 10},                      # a decrease alone and a dividend
        N[1]: {"open": 12, "close": 11, "base": 12.5},                    # a decrease alone: the opening counts
        N[2]: {"open": 17, "close": 5.5, "base": 5.5},                    # a decrease with a bonus
        L[1]: {"open": 12},                                               # no base, but the new form
    })                                                                    # and on N[3] a decrease moves nothing
    price_history(history, "FFFF", FILLER + L, 10, {}, member=False)
    (history / "check.json").write_text(json.dumps({"joins": [{"old": "EOLD", "new": "EEEE"}]}))

    aaaa = 800 * K  # its shares before the increase of July 2018
    events = {
        2010: event("AAAA", D[2], bonus=100, capital=aaaa / 1.5 / 1.1 / 2)
        + event("GGGG", D[1], rights=100, price=1) + event("GGGG", D[3], rights=100, price=8),
        2011: event("AAAA", FILLER[0], restricted=10, capital=aaaa / 1.5 / 1.1),  # days before it trades again
        2015: event("AAAA", E[2], rights=50, price=1, capital=aaaa / 1.5) + event("BBBB", E[2], rights=50, price=19)
        + event("CCCC", E[2], rights=100, price=1, decrease=50, capital=500 * K / 0.6)
        + event("CCCC", E[4], decrease=40, capital=500 * K / 0.6)
        + event("EOLD", E[3], bonus=50, capital=10 * K / 1.5) + event("GGGG", E[3], decrease=50),
        2016: event("DDDD", N[1], decrease=30, merged=30, capital=200 * K / 0.9 / 0.7)
        + event("DDDD", N[3], decrease=10, merged=10, capital=200 * K / 0.9)
        + event("GGGG", N[1], decrease=20) + event("GGGG", N[2], decrease=50, bonus=100)
        + event("GGGG", N[3], decrease=50),
        2018: event("AAAA", L[3], restricted=25, capital=aaaa) + named("YOAA")
        + [{"Payın Kodu": "FFFF", "Özellik": "Eski", "Hak Kullanım Başlangıç Tarihi": "no date"}],
    }
    for year in range(2009, 2019):
        capital_list(source, f"{year}12", events.get(year, []))
    capital_list(source, "201901")

    last = {"AAAA": 5.35, "CCCC": 9.95, "DDDD": 6.2, "YOAA": 9.5}
    ratio_list(source, "201612",
               {"CCCC": (500 * K * 10.35 * P, 500 * K * 0.15 * P * 0.85), "AAAA": (800 * K * 5.7 * P, None)})
    ratio_list(source, "201808", {"DDDD": (200 * K * last["DDDD"] * P, 200 * K * 0.1 * P * 0.85),
                                  "AAAA": (1000 * K * last["AAAA"] * P, 800 * K * 0.9 * P * 0.85)})  # an older total
    ratio_list(source, "201812", {
        # 800 shares until the increase of July, 1000 after it; 0.10 a share is already known.
        "AAAA": (1000 * K * last["AAAA"] * P, 800 * K * (0.1 + 0.25) * P * 0.85),
        "CCCC": (500 * K * last["CCCC"] * P, 500 * K * 0.4 * P * 0.85),
        "YOAA": (100 * K * last["YOAA"] * P, 100 * K * 0.5 * P),          # no tax
    })
    newest_ratio_list(source, "201901",
                      {"AAAA": (1000 * K * 535.0, None), "EEEE": (10 * K * 20 * P, 10 * K * 0.2 * P * 0.85)})
    table_file(source, table_rows())
    return source, history


def run(folder, capsys=None):
    code = prepare.main(["--source", str(folder / "source")], history=folder / "history", target=folder / "out")
    return code if capsys is None else (code, capsys.readouterr())


@pytest.fixture(scope="module")
def market(tmp_path_factory):
    folder = tmp_path_factory.mktemp("market")
    make_market(folder)
    assert run(folder) == 0
    return folder


@pytest.fixture
def copy(market, tmp_path):
    for name in ("source", "history"):
        shutil.copytree(market / name, tmp_path / name)
    return tmp_path


def result(market):
    return data.read(market / "out"), json.loads((market / "out" / "check.json").read_text())


def of(frame, day):
    return frame.loc[day.isoformat()]


# The rules.

def test_each_ex_day_has_its_split_and_dividend_and_gives_the_theoretical_price(market):
    stocks = result(market)[0].stocks
    # code, day, split, dividend, theoretical price of the exchange
    cases = [
        ("AAAA", D[2], 2.0, 0, 10),                                       # bonus
        ("AAAA", E[2], 8.5 * 1.5 / 9, 1.5, 6),                            # rights and a dividend, old form
        ("BBBB", D[2], 20 / 14, 0, 14),                                   # a large step with no event
        ("BBBB", D[4], 1.0, 1.4, 12.6),                                   # a small one
        ("GGGG", D[1], 2.0, 0, 10),                                       # not the ratio of the list
        ("GGGG", D[3], 20 / 18, 0, 9),                                    # the ratio of the list
        ("GGGG", D[4], 8.8 / 6, 0, 9 * 6 / 8.8),                         # the step from the average price
        ("GGGG", E[3], 0.5, 1, 10),                                       # a decrease that the opening shows
        ("GGGG", N[1], 0.8, 0, 12.5),
        ("GGGG", N[2], 2.0, 0, 5.5),                                      # with a bonus it does not count
        ("GGGG", N[3], 1.0, 0, 5.5),                                      # own shares: the price stays
        ("BBBB", E[2], 1.0, 2, 18),                                       # rights worth nothing
        ("CCCC", E[2], 10 / 10.5, 0, 10.5),                               # decrease with rights
        ("CCCC", E[4], 1.0, 0, 10.5),                                     # decrease without rights
        ("EEEE", E[3], 1.5, 0, 20),                                       # listed under the old code
        ("DDDD", N[1], 10 / 6, 0, 6),                                     # demerger
        ("DDDD", N[3], 1.0, 0, 6.3),                                      # a merger moves nothing
        ("AAAA", L[3], 1.0, 0, 5.35),                                     # an increase without rights
        ("AAAA", N[2], 1.0, 0.3, 5.7),                                    # new form
        ("AAAA", MAY[1], 1.0, 0.1, 5.6),
        ("AAAA", L[1], 1.0, 0.25, 5.35),                                  # the list: what is left of the year
        ("CCCC", N[3], 1.0, 0.15, 10.35),                                 # the base misses it
        ("CCCC", L[1], 1.0, 0.2, 10.15),                                  # two days, equal parts
        ("CCCC", L[3], 1.0, 0.2, 9.95),
        ("CCCC", Z[1], 1.0, 0, 9.95),                                     # no amount
        ("DDDD", L[1], 1.0, 0.1, 6.2),                                    # from the last list that holds it
        ("YOAA", L[2], 1.0, 0.5, 9.5),                                    # an investment trust pays no tax
        ("EEEE", Z[0], 1.0, 0.2, 19.8),                                   # from the newest layout of the list
    ]
    for code, day, split, dividend, theoretical in cases:
        frame = stocks[code]
        row = of(frame, day)
        before = frame.close.iloc[frame.index.get_loc(day.isoformat()) - 1]
        assert row.split == pytest.approx(split), (code, day)
        assert row.dividend == pytest.approx(dividend * P), (code, day)
        assert (before - row.dividend) / row.split == pytest.approx(theoretical * P), (code, day)
    touched = {(code, day) for code, day, *_ in cases}
    for code, frame in stocks.items():
        for day, split, dividend in zip(frame.index.date, frame.split, frame.dividend):
            assert (code, day) in touched or (split == 1 and dividend == 0), (code, day)


def test_the_folder_holds_the_shares_of_the_index_and_the_figures_of_the_day(market):
    market_data = result(market)[0]
    assert sorted(market_data.stocks) == ["AAAA", "BBBB", "CCCC", "DDDD", "EEEE", "GGGG", "YOAA"]  # FFFF never was
    assert market_data.days == sorted(set(DAYS + FILLER))
    assert of(market_data.index, D[0]).tolist() == [100, 200, 101]      # the dollar rate of the next date
    assert of(market_data.index, D[4]).usd_try == 999                  # also one on a Saturday
    assert of(market_data.index, Z[1]).usd_try == 250
    assert of(market_data.stocks["AAAA"], D[0]).tolist()[:6] == [20 * P] * 4 + [7_000_000, 7_000_000 * 20 * P]
    assert [of(market_data.stocks["BBBB"], day).member for day in E[2:]] == [1, 1, 0]
    assert prepare.DATA_DIR == rounds.DATA_DIR


def test_the_check_says_how_every_step_is_explained(market):
    check = result(market)[1]
    lists = {name: [(item["code"], item["day"]) for item in items] for name, items in check["lists"].items()}
    assert lists["demergers"] == [("DDDD", N[1].isoformat())]
    assert lists["beyond_limit"] == [("BBBB", E[0].isoformat())]
    assert lists["openings_without_a_base"] == [("GGGG", D[1].isoformat())]
    assert lists["old_steps_without_an_event"] == [("BBBB", D[2].isoformat()), ("GGGG", D[4].isoformat())]
    assert lists["codes_without_an_event"] == [("CCCC", N[0].isoformat())]
    assert lists["events_without_a_row"] == [("AAAA", FILLER[0].isoformat())]
    assert lists["dividends_missing"] == [("CCCC", Z[1].isoformat())]
    assert lists["dividends_in_equal_parts"] == [("CCCC", L[1].isoformat()), ("CCCC", L[3].isoformat())]
    assert lists["share_counts_differ"] == [("AAAA", FILLER[0].isoformat()), ("AAAA", L[3].isoformat())]
    assert lists["base_differs"] == [("AAAA", E[2].isoformat()), ("BBBB", E[2].isoformat()),
                                     ("GGGG", E[3].isoformat()), ("CCCC", N[3].isoformat())]
    assert lists["shares_without_a_trade_name"] == []
    assert check["years"]["2010"]["splits"] == {"bonus": 1, "opening": 1, "rights": 1, "step": 2}
    assert check["years"]["2015"] == {"dividends": {"prices": 3},
                                      "splits": {"bonus": 1, "decrease": 1, "decrease+rights": 1, "rights": 1,
                                                 "rights worth nothing": 1}}
    assert check["years"]["2018"]["dividends"] == {"equal parts": 2, "list": 3, "prices": 1}
    assert check["counts"]["base_agrees"] > 0
    assert set(check["files"]) >= {"source/serart_M_201512.zip", "source/degoran_M_201812.zip", "bist/AAAA.csv",
                                   "bist/check.json", f"source/{bist_lists.TABLE_NAME}"}
    assert check["data_sha256"] == result(market)[0].sha256


def test_the_same_input_gives_the_same_bytes_and_no_price_reaches_the_check(market, copy, capsys):
    code, said = run(copy, capsys)
    assert code == 0
    files = sorted(p.relative_to(market / "out") for p in (market / "out").rglob("*") if p.is_file())
    assert sorted(p.relative_to(copy / "out") for p in (copy / "out").rglob("*") if p.is_file()) == files
    for name in files:
        assert (copy / "out" / name).read_bytes() == (market / "out" / name).read_bytes(), name
    texts = [(market / "out" / name).read_text(encoding="utf-8") for name in ("check.json", "check.md")]
    for text in texts + [said.out.split("Written:")[1].split("\n", 1)[1]]:
        # Without the hashes, the days, the years and the names (of files, of fields), only counts and
        # relative sizes are left.
        text = re.sub(r"[0-9a-f]{64}|\d{4}-\d\d-\d\d|\S+\.(zip|csv)|\b20\d\d\b|[A-Za-z]+-?\d+", "", text)
        assert max(float(number) for number in re.findall(r"\d+(?:\.\d+)?", text)) < 100, text


@pytest.mark.parametrize("new_form, close, base, event_that_day, amount", [
    (False, 100.0, 99.5, False, None),     # half a percent below the average price is rounding
    (False, 100.0, 99.3, False, 0.7),
    (False, 100.0, 99.2, True, None),      # with an event the step has to be larger
    (False, 100.0, 98.8, True, 1.2),
    (False, 1.0, 0.992, False, None),      # less than 0.01
    (False, 2.0, 1.986, False, 0.014),
    (True, 100.0, 99.9995, False, None),   # the new form: any step its base shows
    (True, 100.0, 99.99, False, 0.01),
])
def test_when_a_base_below_the_last_price_is_a_dividend(new_form, close, base, event_that_day, amount):
    nothing = bist_lists.Event("AAAA", N[1], 0.0, False, 0.0, 0.0, 0.0, 1.0, 1.0, False, CAPITAL)  # changes nothing
    before = Day(N[0], close, close, close, close, 1, 1.0, True, False if new_form else None, "", None, close,
                 False, None)
    row = before._replace(day=N[1], ex_codes="06" if new_form else "", base=base, wap=None)
    found = prepare._from_base(before, row, [nothing] if event_that_day else [])
    assert found is None if amount is None else found == pytest.approx(amount)


@pytest.mark.parametrize("year, name, rate", [
    (2021, "AAAA SANAYİ A.Ş.", 0.15), (2022, "AAAA SANAYİ A.Ş.", 0.10), (2024, "", 0.10), (2025, "", 0.15),
    (2023, "AAAA YATIRIM ORTAKLIĞI A.Ş.", 0.0), (2025, "AAAA Yatırım Ortaklığı AŞ", 0.0),
    (2025, "AAAA YATIRIM ORTAKLIĞI YÖNETİMİ A.Ş.", 0.15),
])
def test_the_tax_withheld_from_a_dividend(year, name, rate):
    assert prepare.tax_rate(year, name) == rate


def test_a_list_of_ratios_is_compared_with_the_capital_before_a_later_increase():
    doubled = bist_lists.Event("AAAA", N[1], 0.0, False, 0.0, 0.0, 1.0, 2.0, 2.0, False, 2_000_000.0)
    ratios = {(2015, 12): {"AAAA": bist_lists.Ratio(5.0 * 1_000_000 / 1000, 1.0)}}  # 1 000 000 shares then
    lists = bist_lists.Lists({"AAAA": [doubled]}, {}, ratios, set(), {})
    prepare.check_units(lists, {"AAAA": (["2015-12-31"], ["5.0"])})
    with pytest.raises(BistFileError, match="2015-12: market value / close is 0.0005 times"):
        prepare.check_units(lists._replace(events={"AAAA": [doubled._replace(shares=1.0)]}),
                            {"AAAA": (["2015-12-31"], ["5.0"])})


# Reading the lists.

def test_older_sheets_two_rows_of_one_day_an_empty_percentage_and_no_column_for_demergers(tmp_path):
    header = ["KOD", "HİSSE", "ÖNCSER", "BDL", "BDLY", "RHKDAN", "BIRDEV", "İÇK", "İÇKY", "ITEM", "ITEMY",
              "SERAZALTIM", "SERAZALTIMY", "RHKTB", "RHKF"]

    def row(code, previous, day, rights=0.0, cut=0.0, bonus=0.0, price=0.0):
        return [code, "MADE UP", previous, previous * rights / 100, rights, 0.0, 0.0, bonus * previous / 100, None,
                0.0, 0.0, previous * cut / 100, cut, day, price]

    sheet = [["SERMAYE"], header,
             row("AAAA2", 1000.0, date(2010, 3, 3), cut=80),
             row("AAAA", 200.0, date(2010, 3, 3), rights=100, price=P),
             row("BBBB", 1000.0, date(2010, 3, 4), bonus=30),              # its percentage is left empty
             row("CCCC.1", 1000.0, date(2010, 3, 5), cut=40),
             ["1.0", "TOPLAM", None, 5.0, None, None, None, None, None, None, None, None, None, None, None]]
    zipped(tmp_path, "serart201012.zip", serart__xls=xls(sheet))
    events = bist_lists.read_lists(tmp_path, lambda code: code).events

    both = events["AAAA"][0]
    assert (both.decrease, both.rights, both.price, both.demerger) == (0.8, 1.0, P, False)
    assert both.shares == pytest.approx(0.4) and len(events["AAAA"]) == 1
    assert events["BBBB"][0].bonus == pytest.approx(0.3)
    assert events["BBBB"][0].capital == pytest.approx(1000 * 1000.0 * 1.3)  # these sheets count in thousand TL
    alone = events["CCCC"][0]
    assert not alone.demerger and alone.decrease == 0.4 and alone.day == date(2010, 3, 5)


def test_a_percentage_that_is_left_empty_comes_from_the_amount(tmp_path):
    plain = event("AAAA", date(2014, 5, 5), rights=100, price=1, bonus=20, decrease=50)
    empty = event("BBBB", date(2014, 5, 5), rights=100, price=1, bonus=20, decrease=50)
    for row in empty:
        row["Sermaye Azaltımı (%)"] = row["Rüçhan Hakkı Kullandırılarak (%)"] = row["İç Kaynaklardan (%)"] = None
    # A decrease of more than the capital: the new shares are measured against the capital before.
    whole = event("CCCC", date(2014, 5, 5), decrease=150)[1] | {
        "İç Kaynaklardan (%)": None, "İç Kaynaklardan (TL)": 2 * CAPITAL}
    taken = event("DDDD", date(2014, 5, 5))[1] | {
        "Birleşme, Devralma ve Bölünme Nedeniyle Sermaye Azaltımı (%)": None,
        "Birleşme, Devralma ve Bölünme Nedeniyle Sermaye Azaltımı (TL)": CAPITAL / 4}
    capital_list(tmp_path, "201412", plain + empty + [whole, taken])
    events = bist_lists.read_lists(tmp_path, lambda code: code).events
    for code in ("AAAA", "BBBB"):
        found = events[code][0]
        assert (found.decrease, found.rights, found.bonus) == pytest.approx((0.5, 1.0, 0.2)), code
        assert found.capital == pytest.approx(CAPITAL * 0.5 * 2.2), code
    assert (events["CCCC"][0].decrease, events["CCCC"][0].bonus) == pytest.approx((1.5, 2.0))
    assert events["DDDD"][0].demerger and events["DDDD"][0].shares == pytest.approx(0.75)


def test_a_later_list_counts_and_headers_are_found_in_any_case_and_place(tmp_path):
    spaced = ["x", "", ""] + [name.upper().replace(" ", "  ") for name in COLUMNS]
    capital_list(tmp_path, "201412", event("AAAA", date(2014, 5, 5), bonus=10))
    rows = event("AAAA", date(2014, 5, 5), bonus=20) + [{"Payın Kodu": "AAAA", "Özellik": "Eski"}] + [
        {"Payın Kodu": "AAAA", "Özellik": "İşlem Görmüyor", "Hak Kullanım Başlangıç Tarihi": "06.05.2014"}]
    table = [["SERMAYE"], spaced] + [["", "", ""] + [row.get(name) for name in COLUMNS] for row in rows]
    zipped(tmp_path, "serart201512.zip", list__xlsx=xlsx(table))
    lists = bist_lists.read_lists(tmp_path, lambda code: code)
    assert [(e.day, e.bonus, e.shares) for e in lists.events["AAAA"]] == [(date(2014, 5, 5), 0.2, 1.2)]


@pytest.mark.parametrize("break_it, message", [
    (lambda c: capital_list(c, "201512", columns=[n for n in COLUMNS if n != "Pay Satış Fiyatı (TL)"]),
     "serart_M_201512.zip, sheet 'Sheet': no row with the columns Pay Satış Fiyatı (TL)"),
    (lambda c: capital_list(c, "201512", [event("AAAA", E[2])[1] | {"İç Kaynaklardan (%)": "secret"}]),
     "sheet 'Sheet', row 5: İç Kaynaklardan (%) is not a number"),
    (lambda c: capital_list(c, "201512", [event("AAAA", E[2])[1] | {"Hak Kullanım Başlangıç Tarihi": "secret"}]),
     "row 5: Hak Kullanım Başlangıç Tarihi is not a date"),
    (lambda c: capital_list(c, "201512", event("AAAA", E[2], rights=50)), "rights without Pay Satış Fiyatı"),
    (lambda c: shutil.copy(c / "serart_M_201512.zip", c / "serart201512.zip"), "two files of one month"),
    (lambda c: (c / "serart_M_201212.zip").write_bytes(b"secret"), "serart_M_201212.zip: not a zip file"),
    (lambda c: zipped(c, "serart_M_201212.zip", a__xlsx=b"PK", b__xls=b"x"), "not one Excel file inside"),
    (lambda c: zipped(c, "serart_M_201212.zip", a__xlsx=b"PK secret"), "not an Excel file that can be read"),
    (lambda c: ratio_list(c, "201812", {"EOLD": (1000.0, 2000.0), "EEEE": (1000.0, 3000.0)}), "two rows for EEEE"),
    (lambda c: (c / "serart_M_201412.zip").unlink(), "missing lists: the capital increases of 2014"),
    (lambda c: (c / "degoran_M_201901.zip").unlink(), "missing lists: the valuation ratios of 2019"),
    (lambda c: (c / "degoran_M_201612.zip").unlink(), "missing lists: the valuation ratios of 2016"),
    (lambda c: table_file(c, [r for r in table_rows() if r[0] != N[1]]), "no index value on 2016-03-02"),
    (lambda c: table_file(c, table_rows()[:-1]), "no dollar rate after 2019-01-08"),
    (lambda c: table_file(c, table_rows() + table_rows()[:1]), "an unknown date or number, or a day twice"),
    (lambda c: table_file(c, table_rows() + [(date(2019, 2, 1), "secret", 1, 1)]), "an unknown date or number"),
    (lambda c: ratio_list(c, "201812", {"AAAA": (1000 * K * 535.0, 10_000_000_000.0)}),
     "AAAA 2018-07-03: a dividend that is not below the last close"),
    (lambda c: capital_list(c, "201512", [event("AAAA", E[2])[1] | {"Önceki Sermaye (TL)": 0}]),
     "row 5: Önceki Sermaye (TL) is missing or less than what is taken from it"),
    (lambda c: capital_list(c, "201512", [event("AAAA", E[2], rights=50, price=1, decrease=100)[1]]),
     "row 5: Sermaye Azaltımı (%) takes all of the capital"),
    (lambda c: capital_list(c, "201512", [event("AAAA", E[2])[1] | {"Payın Kodu": "TOPLAM 1"}]),
     "row 5: Payın Kodu is not a code"),
    (lambda c: capital_list(c, "201512", [event("AAAA", E[2], bonus=size)[1] for size in (10, 20)]),
     "row 6: a second, different event of AAAA on 2015-03-04"),
    (lambda c: ratio_list(c, "201812", {"AAAA": (1000.0, 2000.0), "AAAA.E": (1000.0, 3000.0)}),
     "a second row for AAAA"),
    (lambda c: ratio_list(c, "201812", {"AAAA": (10_000 * K * 535.0, 1000.0)}),
     "ratios of 2018-12: market value / close is 0.01 times the capital, neither TRY nor thousand TRY"),
    (lambda c: ratio_list(c, "201812", {"YOAA": (1000.0, 2000.0)}), "2018-12: no code to compare the unit"),
    (lambda c: (c / bist_lists.TABLE_NAME).unlink(), "EVDS_BIST100_USDTRY.csv: not in the folder"),
    (lambda c: (c / bist_lists.TABLE_NAME).write_text("Tarih;TP_MK_F_BILESIK;TP_MK_G_BILESIK\n"),
     "the header lacks TP_DK_USD_A_YTL"),
])
def test_a_list_that_cannot_be_used_is_refused_with_its_place_and_nothing_is_written(copy, capsys, break_it, message):
    break_it(copy / "source")
    code, said = run(copy, capsys)
    assert code == 1 and message in said.err, said.err
    assert "secret" not in said.err and "10000000" not in said.err
    assert not (copy / "out").exists()


def test_other_files_are_left_alone(copy, capsys):
    (copy / "out").mkdir()
    (copy / "out" / "mine.txt").write_text("keep")
    code, said = run(copy, capsys)
    assert code == 1 and "holds files that are not of an earlier result" in said.err
    assert [p.name for p in (copy / "out").iterdir()] == ["mine.txt"]
    (copy / "history" / "AAAA.csv").write_text("day,close\n")
    code, said = run(copy, capsys)
    assert code == 1 and "AAAA.csv: not a file of the price reader" in said.err


def test_the_price_reader_has_to_run_first(tmp_path, capsys):
    with pytest.raises(BistFileError, match="run the price reader first"):
        bist_lists.read_joins(tmp_path)
    price_history(tmp_path, "FFFF", L, 10, {}, member=False)  # a history, but of no share of the index
    assert prepare.main(["--source", str(tmp_path)], history=tmp_path, target=tmp_path / "out") == 1
    assert "no share of the BIST 100" in capsys.readouterr().err


def test_without_the_excel_readers_the_command_says_what_to_install(copy, capsys, monkeypatch):
    monkeypatch.setitem(sys.modules, "openpyxl", None)
    code, said = run(copy, capsys)
    assert code == 1 and "install requirements-bist.txt" in said.err
