"""Market-data service — routing, resolution, and data-fetch orchestration.

Phase 2A3A: ``RouteRule``, ``RoutePolicy``, and ``MarketDataService``.
Phase 2A7A: deterministic service-level instrument search.
No concrete provider imports.  No string-parsing compatibility layer.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

from trade_tool.instruments import (
    AdjustmentPolicy,
    AssetClass,
    Instrument,
    InstrumentSearchResult,
    ProviderInstrument,
    Timeframe,
)
from trade_tool.market_data.provider import (
    InstrumentNotFoundError,
    InvalidResponseError,
    MarketDataProvider,
    MarketDataResult,
    ProviderUnavailableError,
    UnsupportedTimeframeError,
)
from trade_tool.market_data.sessions import get_venue_session
from trade_tool.market_data.timing import (
    classify_freshness_24_7,
    detect_gaps_24_7,
    is_last_candle_complete,
)

# ---------------------------------------------------------------------------
# RouteRule
# ---------------------------------------------------------------------------

_VENUE_RE = re.compile(r"^[A-Z][A-Z0-9]*$")


def _validate_non_empty_str(value: str, label: str) -> None:
    """*value* must be a non-empty, non-whitespace-only string."""
    if not isinstance(value, str) or not value.strip():
        raise ValueError(
            f"{label} must be a non-empty string, got {value!r}"
        )


@dataclass(frozen=True)
class RouteRule:
    """A single deterministic routing rule.

    Specificity tiers (highest to lowest):

    1. ``canonical_id`` — exact instrument match
    2. ``asset_class`` + ``venue`` — all instruments of that class on that venue
    3. ``asset_class`` only — all instruments of that class on any venue

    Tuple order is the tie-breaker **within** the same tier.
    """

    provider: str
    canonical_id: str | None = None
    asset_class: AssetClass | None = None
    venue: str | None = None

    def __post_init__(self) -> None:
        # provider
        _validate_non_empty_str(self.provider, "provider")

        # canonical_id (when supplied)
        if self.canonical_id is not None:
            _validate_non_empty_str(self.canonical_id, "canonical_id")

        # asset_class (when supplied)
        if self.asset_class is not None and not isinstance(self.asset_class, AssetClass):
            raise ValueError(
                f"asset_class must be AssetClass or None, "
                f"got {type(self.asset_class).__name__!r}"
            )

        # venue (when supplied) — canonical uppercase form consistent with
        # Instrument venue semantics
        if self.venue is not None:
            if not isinstance(self.venue, str) or not _VENUE_RE.match(self.venue):
                raise ValueError(
                    f"venue must be uppercase alphanumeric, got {self.venue!r}"
                )

        # ---------------------------------------------------------------
        # At least one selector
        # ---------------------------------------------------------------
        if (
            self.canonical_id is None
            and self.asset_class is None
            and self.venue is None
        ):
            raise ValueError(
                "RouteRule must have at least one selector: "
                "canonical_id, asset_class, or venue"
            )

        # Venue-only is NOT allowed — the precedence table has no venue-only tier
        if (
            self.venue is not None
            and self.canonical_id is None
            and self.asset_class is None
        ):
            raise ValueError(
                "venue-only RouteRule is not allowed; "
                "combine venue with asset_class or canonical_id"
            )


# ---------------------------------------------------------------------------
# Routing helpers
# ---------------------------------------------------------------------------


def _rule_tier(rule: RouteRule) -> int:
    """Return the specificity tier of *rule* (1, 2, or 3)."""
    if rule.canonical_id is not None:
        return 1
    if rule.asset_class is not None and rule.venue is not None:
        return 2
    # asset_class-only (venue-only already rejected at construction)
    return 3


def _rule_matches(rule: RouteRule, instrument: Instrument) -> bool:
    """Return True if every non-None selector on *rule* matches *instrument*."""
    if rule.canonical_id is not None and rule.canonical_id != instrument.canonical_id:
        return False
    if rule.asset_class is not None and rule.asset_class != instrument.asset_class:
        return False
    if rule.venue is not None and rule.venue != instrument.venue:
        return False
    return True


# ---------------------------------------------------------------------------
# RoutePolicy
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class RoutePolicy:
    """Ordered, deterministic provider routing.

    Rules are evaluated by specificity tier, not by tuple position.
    Within the same tier, tuple order is the tie-breaker.
    """

    rules: tuple[RouteRule, ...]
    default_provider: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.rules, tuple):
            raise TypeError(
                f"rules must be a tuple, got {type(self.rules).__name__!r}"
            )
        for i, rule in enumerate(self.rules):
            if not isinstance(rule, RouteRule):
                raise TypeError(
                    f"rules[{i}] must be RouteRule, "
                    f"got {type(rule).__name__!r}"
                )

        if self.default_provider is not None:
            _validate_non_empty_str(self.default_provider, "default_provider")

    # -- public ---------------------------------------------------------------

    def select_provider(self, instrument: Instrument) -> str:
        """Select a provider for *instrument* using deterministic precedence.

        Raises:
            InstrumentNotFoundError: no rule matches and no default configured.
        """
        # Group matching rules by specificity tier (preserving tuple order)
        tier_matches: dict[int, list[RouteRule]] = {1: [], 2: [], 3: []}

        for rule in self.rules:
            if not _rule_matches(rule, instrument):
                continue
            tier = _rule_tier(rule)
            tier_matches[tier].append(rule)

        # Highest-priority tier that has matches — first rule wins (tuple order)
        for tier in (1, 2, 3):
            if tier_matches[tier]:
                return tier_matches[tier][0].provider

        # Fallback
        if self.default_provider is not None:
            return self.default_provider

        raise InstrumentNotFoundError(
            f"No route for instrument {instrument.canonical_id!r}"
        )


# ---------------------------------------------------------------------------
# Default route policy — explicit, no implicit catch-all
# ---------------------------------------------------------------------------

DEFAULT_ROUTE_POLICY = RoutePolicy(
    rules=(
        RouteRule(
            provider="CCXT_BINANCE",
            asset_class=AssetClass.CRYPTO,
            venue="BINANCE",
        ),
    ),
    default_provider=None,
)
"""Default routing: Binance spot crypto → CCXT_BINANCE.

