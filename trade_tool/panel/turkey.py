"""The BIST 100 and the dollar rate for the panel, from the central bank (DEC-17).

No page and no file: ``market_data.evds`` asks, this puts the answer into the panel's series.
"""

from __future__ import annotations

from datetime import date, timedelta

import pandas as pd

from trade_tool.market_data.evds import daily_series

# The BIST 100, its return index with dividends and the price of one US dollar in lira.
_CODES = ("TP.MK.F.BILESIK", "TP.MK.G.BILESIK", "TP.DK.USD.A.YTL")
# The panel asks from so long ago, or from an older purchase.
ASKED_BACK = timedelta(days=420)
_MARGIN = timedelta(days=15)  # asked for on both sides of the range, for the dollar rate


def turkey(
    api_key: str, first: date, last: date, *, session=None
) -> tuple[pd.Series, pd.Series, pd.Series]:
    """The BIST 100, its return index and the price of one dollar in lira, each by day.

    The bank dates a rate with the business day after its announcement.  Here it stands at the day
    of the announcement: each value moves to the day before it that has one, and the first value
    falls away.  So 15 days more are asked for on both sides: before *first*, so that a *first*
    without a rate of its own has the last one before it, and after *last*, where the rate that was
    announced on it is dated.  The series start up to 15 days before *first* and hold nothing later
    than *last*.  Errors are those of ``daily_series``.
    """
    series = daily_series(api_key, _CODES, first - _MARGIN, last + _MARGIN, session=session)
    index, total, dated = (series[code] for code in _CODES)
    announced = dict(zip(dated, list(dated.values())[1:]))
    return tuple(
        pd.Series({day: value for day, value in values.items() if day <= last}, dtype="float64")
        for values in (index, total, announced)
    )
