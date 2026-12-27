"""Contract of the news record, the batch and the offline fake."""

from dataclasses import replace
from datetime import datetime, timedelta, timezone
import json
from zoneinfo import ZoneInfo

import pytest

from trade_tool.instruments import Instrument
from trade_tool.news import (
    FakeNewsProvider, NewsAuthenticationError, NewsBatch, NewsError,
    NewsInvalidResponseError, NewsItem, NewsNetworkError,
    NewsProviderUnavailableError, NewsRateLimitError, deduplicate,
)


NOON = datetime(2026, 3, 2, 12, 0, tzinfo=timezone.utc)
MINUTE = timedelta(minutes=1)
HOUR = timedelta(hours=1)
ASELS, GARAN, THYAO = (Instrument.equity(venue="XIST", symbol=symbol)
                       for symbol in ("ASELS", "GARAN", "THYAO"))


def item(**changes):
    values = dict(
        provider_id="fake", publisher="Example Wire", source_item_id="a1",
        headline="Company announces results", language="en",
        url="https://example.com/a1", published_at=NOON, received_at=NOON + MINUTE,
        instrument_ids=(THYAO.canonical_id,), metadata=(("category", "results"),))
    values.update(changes)
    return NewsItem(**values)


def fake(*items, covered=(THYAO,), clock=lambda: NOON + 2 * HOUR, error=None):
    return FakeNewsProvider(items=items, covered=covered, clock=clock, error=error)


def fetch(provider, instruments=(THYAO,)):
    return provider.fetch(instruments, start=NOON, end=NOON + HOUR, timeout_seconds=10)


def test_an_item_fetched_twice_is_one_item_and_a_changed_headline_is_a_second():
    times = iter([NOON + 5 * MINUTE, NOON + 10 * MINUTE])
    provider = fake(item(), item(), clock=lambda: next(times))
    first, second = fetch(provider), fetch(provider)
    (early,), (late,) = first.items, second.items
    assert (early.received_at, late.received_at) == (first.received_at, second.received_at)
    assert early.received_at < late.received_at
    assert early.content_hash == late.content_hash
    assert deduplicate([late, early]) == (early,)
    assert len(deduplicate([early, replace(late, headline="Company corrects results")])) == 2


def test_only_provider_source_id_and_content_make_two_items_the_same():
    assert len(deduplicate([item(), item(provider_id="other")])) == 2
    assert len(deduplicate([item(), item(source_item_id="a2")])) == 2
    no_id = item(source_item_id=None)
    assert len(deduplicate([no_id, replace(no_id, url=None)])) == 1
    assert len(deduplicate([no_id, replace(no_id, headline="Another headline")])) == 2


def test_the_one_received_first_stays_and_the_order_of_the_input_does_not_matter():
    early = item(received_at=NOON + 5 * MINUTE, metadata=(("page", "2"),))
    late = item(received_at=NOON + 10 * MINUTE, metadata=(("page", "1"),))
    assert deduplicate([late, early]) == (early,)
    twin = replace(early, url="https://example.com/other")
    assert deduplicate([early, twin]) == deduplicate([twin, early])
    older = item(source_item_id="a0", published_at=NOON - HOUR, received_at=NOON + HOUR)
    assert deduplicate([early, older]) == (older, early)


def test_the_same_headline_about_two_companies_stays_twice():
    about_thyao = item(source_item_id=None, headline="Shares close higher")
    about_asels = replace(about_thyao, instrument_ids=(ASELS.canonical_id,))
    assert len(deduplicate([about_thyao, about_asels])) == 2


@pytest.mark.parametrize("change", [
    {"publisher": "Other Wire"}, {"headline": "Company cancels results"}, {"language": "tr"},
    {"published_at": NOON + MINUTE}, {"instrument_ids": (ASELS.canonical_id,)},
])
def test_the_hash_covers_what_the_item_says(change):
    assert item(**change).content_hash != item().content_hash


def test_the_hash_ignores_spelling_details_and_how_the_item_came():
    composed = item(headline="Caf\u00e9 opens")
    other = item(
        headline=" Cafe\u0301 \t\n opens ", provider_id="other", source_item_id="b",
        url=None, received_at=NOON + HOUR, metadata=())
    assert other.content_hash == composed.content_hash


@pytest.mark.parametrize("change", [
    {}, {"source_item_id": None, "url": None, "metadata": ()},
])
def test_a_record_goes_to_json_and_back_unchanged(change):
    original = item(**change)
    stored = json.dumps(original.to_dict())
    assert NewsItem.from_dict(json.loads(stored)) == original


@pytest.mark.parametrize("change", [
    {"provider_id": " "}, {"publisher": ""}, {"headline": "\n"}, {"source_item_id": ""},
    {"language": "EN"}, {"language": "eng"},
    {"url": "ftp://example.com/a1"}, {"url": "https:///a1"}, {"url": "https://[a1"},
    {"published_at": NOON.replace(tzinfo=None)},
    {"published_at": NOON.replace(tzinfo=ZoneInfo("Europe/London"))},
    {"received_at": NOON.astimezone(timezone(3 * HOUR))},
    {"instrument_ids": ()},
    {"instrument_ids": [THYAO.canonical_id]},
    {"instrument_ids": ("EQUITY:XIST:thyao",)},
    {"instrument_ids": (THYAO.canonical_id, ASELS.canonical_id)},
    {"instrument_ids": (THYAO.canonical_id, THYAO.canonical_id)},
    {"metadata": {"category": "results"}},
    {"metadata": [("category", "results")]},
    {"metadata": (("page", 1),)},
    {"metadata": (("b", "1"), ("a", "2"))},
])
def test_the_record_refuses_a_bad_field_and_names_it(change):
    (name,) = change
    with pytest.raises(ValueError, match=name):
        item(**change)


