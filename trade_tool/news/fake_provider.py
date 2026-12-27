"""An offline news source with given items: no network, no file, no system clock."""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime
from typing import Callable, Iterable, Sequence

from trade_tool.instruments import Instrument
from trade_tool.news.models import NewsBatch, NewsItem, deduplicate
from trade_tool.news.provider import NewsError, check_request


class FakeNewsProvider:
    """Answers from ``items`` for the ``covered`` instruments.

    ``clock`` says when an answer arrived, and the delivered items carry that
    time as ``received_at``. With an ``error`` set, every call raises it.
    """

    provider_id = "fake"

    def __init__(self, *, items: Iterable[NewsItem], covered: Iterable[Instrument],
                 clock: Callable[[], datetime], error: NewsError | None = None) -> None:
        self._items = tuple(items)
        self._covered = frozenset(i.canonical_id for i in covered)
        self._clock = clock
        self.error = error

    def fetch(self, instruments: Sequence[Instrument], *, start: datetime, end: datetime,
              timeout_seconds: float) -> NewsBatch:
        asked = check_request(instruments, start, end, timeout_seconds)
        if self.error is not None:
            raise self.error
        now = self._clock()
        looked_at = self._covered.intersection(asked)
        found = deduplicate(
            replace(item, received_at=now) for item in self._items
            if start <= item.published_at < end and looked_at.intersection(item.instrument_ids))
        return NewsBatch(
            provider_id=self.provider_id, instrument_ids=asked, start=start, end=end,
            received_at=now, items=found,
            not_covered=tuple(i for i in asked if i not in self._covered), complete=True)
