"""Market data fetching via ccxt — public OHLCV from exchanges.

This is the existing DataFetcher implementation moved from the old
``trade_tool/market_data.py`` module.  Behaviour is preserved exactly.

Phase 2A3B adds ``CcxtCryptoProvider``, a ``MarketDataProvider`` wrapper
around ``DataFetcher``.  ``DataFetcher`` itself is unchanged.
"""

from __future__ import annotations

import sys
from datetime import datetime, timezone

import pandas as pd

from trade_tool.config import DEFAULT_LIMIT
from trade_tool.instruments import (
    AdjustmentPolicy,
    AssetClass,
    Instrument,
    InstrumentSearchResult,
    MarketType,
    ProviderInstrument,
    Timeframe,
)
from trade_tool.market_data.provider import (
    InstrumentNotFoundError,
    InsufficientDataError,
    InvalidResponseError,
    MarketDataProvider,
    MarketDataResult,
    NetworkError,
    ProviderCapabilities,
    ProviderUnavailableError,
)

try:
    import ccxt
except ImportError:
    print("Missing dependency 'ccxt'. Install with: pip install ccxt")
    sys.exit(1)


class DataFetcher:
    """Wraps ccxt to fetch public OHLCV data for one or many symbols.

    A single exchange instance is reused across all symbols so ccxt's
    built-in rate limiter (enableRateLimit=True) paces every call
    automatically — no manual sleeping required.
    """

    def __init__(self, exchange_id: str = "binance"):
        exchange_class = getattr(ccxt, exchange_id)
        self.exchange = exchange_class({"enableRateLimit": True})

    def fetch_ohlcv(self, symbol: str, timeframe: str, limit: int = DEFAULT_LIMIT) -> pd.DataFrame:
        """Fetch candles for a single symbol and return a clean, indexed DataFrame.

        Raises:
            RuntimeError: wraps any ccxt/network error with a clear message.
        """
        try:
            raw = self.exchange.fetch_ohlcv(symbol, timeframe=timeframe, limit=limit)
        except ccxt.BadSymbol as e:
            raise RuntimeError(f"Unknown trading pair '{symbol}' on {self.exchange.id}.") from e
        except ccxt.NetworkError as e:
            raise RuntimeError(f"Network error while contacting {self.exchange.id}: {e}") from e
        except ccxt.ExchangeError as e:
            raise RuntimeError(f"Exchange error from {self.exchange.id}: {e}") from e
        except Exception as e:  # noqa: BLE001 - surface anything unexpected clearly
            raise RuntimeError(f"Unexpected error fetching OHLCV data: {e}") from e

        if not raw:
            raise RuntimeError(f"No OHLCV data returned for {symbol} @ {timeframe}.")
        if len(raw) < 3:
            raise RuntimeError(f"Too few candles returned for {symbol} @ {timeframe} to evaluate signals.")

        df = pd.DataFrame(raw, columns=["timestamp", "open", "high", "low", "close", "volume"])
        df["timestamp"] = pd.to_datetime(df["timestamp"], unit="ms", utc=True)
        df.set_index("timestamp", inplace=True)
        return df

    def fetch_all(self, symbols: list[str], timeframe: str, limit: int = DEFAULT_LIMIT
                   ) -> tuple[dict[str, pd.DataFrame], dict[str, str]]:
        """Fetch OHLCV for every symbol in the watchlist.

        A failure on one symbol never aborts the scan — it's captured in the
        `errors` dict and the remaining symbols are still fetched.
        """
        data: dict[str, pd.DataFrame] = {}
        errors: dict[str, str] = {}
        for symbol in symbols:
            try:
                data[symbol] = self.fetch_ohlcv(symbol, timeframe, limit)
            except RuntimeError as e:
                errors[symbol] = str(e)
        return data, errors


# ---------------------------------------------------------------------------
# Immutable capabilities constant (reused across instances)
# ---------------------------------------------------------------------------

_CCXT_CAPABILITIES = ProviderCapabilities(
    provider="CCXT_BINANCE",
    asset_classes=frozenset({AssetClass.CRYPTO}),
    supported_timeframes=frozenset({
        Timeframe("15m"),
        Timeframe("1h"),
        Timeframe("4h"),
        Timeframe("1d"),
    }),
    supports_search=False,
    supports_intraday=True,
    supports_adjusted_ohlcv=False,
    supports_streaming=False,
    max_lookback_candles=None,
    rate_limit_requests_per_second=None,
    max_instruments_per_request=None,
)
"""Module-level immutable capabilities for CcxtCryptoProvider."""


