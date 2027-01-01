"""Optional Yahoo Finance adapter for split-adjusted XIST daily candles.

Daily timestamps are exchange-local calendar labels reconstructed at UTC
midnight. ``Close`` with auto_adjust=False supplies the approved split-adjusted
series; dividend-inclusive ``Adj Close`` is never used. Session metadata is
enriched by MarketDataService, not inferred by this adapter.
"""
from __future__ import annotations

import importlib
import json
from datetime import datetime, timezone
from threading import RLock

import pandas as pd
import requests

from trade_tool.instruments import (
    AdjustmentPolicy, AssetClass, Instrument, ProviderInstrument, Timeframe,
)
from trade_tool.market_data.provider import (
    InsufficientDataError, InstrumentNotFoundError, InvalidResponseError,
    MarketDataResult, NetworkError, ProviderCapabilities, ProviderUnavailableError,
    RateLimitError, UnsupportedTimeframeError,
)
from trade_tool.market_data.validation import validate_daily_ohlcv


_HISTORY_LOCK = RLock()
_CAPABILITIES = ProviderCapabilities(
    provider="YAHOO_FINANCE", asset_classes=frozenset({AssetClass.EQUITY}),
    supported_timeframes=frozenset({Timeframe("1d")}),
    supports_adjusted_ohlcv=True, max_lookback_candles=5000,
    max_instruments_per_request=1,
)


class YahooFinanceProvider:
    """Read-only daily adapter; importing/constructing it performs no I/O.

    Fewer candles than asked for are refused. With *short_history* the ones that there are
    come back; none at all stays ``InstrumentNotFoundError``.
    """

    def __init__(self, *, ticker_factory=None, short_history: bool = False):
        self._ticker_factory = ticker_factory
        self._short_history = short_history

    @property
    def provider_id(self) -> str:
        return _CAPABILITIES.provider

    @property
    def capabilities(self) -> ProviderCapabilities:
        return _CAPABILITIES

    def search_instruments(self, query, asset_class=None):
        raise NotImplementedError("YahooFinanceProvider does not support search")

    def resolve_instrument(self, instrument: Instrument) -> ProviderInstrument | None:
        if instrument.asset_class != AssetClass.EQUITY or instrument.venue != "XIST":
            return None
        return ProviderInstrument(instrument=instrument, provider=self.provider_id,
                                  provider_symbol=f"{instrument.symbol}.IS",
                                  provider_venue_id="IST")

    def supported_timeframes(self, provider_instrument: ProviderInstrument):
        if not isinstance(provider_instrument, ProviderInstrument):
            raise TypeError("provider_instrument must be ProviderInstrument")
        expected = self.resolve_instrument(provider_instrument.instrument)
        if expected is None or (
            provider_instrument.provider != expected.provider
            or provider_instrument.provider_symbol != expected.provider_symbol
            or provider_instrument.provider_venue_id != expected.provider_venue_id
        ):
            raise InvalidResponseError("Unsupported Yahoo Finance instrument mapping")
        return _CAPABILITIES.supported_timeframes

    def fetch_ohlcv(self, provider_instrument: ProviderInstrument, timeframe: Timeframe,
                    limit: int = 300, adjustment: AdjustmentPolicy = AdjustmentPolicy.RAW
                    ) -> MarketDataResult:
        self.supported_timeframes(provider_instrument)
        if not isinstance(timeframe, Timeframe):
            raise TypeError("timeframe must be Timeframe")
        if timeframe != Timeframe("1d"):
            raise UnsupportedTimeframeError("Yahoo Finance supports daily candles only")
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 5000:
            raise ValueError("limit must be an integer in 1..5000")
        if not isinstance(adjustment, AdjustmentPolicy):
            raise TypeError("adjustment must be AdjustmentPolicy")
        if adjustment != AdjustmentPolicy.SPLIT_ADJUSTED:
            raise NotImplementedError("Yahoo Finance supports SPLIT_ADJUSTED only")

        requested_at = datetime.now(timezone.utc)
        raw = self._history(provider_instrument.provider_symbol, limit)
        received_at = datetime.now(timezone.utc)
        candles = _normalize(raw)
        if len(candles) < limit and not self._short_history:
            raise InsufficientDataError(f"Yahoo Finance returned {len(candles)} candles; {limit} required")
        candles = candles.tail(limit).copy()
        return MarketDataResult(
            instrument=provider_instrument.instrument, timeframe=timeframe,
            candles=candles, source=self.provider_id, requested_at=requested_at,
            received_at=received_at, last_candle_time=candles.index[-1].to_pydatetime(),
            adjustment=adjustment,
        )

    def _history(self, symbol: str, limit: int):
        return request_history(
            symbol, ticker_factory=self._ticker_factory,
            interval="1d", period=f"{max(30, limit * 2)}d", start=None, end=None,
            prepost=False, actions=False, auto_adjust=False, back_adjust=False,
            repair=False, keepna=False, rounding=False, timeout=10.0,
        )


