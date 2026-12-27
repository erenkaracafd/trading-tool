"""The exchange's lists of capital increases and valuation ratios, and the central bank's table.

``serart<YYYYMM>.zip`` (later ``serart_M_<YYYYMM>.zip``) lists the capital increases of a year up
to that month, ``degoran...`` the valuation ratios at the end of that month. Each zip holds one
Excel file. The columns are found by their names, and codes go to the newest name of the share.
An event that stands in two lists counts once; if they differ, the later list counts.
``EVDS_BIST100_USDTRY.csv`` is the table of the central bank.

No message holds the content of a cell: an error names the file, the sheet and the row.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import math
import re
import warnings
import zipfile
from datetime import date, datetime
from pathlib import Path
from typing import Callable, NamedTuple, Optional

from trade_tool.market_data.bist_files import BistFileError

TABLE_NAME = "EVDS_BIST100_USDTRY.csv"
TABLE_COLUMNS = ("Tarih", "TP_MK_F_BILESIK", "TP_MK_G_BILESIK", "TP_DK_USD_A_YTL")
_LIST = re.compile(r"(serart|degoran)(?:_M_)?(\d{4})(0[1-9]|1[0-2])\.zip", re.IGNORECASE)
_CODE = re.compile(r"[A-Z0-9]{2,12}")
_NO_FIGURE = ("vy", "-", "---")  # the exchange writes VY ("veri yok") where it has no figure


class _Layout(NamedTuple):
    """The columns of a list of capital increases, by the names in its header. A part of an event is
    a pair: its percentage and its amount."""

    code: str
    title: Optional[str]  # the trade name; the old sheets have a short name only
    previous: str  # the capital before
    decrease: tuple
    merged: Optional[tuple]  # what a merger, an acquisition or a demerger takes
    rights: tuple
    price: str  # of a right; the first of two columns of this name
    day: str  # the ex-day
    bonus: tuple  # pairs: from internal resources and as a stock dividend
    added: tuple  # the amounts that a row adds to the capital
    unit: float  # TL in one unit of the amounts

    @property
    def taken(self) -> tuple:
        """The amounts that a row takes from the capital."""
        return tuple(pair[1] for pair in (self.decrease, self.merged) if pair)


_WORDS = _Layout(  # 2014 on
    "Payın Kodu", "Ticaret Ünvanı", "Önceki Sermaye (TL)",
    ("Sermaye Azaltımı (%)", "Sermaye Azaltımı (TL)"),
    ("Birleşme, Devralma ve Bölünme Nedeniyle Sermaye Azaltımı (%)",
     "Birleşme, Devralma ve Bölünme Nedeniyle Sermaye Azaltımı (TL)"),
    ("Rüçhan Hakkı Kullandırılarak (%)", "Rüçhan Hakkı Kullandırılarak (TL)"),
    "Pay Satış Fiyatı (TL)", "Hak Kullanım Başlangıç Tarihi",
    (("İç Kaynaklardan (%)", "İç Kaynaklardan (TL)"), ("Kar Payından (%)", "Kar Payından (TL)")),
    ("Rüçhan Hakkı Kullandırılarak (TL)", "Rüçhan Hakkı Kullandırılmadan (TL)", "Birleşme ve Devralma (TL)",
     "İç Kaynaklardan (TL)", "Kar Payından (TL)"),
    1.0)
_SHORT = _Layout(  # 2009, a row of short names; thousand TL
    "KOD", None, "ÖNCSER", ("SERAZALTIMY", "SERAZALTIM"), None, ("BDLY", "BDL"), "RHKF", "RHKTB",
    (("İÇKY", "İÇK"), ("ITEMY", "ITEM")), ("BDL", "DİĞER", "İÇK", "ITEM"), 1000.0)
_LAYOUTS = (_WORDS, _SHORT, _SHORT._replace(added=("BDL", "RHKDAN", "BIRDEV", "İÇK", "ITEM")))  # 2010 to 2013
_SERIES = "Özellik"
_VALUE, _DIVIDEND, _SHARE_CODE = "PİYASA DEĞERİ", "NAKİT NET TEMETTÜ", "PAY KODU"
_PLAIN = str.maketrans("İIıĞğÜüŞşÖöÇç", "iiigguussoocc")
# Other names of the same columns, in the lists of 2014 to 2022.
_OTHER_NAMES = {"Ticaret Unvanı": "Ticaret Ünvanı", **{
    f"Birleşme veya Devralma Nedeniyle Sermaye Azaltımı ({unit})":
    f"Birleşme, Devralma ve Bölünme Nedeniyle Sermaye Azaltımı ({unit})" for unit in ("TL", "%")}}


class Event(NamedTuple):
    """A capital increase or decrease of one share on its ex-day. Shares are per share before."""

    code: str
    day: date
    decrease: float  # of the capital, as a share of it
    demerger: bool  # a demerger may be in it: the opening has to show one
    rights: float  # new shares with rights
    price: float  # of one of them
    bonus: float  # new shares from internal resources and as a stock dividend
    shares: float  # shares of the whole company after, per share before
    own_shares: float  # the same from the row of the listed share alone
    company: bool  # ``shares`` is from the company's own row of the event
    capital: float  # of the company after the event, in TL


class Ratio(NamedTuple):
    """One code in a list of valuation ratios. ``value`` is the capital of the company, or of a share
    class, times its last price. Both figures are in the unit of the list (thousand TRY to 2025, TRY
    from November 2026); only what they are to each other and to the price is used."""

    value: Optional[float]  # the market value
    dividend: Optional[float]  # the net cash dividend of the year


class Lists(NamedTuple):
    events: dict  # {code: [Event, ...] by day}
    names: dict  # {year: {code: trade name}}
    ratios: dict  # {(year, month) of the list: {code: Ratio}}
    capital_months: set  # the (year, month) of the lists of capital increases
    files: dict  # {name: sha256}


def key(text) -> str:
    """A header or a name to compare: no spaces, no case and no Turkish letters, as some lists
    write none."""
    return "".join(str(text).split()).translate(_PLAIN).lower().replace("\u0307", "")


def read_joins(history: Path) -> Callable[[str], str]:
    """The newest code of a share, from the joins that the price reader found."""
    path = history / "check.json"
    if not path.is_file():
        raise BistFileError(f"{path}: not found; run the price reader first")
    successor = {item["old"]: item["new"] for item in json.loads(path.read_bytes())["joins"]}

    def newest(code: str) -> str:
        while code in successor:
            code = successor[code]
        return code

    return newest


def _excel(data: bytes, label: str) -> tuple[str, list[list]]:
    """The first sheet of an Excel file, ``.xlsx`` or ``.xls``: its name and its cells."""
    try:
        if data[:2] == b"PK":
            import openpyxl

            with warnings.catch_warnings():
                warnings.filterwarnings("ignore", message="Workbook contains no default style")
                # Not read_only: it believes the size a file states, which can be wrong.
                sheet = openpyxl.load_workbook(io.BytesIO(data), data_only=True).worksheets[0]
            return sheet.title, [list(row) for row in sheet.iter_rows(values_only=True)]
        import xlrd

        book = xlrd.open_workbook(file_contents=data)
        sheet = book.sheet_by_index(0)

        def value(cell):
            if cell.ctype in (xlrd.XL_CELL_EMPTY, xlrd.XL_CELL_BLANK):
                return None
            if cell.ctype == xlrd.XL_CELL_DATE:
                return xlrd.xldate_as_datetime(cell.value, book.datemode)
            return "#error" if cell.ctype == xlrd.XL_CELL_ERROR else cell.value

        return sheet.name, [[value(cell) for cell in sheet.row(i)] for i in range(sheet.nrows)]
    except ImportError:
        raise BistFileError(f"{label}: install requirements-bist.txt to read Excel files") from None
    except Exception:  # whatever the two readers raise on a broken file
        raise BistFileError(f"{label}: not an Excel file that can be read") from None


def _header(rows: list[list], choices: tuple, label: str) -> tuple[int, dict[str, int], int]:
    """The row that holds all names of one of *choices*, the column of each, and which choice it is."""
    other = {key(old): key(new) for old, new in _OTHER_NAMES.items()}
    missing = None
    for number, row in enumerate(rows):
        cells = [other.get(key(cell), key(cell)) if isinstance(cell, str) else "" for cell in row]
        for choice, names in enumerate(choices):
            lacking = [name for name in names if key(name) not in cells]
            if not lacking:
                return number, {name: cells.index(key(name)) for name in names}, choice
            missing = lacking if missing is None else min(missing, lacking, key=len)
    raise BistFileError(f"{label}: no row with the columns {', '.join(missing or choices[0])}")


def _text(cell) -> str:
    return "" if cell is None else str(cell).strip()


def _number(cell, label: str, column: str) -> float:
    """A number of at least zero; an empty cell is zero."""
    if _text(cell) == "":
        return 0.0
    if isinstance(cell, bool) or not isinstance(cell, (int, float)) or not 0 <= cell < math.inf:
        raise BistFileError(f"{label}: {column} is not a number of at least zero")
    return float(cell)


def _date(cell) -> Optional[date]:
    """The day of a date cell or of a text DD.MM.YYYY; None for anything else."""
    if isinstance(cell, datetime):
        return cell.date()
    match = re.fullmatch(r"(\d\d)\.(\d\d)\.(\d{4})", _text(cell))
    try:
        return date(int(match[3]), int(match[2]), int(match[1])) if match else None
    except ValueError:
        return None


def _names(part) -> tuple:
    """The column names in a layout or in one of its fields."""
    if isinstance(part, str):
        return (part,)
    return tuple(name for inner in part for name in _names(inner)) if isinstance(part, tuple) else ()


def _part(row: list, at: dict, pair: Optional[tuple], base: float, label: str) -> float:
    """One part of an event as a share of *base*: its percentage, or where that is empty its amount
    divided by *base*."""
    if pair is None:
        return 0.0
    percent, amount = pair
    if _text(row[at[percent]]):
        return _number(row[at[percent]], label, percent) / 100
    added = _number(row[at[amount]], label, amount)
    return added / base if added and base > 0 else 0.0  # no base: ``_shares`` refuses the row


def _shares(row: list, at: dict, layout: _Layout, label: str) -> float:
    """The shares after the event of *row*, per share before, from its amounts of capital."""
    previous = _number(row[at[layout.previous]], label, layout.previous)
    added = sum(_number(row[at[name]], label, name) for name in layout.added)
    taken = sum(_number(row[at[name]], label, name) for name in layout.taken)
    if not previous > 0 or not previous + added - taken > 0:
        raise BistFileError(f"{label}: {layout.previous} is missing or less than what is taken from it")
    return 1 + (added - taken) / previous


def _in_turn(rows: list) -> list:
    """The rows of one share and day, each ``(place, event, capital before)``, as ``(place, event)``.
    The older sheets can write a decrease and the rights on what is left of the capital in two rows:
    these are one event."""
    if len(rows) == 2:
        (where, cut, before), (_, then, after) = sorted(rows, key=lambda item: -item[2])
        if cut.decrease and not (cut.rights or cut.bonus or then.decrease) and math.isclose(
                after, before * (1 - cut.decrease), rel_tol=0.001):
            return [(where, then._replace(decrease=cut.decrease, demerger=False, shares=cut.shares * then.shares,
                                          own_shares=cut.own_shares * then.own_shares))]
    return [(where, event) for where, event, _ in rows]


def _capital(rows: list[list], label: str, wanted: Callable[[str], bool] = lambda code: True):
    """The events of a list of capital increases, each with its row, and the trade name of each code.
    Numbers are read for the codes of *wanted* only.

    In the lists from 2014 a company's row of an event, which has no code, stands before the rows of
    its share groups. A row without an ex-day is no event: the increase has not happened. The older
    sheets write a further event of a code with a number after it, and have no column for what a
    merger or a demerger takes.
    """
    header, at, choice = _header(rows, tuple(_names(layout) for layout in _LAYOUTS), label)
    layout = _LAYOUTS[choice]
    series = next((i for i, cell in enumerate(rows[header]) if isinstance(cell, str) and key(cell) == key(_SERIES)),
                  None)
    events, names, company = [], {}, None
    for number, row in enumerate(rows[header + 1:], header + 2):
        where = f"{label}, row {number}"
        code, dated = _text(row[at[layout.code]]), _text(row[at[layout.day]])
        title = _text(row[at[layout.title]]) if layout.title else ""
        kind = "" if series is None else _text(row[series])
        if layout.title is None:
            code = re.sub(r"(?<=[A-Z])\.?[1-9]$", "", code)
        if not code:
            if layout.title and not kind and not dated and _text(row[at[layout.previous]]):
                company = (title, row, where)
            continue
        if key(code) == key("Equity Code"):  # the English header
            continue
        if not _CODE.fullmatch(code):  # a total
            if _date(row[at[layout.day]]):
                raise BistFileError(f"{where}: {layout.code} is not a code")
            continue
        if kind and key(kind) != key("Eski"):  # not the listed share
            continue
        if title:
            names[code] = title
        if not dated or not wanted(code):
            continue
        day = _date(row[at[layout.day]])
        if day is None:
            raise BistFileError(f"{where}: {layout.day} is not a date")
        previous = _number(row[at[layout.previous]], where, layout.previous)
        taken = sum(_number(row[at[name]], where, name) for name in layout.taken)
        left = previous - taken if taken < previous else previous  # what new shares are measured against
        decrease = _part(row, at, layout.decrease, previous, where)
        merged = _part(row, at, layout.merged, previous, where)
        rights = _part(row, at, layout.rights, left, where)
        bonus = sum(_part(row, at, pair, left, where) for pair in layout.bonus)
        price = _number(row[at[layout.price]], where, layout.price)
        if rights and not price:
            raise BistFileError(f"{where}: rights without {layout.price}")
        if rights and not decrease < 1:
            raise BistFileError(f"{where}: {layout.decrease[0]} takes all of the capital")
        own = _shares(row, at, layout, where)  # refuses a row without the capital before
        of_company = company is not None and company[0] == title
        source, place = (company[1], company[2]) if of_company else (row, where)
        whole = _shares(source, at, layout, place)
        capital = _number(source[at[layout.previous]], place, layout.previous) * whole * layout.unit
        event = Event(code, day, decrease, merged > 0, rights, price, bonus, whole, own, of_company, capital)
        events.append((where, event, previous))
    days = {}
    for item in events:
        days.setdefault((item[1].code, item[1].day), []).append(item)
    return [item for rows_of_day in days.values() for item in _in_turn(rows_of_day)], names


def _ratios(rows: list[list], label: str) -> dict[str, Ratio]:
    """Every code of a list of valuation ratios; rows without a code are headings and totals.

    To 2025 the code is in the first column. From November 2026 the sheet names the column of the code.
    """
    header, at, choice = _header(rows, ((_VALUE, _DIVIDEND, _SHARE_CODE), (_VALUE, _DIVIDEND)), label)
    code_at = at[_SHARE_CODE] if choice == 0 else 0

    def figure(cell, where: str, column: str) -> Optional[float]:
        if _text(cell) == "" or key(cell) in _NO_FIGURE:
            return None
        return _number(cell, where, column)

    found = {}
    for number, row in enumerate(rows[header + 1:], header + 2):
        code, where = _text(row[code_at]).removesuffix(".E"), f"{label}, row {number}"
        if not _CODE.fullmatch(code):
            continue
        ratio = Ratio(figure(row[at[_VALUE]], where, _VALUE), figure(row[at[_DIVIDEND]], where, _DIVIDEND))
        if found.setdefault(code, ratio) != ratio:
            raise BistFileError(f"{where}: a second row for {code}")
    return found


def read_lists(folder: Path, newest: Callable[[str], str], codes: Optional[set] = None) -> Lists:
    """Every list in *folder*, the earlier ones first. With *codes*, the capital increases of these
    shares only."""
    found = {}
    for path in sorted(Path(folder).iterdir()):
        if match := _LIST.fullmatch(path.name):
            kind, month = match[1].lower(), (int(match[2]), int(match[3]))
            if (month, kind) in found:
                raise BistFileError(f"two files of one month: {found[month, kind].name} and {path.name}")
            found[month, kind] = path
        elif path.name.lower().startswith(("serart", "degoran")):
            print(f"Ignored: {path.name}")
    events, names, ratios, months, files = {}, {}, {}, set(), {}
    for (month, kind), path in sorted(found.items()):
        data = path.read_bytes()
        files[path.name] = hashlib.sha256(data).hexdigest()
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as archive:  # the newest zips hold a readme too
                content = [archive.read(name) for name in archive.namelist()
                           if name.lower().endswith((".xls", ".xlsx"))]
        except (zipfile.BadZipFile, RuntimeError, EOFError):
            raise BistFileError(f"{path.name}: not a zip file that can be read") from None
        if len(content) != 1:
            raise BistFileError(f"{path.name}: not one Excel file inside")
        sheet, rows = _excel(content[0], path.name)
        label = f"{path.name}, sheet {sheet!r}"
        if kind == "degoran":
            ratios[month] = {}
            for code, ratio in _ratios(rows, label).items():
                if ratios[month].setdefault(newest(code), ratio) != ratio:
                    raise BistFileError(f"{label}: two rows for {newest(code)}")
            continue
        months.add(month)
        here, titles = _capital(rows, label, lambda code: codes is None or newest(code) in codes)
        of_list = {}
        for where, event in here:
            event = event._replace(code=newest(event.code))
            if of_list.setdefault((event.code, event.day), event) != event:
                raise BistFileError(f"{where}: a second, different event of {event.code} on {event.day}")
        events.update(of_list)
        names.setdefault(month[0], {}).update((newest(code), title) for code, title in titles.items())
    by_code = {}
    for (code, _), event in sorted(events.items()):
        by_code.setdefault(code, []).append(event)
    return Lists(by_code, names, ratios, months, files)


def read_table(path: Path) -> dict[date, tuple[Optional[float], ...]]:
    """``{day: (price index, return index, dollar)}`` of the central bank's table; None where empty."""
    path = Path(path)
    if not path.is_file():
        raise BistFileError(f"{path.name}: not in the folder")
    lines = csv.reader(io.StringIO(path.read_bytes().decode("utf-8-sig", errors="replace")), delimiter=";")
    header = [key(name) for name in next(lines, [])]
    if missing := [name for name in TABLE_COLUMNS if key(name) not in header]:
        raise BistFileError(f"{path.name}: the header lacks {', '.join(missing)}")
    at = [header.index(key(name)) for name in TABLE_COLUMNS]
    table = {}
    for number, row in enumerate(lines, 2):
        if not any(row):
            continue
        try:
            day, *values = (row[i].strip() for i in at)
            day = datetime.strptime(day, "%d-%m-%Y").date()
            values = tuple(float(value) if value else None for value in values)
            if day in table or not all(value is None or 0 < value < math.inf for value in values):
                raise ValueError
        except (IndexError, ValueError):
            raise BistFileError(f"{path.name}, row {number}: an unknown date or number, or a day twice") from None
        table[day] = values
    return table