# ---------------------------------------------------------------------------
# Error translation helper
# ---------------------------------------------------------------------------


def _translate_datafetcher_error(error: RuntimeError) -> "MarketDataError":
    """Translate a ``RuntimeError`` from ``DataFetcher`` to a typed
    ``MarketDataError`` subclass based on the characterized message prefix.

    Preserves exception chaining: the returned error has *error* as its
    ``__cause__``.
    """
    msg = str(error)

    if msg.startswith("Unknown trading pair"):
        exc: MarketDataError = InstrumentNotFoundError(msg)
    elif msg.startswith("Network error while contacting"):
        exc = NetworkError(msg)
    elif msg.startswith("Exchange error from"):
        exc = ProviderUnavailableError(msg)
    elif msg.startswith("No OHLCV data returned"):
        exc = InsufficientDataError(msg)
    elif msg.startswith("Too few candles returned"):
        exc = InsufficientDataError(msg)
    elif msg.startswith("Unexpected error fetching OHLCV data"):
        exc = InvalidResponseError(msg)
    else:
        exc = InvalidResponseError(msg)

    return exc


# ---------------------------------------------------------------------------
# CcxtCryptoProvider
# ---------------------------------------------------------------------------


class CcxtCryptoProvider:
    """``MarketDataProvider`` wrapping ``DataFetcher`` for Binance spot crypto.

    Architecture::

        MarketDataService
                ↓
        CcxtCryptoProvider   ← this class
                ↓
        DataFetcher          ← unchanged legacy adapter
                ↓
        ccxt

    ``DataFetcher`` is never modified.  This provider translates between the
    new typed domain model and the legacy string-based ``DataFetcher`` API.
    """

    def __init__(self, fetcher: DataFetcher | None = None) -> None:
        """Create a provider.

        Args:
            fetcher: Optional ``DataFetcher`` instance for test injection.
                     When ``None``, creates ``DataFetcher("binance")``.
        """
        self._fetcher = fetcher if fetcher is not None else DataFetcher("binance")

    # -- MarketDataProvider properties ----------------------------------------

    @property
    def provider_id(self) -> str:
        return "CCXT_BINANCE"

    @property
    def capabilities(self) -> ProviderCapabilities:
        return _CCXT_CAPABILITIES

    # -- search ---------------------------------------------------------------

    def search_instruments(
        self,
        query: str,
        asset_class: AssetClass | None = None,
    ) -> list[InstrumentSearchResult]:
        """Search is not supported.

        Raises:
            NotImplementedError: Always.  Check ``capabilities.supports_search``
                before calling.
        """
        raise NotImplementedError(
            "CcxtCryptoProvider does not support instrument search. "
            "Check capabilities.supports_search before calling."
        )

    # -- resolve --------------------------------------------------------------

    def resolve_instrument(
        self,
        instrument: Instrument,
    ) -> ProviderInstrument | None:
        """Resolve a canonical ``Instrument`` to a ``ProviderInstrument``.

        Pure data transformation — no network call, no symbol existence check.

        Returns:
            ``ProviderInstrument`` for Binance SPOT crypto, or ``None`` if the
            instrument is not a Binance SPOT crypto instrument.
        """
        if (
            instrument.asset_class != AssetClass.CRYPTO
            or instrument.venue != "BINANCE"
            or instrument.market_type != MarketType.SPOT
        ):
            return None

        provider_symbol = (
            f"{instrument.base_currency}/{instrument.quote_currency}"
        )
        return ProviderInstrument(
            instrument=instrument,
            provider=self.provider_id,
            provider_symbol=provider_symbol,
            provider_venue_id="binance",
        )

    # -- supported_timeframes -------------------------------------------------

    def supported_timeframes(
        self,
        provider_instrument: ProviderInstrument,
    ) -> frozenset[Timeframe]:
        """Return supported timeframes for *provider_instrument*.

        Raises:
            InvalidResponseError: *provider_instrument* belongs to a different
                provider or references an unsupported instrument.
        """
        if provider_instrument.provider != self.provider_id:
            raise InvalidResponseError(
                f"CcxtCryptoProvider received a ProviderInstrument from "
                f"provider {provider_instrument.provider!r}"
            )
        inst = provider_instrument.instrument
        if (
            inst.asset_class != AssetClass.CRYPTO
            or inst.venue != "BINANCE"
            or inst.market_type != MarketType.SPOT
        ):
            raise InvalidResponseError(
                f"CcxtCryptoProvider does not support instrument "
                f"{inst.canonical_id!r}"
            )
        return _CCXT_CAPABILITIES.supported_timeframes

    # -- fetch_ohlcv ----------------------------------------------------------

    def fetch_ohlcv(
        self,
        provider_instrument: ProviderInstrument,
        timeframe: Timeframe,
        limit: int = 300,
        adjustment: AdjustmentPolicy = AdjustmentPolicy.RAW,
    ) -> MarketDataResult:
        """Fetch normalised OHLCV via the wrapped ``DataFetcher``.

        Args:
            provider_instrument: Resolved provider mapping.
            timeframe: Candle interval.
            limit: Maximum candles to request.
            adjustment: Price adjustment policy.  Only ``RAW`` is supported.

        Returns:
            ``MarketDataResult`` with UTC-indexed candles.

        Raises:
            TypeError: Invalid argument types.
            ValueError: *limit* is not a positive integer.
            NotImplementedError: *adjustment* is not ``RAW``.
            ``MarketDataError`` subclasses: Translated from ``DataFetcher``
                ``RuntimeError``.
        """
        # -- input validation -------------------------------------------------
        if not isinstance(provider_instrument, ProviderInstrument):
            raise TypeError(
                f"provider_instrument must be ProviderInstrument, "
                f"got {type(provider_instrument).__name__!r}"
            )
        if provider_instrument.provider != self.provider_id:
            raise InvalidResponseError(
                f"CcxtCryptoProvider received a ProviderInstrument from "
                f"provider {provider_instrument.provider!r}"
            )

        inst = provider_instrument.instrument
        if (
            inst.asset_class != AssetClass.CRYPTO
            or inst.venue != "BINANCE"
            or inst.market_type != MarketType.SPOT
        ):
            raise InvalidResponseError(
                f"CcxtCryptoProvider does not support instrument "
                f"{inst.canonical_id!r}"
            )

        if not isinstance(timeframe, Timeframe):
            raise TypeError(
                f"timeframe must be Timeframe, got {type(timeframe).__name__!r}"
            )

        if isinstance(limit, bool) or not isinstance(limit, int) or limit <= 0:
            raise ValueError(
                f"limit must be a positive int, got {limit!r}"
            )

        if not isinstance(adjustment, AdjustmentPolicy):
            raise TypeError(
                f"adjustment must be AdjustmentPolicy, "
                f"got {type(adjustment).__name__!r}"
            )

        if adjustment != AdjustmentPolicy.RAW:
            raise NotImplementedError(
                f"CcxtCryptoProvider supports AdjustmentPolicy.RAW only, "
                f"got {adjustment}"
            )

        # -- fetch via DataFetcher --------------------------------------------
        requested_at = datetime.now(timezone.utc)
        try:
            df = self._fetcher.fetch_ohlcv(
                provider_instrument.provider_symbol,
                timeframe.value,
                limit,
            )
        except RuntimeError as e:
            raise _translate_datafetcher_error(e) from e
        received_at = datetime.now(timezone.utc)

        # -- build result -----------------------------------------------------
        # Raw adapter output: this provider supplies only normalised OHLCV,
        # identity, source, request/receive timestamps, final candle time, and
        # adjustment.  Completion/freshness/gap values stay at their raw
        # dataclass defaults (has_gaps=False, last_candle_complete=True,
        # freshness=UNKNOWN) until MarketDataService validates and enriches
        # the result.  Direct provider output must not be treated as
        # session-aware metadata.
        return MarketDataResult(
            instrument=inst,
            timeframe=timeframe,
            candles=df,
            source=self.provider_id,
            requested_at=requested_at,
            received_at=received_at,
            last_candle_time=df.index[-1].to_pydatetime(),
            adjustment=AdjustmentPolicy.RAW,
        )