@pytest.mark.parametrize("change, named", [
    ({"extra": "x"}, "extra"),
    ({"schema_version": 2}, "schema_version"),
    ({"schema_version": True}, "schema_version"),
    ({"content_hash": "0" * 64}, "content_hash"),
    ({"published_at": "2026-03-02T12:00:00"}, "published_at"),
    ({"published_at": "yesterday"}, "published_at"),
    ({"received_at": None}, "received_at"),
    ({"instrument_ids": ["EQUITY:XIST:thyao"]}, "instrument_ids"),
    ({"instrument_ids": {THYAO.canonical_id: 1}}, "instrument_ids"),
    ({"metadata": [["category", "results"]]}, "metadata"),
])
def test_a_stored_record_that_does_not_fit_is_refused(change, named):
    with pytest.raises(ValueError, match=named):
        NewsItem.from_dict({**item().to_dict(), **change})


def test_a_stored_record_with_a_missing_field_is_refused():
    stored = item().to_dict()
    del stored["url"]
    with pytest.raises(ValueError, match="url"):
        NewsItem.from_dict(stored)


def test_the_window_is_half_open():
    times = {"before": NOON - MINUTE, "start": NOON, "end": NOON + HOUR}
    items = [item(source_item_id=name, published_at=at) for name, at in times.items()]
    assert [i.source_item_id for i in fetch(fake(*items)).items] == ["start"]


def test_the_answer_tells_an_instrument_not_covered_from_one_without_news():
    provider = fake(
        item(),
        item(source_item_id="g", instrument_ids=(GARAN.canonical_id,)),
        covered=(THYAO, ASELS))
    answer = fetch(provider, [THYAO, GARAN, ASELS, THYAO])
    assert answer.instrument_ids == tuple(i.canonical_id for i in (ASELS, GARAN, THYAO))
    assert answer.not_covered == (GARAN.canonical_id,)
    assert [i.source_item_id for i in answer.items] == ["a1"]
    assert answer.complete
    assert fetch(provider, [ASELS]).items == ()


@pytest.mark.parametrize("change, message", [
    ({"items": (item(published_at=NOON - MINUTE),)}, "outside the window"),
    ({"items": (item(published_at=NOON + HOUR),)}, "outside the window"),
    ({"items": (item(provider_id="other"),)}, "another provider"),
    ({"items": (item(instrument_ids=(ASELS.canonical_id,)),)}, "none of the asked"),
    ({"items": (item(), item(received_at=NOON + HOUR))}, "twice"),
    ({"items": [item()]}, "items must be a tuple"),
    ({"items": (item().to_dict(),)}, "items must be a tuple"),
    ({"provider_id": "", "items": ()}, "provider_id"),
    ({"instrument_ids": (), "items": ()}, "instrument_ids"),
    ({"instrument_ids": ("THYAO",), "items": ()}, "instrument_ids"),
    ({"not_covered": (ASELS.canonical_id,)}, "not_covered"),
    ({"not_covered": [THYAO.canonical_id]}, "not_covered"),
    ({"end": NOON, "items": ()}, "start must be before end"),
    ({"start": NOON.replace(tzinfo=None), "items": ()}, "start"),
    ({"end": (NOON + HOUR).replace(tzinfo=None), "items": ()}, "end"),
    ({"received_at": NOON.replace(tzinfo=None)}, "received_at"),
    ({"complete": 1}, "complete"),
])
def test_the_batch_refuses(change, message):
    values = dict(
        provider_id="fake", instrument_ids=(THYAO.canonical_id,), start=NOON, end=NOON + HOUR,
        received_at=NOON + 2 * HOUR, items=(item(),), not_covered=(), complete=True)
    NewsBatch(**values)
    with pytest.raises(ValueError, match=message):
        NewsBatch(**{**values, **change})


@pytest.mark.parametrize("error", [
    NewsAuthenticationError("key refused"),
    NewsRateLimitError("slow down", retry_after_seconds=30),
    NewsNetworkError("no answer"),
    NewsProviderUnavailableError("out of service"),
    NewsInvalidResponseError("cannot be read"),
])
def test_a_failure_reaches_the_caller_as_itself(error):
    with pytest.raises(NewsError) as caught:
        fetch(fake(item(), error=error))
    assert caught.value is error
    assert getattr(error, "retry_after_seconds", 30) == 30


def test_a_rate_limit_without_a_known_wait_says_none():
    assert NewsRateLimitError("slow down").retry_after_seconds is None


@pytest.mark.parametrize("change", [
    {"instruments": []},
    {"instruments": [THYAO.canonical_id]},
    {"end": NOON},
    {"start": NOON.replace(tzinfo=None)},
    {"timeout_seconds": 0},
    {"timeout_seconds": float("inf")},
    {"timeout_seconds": True},
    {"timeout_seconds": "10"},
])
def test_a_mistake_of_the_caller_is_refused_before_anything_is_asked(change):
    request = dict(instruments=[THYAO], start=NOON, end=NOON + HOUR, timeout_seconds=10)
    request.update(change)
    provider = fake(error=NewsNetworkError("no answer"))
    with pytest.raises(ValueError):
        provider.fetch(request.pop("instruments"), **request)
