"""Candle history store (M1-2): paging, resuming, retries and refusing bad data.

The exchange is a fake; nothing reaches the network.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta, timezone

import ccxt
import pandas as pd
import pytest

from trade_tool.config import WATCHLIST
from trade_tool.market_data import DataFetcher, history
from trade_tool.market_data.history import HistoryDataError, load_history, update_history
from trade_tool.market_data.provider import NetworkError, ProviderUnavailableError
from trade_tool.market_data.providers.ccxt_history import MAX_RETRIES, CcxtHistorySource

START = datetime(2024, 1, 1, tzinfo=timezone.utc)
HOUR_MS = 3_600_000


def hours(count):
    """Open time of the hourly candle *count* hours after START, in milliseconds."""
    return int(START.timestamp() * 1000) + count * HOUR_MS


def make_candles(count, missing=()):
    return [
        [hours(i), 100.0 + i % 7, 103.0 + i % 7, 98.0 + i % 7, 101.0 + i % 7, 10.0 + i]
        for i in range(count)
        if i not in missing
    ]


class FakeExchange:
    """Serves the candles that have opened by ``now_ms``, as Binance does."""

    id = "binance"

    def __init__(self, candles, now_ms):
        self.candles = candles
        self.now_ms = now_ms
        self.requests = []
        self.failures = 0
        self.error = ccxt.RequestTimeout

    def fetch_time(self):
        return self.now_ms

    def fetch_ohlcv(self, symbol, timeframe, since=None, limit=None):
        self.requests.append(since)
        if self.failures:
            self.failures -= 1
            raise self.error("try again")
        opened = [list(candle) for candle in self.candles if candle[0] <= self.now_ms]
        if since is None:
            return opened[-limit:]
        return [candle for candle in opened if candle[0] >= since][:limit]


def source_for(exchange, sleeps=None):
    waits = [] if sleeps is None else sleeps
    return CcxtHistorySource(exchange, sleep=waits.append)


def download(exchange, directory, start=START, sleeps=None):
    return update_history(
        source_for(exchange, sleeps), "BTC/USDT", "1h", start, exchange.now_ms, directory
    )


def load(directory, start=None, end=None):
    return load_history("BTC/USDT", "1h", start, end, directory)


def contents(directory):
    return {path.name: path.read_bytes() for path in directory.iterdir()}


def test_pages_through_the_history_and_loads_like_data_fetcher(tmp_path, monkeypatch):
    exchange = FakeExchange(make_candles(2501), hours(2500) + HOUR_MS // 2)  # the last is forming

    manifest, added = download(exchange, tmp_path)

    assert exchange.requests == [hours(0), hours(1000), hours(2000)]
    assert added == manifest["count"] == 2500
    assert manifest["first_candle"] == "2024-01-01T00:00:00Z"
    assert manifest["last_candle"] == "2024-04-14T03:00:00Z"
    assert manifest["gaps"] == []
    csv_bytes = (tmp_path / "BTC-USDT_1h.csv").read_bytes()
    assert manifest["sha256"] == hashlib.sha256(csv_bytes).hexdigest()

    monkeypatch.setattr(ccxt, "binance", lambda config: exchange)
    closed = DataFetcher("binance").fetch_ohlcv("BTC/USDT", "1h", limit=2501).iloc[:-1]
    pd.testing.assert_frame_equal(load(tmp_path), closed)
    part = load(tmp_path, START + timedelta(hours=10), START + timedelta(hours=20))
    assert list(part.index) == [START + timedelta(hours=i) for i in range(10, 20)]


def test_later_run_adds_only_the_missing_closed_candles(tmp_path):
    forming = [hours(1500), 101.0, 102.0, 100.0, 101.5, 1.0]
    exchange = FakeExchange(make_candles(1500) + [forming], hours(1500) + HOUR_MS // 2)
    download(exchange, tmp_path / "resumed")
    assert load(tmp_path / "resumed").index[-1] == START + timedelta(hours=1499)

    exchange.candles = make_candles(1600)  # candle 1500 now has its final values
    exchange.now_ms = hours(1600)
    exchange.requests.clear()
    _, added = download(exchange, tmp_path / "resumed")

    assert exchange.requests == [hours(1500)]
    assert added == 100
    download(exchange, tmp_path / "at_once")
    assert contents(tmp_path / "resumed") == contents(tmp_path / "at_once")


def test_earlier_start_adds_only_the_older_candles(tmp_path):
    exchange = FakeExchange(make_candles(48), hours(48))
    download(exchange, tmp_path / "resumed", start=START + timedelta(days=1))
    exchange.requests.clear()

    _, added = download(exchange, tmp_path / "resumed")

    assert exchange.requests == [hours(0)]
    assert added == 24
    download(exchange, tmp_path / "at_once")
    assert contents(tmp_path / "resumed") == contents(tmp_path / "at_once")


@pytest.mark.parametrize("error", [ccxt.RequestTimeout, ccxt.OperationFailed])
def test_temporary_errors_are_retried_a_fixed_number_of_times(tmp_path, error):
    exchange = FakeExchange(make_candles(10), hours(10))
    exchange.error, exchange.failures = error, MAX_RETRIES
    sleeps = []
    manifest, _ = download(exchange, tmp_path, sleeps=sleeps)
    assert manifest["count"] == 10
    assert sleeps == [2 ** attempt for attempt in range(MAX_RETRIES)]

    before = contents(tmp_path)
    exchange.candles, exchange.now_ms = make_candles(12), hours(12)
    exchange.failures = MAX_RETRIES + 1
    exchange.requests.clear()
    with pytest.raises(NetworkError, match="gave up"):
        download(exchange, tmp_path)
    assert len(exchange.requests) == MAX_RETRIES + 1
    assert contents(tmp_path) == before


def test_other_exchange_errors_are_not_retried(tmp_path):
    exchange = FakeExchange(make_candles(10), hours(10))
    exchange.error, exchange.failures = ccxt.BaseError, 1
    sleeps = []
    with pytest.raises(ProviderUnavailableError):
        download(exchange, tmp_path, sleeps=sleeps)
    assert sleeps == []
    assert len(exchange.requests) == 1


@pytest.mark.parametrize("answered", [0, 10])  # nothing, or only a part
def test_short_answer_for_older_candles_is_refused(tmp_path, answered):
    exchange = FakeExchange(make_candles(48), hours(48))
    download(exchange, tmp_path, start=START + timedelta(days=1))
    before = contents(tmp_path)
    exchange.candles = make_candles(answered)

    with pytest.raises(HistoryDataError, match="do not reach"):
        download(exchange, tmp_path)
    assert contents(tmp_path) == before


def test_gap_is_recorded_and_not_filled(tmp_path):
    exchange = FakeExchange(make_candles(1100, missing={1000, 1001, 1002}), hours(1100))

    manifest, _ = download(exchange, tmp_path)

    assert exchange.requests == [hours(0), hours(1000)]
    assert manifest["gaps"] == [
        {"after": "2024-02-11T15:00:00Z", "before": "2024-02-11T19:00:00Z", "missing": 3}
    ]
    assert len(load(tmp_path)) == 1097
    in_the_gap = load(tmp_path, START + timedelta(hours=1000), START + timedelta(hours=1003))
    assert in_the_gap.empty


def change_a_price(lines):
    lines[2] = lines[2].replace("104.0", "104.5")


def swap_two_candles(lines):
    lines[2], lines[3] = lines[3], lines[2]


def put_high_below_low(lines):
    fields = lines[2].split(",")
    fields[2] = "1.0"
    lines[2] = ",".join(fields)


def drop_the_last_candle(lines):
    del lines[-2]


@pytest.mark.parametrize(
    "damage, hash_rewritten, reason",
    [
        (change_a_price, False, "SHA-256"),
        (swap_two_candles, True, "wrong order"),
        (put_high_below_low, True, "impossible prices"),
        (drop_the_last_candle, True, "manifest does not describe"),
    ],
)
def test_damaged_file_is_refused_and_left_as_it_is(tmp_path, damage, hash_rewritten, reason):
    exchange = FakeExchange(make_candles(10), hours(10))
    download(exchange, tmp_path)
    csv_path = tmp_path / "BTC-USDT_1h.csv"
    lines = csv_path.read_bytes().decode().split("\n")
    original = list(lines)
    damage(lines)
    assert lines != original
    csv_path.write_bytes("\n".join(lines).encode())
    if hash_rewritten:  # so that the check behind the hash is the one that fails
        manifest_path = tmp_path / "BTC-USDT_1h.manifest.json"
        manifest = json.loads(manifest_path.read_text())
        manifest["sha256"] = hashlib.sha256(csv_path.read_bytes()).hexdigest()
        manifest_path.write_text(json.dumps(manifest))
    before = contents(tmp_path)

    with pytest.raises(HistoryDataError, match=reason):
        load(tmp_path)
    exchange.candles, exchange.now_ms = make_candles(12), hours(12)
    with pytest.raises(HistoryDataError, match=reason):
        download(exchange, tmp_path)
    assert contents(tmp_path) == before


def test_impossible_candle_from_the_exchange_is_not_stored(tmp_path):
    candles = make_candles(10)
    candles[3][2] = candles[3][3] - 1.0  # high below low

    with pytest.raises(HistoryDataError, match="impossible prices"):
        download(FakeExchange(candles, hours(10)), tmp_path)

    assert list(tmp_path.iterdir()) == []


def test_range_that_was_not_downloaded_is_refused(tmp_path):
    download(FakeExchange(make_candles(10), hours(10)), tmp_path)
    ranges = [
        (None, 11),  # ends after the download
        (-1, None),  # starts before it
        (11, None),  # lies after it
        (None, -1),  # lies before it
        (5, 3),  # reversed
    ]

    def at(hour):
        return None if hour is None else START + timedelta(hours=hour)

    for start, end in ranges:
        with pytest.raises(HistoryDataError, match="not inside the download"):
            load(tmp_path, at(start), at(end))


def test_command_stores_every_pair_and_reports_a_failed_one(tmp_path, capsys):
    exchange = FakeExchange(make_candles(48), hours(48))
    command = ["--from", "2024-01-01", "--timeframe", "1h"]
    assert history.main(command, source=source_for(exchange), directory=tmp_path) == 0
    assert {path.name for path in tmp_path.glob("*.csv")} == {
        f"{symbol.replace('/', '-')}_1h.csv" for symbol in WATCHLIST
    }

    exchange.candles, exchange.now_ms = make_candles(49), hours(49)
    exchange.failures = MAX_RETRIES + 1  # only the first pair runs out of retries
    assert history.main(command, source=source_for(exchange), directory=tmp_path) == 1

    assert f"{WATCHLIST[0]} 1h: FAILED" in capsys.readouterr().err
    assert len(load_history(WATCHLIST[0], "1h", directory=tmp_path)) == 48
    assert len(load_history(WATCHLIST[1], "1h", directory=tmp_path)) == 49
