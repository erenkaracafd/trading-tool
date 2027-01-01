"""Alpaca daily candles of US stocks and SPY, from the free plan (#266).

A ``MarketDataProvider`` for equities on XNAS and XNYS and for the funds of NYSE Arca (``ETF`` on
``ARCX``).  Every HTTP call goes through ``session``, so tests inject a made-up one.

* Closed days only.  The free plan gives the prices of all exchanges (``sip``) when they are at
  least 15 minutes old, so a request ends 16 minutes before now, and the candle of the current New
  York date is left out until 16:30 there.
* As in the Twelve Data adapter, the index is the trading date at midnight UTC: a label of the
  day, not the time of an opening.
* No search, no intraday candles, no cache, no retry.
* The keys go only into the headers of requests to the data address, which takes no orders.
  Redirects are not followed, and no error quotes a key, a request or an answer.
"""

from __future__ import annotations

from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

import pandas as pd
import requests

from trade_tool.instruments import (
    AdjustmentPolicy,
    AssetClass,
    Instrument,
    InstrumentSearchResult,
    ProviderInstrument,
    Timeframe,
)
from trade_tool.market_data.provider import (
    AuthenticationError,
    InstrumentNotFoundError,
    InvalidResponseError,
    MarketDataError,
    MarketDataResult,
    NetworkError,
    ProviderCapabilities,
    ProviderUnavailableError,
    RateLimitError,
    UnsupportedTimeframeError,
)
from trade_tool.market_data.validation import validate_daily_ohlcv

_DATA_URL = "https://data.alpaca.markets"  # the only address that is called
_TIMEOUT = 10.0
_NEW_YORK = ZoneInfo("America/New_York")
_DAY_FINISHED = time(16, 30)  # New York; before it the candle of the date is not finished
_SIP_DELAY = timedelta(minutes=16)  # the free plan refuses younger prices of all exchanges
_PAGE_SIZE = 10_000  # the largest page of bars

# The tape of a trade names the listing: A is the New York Stock Exchange, C is Nasdaq, B the
# others, above all the funds of NYSE Arca.  These three listings are all that is served.
_LISTINGS = {
    "A": (AssetClass.EQUITY, "XNYS"),
    "C": (AssetClass.EQUITY, "XNAS"),
    "B": (AssetClass.ETF, "ARCX"),
}
_SERVED = frozenset(_LISTINGS.values())

_ADJUSTMENTS = {
    AdjustmentPolicy.RAW: "raw",
    AdjustmentPolicy.SPLIT_ADJUSTED: "split",
    AdjustmentPolicy.TOTAL_RETURN: "all",
}

_CAPABILITIES = ProviderCapabilities(
    provider="ALPACA",
    asset_classes=frozenset({AssetClass.EQUITY, AssetClass.ETF}),
    supported_timeframes=frozenset({Timeframe("1d")}),
    supports_search=False,
    supports_intraday=False,
    supports_adjusted_ohlcv=True,
    supports_streaming=False,
)


def _classify_error(status: int, message: str) -> MarketDataError:
    """The error of an answer with this status, as the Twelve Data adapter maps it."""
    lowered = message.lower()
    # Alpaca refuses keys with 403 too; only a refused plan says "subscription".
    if status == 401 or (status == 403 and "subscription" not in lowered):
        return AuthenticationError("Alpaca rejected the API keys")
    if status == 403:
        return ProviderUnavailableError("Alpaca's plan does not grant access to these prices")
    if status == 429:
        return RateLimitError("Alpaca rate limit exceeded")
    if status == 404 or (status == 400 and "invalid symbol" in lowered):
        return InstrumentNotFoundError("Alpaca does not know the requested instrument")
    if status == 400:
        return InvalidResponseError("Alpaca rejected the request parameters")
    return ProviderUnavailableError(f"Alpaca is unavailable (status {status})")


