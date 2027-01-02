"""The pictures of the panel: how a price came to where it is (DEC-17). Texts in Turkish.

A picture is a Plotly figure made from closes by day, with no Streamlit and no question to a
source; Plotly is imported only when one is made. Every day and number that can be read in it
is written here, as on the rest of the page, so that Plotly writes none of its own.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal

import pandas as pd

from trade_tool.panel.turkish_numbers import write_number
from trade_tool.panel.words import SHORT_MONTHS

# For st.plotly_chart: no tool bar, and so not the button that Streamlit puts into it.
CONFIG = {"displayModeBar": False}

_PRICE = "#257de0"
_GRAY = "#808080"
_BACK = timedelta(days=364)  # the last close and the 364 days before it: 365 days
_AVERAGE_DAYS = 200
_MOST_DAYS = 6
_DASHES = {"dash": 9, "dot": 3}  # the length of a dash, as Plotly draws a line up to 3 px wide
# The columns of ``open_by_day`` that are indexes, with the names and colours of their lines.
_INDEX_LINES = (("SPY", "SPY'ye koysaydın", "#e76624"),
                ("BIST100", "BIST 100'e koysaydın", "#00a888"))


@dataclass(frozen=True)
class Line:
    """A line of a picture; *decimals* are those of its values under the pointer."""

    name: str
    values: pd.Series  # by day, oldest first
    decimals: int
    color: str = _GRAY
    width: float = 1.5
    dash: str = "solid"
    step: bool = False  # level up to the next day, then straight up or down


def market_picture(closes: pd.Series, name: str, *, decimals: int, sign: str):
    """The closes of the last 365 days, and the average of the last 200 closes from the
    first day on which there are 200."""
    closes = _by_day(closes)
    start = closes.index[-1] - _BACK
    lines = [Line(name, closes[closes.index >= start], decimals, _PRICE, 2)]
    average = closes.rolling(_AVERAGE_DAYS).mean().dropna()
    average = average[average.index >= start]
    if not average.empty:
        lines.append(Line("200 günlük ortalama", average, decimals))
    return picture(lines, sign)


def purchase_picture(
    closes: pd.Series, price: Decimal, stop: Decimal | None, *,
    decimals: Callable[[Decimal], int], sign: str,
):
    """The closes from the day of a purchase on, with level lines at the price paid and at the
    stop. *decimals* says with how many a price is written."""
    closes = _by_day(closes)
    last = Decimal(str(float(closes.iloc[-1])))
    lines = [
        Line("Fiyat", closes, decimals(last), _PRICE, 2),
        _level("Alış fiyatın", closes, price, decimals(price), "dash"),
    ]
    if stop is not None:
        lines.append(_level("Zararı kesme fiyatın", closes, stop, decimals(stop), "dot"))
    return picture(lines, sign)


def portfolio_picture(by_day: pd.DataFrame):
    """What the open purchases have cost and what they were worth, day by day in dollars, and
    what the same dollars were worth in each index that *by_day* has."""
    lines = [
        Line("Koyduğun para", by_day["cost"], 2, dash="dash", step=True),
        Line("Değeri", by_day["value"], 2, _PRICE, 2),
    ]
    lines += [Line(name, by_day[column], 2, color, 2)
              for column, name, color in _INDEX_LINES if column in by_day]
    return picture(lines, "$")


def picture(lines: list[Line], sign: str):
    """The figure of *lines*: days under it, round figures beside it and, under the pointer,
    the day and then each line's name and value, followed by *sign*."""
    import plotly.graph_objects as go  # only now: the page does not wait for it

    figure = go.Figure([
        go.Scatter(
            x=list(line.values.index), y=list(line.values), name=line.name, mode="lines",
            line={"color": line.color, "width": line.width, "dash": line.dash,
                  "shape": "hv" if line.step else "linear"},
            customdata=[_written(value, line.decimals, sign) for value in line.values],
            hovertemplate="%{customdata}",
        )
        for line in lines
    ])
    first = min(line.values.index[0] for line in lines)
    last = max(line.values.index[-1] for line in lines)
    days = _days(first, last)
    with_year = (last - first).days + 1 > 366  # the days that it covers
    ticks, places = _ticks(pd.concat([line.values for line in lines]))
    figure.update_layout(
        # Plotly hides a day that would reach past the edge: room for half of "Ara 2026"
        height=260, margin={"l": 30, "r": 30, "t": 0, "b": 0},
        showlegend=False, hovermode="x unified",  # the page writes the names: line_names
        hoverlabel={"namelength": -1},  # Plotly cuts a longer name off
        dragmode=False,  # with the fixed ranges: a finger moves the page
        xaxis={"tickmode": "array", "tickvals": days, "showgrid": False, "fixedrange": True,
               "ticktext": [_day(day, with_year=with_year) for day in days],
               "hoverformat": "%d.%m.%Y"},
        yaxis={"tickmode": "array", "tickvals": [float(tick) for tick in ticks],
               "ticktext": [write_number(tick, places) for tick in ticks],
               "zeroline": False, "fixedrange": True},
    )
    return figure


