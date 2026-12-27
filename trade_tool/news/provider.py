"""The contract of a news source: what is asked, what comes back, what fails."""

from __future__ import annotations

from datetime import datetime
import math
from typing import Protocol, Sequence

from trade_tool.instruments import Instrument
from trade_tool.news.models import NewsBatch, check, check_window


class NewsError(Exception):
    """Base of all news errors. The text of one never holds a key."""


class NewsAuthenticationError(NewsError):
    """The key is missing or refused."""


class NewsRateLimitError(NewsError):
    """Too many requests; ``retry_after_seconds`` is None when the wait is not known."""

    def __init__(self, message: str, retry_after_seconds: float | None = None) -> None:
        super().__init__(message)
        self.retry_after_seconds = retry_after_seconds


class NewsNetworkError(NewsError):
    """The source was not reached, or not in time."""


class NewsProviderUnavailableError(NewsError):
    """The source is out of service."""


class NewsInvalidResponseError(NewsError):
    """The answer of the source cannot be used."""


class NewsProvider(Protocol):
    """A read-only source of news about instruments.

    The window is half-open (``start <= published_at < end``) in aware UTC.
    ``timeout_seconds`` is the limit of the whole call, with all its pages and
    retries. A failure is raised as a ``NewsError``, and no provider silently
    takes the place of another.
    """

    @property
    def provider_id(self) -> str: ...

    def fetch(self, instruments: Sequence[Instrument], *, start: datetime, end: datetime,
              timeout_seconds: float) -> NewsBatch: ...


def check_request(instruments: Sequence[Instrument], start: datetime, end: datetime,
                  timeout_seconds: float) -> tuple[str, ...]:
    """Refuse a mistake of the caller before anything is asked; return the asked IDs."""
    asked = tuple(instruments)
    check(asked and all(isinstance(i, Instrument) for i in asked),
          "instruments must name at least one Instrument")
    check_window(start, end)
    check(type(timeout_seconds) in (int, float) and math.isfinite(timeout_seconds)
          and timeout_seconds > 0, "timeout_seconds must be a finite positive number")
    return tuple(sorted({i.canonical_id for i in asked}))
