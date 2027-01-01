"""Daily series of EVDS, the data service of the central bank of Turkey (#277).

* One address, with the parameters in its path and without a question mark.  The key of the member
  goes only into the header ``key``; no error quotes it or an answer, and redirects are not
  followed.
* A request gives at most 1,000 observations and silently drops the older ones, so a long range is
  asked for in pieces of at most 900 calendar days.
* The guide of the service does not describe its JSON answer; ``_values_of`` alone knows its form.
* No cache and no retry.
"""

from __future__ import annotations

import math
import re
from collections.abc import Sequence
from datetime import date, datetime, timedelta

import requests

from trade_tool.market_data.provider import (
    AuthenticationError,
    InstrumentNotFoundError,
    InvalidResponseError,
    NetworkError,
    ProviderUnavailableError,
    RateLimitError,
)

_ADDRESS = "https://evds3.tcmb.gov.tr/igmevdsms-dis/"  # the only address that is called
_TIMEOUT = 10.0
_PIECE = timedelta(days=899)  # from the first day of a piece to its last: 900 days with both
_CODE = re.compile(r"[A-Z0-9.]+")


def daily_series(
    api_key: str, codes: Sequence[str], first: date, last: date, *, session=None
) -> dict[str, dict[date, float]]:
    """The values of *codes* from *first* to *last*, by code, oldest day first.

    A day without a value is left out.  *session* has a requests-like ``get``.

    Raises:
        ValueError: the key is not a line of plain characters, a code has other characters than
            capital letters, digits and dots, or *first* is after *last*.  Nothing is asked then.
        MarketDataError: a refused key, too many calls, no connection, a server error, an answer of
            another form or a code without any value, each as its subclass.
    """
    if not (isinstance(api_key, str) and api_key.strip() and api_key.isascii()
            and api_key.isprintable()):
        raise ValueError("the EVDS key is missing or not a line of plain characters")
    if not codes or not all(_CODE.fullmatch(code) for code in codes):
        raise ValueError("a series code has capital letters, digits and dots only")
    if first > last:
        raise ValueError("first cannot be after last")
    session = requests.Session() if session is None else session

    found: dict[str, dict[date, float]] = {code: {} for code in codes}
    start = first
    while start <= last:
        end = min(start + _PIECE, last)
        url = (f"{_ADDRESS}series={'-'.join(codes)}&startDate={start:%d-%m-%Y}"
               f"&endDate={end:%d-%m-%Y}&type=json")
        for code, day, value in _values_of(_request_json(session, url, api_key), codes):
            found[code][day] = value
        start = end + timedelta(days=1)

    for code, values in found.items():
        if not values:
            raise InstrumentNotFoundError(f"EVDS has no value of {code} from {first} to {last}")
    return {code: dict(sorted(values.items())) for code, values in found.items()}


def _request_json(session, url: str, api_key: str) -> object:
    """GET *url* and return what the JSON of the answer holds."""
    try:
        response = session.get(url, headers={"key": api_key}, timeout=_TIMEOUT,
                               allow_redirects=False)
    except requests.exceptions.RequestException:
        # Not chained: the text of such an error can quote a header, and so the key.
        raise NetworkError("Failed to reach EVDS") from None
    status = response.status_code
    if status in (401, 403):
        raise AuthenticationError("EVDS refused the key")
    if status == 429:
        raise RateLimitError("EVDS rate limit exceeded")
    if status != 200:
        raise ProviderUnavailableError(f"EVDS is unavailable (status {status})")
    try:
        return response.json()
    except ValueError:
        raise InvalidResponseError("EVDS returned an answer that is not JSON") from None


def _values_of(payload: object, codes: Sequence[str]) -> list[tuple[str, date, float]]:
    """``(code, day, value)`` for each value of an answer.

    Only this knows the form of an answer: a list ``items``, each entry with its day as ``Tarih``
    (``dd-mm-yyyy``) and a field for each code, named with ``_`` for its dots.  The field holds the
    value as text or as a number, and ``null`` on a day without a value.
    """
    items = payload.get("items") if isinstance(payload, dict) else None
    if not isinstance(items, list):
        raise InvalidResponseError("EVDS answer without the list 'items'")
    found = []
    for item in items:
        if not isinstance(item, dict):
            raise InvalidResponseError("EVDS answer: an entry of 'items' is not an object")
        try:
            day = datetime.strptime(item["Tarih"], "%d-%m-%Y").date()
        except (KeyError, TypeError, ValueError):
            raise InvalidResponseError(
                "EVDS answer: an entry without 'Tarih' as dd-mm-yyyy") from None
        for code in codes:
            field = code.replace(".", "_")
            if field not in item:
                raise InvalidResponseError(f"EVDS answer: an entry without {field!r}")
            value = item[field]
            if value is None:
                continue
            try:
                number = math.nan if isinstance(value, bool) else float(value)
            except (TypeError, ValueError, OverflowError):
                number = math.nan
            if not math.isfinite(number):
                raise InvalidResponseError(f"EVDS answer: {field!r} does not hold a number")
            found.append((code, day, number))
    return found
