"""The price pictures of the panel (issue #289). Made-up closes only: no page and no source."""

from __future__ import annotations

import re
import subprocess
import sys
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from trade_tool.panel.charts import (
    line_names, market_picture, portfolio_picture, purchase_picture,
)

ROOT = Path(__file__).resolve().parents[1]
END = date(2026, 12, 31)


def closes(values) -> pd.Series:
    """Made-up daily closes as the candles give them, the last one on END."""
    index = pd.date_range(end=END, periods=len(values), freq="D", tz="UTC")
    return pd.Series(np.asarray(values, dtype=float), index=index)


def market(values, decimals=2):
    return market_picture(closes(values), "Fiyat", decimals=decimals, sign="$")


def purchase(values, price, stop=None, decimals=lambda price: 2):
    stop = None if stop is None else Decimal(str(stop))
    return purchase_picture(
        closes(values), Decimal(str(price)), stop, decimals=decimals, sign="$")


@pytest.mark.parametrize("days, names", [
    (199, ["Fiyat"]), (250, ["Fiyat", "200 günlük ortalama"]),
])
def test_the_average_begins_with_the_200th_close(days, names):
    price, *average = market(range(1, days + 1)).data

    assert [line.name for line in (price, *average)] == names
    if average:
        assert average[0].x == price.x[199:]
        assert list(average[0].y[:2]) == [100.5, 101.5]  # of 1 to 200 and of 2 to 201


def test_only_the_last_365_days_are_shown():
    price, average = market(range(1, 731)).data

    assert (price.x[0], price.x[-1], len(price.x)) == (END - timedelta(days=364), END, 365)
    assert (average.x[0], average.y[0]) == (price.x[0], 266.5)  # of 167 to 366, before it too


def test_each_line_has_its_look():
    figure = market(range(1, 251))
    lines = [*figure.data, *purchase([10, 11], 10, stop=9).data[1:]]

    assert [(line.name, line.line.color, line.line.width, line.line.dash) for line in lines] == [
        ("Fiyat", "#257de0", 2, "solid"),
        ("200 günlük ortalama", "#808080", 1.5, "solid"),
        ("Alış fiyatın", "#808080", 1.5, "dash"),
        ("Zararı kesme fiyatın", "#808080", 1.5, "dot"),
    ]
    assert {(line.mode, line.fill) for line in lines} == {("lines", None)}
    layout = figure.layout
    assert (layout.height, layout.title.text, layout.xaxis.showgrid) == (260, None, False)


def test_a_picture_stays_where_it_is():
    layout = market(range(1, 251)).layout

    assert (layout.dragmode, layout.xaxis.fixedrange, layout.yaxis.fixedrange) == (
        False, True, True)


def names_written(figure):
    """The width and the look of the stroke and the name of each line, as the page writes them
    above a picture."""
    return re.findall(
        r'height:([^;]+);background:([^"]+)"></span><span style="opacity:0\.6">([^<]+)</span>',
        line_names(figure))


def dashes(length):
    return f"repeating-linear-gradient(90deg,#808080 0 {length}px,transparent 0 {2 * length}px)"


def test_the_page_writes_the_names_of_the_lines_itself():
    figure = purchase([10, 11], 10, stop=9)

    assert figure.layout.showlegend is False  # Plotly shows no list
    assert names_written(figure) == [
        ("2px", "#257de0", "Fiyat"),
        ("1.5px", dashes(9), "Alış fiyatın"),
        ("1.5px", dashes(3), "Zararı kesme fiyatın"),
    ]
    assert "flex-wrap:wrap" in line_names(figure)  # on a narrow page


