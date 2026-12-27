"""What the parts of the daily stock strategy hand to each other."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Protocol, Sequence


@dataclass(frozen=True)
class Bar:
    """One stock on one trading day, in the prices and shares of that day.

    On an ex-date a share of the day before first paid ``dividend`` (gross, TRY) and
    then became ``split`` shares.
    """

    open: float
    high: float
    low: float
    close: float
    split: float = 1.0
    dividend: float = 0.0


@dataclass(frozen=True)
class Candidate:
    """A stock to buy at the next opening, with its close and ATR14 at the decision."""

    symbol: str
    close: float
    atr: float


@dataclass(frozen=True)
class Decision:
    """What the rules want at a close; both take place at the next opening."""

    buys: tuple[Candidate, ...] = ()  # the most wanted first, never a held stock
    sells: tuple[str, ...] = ()  # held stocks


class Strategy(Protocol):
    def decide(self, day: date, held: Sequence[str]) -> Decision:
        """The decision at the close of ``day``, from nothing later than that close."""
        ...

    def atr(self, day: date, symbol: str) -> float:
        """ATR14 at the close of ``day``, in the prices of that day."""
        ...