def request_history(symbol: str, *, ticker_factory=None, **options):
    """``Ticker(symbol).history(**options)`` of yfinance, one call at a time.

    yfinance is imported here, on the first call, and its errors are raised as market
    data errors. ``stock_history`` asks through this function too.
    """
    try:
        yf = importlib.import_module("yfinance")
    except ModuleNotFoundError as exc:
        if exc.name != "yfinance":
            raise
        if ticker_factory is None:
            raise ProviderUnavailableError("Install requirements-yahoo.txt to use Yahoo Finance") from exc
        yf = None

    rate_errors = (yf.exceptions.YFRateLimitError,) if yf is not None else ()
    missing_errors = (yf.exceptions.YFPricesMissingError, yf.exceptions.YFTzMissingError) if yf is not None else ()
    data_errors = (yf.exceptions.YFDataException,) if yf is not None else ()
    network_errors = (requests.exceptions.RequestException,)
    decode_errors = (json.JSONDecodeError, requests.exceptions.JSONDecodeError)
    try:
        curl_errors = importlib.import_module("curl_cffi.requests.exceptions")
    except ModuleNotFoundError as exc:
        if exc.name not in ("curl_cffi", "curl_cffi.requests", "curl_cffi.requests.exceptions"):
            raise
    else:
        network_errors += (curl_errors.RequestException,)

    # yfinance's exception visibility is process-global. Serialize the full
    # factory/history call and restore even on an unknown programming error.
    with _HISTORY_LOCK:
        previous = yf.config.debug.hide_exceptions if yf is not None else None
        try:
            if yf is not None:
                yf.config.debug.hide_exceptions = False
            factory = ticker_factory if ticker_factory is not None else yf.Ticker
            return factory(symbol).history(**options)
        except rate_errors as exc:
            raise RateLimitError("Yahoo Finance rate limit exceeded") from exc
        except missing_errors as exc:
            raise InstrumentNotFoundError("Yahoo Finance instrument has no price/timezone data") from exc
        except decode_errors as exc:
            raise InvalidResponseError("Yahoo Finance response decoding failed") from exc
        except network_errors as exc:
            raise NetworkError("Yahoo Finance request failed") from exc
        except data_errors as exc:
            raise ProviderUnavailableError("Yahoo Finance data unavailable") from exc
        finally:
            if yf is not None:
                yf.config.debug.hide_exceptions = previous


def _normalize(raw: pd.DataFrame) -> pd.DataFrame:
    if not isinstance(raw, pd.DataFrame):
        raise InvalidResponseError("Yahoo Finance history must be a DataFrame")
    if raw.empty:
        raise InstrumentNotFoundError("Yahoo Finance returned no candles")
    columns = ["Open", "High", "Low", "Close", "Volume"]
    if not raw.columns.is_unique or not set(columns).issubset(raw.columns):
        raise InvalidResponseError("Yahoo Finance history has missing or duplicate OHLCV columns")
    if not isinstance(raw.index, pd.DatetimeIndex) or raw.index.isna().any():
        raise InvalidResponseError("Yahoo Finance history has invalid daily timestamps")
    candles = raw[columns].copy()
    candles.columns = [name.lower() for name in columns]
    # Keep the exchange-local date, not the UTC date of local midnight.
    candles.index = pd.DatetimeIndex(pd.to_datetime(raw.index.date, utc=True))
    candles = candles.sort_index(kind="stable")
    candles = candles[~candles.index.duplicated(keep="last")]
    try:
        for column in candles:
            numeric = pd.to_numeric(candles[column], errors="raise")
            if pd.api.types.is_bool_dtype(numeric) or pd.api.types.is_complex_dtype(numeric):
                raise ValueError("OHLCV values must be real numbers, not bool or complex")
            candles[column] = numeric.astype("float64")
        validate_daily_ohlcv(candles)
    except (ValueError, TypeError) as exc:
        raise InvalidResponseError("Yahoo Finance returned invalid OHLCV data") from exc
    return candles