@pytest.mark.parametrize("price, decimals, under_the_pointer, beside", [
    (90_000, 2, "90.000,00 $", ["80.000", "82.000", "84.000", "86.000", "88.000", "90.000"]),
    (12.5, 2, "12,50 $", ["11,25", "11,50", "11,75", "12,00", "12,25", "12,50"]),
    (0.0000123, 8, "0,00001230 $", [
        "0,00001100", "0,00001125", "0,00001150", "0,00001175", "0,00001200", "0,00001225",
        "0,00001250",
    ]),
])
def test_the_numbers_are_written_as_on_the_page(price, decimals, under_the_pointer, beside):
    figure = market(np.linspace(price * 0.9, price, 30), decimals)

    [line] = figure.data
    assert (line.hovertemplate, line.customdata[-1]) == ("%{customdata}", under_the_pointer)
    assert list(figure.layout.yaxis.ticktext) == beside
    assert figure.layout.xaxis.hoverformat == "%d.%m.%Y"  # the day under the pointer
    assert figure.layout.hovermode == "x unified"


@pytest.mark.parametrize("days, under", [
    (7, ["25 Ara", "26 Ara", "27 Ara", "29 Ara", "30 Ara", "31 Ara"]),
    (365, ["1 Oca", "15 Mar", "27 May", "7 Ağu", "19 Eki", "31 Ara"]),
    (366, ["31 Ara", "14 Mar", "26 May", "7 Ağu", "19 Eki", "31 Ara"]),
    (367, ["Ara 2025", "Mar 2026", "May 2026", "Ağu 2026", "Eki 2026", "Ara 2026"]),
    (1826, ["Oca 2022", "Oca 2023", "Oca 2024", "Ara 2024", "Ara 2025", "Ara 2026"]),
], ids=["a-week", "a-year", "366-days", "367-days", "five-years"])
def test_the_days_under_a_picture(days, under):
    figure = purchase(range(1, days + 1), 1)

    assert list(figure.layout.xaxis.ticktext) == under
    assert figure.layout.xaxis.tickvals[0] == END - timedelta(days=days - 1)
    assert figure.layout.xaxis.tickvals[-1] == END
    margin = figure.layout.margin
    assert min(margin.l, margin.r) >= 30  # with less, Plotly hides the day at an edge


def test_the_lines_of_a_purchase_are_level_and_written_like_their_prices():
    figure = purchase([99, 105], 100, stop=95, decimals=lambda price: 2 if price >= 100 else 4)

    assert [list(line.y) for line in figure.data] == [[99, 105], [100, 100], [95, 95]]
    assert [line.customdata[-1] for line in figure.data] == ["105,00 $", "100,00 $", "95,0000 $"]


def test_the_lines_of_the_portfolio():
    figures = {"cost": [750, 1150], "value": [750, 3200 / 3],
               "SPY": [750, 1187.5], "BIST100": [750, 1200]}
    days = pd.DataFrame(figures, index=[date(2026, 6, 1), date(2026, 9, 1)])

    figure = portfolio_picture(days)
    lines = figure.data

    assert [(line.name, line.line.color, line.line.width, line.line.dash, line.line.shape)
            for line in lines] == [
        ("Koyduğun para", "#808080", 1.5, "dash", "hv"),  # in steps
        ("Değeri", "#257de0", 2, "solid", "linear"),
        ("SPY'ye koysaydın", "#e76624", 2, "solid", "linear"),
        ("BIST 100'e koysaydın", "#00a888", 2, "solid", "linear"),
    ]
    assert (figure.layout.showlegend, names_written(figure)) == (False, [
        ("1.5px", dashes(9), "Koyduğun para"), ("2px", "#257de0", "Değeri"),
        ("2px", "#e76624", "SPY'ye koysaydın"), ("2px", "#00a888", "BIST 100'e koysaydın"),
    ])
    assert lines[1].customdata[-1] == "1.066,67 $"
    assert len(portfolio_picture(days[["cost", "value"]]).data) == 2  # no index to show


def test_plotly_is_imported_only_when_a_picture_is_drawn():
    # The page itself has Plotly already: "import streamlit" brings it in.
    code = "import sys, trade_tool.panel.charts; print('plotly' in sys.modules)"

    asked = subprocess.run(
        [sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, timeout=120)

    assert (asked.returncode, asked.stdout.strip()) == (0, "False")
