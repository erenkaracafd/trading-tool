"""Deterministic application market-data composition (Phase 2A8B).

The single application composition boundary for market-data providers and
routing: ``build_application_market_data_service`` assembles the provider
registry and an explicit fail-closed route policy.

* Binance crypto (``CcxtCryptoProvider`` / ``CCXT_BINANCE``) is always
  registered — public market data, no key required.
* Twelve Data daily equities (``TwelveDataProvider`` / ``TWELVE_DATA``) are
  registered only when the caller supplies a non-empty, non-whitespace API
  key.  A missing or blank key yields a valid crypto-only service (no
  error is raised).
* Explicit ``YAHOO_FINANCE`` mode registers Yahoo for XIST only and rejects
  Twelve Data configuration. No other equity venue or fallback is routed.
* Alpaca daily candles (``AlpacaProvider`` / ``ALPACA``) are registered only
  when the caller supplies ``alpaca_keys``: equities on XNAS and XNYS and
  ETFs on ARCX.  This may stand beside the Yahoo mode, but not beside a
  Twelve Data key, which would give one market two sources.

The factory performs no environment lookup, no global singleton
construction, no disk write, no logging, and no secret persistence.  The
caller supplies the keys, and no key is ever exposed through repr,
exceptions, or returned metadata.

``DEFAULT_ROUTE_POLICY`` and callers that omit the explicit selector retain
their existing behavior.
"""

from __future__ import annotations

from trade_tool.instruments import AssetClass
from trade_tool.market_data.provider import MarketDataProvider
from trade_tool.market_data.providers.alpaca import AlpacaProvider
from trade_tool.market_data.providers.ccxt_crypto import (
    CcxtCryptoProvider,
    DataFetcher,
)
from trade_tool.market_data.providers.twelve_data import TwelveDataProvider
from trade_tool.market_data.service import (
    MarketDataService,
    RoutePolicy,
    RouteRule,
)

# Canonical MICs served by the Twelve Data daily-equity adapter.  The route
# policy enumerates them explicitly: equities on any other venue have no
# route (fail closed).
_EQUITY_VENUES: tuple[str, ...] = ("XIST", "XNAS", "XNYS")

# What the Alpaca adapter serves: US stocks and the funds of NYSE Arca, such as SPY.
_ALPACA_MARKETS: tuple[tuple[AssetClass, str], ...] = (
    (AssetClass.EQUITY, "XNAS"),
    (AssetClass.EQUITY, "XNYS"),
    (AssetClass.ETF, "ARCX"),
)


