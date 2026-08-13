"""Twelve Data daily-equity market-data adapter (offline-first).

Phase 2A5A: a ``MarketDataProvider``-compatible adapter for the Twelve Data
REST API (https://api.twelvedata.com) covering daily (EOD) OHLCV for
equities on BIST (``XIST``), NASDAQ (``XNAS``) and NYSE (``XNYS``).

Offline-first: the adapter performs no network I/O on its own.  Every HTTP
call goes through an injected ``session`` (a requests-like object), so tests
inject a fake transport and zero network calls are made.

Scope and honesty:

* Daily (EOD) data only — the adapter never advertises real-time prices,
  session completion, or session-aware gap detection.  XIST is an
  end-of-day market; completion/freshness/gap enrichment belongs to
  ``MarketDataService``.
* No caching, retry loops, schedulers, or marketing-plan limits (e.g. daily
  credit quotas) are baked into the adapter.
* ``RAW`` and ``SPLIT_ADJUSTED`` series are supported via the ``adjust``
  request parameter; ``TOTAL_RETURN`` is explicitly rejected.
* Daily values arrive as date-only strings (``YYYY-MM-DD``) in the
  exchange's local calendar.  They are normalized to UTC midnight solely
  to satisfy ``MarketDataResult``'s UTC index contract: the index is a
  canonical trading-day label, NOT the exact exchange session-open
  timestamp.  Time-bearing strings are rejected, never silently assigned
  a timezone.
* The API key is sent only via the ``Authorization`` header — never in
  the URL, query parameters, logs, or exception messages.
"""

from __future__ import annotations

import math
import re
from datetime import datetime, timezone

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
    InsufficientDataError,
    InvalidResponseError,
    MarketDataError,
    MarketDataResult,
    NetworkError,
    ProviderCapabilities,
    ProviderUnavailableError,
    RateLimitError,
    UnsupportedTimeframeError,
)


# ---------------------------------------------------------------------------
# Module-level constants
# ---------------------------------------------------------------------------

_TWELVE_DATA_CAPABILITIES = ProviderCapabilities(
    provider="TWELVE_DATA",
    asset_classes=frozenset({AssetClass.EQUITY}),
    supported_timeframes=frozenset({Timeframe("1d")}),
    supports_search=True,
    supports_intraday=False,
    supports_adjusted_ohlcv=True,
    supports_streaming=False,
)
"""Module-level immutable capabilities for TwelveDataProvider."""

# Canonical MIC (ISO 10383) -> Twelve Data ``exchange`` request parameter.
# Note: Twelve Data identifies the BIST venue (canonical ``XIST``) as
# ``BIST``.
_EXCHANGE_PARAMS: dict[str, str] = {
    "XIST": "BIST",
    "XNAS": "NASDAQ",
    "XNYS": "NYSE",
}

# Venue identifiers seen in ``symbol_search`` rows (ISO 10383 MICs and
# Twelve Data ``exchange`` display names) -> canonical MIC.  ``mic_code``
# is authoritative; the ``exchange`` display name is consulted only when
# ``mic_code`` is absent or malformed.  Anything outside this table is
# skipped, never guessed at.
_VENUE_TO_MIC: dict[str, str] = {
    "XIST": "XIST",
    "BIST": "XIST",
    "XNAS": "XNAS",
    "XNGS": "XNAS",
    "XNCM": "XNAS",
    "XNMS": "XNAS",
    "NASDAQ": "XNAS",
    "XNYS": "XNYS",
    "NYSE": "XNYS",
}

# Daily (EOD) values arrive as canonical trading-day labels; only strict
# ``YYYY-MM-DD`` strings are accepted.  Anything time-bearing (intraday
# timestamps, ISO strings, offsets) is rejected.
_DATE_ONLY_RE: re.Pattern[str] = re.compile(r"^\d{4}-\d{2}-\d{2}$")

# Twelve Data ``outputsize`` upper bound for ``time_series`` (documented
# maximum of the ``outputsize`` parameter).  Larger requested limits are
# clamped to this value.
_MAX_OUTPUTSIZE = 5000

