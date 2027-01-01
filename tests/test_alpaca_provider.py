"""The Alpaca daily-candle adapter (#266), with a made-up session, made-up keys and prices."""

from __future__ import annotations

import traceback
from datetime import date, datetime, timezone
from unittest.mock import MagicMock
from zoneinfo import ZoneInfo

import pandas as pd
import pytest
import requests

from trade_tool.instruments import AdjustmentPolicy, AssetClass, Instrument, Timeframe
from trade_tool.market_data.bootstrap import build_application_market_data_service
from trade_tool.market_data.provider import (
    AuthenticationError,
    InstrumentNotFoundError,
    InvalidResponseError,
    NetworkError,
    ProviderUnavailableError,
    RateLimitError,
    UnsupportedTimeframeError,
)
from trade_tool.market_data.providers.alpaca import AlpacaProvider

KEY, SECRET = "made-up-key-id", "made-up-secret-key"
HEADERS = {"APCA-API-KEY-ID": KEY, "APCA-API-SECRET-KEY": SECRET}
NOW = datetime(2027, 1, 6, 22, 0, tzinfo=timezone.utc)  # a Wednesday, 17:00 in New York
AAPL = Instrument.equity(venue="XNAS", symbol="AAPL")
SPY = Instrument.etf(venue="ARCX", symbol="SPY")


class FakeResponse:
    def __init__(self, payload, status=200):
        self.status_code = status
        self._payload = payload

    def json(self):
        if isinstance(self._payload, str):
            raise ValueError("not JSON")
        return self._payload


class FakeSession:
    """Records every request and answers with the given answers, one after the other."""

    def __init__(self, *answers):
        self._answers = list(answers)
        self.calls = []

    def get(self, url, **options):
        self.calls.append((url, options))
        answer = self._answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer


def bar(day: str, close: float = 20.0) -> dict:
    """A daily bar: its time is midnight in New York, written in UTC."""
    midnight = datetime.fromisoformat(day).replace(tzinfo=ZoneInfo("America/New_York"))
    return {
        "t": midnight.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "o": close - 0.5, "h": close + 1, "l": close - 1, "c": close,
        "v": 1000, "n": 5, "vw": close,
    }


def page(bars: dict, token: str | None = None) -> FakeResponse:
    return FakeResponse({"bars": bars, "next_page_token": token})


def provider(*answers, now: datetime = NOW):
    session = FakeSession(*answers)
    return AlpacaProvider(KEY, SECRET, session=session, now=lambda: now), session


def fetch(source, instrument=AAPL, **options):
    mapping = source.resolve_instrument(instrument)
    return source.fetch_ohlcv(mapping, Timeframe("1d"), **options)


def days(result) -> list[str]:
    return [str(moment.date()) for moment in result.candles.index]


def test_request_and_candles():
    source, session = provider(
        page({"SPY": [bar("2027-01-05", 20.0), bar("2027-01-06", 21.0)]})
    )

    result = fetch(source, SPY, limit=2)

    [(url, options)] = session.calls
    assert url == "https://data.alpaca.markets/v2/stocks/bars"
    assert options["headers"] == HEADERS
    assert options["allow_redirects"] is False and options["timeout"] > 0
    params = dict(options["params"])
    assert params.pop("start") < "2027-01-05"
    assert params == {
        "symbols": "SPY", "timeframe": "1Day", "adjustment": "raw", "feed": "sip",
        "end": "2027-01-06T21:44:00Z", "limit": 10000,  # 16 minutes before NOW
    }
    assert list(result.candles.columns) == ["open", "high", "low", "close", "volume"]
    assert list(result.candles.index) == [
        pd.Timestamp("2027-01-05", tz="UTC"), pd.Timestamp("2027-01-06", tz="UTC")
    ]
    assert result.candles.iloc[-1].tolist() == [20.5, 22.0, 20.0, 21.0, 1000.0]
    assert (result.source, result.instrument) == ("ALPACA", SPY)
    assert result.last_candle_time == datetime(2027, 1, 6, tzinfo=timezone.utc)