class AlpacaProvider:
    """``MarketDataProvider`` adapter for Alpaca's daily candles of US stocks and SPY."""

    def __init__(self, key_id: str, secret_key: str, *, session=None, now=None) -> None:
        """*session* has a requests-like ``get``; *now* returns the current, aware ``datetime``.

        Raises:
            ValueError: a key is missing or blank.
        """
        if any(not isinstance(key, str) or not key.strip() for key in (key_id, secret_key)):
            raise ValueError("key_id and secret_key must be non-empty, non-whitespace strings")
        self._headers = {"APCA-API-KEY-ID": key_id, "APCA-API-SECRET-KEY": secret_key}
        self._session = session if session is not None else requests.Session()
        self._now = now if now is not None else lambda: datetime.now(timezone.utc)

    @property
    def provider_id(self) -> str:
        return "ALPACA"

    @property
    def capabilities(self) -> ProviderCapabilities:
        return _CAPABILITIES

    def search_instruments(self, query, asset_class=None) -> list[InstrumentSearchResult]:
        """Not supported: ``capabilities.supports_search`` is False."""
        raise NotImplementedError("AlpacaProvider does not support instrument search")

    def instrument_for(self, symbol: str) -> Instrument:
        """The instrument of a ticker, named by the tape of its latest trade.

        Tape ``A`` is ``EQUITY:XNYS``, ``C`` is ``EQUITY:XNAS`` and ``B`` is ``ETF:ARCX``.  ``B``
        also covers a few small companies, for which the word ETF is wrong; it has no effect on
        their prices.

        Raises:
            InstrumentNotFoundError: no trade, another tape, or a ticker that the instrument model
                refuses, such as one with a dot.  Other failures are as for ``fetch_ohlcv``.
        """
        symbol = symbol.strip().upper()
        params = {"symbols": symbol, "feed": "delayed_sip"}
        trades = self._request_json("/v2/stocks/trades/latest", params).get("trades")
        if not isinstance(trades, dict):
            raise InvalidResponseError("Alpaca returned an answer of another form")
        if symbol not in trades:
            raise InstrumentNotFoundError(f"Alpaca has no trade of {symbol!r}")
        tape = trades[symbol].get("z") if isinstance(trades[symbol], dict) else None
        if not isinstance(tape, str):
            raise InvalidResponseError("Alpaca returned a trade without its tape")
        if tape not in _LISTINGS:
            raise InstrumentNotFoundError(f"{symbol!r} trades on tape {tape!r}, not served here")
        asset_class, venue = _LISTINGS[tape]
        build = Instrument.etf if asset_class is AssetClass.ETF else Instrument.equity
        try:
            return build(venue=venue, symbol=symbol)
        except ValueError:
            raise InstrumentNotFoundError(f"{symbol!r} cannot be named as a ticker") from None

    def resolve_instrument(self, instrument: Instrument) -> ProviderInstrument | None:
        """The mapping of a served instrument, without a call; ``None`` for any other."""
        if (instrument.asset_class, instrument.venue) not in _SERVED:
            return None
        return ProviderInstrument(instrument=instrument, provider=self.provider_id,
                                  provider_symbol=instrument.symbol,
                                  provider_venue_id=instrument.venue)

    def supported_timeframes(self, provider_instrument: ProviderInstrument) -> frozenset[Timeframe]:
        """``1d``; ``InvalidResponseError`` for another provider's or an unserved instrument."""
        if provider_instrument.provider != self.provider_id:
            raise InvalidResponseError(f"AlpacaProvider received a ProviderInstrument from "
                                       f"provider {provider_instrument.provider!r}")
        instrument = provider_instrument.instrument
        if (instrument.asset_class, instrument.venue) not in _SERVED:
            raise InvalidResponseError(
                f"AlpacaProvider does not support instrument {instrument.canonical_id!r}")
        return _CAPABILITIES.supported_timeframes

    def fetch_ohlcv(
        self,
        provider_instrument: ProviderInstrument,
        timeframe: Timeframe,
        limit: int = 300,
        adjustment: AdjustmentPolicy = AdjustmentPolicy.RAW,
    ) -> MarketDataResult:
        """The last *limit* closed trading days, or as many as there are.

        ``RAW``, ``SPLIT_ADJUSTED`` and ``TOTAL_RETURN`` become ``raw``, ``split`` and ``all``.

        Raises:
            InstrumentNotFoundError: Alpaca has no closed candle of the instrument.
            MarketDataError: refused keys, too many calls, no connection, a server error or an
                answer of another form, each as its subclass.
        """
        if not isinstance(provider_instrument, ProviderInstrument):
            raise TypeError("provider_instrument must be a ProviderInstrument")
        supported = self.supported_timeframes(provider_instrument)  # refuses what is not served
        if not isinstance(timeframe, Timeframe):
            raise TypeError(f"timeframe must be Timeframe, got {type(timeframe).__name__!r}")
        if timeframe not in supported:
            raise UnsupportedTimeframeError(f"AlpacaProvider supports '1d' only, got {timeframe!r}")
        if isinstance(limit, bool) or not isinstance(limit, int) or limit <= 0:
            raise ValueError(f"limit must be a positive int, got {limit!r}")
        if not isinstance(adjustment, AdjustmentPolicy):
            raise TypeError(f"adjustment must be an AdjustmentPolicy, got {adjustment!r}")

        symbol = provider_instrument.provider_symbol
        requested_at = self._now().astimezone(timezone.utc)
        end = requested_at - _SIP_DELAY
        # Half as many days again, and some more, hold the weekends and holidays.  The cap keeps a
        # huge limit from leaving the calendar.
        start = end - timedelta(days=min(limit, _PAGE_SIZE) * 3 // 2 + 10)
        params = {
            "symbols": symbol,
            "timeframe": "1Day",
            "adjustment": _ADJUSTMENTS[adjustment],
            "feed": "sip",
            "start": start.date().isoformat(),
            "end": end.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "limit": _PAGE_SIZE,
        }

        candles: dict = {}  # trading day -> open, high, low, close, volume
        token = None
        while True:
            paged = {**params, "page_token": token} if token else params
            payload = self._request_json("/v2/stocks/bars", paged)
            try:
                for bar in (payload["bars"] or {}).get(symbol, []):
                    moment = datetime.fromisoformat(bar["t"])
                    if moment.tzinfo is None:
                        raise ValueError("a time without a zone")
                    day = moment.astimezone(_NEW_YORK).date()
                    candles[day] = [bar[name] for name in ("o", "h", "l", "c", "v")]
            except (AttributeError, KeyError, TypeError, ValueError):
                raise InvalidResponseError("Alpaca returned an answer of another form") from None
            token = payload.get("next_page_token")
            if not token:
                break

        new_york = requested_at.astimezone(_NEW_YORK)
        if new_york.time() < _DAY_FINISHED:
            candles.pop(new_york.date(), None)
        days = sorted(candles)[-limit:]
        instrument = provider_instrument.instrument
        if not days:
            raise InstrumentNotFoundError(
                f"Alpaca has no closed daily candle of {instrument.canonical_id!r}")
        frame = pd.DataFrame([candles[day] for day in days],
                             columns=["open", "high", "low", "close", "volume"],
                             index=pd.to_datetime(days, utc=True))
        try:
            validate_daily_ohlcv(frame)
        except ValueError as error:
            raise InvalidResponseError(f"Alpaca returned invalid candles: {error}") from error

        return MarketDataResult(
            instrument=instrument,
            timeframe=timeframe,
            candles=frame.astype("float64"),
            source=self.provider_id,
            requested_at=requested_at,
            received_at=self._now().astimezone(timezone.utc),
            last_candle_time=frame.index[-1].to_pydatetime(),
            adjustment=adjustment,
        )

    def _request_json(self, path: str, params: dict[str, object]) -> dict:
        """GET *path* of the data address and return the JSON object of the answer."""
        try:
            response = self._session.get(_DATA_URL + path, params=params, headers=self._headers,
                                         timeout=_TIMEOUT, allow_redirects=False)
        except requests.exceptions.RequestException:
            # Not chained: the text of such an error can quote a header, and so a key.
            raise NetworkError("Failed to reach the Alpaca API") from None
        try:
            payload = response.json()
        except (ValueError, TypeError):
            payload = None
        if response.status_code != 200:
            message = payload.get("message") if isinstance(payload, dict) else None
            raise _classify_error(response.status_code, str(message or ""))
        if not isinstance(payload, dict):
            raise InvalidResponseError("Alpaca returned an answer that is not a JSON object")
        return payload
