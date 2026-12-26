"""Paged download of closed candles through ccxt (public data, no key).

``DataFetcher`` returns only the newest candles. This adapter walks forward from a
start time, up to ``PAGE_LIMIT`` candles per request and no more than the range
holds, and returns only candles that had closed at the given time, so a forming
candle never enters the history.
"""

from __future__ import annotations

import sys
import time
from datetime import timedelta
from typing import Any, Callable

from trade_tool.instruments import Timeframe
from trade_tool.market_data.provider import (
    InstrumentNotFoundError,
    InvalidResponseError,
    NetworkError,
    ProviderUnavailableError,
)
from trade_tool.market_data.timing import timeframe_to_timedelta

try:
    import ccxt
except ImportError:
    print("Missing dependency 'ccxt'. Install with: pip install ccxt")
    sys.exit(1)

PAGE_LIMIT = 1000
# Retries after the first attempt, only for ccxt.OperationFailed (network errors and the
# exchange's "busy, try again" answers); the wait doubles from 1 s.
MAX_RETRIES = 4


class CcxtHistorySource:
    """Closed candles of one ccxt exchange, Binance spot by default."""

    def __init__(
        self, exchange: Any = None, *, sleep: Callable[[float], None] = time.sleep
    ) -> None:
        if exchange is None:
            exchange = ccxt.binance({"enableRateLimit": True})
        self._exchange = exchange
        self._sleep = sleep

    @property
    def source_id(self) -> str:
        return self._exchange.id

    def server_time_ms(self) -> int:
        """The exchange's clock: a wrong local clock must not make a candle look closed."""
        now_ms = self._request("server time", self._exchange.fetch_time)
        if not isinstance(now_ms, int):
            raise InvalidResponseError(f"server time: unexpected answer {now_ms!r}")
        return now_ms

    def fetch_closed(self, symbol: str, timeframe: str, start_ms: int, end_ms: int) -> list[list]:
        """Candles that open at or after *start_ms* and had closed at *end_ms*, oldest first."""
        step_ms = timeframe_to_timedelta(Timeframe(timeframe)) // timedelta(milliseconds=1)
        candles: list[list] = []
        since = start_ms
        while since + step_ms <= end_ms:
            limit = min(PAGE_LIMIT, (end_ms - since) // step_ms)
            page = self._request(
                symbol,
                lambda: self._exchange.fetch_ohlcv(
                    symbol, timeframe=timeframe, since=since, limit=limit
                ),
            )
            if not page:
                break
            if page[0][0] < since or page[-1][0] < since:
                raise InvalidResponseError(f"{symbol}: candles older than requested")
            candles.extend(candle for candle in page if candle[0] + step_ms <= end_ms)
            since = page[-1][0] + step_ms
        return candles

    def _request(self, what: str, call: Callable[[], Any]) -> Any:
        for attempt in range(MAX_RETRIES + 1):
            try:
                return call()
            except ccxt.OperationFailed as exc:  # the parent of ccxt.NetworkError
                if attempt == MAX_RETRIES:
                    raise NetworkError(f"{what}: gave up after {attempt + 1} attempts: {exc}") from exc
                self._sleep(2 ** attempt)
            except ccxt.BadSymbol as exc:
                raise InstrumentNotFoundError(f"{what}: unknown trading pair: {exc}") from exc
            except ccxt.BaseError as exc:
                raise ProviderUnavailableError(f"{what}: exchange error: {exc}") from exc
