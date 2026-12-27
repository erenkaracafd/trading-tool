"""A news item in one form for every source, and the answer to one request."""

from __future__ import annotations

from dataclasses import dataclass, fields
from datetime import datetime, timedelta
import hashlib
import json
import re
from typing import Any, Iterable, Mapping
import unicodedata
from urllib.parse import urlsplit

from trade_tool.instruments import instrument_from_canonical_id


NEWS_SCHEMA_VERSION = 1


def check(condition: object, message: str) -> None:
    """Refuse with a message that names the field and holds no value of it."""
    if not condition:
        raise ValueError(message)


def _check_text(value: Any, name: str) -> None:
    check(isinstance(value, str) and value.strip(), f"{name} must be a non-empty text")


def _check_utc(value: Any, name: str) -> None:
    # A zone that is UTC at all times, not one whose offset happens to be zero now.
    check(isinstance(value, datetime) and value.tzinfo is not None
          and value.tzinfo.utcoffset(None) == timedelta(0),
          f"{name} must be an aware UTC time")


def check_window(start: datetime, end: datetime) -> None:
    """A half-open window in UTC: ``start <= published_at < end``."""
    _check_utc(start, "start")
    _check_utc(end, "end")
    check(start < end, "start must be before end")


def _check_ids(value: Any, name: str) -> None:
    check(type(value) is tuple, f"{name} must be a tuple")
    try:
        for canonical_id in value:
            instrument_from_canonical_id(canonical_id)
    except ValueError:
        raise ValueError(f"{name} holds an ID that is not canonical") from None
    check(list(value) == sorted(set(value)), f"{name} must be sorted and without repeats")


@dataclass(frozen=True)
class NewsItem:
    """One news item, checked when it is made.

    ``received_at`` is the moment this program got the item, so that a later
    replay uses nothing before it was known. ``metadata`` holds details of the
    provider for the audit as (key, value) pairs sorted by key.
    """

    provider_id: str
    publisher: str
    source_item_id: str | None
    headline: str
    language: str
    url: str | None
    published_at: datetime
    received_at: datetime
    instrument_ids: tuple[str, ...]
    metadata: tuple[tuple[str, str], ...] = ()

    def __post_init__(self) -> None:
        for name in ("provider_id", "publisher", "headline"):
            _check_text(getattr(self, name), name)
        if self.source_item_id is not None:
            _check_text(self.source_item_id, "source_item_id")
        check(isinstance(self.language, str) and re.fullmatch("[a-z]{2}", self.language),
              "language must be two small letters (ISO 639-1)")
        if self.url is not None:
            try:
                parts = urlsplit(self.url) if isinstance(self.url, str) else None
            except ValueError:  # its text can quote the address, which may hold a key
                parts = None
            check(parts and parts.scheme in ("http", "https") and parts.hostname,
                  "url must be an http or https address")
        _check_utc(self.published_at, "published_at")
        _check_utc(self.received_at, "received_at")
        _check_ids(self.instrument_ids, "instrument_ids")
        check(self.instrument_ids, "instrument_ids must name at least one instrument")
        check(type(self.metadata) is tuple and all(
            type(pair) is tuple and len(pair) == 2 and all(isinstance(text, str) for text in pair)
            for pair in self.metadata), "metadata must be a tuple of (text, text) pairs")
        keys = [key for key, _ in self.metadata]
        check(keys == sorted(set(keys)), "metadata must be sorted by key without repeats")

    @property
    def content_hash(self) -> str:
        """SHA-256 over what the item says: publisher, headline, language,
        publication time and instruments. The headline counts in Unicode NFC,
        with every run of white space as one space and none at its ends."""
        headline = " ".join(unicodedata.normalize("NFC", self.headline).split())
        said = [self.publisher, headline, self.language,
                self.published_at.isoformat(), self.instrument_ids]
        return hashlib.sha256(json.dumps(said).encode("ascii")).hexdigest()

    def to_dict(self) -> dict[str, Any]:
        data = {f.name: getattr(self, f.name) for f in fields(self)}
        data.update(
            schema_version=NEWS_SCHEMA_VERSION, content_hash=self.content_hash,
            published_at=self.published_at.isoformat(), received_at=self.received_at.isoformat(),
            instrument_ids=list(self.instrument_ids), metadata=dict(self.metadata))
        return data

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> NewsItem:
        names = {f.name for f in fields(cls)} | {"schema_version", "content_hash"}
        check(set(data) == names,
              f"missing or unknown fields: {sorted(map(str, set(data) ^ names))}")
        values = dict(data)
        version, stored_hash = values.pop("schema_version"), values.pop("content_hash")
        check(type(version) is int and version == NEWS_SCHEMA_VERSION,
              "unsupported schema_version")
        for name in ("published_at", "received_at"):
            try:
                values[name] = datetime.fromisoformat(values[name])
            except (TypeError, ValueError):
                raise ValueError(f"{name} must be an ISO 8601 time") from None
        check(isinstance(values["instrument_ids"], list), "instrument_ids must be a list")
        check(isinstance(values["metadata"], dict), "metadata must be an object")
        values["instrument_ids"] = tuple(values["instrument_ids"])
        values["metadata"] = tuple(sorted(values["metadata"].items()))
        item = cls(**values)
        check(stored_hash == item.content_hash, "content_hash does not fit the content")
        return item


def deduplicate(items: Iterable[NewsItem]) -> tuple[NewsItem, ...]:
    """Each item once, in publication order, whatever the order of the input.

    Two items are the same when provider, source ID and content hash agree, and
    the one received first stays. The same ID with other content is a revision,
    so both stay.
    """
    ordered = sorted(items, key=lambda item: (
        item.published_at, item.received_at, json.dumps(item.to_dict(), sort_keys=True)))
    first: dict[tuple[str, str | None, str], NewsItem] = {}
    for item in ordered:
        first.setdefault((item.provider_id, item.source_item_id, item.content_hash), item)
    return tuple(first.values())


@dataclass(frozen=True)
class NewsBatch:
    """The answer to one request for ``instrument_ids`` in one window.

    An instrument in ``not_covered`` was not looked at, which is not the same as
    having no news. ``complete`` is false when the provider could not deliver
    the whole window, for example because of a limit on pages or history.
    """

    provider_id: str
    instrument_ids: tuple[str, ...]
    start: datetime
    end: datetime
    received_at: datetime
    items: tuple[NewsItem, ...]
    not_covered: tuple[str, ...]
    complete: bool

    def __post_init__(self) -> None:
        _check_text(self.provider_id, "provider_id")
        _check_ids(self.instrument_ids, "instrument_ids")
        check(self.instrument_ids, "instrument_ids must name at least one instrument")
        check_window(self.start, self.end)
        _check_utc(self.received_at, "received_at")
        _check_ids(self.not_covered, "not_covered")
        check(set(self.not_covered) <= set(self.instrument_ids),
              "not_covered must be among the asked instruments")
        check(type(self.complete) is bool, "complete must be true or false")
        check(type(self.items) is tuple and all(isinstance(i, NewsItem) for i in self.items),
              "items must be a tuple of news items")
        for item in self.items:
            check(self.start <= item.published_at < self.end,
                  "items: one was published outside the window")
            check(item.provider_id == self.provider_id, "items: one is from another provider")
            check(set(item.instrument_ids) & set(self.instrument_ids),
                  "items: one names none of the asked instruments")
        check(len(deduplicate(self.items)) == len(self.items), "items: one appears twice")
