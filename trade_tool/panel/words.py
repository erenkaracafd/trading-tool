"""What the page and the daily message of the panel both say. The words are Turkish."""

from __future__ import annotations

from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from trade_tool.panel.turkish_numbers import write_number

MONTHS = (
    "Ocak", "Şubat", "Mart", "Nisan", "Mayıs", "Haziran",
    "Temmuz", "Ağustos", "Eylül", "Ekim", "Kasım", "Aralık",
)
SHORT_MONTHS = tuple(month[:3] for month in MONTHS)  # "15 Ara", as it is written
MOVEMENT = {"calm": "Sakin", "normal": "Normal", "restless": "Oynak"}
BITCOIN_NAME, SPY_NAME, BIST_NAME = "Bitcoin", "ABD borsası (SPY)", "BIST 100"
SIDES = {True: "yükselişte", False: "düşüşte"}  # the general direction of a rising market
# What follows a day of each month, as in "31 Aralık'ta"; with an "n" after it, "since".
AFTER_MONTH = ("ta", "ta", "ta", "da", "ta", "da", "da", "ta", "de", "de", "da", "ta")


def day_in_words(day: date) -> str:
    """``15 Aralık``."""
    return f"{day.day} {MONTHS[day.month - 1]}"


def rounded(value: float, decimals: int) -> Decimal:
    step = Decimal(1).scaleb(-decimals)
    return Decimal(str(value)).quantize(step, rounding=ROUND_HALF_UP) + 0  # no "-0"


def percent(value: float) -> str:
    """``%5,0`` and ``-%5,0``: one decimal."""
    figure = rounded(value, 1)
    return f"{'-' if figure < 0 else ''}%{write_number(abs(figure), 1)}"


def change_in_words(change_pct: float) -> str | None:
    """``%1,2 düştü`` or ``%0,3 yükseldi``; ``None`` for a change that rounds to 0,0."""
    figure = rounded(change_pct, 1)
    if figure == 0:
        return None
    return f"%{write_number(abs(figure), 1)} {'yükseldi' if figure > 0 else 'düştü'}"


def last_day_in_words(change_pct: float) -> str:
    """What the last day did: ``%1,2 düştü``, ``%0,3 yükseldi`` or ``değişmedi``."""
    return change_in_words(change_pct) or "değişmedi"


def direction_in_words(rising: bool | None) -> str:
    """The general direction as it follows ``genel yönü``."""
    return "belli değil" if rising is None else SIDES[rising]