def build_application_market_data_service(
    *,
    twelve_data_api_key: str | None = None,
    ccxt_fetcher=None,
    twelve_data_session=None,
    xist_equity_provider: str | None = None,
    yahoo_ticker_factory=None,
    yahoo_short_history: bool = False,
    alpaca_keys: tuple[str, str] | None = None,
    alpaca_session=None,
) -> MarketDataService:
    """Build the application ``MarketDataService`` with deterministic routing.

    Args:
        twelve_data_api_key: Optional Twelve Data API key.  Twelve Data is
            registered only when this is a non-empty, non-whitespace
            string; ``None``, ``""``, or whitespace-only yields a valid
            crypto-only service (no error raised).
        ccxt_fetcher: Optional ``DataFetcher`` injection for deterministic
            tests.  When ``None`` the provider's normal production fetcher
            (``DataFetcher("binance")``) is created; constructing the ccxt
            exchange object is lazy and performs no network request.
        twelve_data_session: Optional requests-like HTTP session injection
            for deterministic tests.  Only used when Twelve Data is
            configured; construction performs no network request.
        xist_equity_provider: None preserves automatic key-based composition.
            TWELVE_DATA requires a nonblank key. YAHOO_FINANCE selects only
            XIST equities and rejects any Twelve Data key/session.
        yahoo_ticker_factory: Optional offline ticker injection, accepted only
            in explicit YAHOO_FINANCE mode.
        yahoo_short_history: Let Yahoo give the candles there are when they are
            fewer than asked for, accepted only in explicit YAHOO_FINANCE mode.
        alpaca_keys: Optional pair of Alpaca key ID and secret key.  ``None``
            routes nothing to Alpaca.  A blank part raises ``ValueError``, and
            so does a pair together with a Twelve Data key.
        alpaca_session: Optional requests-like HTTP session injection for
            deterministic tests.  Only used when ``alpaca_keys`` is given.

    Returns:
        A ``MarketDataService`` with an explicit fail-closed route policy:

        * CRYPTO + BINANCE → ``CCXT_BINANCE`` (always).
        * EQUITY + XIST/XNAS/XNYS → ``TWELVE_DATA`` (only when configured).
        * EQUITY + XIST → ``YAHOO_FINANCE`` (explicit Yahoo mode only).
        * EQUITY + XNAS/XNYS and ETF + ARCX → ``ALPACA`` (with
          ``alpaca_keys`` only).

        There is no default provider and no cross-market fallback:
        unsupported or unrouted instruments raise
        ``InstrumentNotFoundError`` before any provider is called.
    """
    if xist_equity_provider not in (None, "TWELVE_DATA", "YAHOO_FINANCE"):
        raise ValueError("Invalid xist_equity_provider selector")
    if yahoo_ticker_factory is not None and xist_equity_provider != "YAHOO_FINANCE":
        raise ValueError("yahoo_ticker_factory requires YAHOO_FINANCE mode")
    if yahoo_short_history and xist_equity_provider != "YAHOO_FINANCE":
        raise ValueError("yahoo_short_history requires YAHOO_FINANCE mode")
    has_twelve_key = isinstance(twelve_data_api_key, str) and bool(twelve_data_api_key.strip())
    if xist_equity_provider == "TWELVE_DATA" and not has_twelve_key:
        raise ValueError("TWELVE_DATA mode requires a nonblank API key")
    if xist_equity_provider == "YAHOO_FINANCE" and (
        twelve_data_api_key is not None or twelve_data_session is not None
    ):
        raise ValueError("YAHOO_FINANCE mode rejects Twelve Data configuration")
    if alpaca_keys is not None and has_twelve_key:
        raise ValueError("alpaca_keys and a Twelve Data key would be two sources for one market")

    providers: dict[str, MarketDataProvider] = {
        "CCXT_BINANCE": CcxtCryptoProvider(fetcher=ccxt_fetcher),
    }

    rules: list[RouteRule] = [
        RouteRule(
            provider="CCXT_BINANCE",
            asset_class=AssetClass.CRYPTO,
            venue="BINANCE",
        ),
    ]

    if xist_equity_provider == "YAHOO_FINANCE":
        from trade_tool.market_data.providers.yahoo_finance import YahooFinanceProvider

        providers["YAHOO_FINANCE"] = YahooFinanceProvider(
            ticker_factory=yahoo_ticker_factory, short_history=yahoo_short_history,
        )
        rules.append(RouteRule(provider="YAHOO_FINANCE", asset_class=AssetClass.EQUITY, venue="XIST"))
    elif has_twelve_key:
        providers["TWELVE_DATA"] = TwelveDataProvider(
            twelve_data_api_key,
            session=twelve_data_session,
        )
        for venue in _EQUITY_VENUES:
            rules.append(
                RouteRule(
                    provider="TWELVE_DATA",
                    asset_class=AssetClass.EQUITY,
                    venue=venue,
                )
            )

    if alpaca_keys is not None:
        key_id, secret_key = alpaca_keys
        providers["ALPACA"] = AlpacaProvider(key_id, secret_key, session=alpaca_session)
        rules.extend(
            RouteRule(provider="ALPACA", asset_class=asset_class, venue=venue)
            for asset_class, venue in _ALPACA_MARKETS
        )

    route_policy = RoutePolicy(rules=tuple(rules), default_provider=None)
    return MarketDataService(providers=providers, route_policy=route_policy)