def test_start_reaches_back_far_enough_for_the_limit():
    source, session = provider(page({"AAPL": [bar("2027-01-05")]}))

    fetch(source, limit=300)

    start = date.fromisoformat(session.calls[0][1]["params"]["start"])
    assert (NOW.date() - start).days >= 300 * 365 / 252  # about 252 trading days a year


@pytest.mark.parametrize("limit, expected", [
    (3, ["2027-01-04", "2027-01-05", "2027-01-06"]),
    (10, ["2026-12-30", "2026-12-31", "2027-01-04", "2027-01-05", "2027-01-06"]),
])
def test_limit_over_two_pages(limit, expected):
    source, session = provider(
        page({"AAPL": [bar("2026-12-30"), bar("2026-12-31"), bar("2027-01-04")]}, token="next"),
        page({"AAPL": [bar("2027-01-05"), bar("2027-01-06")]}),
    )

    result = fetch(source, limit=limit)

    assert days(result) == expected
    first, second = [options["params"] for _, options in session.calls]
    assert "page_token" not in first and second == {**first, "page_token": "next"}


WINTER_DAYS = ["2027-01-05", "2027-01-06"]
SUMMER_DAYS = ["2026-07-14", "2026-07-15"]


@pytest.mark.parametrize("now, offered, last", [
    # winter time: 16:30 in New York is 21:30 UTC
    (datetime(2027, 1, 6, 21, 29, tzinfo=timezone.utc), WINTER_DAYS, "2027-01-05"),
    (datetime(2027, 1, 6, 21, 30, tzinfo=timezone.utc), WINTER_DAYS, "2027-01-06"),
    # summer time: 16:30 in New York is 20:30 UTC
    (datetime(2026, 7, 15, 20, 29, tzinfo=timezone.utc), SUMMER_DAYS, "2026-07-14"),
    (datetime(2026, 7, 15, 20, 30, tzinfo=timezone.utc), SUMMER_DAYS, "2026-07-15"),
    # 22:00 in New York, already the next day in UTC
    (datetime(2027, 1, 7, 3, 0, tzinfo=timezone.utc), WINTER_DAYS, "2027-01-06"),
])
def test_today_is_left_out_until_half_past_four_in_new_york(now, offered, last):
    source, _ = provider(page({"AAPL": [bar(day) for day in offered]}), now=now)

    assert days(fetch(source))[-1] == last


@pytest.mark.parametrize("policy, sent", [
    (AdjustmentPolicy.RAW, "raw"),
    (AdjustmentPolicy.SPLIT_ADJUSTED, "split"),
    (AdjustmentPolicy.TOTAL_RETURN, "all"),
])
def test_the_three_adjustments(policy, sent):
    source, session = provider(page({"AAPL": [bar("2027-01-05")]}))

    result = fetch(source, adjustment=policy)

    assert session.calls[0][1]["params"]["adjustment"] == sent
    assert result.adjustment is policy


@pytest.mark.parametrize("answer, expected", [
    (FakeResponse({"message": f"bad keys {KEY} {SECRET}"}, 401), AuthenticationError),
    (FakeResponse({"message": "forbidden."}, 403), AuthenticationError),
    (FakeResponse({"message": "subscription does not permit querying recent SIP data"}, 403),
     ProviderUnavailableError),
    (FakeResponse({"message": "too many requests."}, 429), RateLimitError),
    (FakeResponse({"message": "invalid symbol: AAPL"}, 400), InstrumentNotFoundError),
    (FakeResponse({"message": f"invalid start {KEY}"}, 400), InvalidResponseError),
    (FakeResponse("<html>", 500), ProviderUnavailableError),
    (FakeResponse("", 302), ProviderUnavailableError),  # a redirect is not followed
    # no connection; the text of such an error can quote the headers
    (requests.exceptions.ConnectionError(f"refused, headers {KEY} {SECRET}"), NetworkError),
    (FakeResponse("<html>"), InvalidResponseError),
    (FakeResponse({"message": "no bars here"}), InvalidResponseError),
    (page({"AAPL": [{"t": "2027-01-05T05:00:00Z"}]}), InvalidResponseError),
    (page({"AAPL": [{**bar("2027-01-05"), "t": "2027-01-05"}]}), InvalidResponseError),
    (page({"AAPL": [{**bar("2027-01-05"), "c": -1}]}), InvalidResponseError),
    (page({}), InstrumentNotFoundError),  # no candle at all
])
def test_each_failure_has_its_error_and_quotes_no_key(answer, expected):
    source, _ = provider(answer)

    with pytest.raises(expected) as caught:
        fetch(source)

    text = "".join(traceback.format_exception(caught.value)) + repr(source)
    assert KEY not in text and SECRET not in text


