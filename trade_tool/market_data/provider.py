"""Market-data provider contract — Protocol, result type, capabilities, errors.

Phase 2A2: contract only.  No routing, no service, no caching.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Protocol, runtime_checkable

import pandas as pd

from trade_tool.instruments import (
    AdjustmentPolicy,
    AssetClass,
    Instrument,
    InstrumentSearchResult,
    ProviderInstrument,
    Timeframe,
)

# ---------------------------------------------------------------------------
# Data freshness classification
# ---------------------------------------------------------------------------


from enum import Enum


class DataFreshness(Enum):
    """Authoritative data-freshness classification.

    Separated from candle completion (``last_candle_complete``).
    A forming candle may still be FRESH; a completed candle may be STALE.
    """

    FRESH = "fresh"
    STALE = "stale"
    UNKNOWN = "unknown"


# ---------------------------------------------------------------------------
# Provider capabilities
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ProviderCapabilities:
    """Immutable declaration of what a MarketDataProvider supports.

    ``supported_timeframes`` is advisory — the authoritative answer is
    ``provider.supported_timeframes(provider_instrument)``.
    """
    provider: str
    asset_classes: frozenset[AssetClass]
    supported_timeframes: frozenset[Timeframe] = frozenset()
    supports_search: bool = False
    supports_intraday: bool = False
    supports_adjusted_ohlcv: bool = False
    supports_streaming: bool = False
    max_lookback_candles: int | None = None
    rate_limit_requests_per_second: float | None = None
    max_instruments_per_request: int | None = None

    def __post_init__(self) -> None:
        # provider
        if not isinstance(self.provider, str) or not self.provider.strip():
            raise ValueError(
                f"provider must be a non-empty string, got {self.provider!r}")

        # asset_classes
        if not isinstance(self.asset_classes, frozenset):
            raise TypeError(
                f"asset_classes must be frozenset, got {type(self.asset_classes)}")
        if len(self.asset_classes) == 0:
            raise ValueError("asset_classes must not be empty")
        for ac in self.asset_classes:
            if not isinstance(ac, AssetClass):
                raise TypeError(
                    f"asset_classes must contain AssetClass values, got {ac!r}")

        # supported_timeframes
        if not isinstance(self.supported_timeframes, frozenset):
            raise TypeError(
                f"supported_timeframes must be frozenset, "
                f"got {type(self.supported_timeframes)}")
        for tf in self.supported_timeframes:
            if not isinstance(tf, Timeframe):
                raise TypeError(
                    f"supported_timeframes must contain Timeframe values, "
                    f"got {tf!r}")

        # bool flags
        for name in ("supports_search", "supports_intraday",
                     "supports_adjusted_ohlcv", "supports_streaming"):
            if not isinstance(getattr(self, name), bool):
                raise TypeError(f"{name} must be bool, "
                                f"got {type(getattr(self, name))}")

        # optional numeric fields
        self._validate_optional_int("max_lookback_candles",
                                     self.max_lookback_candles)
        self._validate_optional_int("max_instruments_per_request",
                                     self.max_instruments_per_request)
        self._validate_optional_number("rate_limit_requests_per_second",
                                        self.rate_limit_requests_per_second)

    @staticmethod
    def _validate_optional_int(name: str, value: int | None) -> None:
        if value is None:
            return
        if isinstance(value, bool) or not isinstance(value, int):
            raise TypeError(
                f"{name} must be int or None, got {type(value)}")
        if value <= 0:
            raise ValueError(f"{name} must be positive, got {value}")

    @staticmethod
    def _validate_optional_number(name: str,
                                   value: int | float | None) -> None:
        if value is None:
            return
        if isinstance(value, bool):
            raise TypeError(
                f"{name} must be int, float, or None, got bool")
        if not isinstance(value, (int, float)):
            raise TypeError(
                f"{name} must be int, float, or None, got {type(value)}")
        if value <= 0:
            raise ValueError(f"{name} must be positive, got {value}")


# ---------------------------------------------------------------------------
# MarketDataResult
# ---------------------------------------------------------------------------

_REQUIRED_COLUMNS = frozenset({"open", "high", "low", "close", "volume"})


def _is_utc_datetimeindex(idx: pd.Index) -> bool:
    return isinstance(idx, pd.DatetimeIndex) and idx.tz is not None and str(idx.tz) == "UTC"


def _is_utc_datetime(dt: datetime) -> bool:
    """Return True iff *dt* has a zero UTC offset (i.e. is actually UTC)."""
    if dt.tzinfo is None:
        return False
    offset = dt.tzinfo.utcoffset(dt)
    return offset is not None and offset == timedelta(0)


@dataclass
class MarketDataResult:
    """Normalised OHLCV result for a single instrument/timeframe.

    Only ``.candles`` is passed to indicators — indicator code never sees
    the metadata wrapper.
    """

    instrument: Instrument
    timeframe: Timeframe
    candles: pd.DataFrame
    source: str

    requested_at: datetime
    received_at: datetime
    last_candle_time: datetime

    has_gaps: bool = False
    last_candle_complete: bool = True

    adjustment: AdjustmentPolicy = AdjustmentPolicy.RAW
    freshness: DataFreshness = DataFreshness.UNKNOWN

    def __post_init__(self) -> None:
        # instrument + timeframe
        if not isinstance(self.instrument, Instrument):
            raise TypeError(f"instrument must be Instrument, got {type(self.instrument)}")
        if not isinstance(self.timeframe, Timeframe):
            raise TypeError(f"timeframe must be Timeframe, got {type(self.timeframe)}")

        # candles DataFrame
        if not isinstance(self.candles, pd.DataFrame):
            raise TypeError(f"candles must be a DataFrame, got {type(self.candles)}")
        missing = _REQUIRED_COLUMNS - set(self.candles.columns)
        if missing:
            raise ValueError(f"candles missing required columns: {sorted(missing)}")
        if not _is_utc_datetimeindex(self.candles.index):
            raise ValueError("candles index must be a timezone-aware UTC DatetimeIndex")
        if not self.candles.index.is_monotonic_increasing:
            raise ValueError("candles index must be sorted ascending")
        if self.candles.index.duplicated().any():
            raise ValueError("candles must not contain duplicate timestamps")

        # source
        if not isinstance(self.source, str) or not self.source.strip():
            raise ValueError(f"source must be a non-empty string, got {self.source!r}")

        # timestamps
        for label, val in [("requested_at", self.requested_at),
                           ("received_at", self.received_at),
                           ("last_candle_time", self.last_candle_time)]:
            if not isinstance(val, datetime):
                raise TypeError(f"{label} must be a datetime, got {type(val)}")
            if not _is_utc_datetime(val):
                raise ValueError(
                    f"{label} must be timezone-aware UTC, got {val!r}")

        # adjustment
        if not isinstance(self.adjustment, AdjustmentPolicy):
            raise TypeError(
                f"adjustment must be AdjustmentPolicy, got {type(self.adjustment)}")

        # freshness
        if not isinstance(self.freshness, DataFreshness):
            raise TypeError(
                f"freshness must be DataFreshness, got {type(self.freshness)}")


# ---------------------------------------------------------------------------
# MarketDataProvider Protocol
# ---------------------------------------------------------------------------


@runtime_checkable
class MarketDataProvider(Protocol):
    """Read-only market-data provider.  No trading, no order execution."""

    @property
    def provider_id(self) -> str: ...

    @property
    def capabilities(self) -> ProviderCapabilities: ...

    def search_instruments(
        self,
        query: str,
        asset_class: AssetClass | None = None,
    ) -> list[InstrumentSearchResult]: ...

    def resolve_instrument(
        self,
        instrument: Instrument,
    ) -> ProviderInstrument | None: ...

    def fetch_ohlcv(
        self,
        provider_instrument: ProviderInstrument,
        timeframe: Timeframe,
        limit: int = 300,
        adjustment: AdjustmentPolicy = AdjustmentPolicy.RAW,
    ) -> MarketDataResult: ...

    def supported_timeframes(
        self,
        provider_instrument: ProviderInstrument,
    ) -> frozenset[Timeframe]: ...


# ---------------------------------------------------------------------------
# Error hierarchy
# ---------------------------------------------------------------------------


class MarketDataError(Exception):
    """Base for all market-data errors."""


class InstrumentNotFoundError(MarketDataError):
    """Instrument not found or not supported by this provider."""


class UnsupportedTimeframeError(MarketDataError):
    """Timeframe not available for this instrument."""


class AuthenticationError(MarketDataError):
    """Credentials invalid or missing.  Do not blindly retry."""


class RateLimitError(MarketDataError):
    """Provider rate limit exceeded.  Retry with backoff may be appropriate."""


class NetworkError(MarketDataError):
    """Transient network failure.  Retry may be appropriate."""


class ProviderUnavailableError(MarketDataError):
    """Provider service outage or non-transient unavailability."""


class InvalidResponseError(MarketDataError):
    """Provider returned unparseable or malformed data."""


class InsufficientDataError(MarketDataError):
    """Fewer than minimum required candles returned."""