def line_names(figure) -> str:
    """The names of the lines of *figure* as HTML, each after a short stroke of its color,
    width and dash, for the page to write above the picture.  They wrap where it is narrow;
    Plotly's own list would take a row for each there, and does not move when it grows."""
    names = "".join(
        '<span style="display:flex;align-items:center;gap:0.4rem">'
        f'<span style="width:24px;height:{trace.line.width}px;background:{_stroke(trace.line)}">'
        f'</span><span style="opacity:0.6">{trace.name}</span></span>'  # faded as small text is
        for trace in figure.data
    )
    return ('<div style="display:flex;flex-wrap:wrap;column-gap:1rem;font-size:0.875rem">'
            f'{names}</div>')


def _stroke(line) -> str:
    """The color of a stroke, in dashes as Plotly draws those of *line*.  (The page takes no
    SVG from ``st.html``.)"""
    length = _DASHES.get(line.dash)
    if not length:
        return line.color
    return f"repeating-linear-gradient(90deg,{line.color} 0 {length}px,transparent 0 {2 * length}px)"


def _by_day(closes: pd.Series) -> pd.Series:
    """*closes* by date: the index of candles has a time of day too."""
    return closes.set_axis(pd.to_datetime(closes.index).date)


def _level(name: str, closes: pd.Series, price: Decimal, decimals: int, dash: str) -> Line:
    return Line(name, pd.Series(float(price), index=closes.index), decimals, dash=dash)


def _written(value: float, decimals: int, sign: str) -> str:
    return f"{write_number(Decimal(str(float(value))), decimals)} {sign}".rstrip()


def _days(first: date, last: date) -> list[date]:
    """At most six days from *first* to *last*, evenly apart, those two among them."""
    span = (last - first).days
    count = min(_MOST_DAYS, span + 1)
    return [first + timedelta(days=round(span * n / max(1, count - 1))) for n in range(count)]


def _day(day: date, *, with_year: bool) -> str:
    month = SHORT_MONTHS[day.month - 1]
    return f"{month} {day.year}" if with_year else f"{day.day} {month}"


def _ticks(values: pd.Series) -> tuple[list[Decimal], int]:
    """Round figures from below the smallest of *values* to above the largest, about five
    steps apart, and the decimals they are written with."""
    low, high = Decimal(str(float(values.min()))), Decimal(str(float(values.max())))
    wanted = ((high - low) or abs(high) / 10 or Decimal(1)) / 5
    unit = Decimal(1).scaleb(wanted.adjusted())  # the power of ten below it
    step = next(unit * part for part in (1, 2, Decimal("2.5"), 5, 10) if unit * part >= wanted)
    lowest = int((low / step).to_integral_value(ROUND_FLOOR))
    highest = int((high / step).to_integral_value(ROUND_CEILING))
    decimals = max(0, -step.normalize().as_tuple().exponent)
    return [step * number for number in range(lowest, highest + 1)], decimals