No default provider.  Equity, ETF, and index instruments will receive
``InstrumentNotFoundError`` until their own routes are configured.
"""


# ---------------------------------------------------------------------------
# MarketDataService
# ---------------------------------------------------------------------------


class MarketDataService:
    """Orchestrates provider routing, instrument resolution, and data fetching.

    Responsibilities:

    * Route an ``Instrument`` to a ``provider_id`` via ``RoutePolicy``.
    * Lazily resolve ``Instrument → ProviderInstrument`` with a session-lifetime
      mapping cache.
    * Enforce the provider's supported-timeframe contract before fetching.
    * Delegate ``fetch_ohlcv`` to the selected provider.
    * Validate the provider's returned result (instrument, timeframe,
      non-empty candle set, ``last_candle_time`` consistency) before use.
    * Enrich timing metadata (candle completion, freshness, gaps) for
      known 24/7 venues on an immutable wrapper.
    * Delegate ``search_instruments`` to capability-declared providers in
      deterministic order, validating, deduplicating, and sorting results.
    * Propagate provider errors without translation.

    Non-responsibilities (deferred):

    * Data-result caching (Phase 2A3+).
    * Session-awareness for non-24/7 venues (Phase 2A5+).
    * Search-result caching.
    * Provider fallback.
    * String-symbol parsing.
    * Any knowledge of ``WATCHLIST`` or concrete providers.
    """

    def __init__(
        self,
        providers: dict[str, MarketDataProvider],
        route_policy: RoutePolicy,
    ) -> None:
        """Create a service backed by *providers* and *route_policy*.

        *providers* keys must match each provider's ``provider_id`` property.
        Every value must satisfy the ``MarketDataProvider`` Protocol.
        """
        # -- validate providers dict ------------------------------------------
        if not isinstance(providers, dict):
            raise TypeError(
                f"providers must be a dict, got {type(providers).__name__!r}"
            )

        for key, provider in providers.items():
            if not isinstance(key, str) or not key.strip():
                raise ValueError(
                    f"provider registry key must be a non-empty string, "
                    f"got {key!r}"
                )
            if not isinstance(provider, MarketDataProvider):
                raise TypeError(
                    f"providers[{key!r}] must satisfy MarketDataProvider "
                    f"Protocol, got {type(provider).__name__!r}"
                )
            if provider.provider_id != key:
                raise ValueError(
                    f"providers[{key!r}].provider_id is "
                    f"{provider.provider_id!r}; must equal registry key {key!r}"
                )

        # -- validate route_policy --------------------------------------------
        if not isinstance(route_policy, RoutePolicy):
            raise TypeError(
                f"route_policy must be RoutePolicy, "
                f"got {type(route_policy).__name__!r}"
            )

        self._providers = providers
        self._route_policy = route_policy

        # Mapping cache: (canonical_id, provider_id) → ProviderInstrument | None
        #
        # ``None`` means the provider authoritatively returned ``None`` from
        # ``resolve_instrument`` — this instrument is genuinely unsupported by
        # this provider.  We cache that negative result so we do not keep
        # calling ``resolve_instrument`` for the same (instrument, provider).
        #
        # Transient errors (``MarketDataError`` subclasses raised by
        # ``resolve_instrument``) are **NOT** cached — only a successful
        # return (including ``None``) goes into the cache.
        self._mapping_cache: dict[tuple[str, str], ProviderInstrument | None] = {}

    # -- public ---------------------------------------------------------------

    def fetch_ohlcv(
        self,
        instrument: Instrument,
        timeframe: Timeframe,
        limit: int = 300,
        adjustment: AdjustmentPolicy = AdjustmentPolicy.RAW,
    ) -> MarketDataResult:
        """Fetch normalised OHLCV for *instrument*.

        The requested *timeframe* is validated against the routed provider's
        authoritative ``supported_timeframes`` before any fetch.  After a
        successful fetch, the returned result is validated: the instrument
        and timeframe must match the request, the candle set must be
        non-empty, and ``last_candle_time`` must match the final candle's
        open time.  For known 24/7 venues the result is then enriched with
        timing metadata (candle completion, freshness, gaps).  Enrichment
        never mutates the provider's ``MarketDataResult``: a new wrapper is
        returned that shares the same ``candles`` DataFrame.

        Args:
            instrument: Canonical instrument to fetch data for.
            timeframe: Candle interval.
            limit: Maximum number of candles to request.
            adjustment: Price adjustment policy (only ``RAW`` in Phase 2A3).

        Returns:
            ``MarketDataResult`` wrapper around the provider's result,
            enriched with timing metadata for known 24/7 venues and sharing
            the provider's ``candles`` DataFrame.

        Raises:
            TypeError: invalid argument types.
            ValueError: *limit* is not a positive integer.
            InstrumentNotFoundError: no route or instrument not supported.
            UnsupportedTimeframeError: *timeframe* is not in the provider's
                ``supported_timeframes`` for this instrument.
            ProviderUnavailableError: routed provider not in registry.
            InvalidResponseError: provider returned a result for a different
                instrument or timeframe, an empty candle set, an
                inconsistent ``last_candle_time``, or timing metadata that
                could not be derived from the returned timestamps.
            ``MarketDataError`` subclasses: propagated from provider.
        """
        # -- lightweight argument validation ----------------------------------
        if not isinstance(instrument, Instrument):
            raise TypeError(
                f"instrument must be Instrument, got {type(instrument).__name__!r}"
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

        provider_id = self._route_policy.select_provider(instrument)
        provider = self._get_provider(provider_id)
        pi = self._resolve_provider_instrument(instrument, provider_id)

        # -- supported-timeframe contract -------------------------------------
        supported = provider.supported_timeframes(pi)
        if timeframe not in supported:
            raise UnsupportedTimeframeError(
                f"Timeframe {timeframe!r} is not supported by provider "
                f"{provider_id!r} for {instrument.canonical_id!r}"
            )

        result = provider.fetch_ohlcv(pi, timeframe, limit, adjustment)

        # -- post-fetch validation and enrichment -----------------------------
        # Scope the try/except tightly around validation + enrichment only.
        # Errors raised here by the provider's malformed response or by the
        # timing functions are translated into InvalidResponseError.
        try:
            # -- response identity --------------------------------------------
            if result.instrument != instrument:
                raise InvalidResponseError(
                    f"Provider {provider_id!r} returned data for "
                    f"{result.instrument.canonical_id!r} instead of "
                    f"{instrument.canonical_id!r}"
                )
            if result.timeframe != timeframe:
                raise InvalidResponseError(
                    f"Provider {provider_id!r} returned timeframe "
                    f"{result.timeframe!r} instead of {timeframe!r}"
                )
            if len(result.candles) == 0:
                raise InvalidResponseError(
                    f"Provider {provider_id!r} returned no candles for "
                    f"{instrument.canonical_id!r}"
                )

            # -- last_candle_time vs final candle ------------------------------
            final_candle_time = result.candles.index[-1].to_pydatetime()
            if result.last_candle_time != final_candle_time:
                raise InvalidResponseError(
                    f"Provider {provider_id!r} returned last_candle_time "
                    f"{result.last_candle_time!r} inconsistent with the "
                    f"final candle {final_candle_time!r}"
                )

            # -- timing metadata for known 24/7 venues -------------------------
            # Identity validation above guarantees result.instrument is the
            # requested instrument, so its venue is authoritative.
            session = get_venue_session(result.instrument.venue)
            if session is not None and session.is_24_7:
                return replace(
                    result,
                    last_candle_complete=is_last_candle_complete(
                        result.last_candle_time, result.timeframe,
                        result.received_at,
                    ),
                    freshness=classify_freshness_24_7(
                        result.last_candle_time, result.timeframe,
                        result.received_at,
                    ),
                    has_gaps=detect_gaps_24_7(result.candles, result.timeframe),
                )
            # Unknown / non-24/7 venues: preserve provider-provided values
            # untouched on a distinct wrapper.
            return replace(result)
        except (TypeError, ValueError, IndexError) as exc:
            raise InvalidResponseError(
                f"Provider {provider_id!r} returned a malformed response: {exc}"
            ) from exc

    def resolve_provider_instrument(
        self,
        instrument: Instrument,
    ) -> ProviderInstrument:
        """Resolve *instrument* to a ``ProviderInstrument`` via the route policy.

        Returns:
            The resolved ``ProviderInstrument``.

        Raises:
            InstrumentNotFoundError: no route or provider does not map this
                instrument.
            ProviderUnavailableError: routed provider not in registry.
            InvalidResponseError: provider returned an inconsistent mapping.
        """
        if not isinstance(instrument, Instrument):
            raise TypeError(
                f"instrument must be Instrument, got {type(instrument).__name__!r}"
            )

        provider_id = self._route_policy.select_provider(instrument)
        self._get_provider(provider_id)  # validate existence
        return self._resolve_provider_instrument(instrument, provider_id)

    def search_instruments(
        self,
        query: str,
        asset_class: AssetClass | None = None,
        limit: int = 25,
    ) -> list[InstrumentSearchResult]:
        """Search capability-declared providers for *query*.

        Providers are consulted in deterministic ``provider_id`` order.
        Only providers whose capabilities declare ``supports_search`` are
        called; when *asset_class* is supplied, providers that do not
        declare it are skipped.  *query* and *asset_class* are passed
        through verbatim, and each eligible provider is called at most
        once.  Every returned item is validated (type, provider identity,
        instrument/mapping consistency, asset-class filter) before results
        are deduplicated on ``(canonical_id, provider_id)``, sorted by
        canonical ID, provider ID, then display name, and truncated to a
        single global *limit*.

        Args:
            query: Search text (non-empty; passed to providers unchanged).
            asset_class: Optional asset-class filter.
            limit: Maximum number of results to return.

        Returns:
            Validated, deduplicated, sorted search results (at most
            *limit* entries).

        Raises:
            TypeError: invalid argument types.
            ValueError: *query* is empty/whitespace-only or *limit* is not
                a positive integer.
            InvalidResponseError: provider returned a non-list result, a
                non-``InstrumentSearchResult`` item, an item whose
                provider or instrument mapping does not match, or an item
                violating the requested asset-class filter.
            ``MarketDataError`` subclasses: propagated from providers.
        """
        # -- argument validation ----------------------------------------------
        if not isinstance(query, str):
            raise TypeError(
                f"query must be str, got {type(query).__name__!r}"
            )
        if not query.strip():
            raise ValueError(
                f"query must be a non-empty string, got {query!r}"
            )
        if asset_class is not None and not isinstance(asset_class, AssetClass):
            raise TypeError(
                f"asset_class must be AssetClass or None, "
                f"got {type(asset_class).__name__!r}"
            )
        if isinstance(limit, bool) or not isinstance(limit, int) or limit <= 0:
            raise ValueError(
                f"limit must be a positive int, got {limit!r}"
            )

        # -- collect and validate provider results ----------------------------
        results: list[InstrumentSearchResult] = []
        for provider_id in sorted(self._providers):
            capabilities = self._providers[provider_id].capabilities
            if not capabilities.supports_search:
                continue
            if (
                asset_class is not None
                and asset_class not in capabilities.asset_classes
            ):
                continue

            # Provider exceptions propagate unchanged — no retry, no
            # fallback, no silent partial results.
            provider_results = self._providers[provider_id].search_instruments(
                query, asset_class
            )

            if not isinstance(provider_results, list):
                raise InvalidResponseError(
                    f"Provider {provider_id!r} returned "
                    f"{type(provider_results).__name__!r} instead of a "
                    f"list of search results"
                )
            for item in provider_results:
                if not isinstance(item, InstrumentSearchResult):
                    raise InvalidResponseError(
                        f"Provider {provider_id!r} returned a search item "
                        f"of type {type(item).__name__!r}, expected "
                        f"InstrumentSearchResult"
                    )
                if item.provider_instrument.provider != provider_id:
                    raise InvalidResponseError(
                        f"Provider {provider_id!r} returned a search "
                        f"result with provider="
                        f"{item.provider_instrument.provider!r}"
                    )
                if item.provider_instrument.instrument != item.instrument:
                    raise InvalidResponseError(
                        f"Provider {provider_id!r} returned a search "
                        f"result whose ProviderInstrument maps "
                        f"{item.provider_instrument.instrument.canonical_id!r} "
                        f"instead of {item.instrument.canonical_id!r}"
                    )
                if (
                    asset_class is not None
                    and item.instrument.asset_class != asset_class
                ):
                    raise InvalidResponseError(
                        f"Provider {provider_id!r} returned a "
                        f"{item.instrument.asset_class.value!r} instrument "
                        f"for a {asset_class.value!r} search"
                    )
                results.append(item)

        # -- deduplicate exact provider mappings ------------------------------
        seen: set[tuple[str, str]] = set()
        deduped: list[InstrumentSearchResult] = []
        for item in results:
            key = (
                item.instrument.canonical_id,
                item.provider_instrument.provider,
            )
            if key in seen:
                continue
            seen.add(key)
            deduped.append(item)

        # -- deterministic ordering + global limit ----------------------------
        deduped.sort(key=lambda r: (
            r.instrument.canonical_id,
            r.provider_instrument.provider,
            r.display_name,
        ))
        return deduped[:limit]

    # -- internal -------------------------------------------------------------

    def _get_provider(self, provider_id: str) -> MarketDataProvider:
        """Return the provider registered under *provider_id*.

        Raises:
            ProviderUnavailableError: *provider_id* is not in the registry.
        """
        if provider_id not in self._providers:
            raise ProviderUnavailableError(
                f"Provider {provider_id!r} is not in the service registry"
            )
        return self._providers[provider_id]

    def _resolve_provider_instrument(
        self,
        instrument: Instrument,
        provider_id: str,
    ) -> ProviderInstrument:
        """Resolve *instrument* via *provider_id*, with session-lifetime cache.

        ``None`` from ``provider.resolve_instrument`` is cached and treated as
        authoritative "not supported."  Transient errors are NOT cached.

        Raises:
            InstrumentNotFoundError: provider returned ``None`` (cached or fresh).
            InvalidResponseError: provider returned an inconsistent mapping.
        """
        cache_key = (instrument.canonical_id, provider_id)

        # -- cached path ------------------------------------------------------
        cached = self._mapping_cache.get(cache_key, _SENTINEL)
        if cached is not _SENTINEL:
            if cached is None:
                raise InstrumentNotFoundError(
                    f"Instrument {instrument.canonical_id!r} is not supported "
                    f"by provider {provider_id!r}"
                )
            return cached

        # -- resolve ----------------------------------------------------------
        provider = self._providers[provider_id]
        pi = provider.resolve_instrument(instrument)

        if pi is None:
            # Authoritative None — cache so we don't ask again
            self._mapping_cache[cache_key] = None
            raise InstrumentNotFoundError(
                f"Instrument {instrument.canonical_id!r} is not supported "
                f"by provider {provider_id!r}"
            )

        # -- mapping integrity ------------------------------------------------
        if pi.instrument != instrument:
            raise InvalidResponseError(
                f"Provider {provider_id!r} returned a ProviderInstrument "
                f"for {pi.instrument.canonical_id!r} instead of "
                f"{instrument.canonical_id!r}"
            )
        if pi.provider != provider_id:
            raise InvalidResponseError(
                f"Provider {provider_id!r} returned a ProviderInstrument "
                f"with provider={pi.provider!r}"
            )

        self._mapping_cache[cache_key] = pi
        return pi


# Sentinel for cache lookup distinguishing "not in cache" from cached None
_SENTINEL = object()