# Twelve Data ``outputsize`` upper bound for ``symbol_search`` (documented
# maximum of the ``outputsize`` parameter).  Larger requested limits are
# clamped to this value.
_MAX_SEARCH_OUTPUTSIZE = 120

# ``symbol_search`` default ``outputsize`` when no limit is requested.
_DEFAULT_SEARCH_OUTPUTSIZE = 30

# AdjustmentPolicy -> Twelve Data ``adjust`` request parameter.
_ADJUSTMENT_PARAMS: dict[AdjustmentPolicy, str] = {
    AdjustmentPolicy.RAW: "none",
    AdjustmentPolicy.SPLIT_ADJUSTED: "splits",
}


# ---------------------------------------------------------------------------
# Error classification
# ---------------------------------------------------------------------------


def _classify_error(status: int, message: str) -> MarketDataError:
    """Map a Twelve Data HTTP status / API error code to a typed error.

    The raised message never includes the API key or any request parameter.
    """
    if status == 401:
        return AuthenticationError("Twelve Data rejected the API key")
    if status == 403:
        # 403 means the key/plan is valid but LACKS ACCESS to the
        # requested market or resource — not an invalid credential
        # (that is 401) and not a server failure (that is 5xx).
        return ProviderUnavailableError(
            "Twelve Data API key's plan does not grant access to the "
            "requested market or resource"
        )
    if status == 429:
        return RateLimitError("Twelve Data rate limit exceeded")
    if status == 404:
        return InstrumentNotFoundError(
            "Twelve Data could not find the requested instrument"
        )
    if status == 400:
        # Twelve Data also reports credit exhaustion as HTTP 400.
        lowered = message.lower()
        if "credit" in lowered or "quota" in lowered:
            return RateLimitError("Twelve Data API credits are exhausted")
        return InvalidResponseError(
            "Twelve Data rejected the request parameters"
        )
    return ProviderUnavailableError(
        f"Twelve Data API is unavailable (status {status})"
    )


# ---------------------------------------------------------------------------
# TwelveDataProvider
# ---------------------------------------------------------------------------