def test_serves_only_these_listings_and_daily_candles():
    source, session = provider()

    assert source.resolve_instrument(Instrument.equity(venue="XIST", symbol="THYAO")) is None
    assert source.resolve_instrument(Instrument.etf(venue="XNAS", symbol="QQQ")) is None
    with pytest.raises(UnsupportedTimeframeError):
        source.fetch_ohlcv(source.resolve_instrument(AAPL), Timeframe("1h"))
    assert session.calls == []


@pytest.mark.parametrize("tape, canonical_id", [
    ("A", "EQUITY:XNYS:ZZZ"),
    ("C", "EQUITY:XNAS:ZZZ"),
    ("B", "ETF:ARCX:ZZZ"),
])
def test_the_tape_of_the_latest_trade_names_the_instrument(tape, canonical_id):
    source, session = provider(FakeResponse({"trades": {"ZZZ": {"z": tape, "p": 20.0}}}))

    assert source.instrument_for("zzz").canonical_id == canonical_id

    [(url, options)] = session.calls
    assert url == "https://data.alpaca.markets/v2/stocks/trades/latest"
    assert options["params"] == {"symbols": "ZZZ", "feed": "delayed_sip"}
    assert options["headers"] == HEADERS and options["allow_redirects"] is False


@pytest.mark.parametrize("symbol, answer", [
    ("ZZZ", FakeResponse({"trades": {"ZZZ": {"z": "V"}}})),  # another tape
    ("ZZZ", FakeResponse({"trades": {}})),  # no trade
    ("ZZ.B", FakeResponse({"trades": {"ZZ.B": {"z": "A"}}})),  # a ticker that cannot be named
    ("ZZ!", FakeResponse({"message": "invalid symbol: ZZ!"}, 400)),
])
def test_no_instrument_for_a_ticker_that_cannot_be_named(symbol, answer):
    source, _ = provider(answer)

    with pytest.raises(InstrumentNotFoundError):
        source.instrument_for(symbol)


@pytest.mark.parametrize("options, xist", [
    ({}, set()),
    ({"xist_equity_provider": "YAHOO_FINANCE", "yahoo_ticker_factory": MagicMock()},
     {(AssetClass.EQUITY, "XIST", "YAHOO_FINANCE")}),
])
def test_factory_routes_us_stocks_and_arca_funds_to_alpaca(options, xist):
    session = FakeSession(page({"SPY": [bar("2026-01-05")]}))  # a day long past

    service = build_application_market_data_service(
        ccxt_fetcher=MagicMock(), alpaca_keys=(KEY, SECRET), alpaca_session=session, **options
    )

    rules = {(r.asset_class, r.venue, r.provider) for r in service._route_policy.rules}
    assert rules == xist | {
        (AssetClass.CRYPTO, "BINANCE", "CCXT_BINANCE"),
        (AssetClass.EQUITY, "XNAS", "ALPACA"),
        (AssetClass.EQUITY, "XNYS", "ALPACA"),
        (AssetClass.ETF, "ARCX", "ALPACA"),
    }
    assert service.fetch_ohlcv(SPY, Timeframe("1d"), limit=1).source == "ALPACA"


@pytest.mark.parametrize("options", [
    {"alpaca_keys": ("", SECRET)},
    {"alpaca_keys": (KEY, "   ")},
    {"alpaca_keys": (KEY, None)},
    {"alpaca_keys": (KEY, SECRET), "twelve_data_api_key": "made-up"},
    {"alpaca_keys": (KEY, SECRET), "twelve_data_api_key": "made-up",
     "xist_equity_provider": "TWELVE_DATA"},
])
def test_factory_refuses_blank_keys_and_two_sources(options):
    with pytest.raises(ValueError):
        build_application_market_data_service(ccxt_fetcher=MagicMock(), **options)