class TwelveDataProvider:
    """``MarketDataProvider`` adapter for Twelve Data daily equity OHLCV.

    Architecture::

        MarketDataService
                ↓
        TwelveDataProvider   ← this class
                ↓
        injected session (requests-like) — never created network traffic by
        the adapter itself in tests

    The adapter is intentionally thin: it validates inputs, performs one
    GET request per call, normalises the payload, and maps failures to the
    typed ``MarketDataError`` hierarchy.  There is no caching, retry loop,
    scheduler, or plan-upgrade logic.
    """

    def __init__(
        self,
        api_key: str,
        *,
        session=None,
        base_url: str = "https://api.twelvedata.com",
        timeout: float = 10.0,
    ) -> None:
        """Create a provider.

        Args:
            api_key: Twelve Data API key.  Never logged, never persisted,
                never included in exception messages.
            session: Injected HTTP transport with a requests-like ``get``.
                When ``None`` a ``requests.Session`` is created internally.
            base_url: Twelve Data API base URL.
            timeout: Finite request timeout in seconds (must be > 0).

        Raises:
            ValueError: *api_key* is missing or whitespace-only, or
                *timeout* is not a finite positive number of seconds.
        """
        if not isinstance(api_key, str) or not api_key.strip():
            raise ValueError(
                "api_key must be a non-empty, non-whitespace string"
            )
        if (
            isinstance(timeout, bool)
            or not isinstance(timeout, (int, float))
            or not math.isfinite(timeout)
            or timeout <= 0
        ):
            raise ValueError(
                "timeout must be a finite number of seconds greater than zero"
            )
        self._api_key = api_key
        self._session = session if session is not None else requests.Session()
        self._base_url = base_url.rstrip("/")
        self._timeout = timeout

    # -- MarketDataProvider properties ----------------------------------------

    @property
    def provider_id(self) -> str:
        return "TWELVE_DATA"

    @property
    def capabilities(self) -> ProviderCapabilities:
        return _TWELVE_DATA_CAPABILITIES

    # -- search ---------------------------------------------------------------

    def search_instruments(
        self,
        query: str,
        asset_class: AssetClass | None = None,
        *,
        limit: int | None = None,
    ) -> list[InstrumentSearchResult]:
        """Search Twelve Data for common stocks on the supported venues.

        Only rows whose ``instrument_type`` is ``"Common Stock"`` and whose
        canonical MIC is ``XIST``/``XNAS``/``XNYS`` are kept.  Malformed rows
        are skipped rather than guessed at.

        Args:
            query: Free-text symbol search.
            asset_class: Must be ``None`` or ``AssetClass.EQUITY``.
            limit: Maximum results.  ``None`` uses the API default (30);
                values above 120 are clamped to 120 (Twelve Data's
                ``symbol_search`` ``outputsize`` maximum).

        Returns:
            Deduplicated, deterministically ordered (by canonical id)
            search results, truncated to the effective limit.

        Raises:
            ValueError: *asset_class* is not ``EQUITY``, or *limit* is not a
                positive int (or ``None``).
            ``MarketDataError`` subclasses: Mapped from transport and API
                failures (``NetworkError``, ``AuthenticationError``,
                ``RateLimitError``, ``ProviderUnavailableError``, ...).
        """
        if asset_class is not None and asset_class != AssetClass.EQUITY:
            raise ValueError(
                f"TwelveDataProvider search supports AssetClass.EQUITY only, "
                f"got {asset_class!r}"
            )

        if limit is None:
            effective_limit = _DEFAULT_SEARCH_OUTPUTSIZE
        elif isinstance(limit, bool) or not isinstance(limit, int) or limit <= 0:
            raise ValueError(
                f"limit must be a positive int or None, got {limit!r}"
            )
        else:
            effective_limit = min(limit, _MAX_SEARCH_OUTPUTSIZE)

        payload, _requested_at, _received_at = self._request_json(
            "/symbol_search",
            {
                "symbol": query,
                "outputsize": effective_limit,
            },
        )

        if not isinstance(payload, dict):
            raise InvalidResponseError(
                "Twelve Data search response must be a JSON object"
            )
        if payload.get("status") != "ok":
            raise InvalidResponseError(
                "Twelve Data search response status is not 'ok'"
            )
        data = payload.get("data")
        if not isinstance(data, list):
            raise InvalidResponseError(
                "Twelve Data search response is missing a 'data' list"
            )

        found: dict[str, InstrumentSearchResult] = {}
        for row in data:
            result = self._build_search_result(row)
            if result is None:
                continue
            key = result.instrument.canonical_id
            if key not in found:
                found[key] = result
        results = sorted(
            found.values(), key=lambda r: r.instrument.canonical_id
        )
        return results[:effective_limit]

    @staticmethod
    def _build_search_result(
        row: object,
    ) -> InstrumentSearchResult | None:
        """Build a search result from one ``symbol_search`` row.

        Returns ``None`` when the row is not a common stock on a supported
        venue, or is malformed (missing symbol, unmappable exchange, missing
        instrument type or display name).
        """
        if not isinstance(row, dict):
            return None
        symbol = row.get("symbol")
        instrument_type = row.get("instrument_type")
        if not isinstance(symbol, str) or not symbol.strip():
            return None
        if instrument_type != "Common Stock":
            return None
        mic = TwelveDataProvider._canonical_mic(row)
        if mic is None:
            return None
        display_name = row.get("instrument_name") or symbol
        if not isinstance(display_name, str) or not display_name.strip():
            return None
        try:
            instrument = Instrument.equity(
                venue=mic, symbol=symbol, display_name=display_name
            )
        except ValueError:
            # Symbol cannot be represented canonically (e.g. contains
            # characters outside the canonical identity) — skip, never guess.
            return None
        provider_instrument = ProviderInstrument(
            instrument=instrument,
            provider="TWELVE_DATA",
            provider_symbol=symbol,
            provider_venue_id=_EXCHANGE_PARAMS[mic],
        )
        return InstrumentSearchResult(
            instrument=instrument,
            provider_instrument=provider_instrument,
            display_name=display_name,
        )

    @staticmethod
    def _canonical_mic(row: dict[str, object]) -> str | None:
        """Canonical MIC for a ``symbol_search`` row, or ``None`` if
        unmappable.  ``mic_code`` (ISO 10383) is authoritative — when
        present it is canonicalized via ``_VENUE_TO_MIC`` and the
        ``exchange`` display name is never consulted.  The display name is
        used only when ``mic_code`` is absent or malformed.  Anything
        outside the table is skipped, never guessed at."""
        mic_code = row.get("mic_code")
        if isinstance(mic_code, str) and mic_code.strip():
            return _VENUE_TO_MIC.get(mic_code.strip().upper())
        exchange = row.get("exchange")
        if isinstance(exchange, str) and exchange.strip():
            return _VENUE_TO_MIC.get(exchange.strip().upper())
        return None

    # -- resolve --------------------------------------------------------------

    def resolve_instrument(
        self,
        instrument: Instrument,
    ) -> ProviderInstrument | None:
        """Resolve a canonical ``Instrument`` to a ``ProviderInstrument``.

        Pure data transformation — no network call, no symbol existence
        check.  Only EQUITY instruments on ``XIST``/``XNAS``/``XNYS`` are
        resolved; anything else returns ``None`` (never reinterpreted).
        """
        if instrument.asset_class != AssetClass.EQUITY:
            return None
        exchange_param = _EXCHANGE_PARAMS.get(instrument.venue)
        if exchange_param is None:
            return None
        return ProviderInstrument(
            instrument=instrument,
            provider=self.provider_id,
            provider_symbol=instrument.symbol,
            provider_venue_id=exchange_param,
        )

    # -- supported_timeframes -------------------------------------------------

    def supported_timeframes(
        self,
        provider_instrument: ProviderInstrument,
    ) -> frozenset[Timeframe]:
        """Return supported timeframes for *provider_instrument*.

        Raises:
            InvalidResponseError: *provider_instrument* belongs to a
                different provider or references an unsupported instrument.
        """
        if provider_instrument.provider != self.provider_id:
            raise InvalidResponseError(
                f"TwelveDataProvider received a ProviderInstrument from "
                f"provider {provider_instrument.provider!r}"
            )
        inst = provider_instrument.instrument
        if (
            inst.asset_class != AssetClass.EQUITY
            or inst.venue not in _EXCHANGE_PARAMS
        ):
            raise InvalidResponseError(
                f"TwelveDataProvider does not support instrument "
                f"{inst.canonical_id!r}"
            )
        return _TWELVE_DATA_CAPABILITIES.supported_timeframes

    # -- fetch_ohlcv ----------------------------------------------------------

    def fetch_ohlcv(
        self,
        provider_instrument: ProviderInstrument,
        timeframe: Timeframe,
        limit: int = 300,
        adjustment: AdjustmentPolicy = AdjustmentPolicy.RAW,
    ) -> MarketDataResult:
        """Fetch normalised daily OHLCV via the Twelve Data API.

        Args:
            provider_instrument: Resolved provider mapping.
            timeframe: Candle interval.  Only ``Timeframe("1d")`` is
                supported.
            limit: Maximum candles to request.  Positive int; values above
                5000 are clamped to 5000 (Twelve Data's documented
                ``outputsize`` maximum).
            adjustment: Price adjustment policy.  ``RAW`` maps to
                ``adjust=none`` and ``SPLIT_ADJUSTED`` maps to
                ``adjust=splits``; ``TOTAL_RETURN`` is explicitly
                unsupported and never silently falls back.

        Returns:
            ``MarketDataResult`` with UTC-indexed daily candles.  The UTC
            index is a normalized trading-day label (UTC midnight): daily
            values arrive as date-only strings in the exchange's local
            calendar, NOT as the exact exchange session-open timestamp.

        Raises:
            TypeError: Invalid argument types.
            ValueError: *limit* is not a positive integer.
            UnsupportedTimeframeError: *timeframe* is not daily.
            NotImplementedError: *adjustment* is ``TOTAL_RETURN``.
            ``MarketDataError`` subclasses: Mapped from transport and API
                failures (``NetworkError``, ``AuthenticationError``,
                ``RateLimitError``, ``InstrumentNotFoundError``,
                ``InvalidResponseError``, ``InsufficientDataError``, ...).
        """
        # -- input validation -------------------------------------------------
        if not isinstance(provider_instrument, ProviderInstrument):
            raise TypeError(
                f"provider_instrument must be ProviderInstrument, "
                f"got {type(provider_instrument).__name__!r}"
            )
        if provider_instrument.provider != self.provider_id:
            raise InvalidResponseError(
                f"TwelveDataProvider received a ProviderInstrument from "
                f"provider {provider_instrument.provider!r}"
            )
        inst = provider_instrument.instrument
        exchange_param = _EXCHANGE_PARAMS.get(inst.venue)
        if inst.asset_class != AssetClass.EQUITY or exchange_param is None:
            raise InvalidResponseError(
                f"TwelveDataProvider does not support instrument "
                f"{inst.canonical_id!r}"
            )

        if not isinstance(timeframe, Timeframe):
            raise TypeError(
                f"timeframe must be Timeframe, got {type(timeframe).__name__!r}"
            )
        if timeframe != Timeframe("1d"):
            raise UnsupportedTimeframeError(
                f"TwelveDataProvider supports Timeframe('1d') only, "
                f"got {timeframe!r}"
            )

        if isinstance(limit, bool) or not isinstance(limit, int) or limit <= 0:
            raise ValueError(f"limit must be a positive int, got {limit!r}")
        outputsize = min(limit, _MAX_OUTPUTSIZE)

        if not isinstance(adjustment, AdjustmentPolicy):
            raise TypeError(
                f"adjustment must be AdjustmentPolicy, "
                f"got {type(adjustment).__name__!r}"
            )
        if adjustment == AdjustmentPolicy.TOTAL_RETURN:
            raise NotImplementedError(
                "TwelveDataProvider explicitly does not support "
                "AdjustmentPolicy.TOTAL_RETURN"
            )
        adjust_param = _ADJUSTMENT_PARAMS[adjustment]

        # -- request ----------------------------------------------------------
        payload, requested_at, received_at = self._request_json(
            "/time_series",
            {
                "symbol": provider_instrument.provider_symbol,
                "interval": "1day",
                "exchange": exchange_param,
                "outputsize": outputsize,
                "order": "asc",
                "adjust": adjust_param,
            },
        )

        # -- success-body validation -------------------------------------------
        if not isinstance(payload, dict):
            raise InvalidResponseError(
                "Twelve Data response must be a JSON object"
            )
        if payload.get("status") != "ok":
            raise InvalidResponseError(
                "Twelve Data response status is not 'ok'"
            )
        values = payload.get("values")
        if not isinstance(values, list):
            raise InvalidResponseError(
                "Twelve Data response is missing a 'values' list"
            )
        if not values:
            raise InsufficientDataError("Twelve Data returned no candles")

        # -- normalization -----------------------------------------------------
        parsed_rows: list[dict[str, object]] = []
        datetimes: list[object] = []
        for row in values:
            if not isinstance(row, dict):
                raise InvalidResponseError(
                    "Twelve Data values must be JSON objects"
                )
            try:
                parsed_rows.append(
                    {
                        "open": row["open"],
                        "high": row["high"],
                        "low": row["low"],
                        "close": row["close"],
                        "volume": row["volume"],
                    }
                )
                raw_datetime = row["datetime"]
            except KeyError:
                raise InvalidResponseError(
                    "Twelve Data values are missing required OHLCV fields"
                )
            # Daily values are canonical trading-day labels: accept ONLY
            # strict ``YYYY-MM-DD`` strings.  Anything time-bearing
            # (intraday timestamps, ISO strings, offsets) is rejected —
            # never silently assigned a timezone.
            if not isinstance(raw_datetime, str) or not _DATE_ONLY_RE.match(
                raw_datetime
            ):
                raise InvalidResponseError(
                    "Twelve Data returned a malformed or unexpected "
                    "intraday timestamp"
                )
            datetimes.append(raw_datetime)

        df = pd.DataFrame(
            parsed_rows, columns=["open", "high", "low", "close", "volume"]
        )
        # ``YYYY-MM-DD`` strings parse to UTC midnight; the index is a
        # normalized trading-day label for the trading day, NOT the exact
        # exchange session-open timestamp.
        try:
            index = pd.to_datetime(datetimes, utc=True)
        except (ValueError, TypeError) as e:
            raise InvalidResponseError(
                "Twelve Data returned malformed candle datetimes"
            ) from e
        if index.isna().any():
            raise InvalidResponseError(
                "Twelve Data returned malformed candle datetimes"
            )
        df.index = pd.DatetimeIndex(index)
        df = df.sort_index()
        df = df[~df.index.duplicated(keep="last")]
        for column in ("open", "high", "low", "close", "volume"):
            df[column] = pd.to_numeric(df[column], errors="coerce")
        if df.isna().any().any():
            raise InvalidResponseError(
                "Twelve Data returned non-numeric OHLCV values"
            )
        df = df.astype("float64")

        # -- build result -----------------------------------------------------
        # Raw adapter output: this provider supplies only normalised daily
        # OHLCV, identity, source, request/receive timestamps, final candle
        # time, and the requested adjustment.  Completion/freshness/gap
        # values stay at their raw dataclass defaults (has_gaps=False,
        # last_candle_complete=True, freshness=UNKNOWN) until
        # MarketDataService validates and enriches the result.  Direct
        # provider output must not be treated as session-aware metadata or
        # real-time freshness — XIST is an EOD/daily market.
        return MarketDataResult(
            instrument=inst,
            timeframe=timeframe,
            candles=df,
            source="TWELVE_DATA",
            requested_at=requested_at,
            received_at=received_at,
            last_candle_time=df.index[-1].to_pydatetime(),
            adjustment=adjustment,
        )

    # -- shared HTTP helper ---------------------------------------------------

    def _request_json(
        self, endpoint: str, params: dict[str, object]
    ) -> tuple[object, datetime, datetime]:
        """GET *endpoint* and return ``(payload, requested_at, received_at)``.

        The API key is sent only via the ``Authorization`` header — never
        in the URL, query parameters, logs, or any raised message; request
        parameters are never echoed either.  Transport failures and API
        error bodies map to typed ``MarketDataError`` subclasses.
        """
        requested_at = datetime.now(timezone.utc)
        try:
            response = self._session.get(
                self._base_url + endpoint,
                params=params,
                headers={"Authorization": f"apikey {self._api_key}"},
                timeout=self._timeout,
            )
        except requests.exceptions.RequestException as e:
            raise NetworkError("Failed to reach the Twelve Data API") from e
        received_at = datetime.now(timezone.utc)

        try:
            payload = response.json()
        except (ValueError, TypeError) as e:
            if response.status_code != 200:
                self._raise_classified(response.status_code, "", None)
            raise InvalidResponseError(
                "Twelve Data returned a response that is not valid JSON"
            ) from e

        body_code: int | None = None
        body_message = ""
        if isinstance(payload, dict):
            code = payload.get("code")
            if isinstance(code, int):
                body_code = code
            message = payload.get("message")
            if isinstance(message, str):
                body_message = message

        # HTTP status errors are mapped with the JSON-body message (when
        # present) chained from the requests HTTPError.
        if response.status_code != 200:
            cause: BaseException | None = None
            raise_for_status = getattr(response, "raise_for_status", None)
            if callable(raise_for_status):
                try:
                    raise_for_status()
                except requests.exceptions.HTTPError as e:
                    cause = e
            self._raise_classified(response.status_code, body_message, cause)

        # Twelve Data reports API-level errors as HTTP 200 with an error
        # body; the body code is mapped with the same rules.
        if body_code is not None:
            self._raise_classified(body_code, body_message, None)

        return payload, requested_at, received_at

    @staticmethod
    def _raise_classified(
        status: int, message: str, cause: BaseException | None
    ) -> None:
        """Raise the typed error for a Twelve Data status/error code."""
        raise _classify_error(status, message) from cause
