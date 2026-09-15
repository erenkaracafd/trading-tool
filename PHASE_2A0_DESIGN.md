# Phase 2A0 — Multi-Market Data Contract

**Status:** Approved — architectural contract (historical design baseline)
**Phase:** 2A0 (design only — no implementation)
**Historical baseline:** commit `c4d5c48`, 299 tests, clean tree
**Implementation checkpoint (2026-08-16):** `main` at `54c534a`, 1544 tests passing — see §31 "Implementation Status and Errata" and [`PROJECT_STATUS.md`](PROJECT_STATUS.md)

> This document is the approved Phase 2A design contract. Sections 1–30 preserve the
> historical contract as approved at `c4d5c48`, except for explicitly labelled
> post-baseline amendments (e.g. §24.1 and ADR-14, added by later implementation
> slices — they did not exist at `c4d5c48`). §31 records implementation status and
> errata verified against the current codebase and git history.

---

## 1. Executive summary

At the time this design was written (historical pre-2A context), Trading Tool
hard-coded `DataFetcher("binance")`, `WATCHLIST = ["BTC/USDT", ...]`, and
`symbol: str` as universal identity. Phase 2A replaces these with a provider-agnostic
domain model supporting crypto, BIST equities, US equities, ETFs, and indices — without
breaking existing Binance crypto behaviour.

---

## 2. Current constraints

These describe the pre-2A implementation state at design time. Where a constraint no
longer holds at the 2026-08-16 implementation checkpoint, it is noted in §31.

1. **Indicators consume `pd.DataFrame`** with columns `open, high, low, close, volume` and a UTC `DatetimeIndex`.
2. **Pipeline functions** use `symbol: str` as dictionary keys.
3. **`TradeRecord.symbol`** and **`PositionRecord.symbol`** are plain strings.
4. **`DataFetcher("binance")`** is instantiated directly inside `run_scan`.
5. **`WATCHLIST`** is a module-level list of 7 strings.
6. **Timeframe** is a plain string (`"1h"`, `"4h"`, `"15m"`, `"1d"`).
7. **`STORAGE_PATH = "trades.json"`** holds trade state; no separate persistence store exists.
8. **No market session or timezone metadata** exists on any data object.
9. **Sentiment, indicators, signals, execution** are already modularised and must not be redesigned.

---

## 3. Domain terminology

| Term | Definition |
|------|-----------|
| **Instrument** | Canonical domain entity: a specific financial product on a specific venue. Immutable identity keyed by `canonical_id`. |
| **Venue** | The market where an instrument is traded (e.g., `BINANCE`, `XIST`, `XNAS`). Represented by a canonical venue code. |
| **Provider** | A concrete market-data source (CCXT/Binance, a future equity API). |
| **ProviderInstrument** | Maps a canonical instrument to a provider's symbol space. |
| **MarketDataResult** | Normalised OHLCV return: metadata + `pd.DataFrame`. |
| **Watchlist** | An explicit user-curated list of instruments. |
| **ScanUniverse** | An explicit set of instruments eligible for automated scanning. |
| **Catalog** | Searchable instrument metadata. Not a watchlist. |

---

## 4. Canonical Instrument model

### 4.1 Semantic contract

```python
@dataclass(frozen=True, eq=False)
class Instrument:
    canonical_id: str                       # opaque stable identity key
    asset_class: AssetClass                 # participates in identity
    venue: str                              # canonical venue code; participates
    symbol: str                             # canonical listing symbol; participates

    # Asset-class-specific optional identity fields
    base_currency: str | None = None        # crypto only; participates when present
    quote_currency: str | None = None       # crypto only; participates when present
    trading_currency: str | None = None     # equity/ETF metadata; does NOT participate
    market_type: MarketType | None = None   # SPOT|PERPETUAL for crypto; participates when present; None for equity/ETF/index

    # Non-identity metadata
    display_name: str | None = None         # does NOT participate
    timezone: str = "UTC"                   # IANA; does NOT participate
```

### 4.2 Equality and hashing

`eq=False` suppresses the dataclass auto-generated `__eq__`/`__hash__`. The `Instrument` class provides `__eq__` and `__hash__` based **solely on `canonical_id`**. Two `Instrument` objects with the same `canonical_id` are identical regardless of any metadata difference.

### 4.3 Identity participation

| Field | Participates in identity? |
|-------|--------------------------|
| `canonical_id` | **Defines** identity — opaque to consumers |
| `asset_class` | Yes |
| `venue` | Yes |
| `symbol` | Yes |
| `base_currency` | Yes (when present, crypto only) |
| `quote_currency` | Yes (when present, crypto only) |
| `market_type` | Yes (when present, crypto only) |
| `trading_currency` | **No** — metadata only |
| `display_name` | No — cosmetic |
| `timezone` | No |

**Provider never participates in canonical identity.**

### 4.4 Per-asset-class validation

**CRYPTO:**
- `base_currency` — required
- `quote_currency` — required
- `market_type` — required: `SPOT` or `PERPETUAL`
- `trading_currency` — must be `None`

**EQUITY:**
- `market_type` — must be `None`
- `base_currency` — must be `None`
- `quote_currency` — must be `None`
- `trading_currency` — optional metadata

**ETF:**
- Same identity semantics as equity
- `market_type` — must be `None`

**INDEX:**
- `market_type` — must be `None`
- `trading_currency` — optional metadata

### 4.5 AssetClass and MarketType

```python
class AssetClass(Enum):
    CRYPTO = "crypto"
    EQUITY = "equity"
    ETF = "etf"
    INDEX = "index"


class MarketType(Enum):
    SPOT = "spot"
    PERPETUAL = "perpetual"
```

`FUTURES` is deferred.

### 4.6 Venue

Venue is a **validated string**, not an enum. Prefer standard MIC codes for regulated equity venues:

- `XIST` — Borsa Istanbul
- `XNAS` — NASDAQ
- `XNYS` — NYSE
- `ARCX` — NYSE Arca

For crypto exchanges without suitable MIC codes, use canonical uppercase identifiers (e.g., `BINANCE`). Do not use provider-native venue IDs as canonical venue identity.

A registry of known venues validates strings at construction. Unknown venues are rejected at the boundary.

### 4.7 Canonical ID format

Canonical IDs are generated from structured identity fields. Consumers treat them as **opaque** — business logic must not parse them.

```
{ASSET_CLASS}:{VENUE}:{QUALIFIER}
```

Where `QUALIFIER` is asset-class-specific:

| Asset class | Qualifier | Example |
|------------|-----------|---------|
| CRYPTO SPOT | `{BASE}-{QUOTE}` | `CRYPTO:BINANCE:SPOT:BTC-USDT` |
| CRYPTO PERPETUAL | `{BASE}-{QUOTE}` | `CRYPTO:BINANCE:PERPETUAL:BTC-USDT` |
| EQUITY | `{SYMBOL}` | `EQUITY:XIST:THYAO` |
| EQUITY | `{SYMBOL}` | `EQUITY:XNAS:AAPL` |
| ETF | `{SYMBOL}` | `ETF:ARCX:SPY` |
| INDEX | `{SYMBOL}` | `INDEX:XIST:XU100` |

Properties:
- Provider-independent.
- Provider ID never participates.
- `PERPETUAL` already distinguishes market type; no redundant suffix.
- No collisions across venues, asset classes, or market types.
- Human-readable for debugging.

---

## 5. ProviderInstrument

### 5.1 Contract

```python
@dataclass(frozen=True)
class ProviderInstrument:
    """Maps a canonical Instrument to a specific provider's symbol space."""
    instrument: Instrument
    provider: str                       # "CCXT_BINANCE", "YAHOO_FINANCE", ...
    provider_symbol: str                # provider-native symbol
    provider_venue_id: str              # provider-native venue code
    is_delisted: bool = False           # provider reports as delisted
```

No generic metadata dict in Phase 2A1. Genuinely immutable.

### 5.2 Key decisions

| Question | Answer |
|----------|--------|
| Where is provider symbol stored? | `ProviderInstrument.provider_symbol`. NOT on `Instrument`. |
| One instrument → multiple providers? | Yes. Multiple `ProviderInstrument` entries may point to the same `Instrument`. |
| Unsupported by a provider? | No `ProviderInstrument` entry exists for that provider. |
| Delisted? | `is_delisted = True`. Retained for historical reference. |
| Mutability? | Frozen and genuinely immutable. |

### 5.3 Provider identity

Provider is a **validated string** (`"CCXT_BINANCE"`, `"YAHOO_FINANCE"`, ...), not an enum.

---

## 6. Timeframe

### 6.1 Canonical representation

```python
@dataclass(frozen=True)
class Timeframe:
    """Extensible canonical timeframe. Validated syntax. Immutable."""
    value: str  # "<number><unit>" — unit is m, h, or d
```

Syntax validation: `re.compile(r"^\d+(m|h|d)$")`. Rejects malformed values at construction.

Initial supported values:

```python
Timeframe("15m")
Timeframe("1h")
Timeframe("4h")
Timeframe("1d")
```

Extensible: new intervals (e.g., `"5m"`, `"1w"`) can be added without editing an enum.

### 6.2 Provider mapping

Provider adapters map canonical `Timeframe` values to provider-native interval strings:

```python
TIMEFRAME_MAP_CCXT: dict[Timeframe, str] = {
    Timeframe("15m"): "15m",
    Timeframe("1h"):  "1h",
    Timeframe("4h"):  "4h",
    Timeframe("1d"):  "1d",
}
```

### 6.3 Authoritative support

```python
provider.supported_timeframes(
    provider_instrument: ProviderInstrument
) -> frozenset[Timeframe]
```

Per-provider-instrument query is **authoritative**. `ProviderCapabilities.supported_timeframes` is advisory only. If they conflict, the per-instrument method wins.

### 6.4 Consistency

`MarketDataResult.timeframe` uses the same `Timeframe` type. No `str`/`Timeframe` mismatch.

---

## 7. Adjustment policy

### 7.1 AdjustmentPolicy

```python
class AdjustmentPolicy(Enum):
    RAW = "RAW"
    SPLIT_ADJUSTED = "SPLIT_ADJUSTED"
    TOTAL_RETURN = "TOTAL_RETURN"
```

### 7.2 Policy

| Context | Policy |
|---------|--------|
| Technical historical equity analysis | **`SPLIT_ADJUSTED`** preferred when reliably available |
| Live / current market quote | **`RAW`** |
| Total-return series | NOT the default technical-signal series |

RAW historical data creates artificial price discontinuities across stock splits (a 2:1 split halves the apparent price overnight). `SPLIT_ADJUSTED` data removes those discontinuities, which is essential for RSI, MACD, and SMA on multi-year equity histories.

### 7.3 Fallback

If `SPLIT_ADJUSTED` is requested but the provider does not support it, the provider raises an explicit capability error. There is no silent fallback to `RAW` — consumers must explicitly request `RAW` if they accept unadjusted data. The `adjustment` field on `MarketDataResult` is never `None`.

### 7.4 Provider capability

Declared in `ProviderCapabilities.supports_adjusted_ohlcv`. Reliable split-adjusted equity history is **Mandatory** in the Phase 2A5 provider scorecard.

---

## 8. MarketDataResult

### 8.1 Contract

```python
@dataclass
class MarketDataResult:
    """Normalised OHLCV for a single instrument/timeframe.

    Only ``.candles`` is passed to indicators.
    """
    instrument: Instrument
    timeframe: Timeframe
    candles: pd.DataFrame              # UTC index, sorted, deduplicated
    source: str                        # provider identifier

    # Freshness
    requested_at: datetime             # UTC
    received_at: datetime              # UTC
    last_candle_time: datetime         # most recent candle timestamp (UTC)

    # Completeness — two separate concerns
    has_gaps: bool = False             # missing candles within the returned series
    last_candle_complete: bool = True  # False if the last row is still forming

    # Adjustment
    adjustment: AdjustmentPolicy = AdjustmentPolicy.RAW
```

### 8.2 DataFrame invariants

| Property | Requirement |
|----------|------------|
| Index | `pd.DatetimeIndex`, tz-aware UTC |
| Columns | `["open", "high", "low", "close", "volume"]` |
| Column dtypes | `float64` |
| Sort order | Ascending by timestamp |
| Duplicate timestamps | Removed (keep last) |
| NaN prices | Not allowed in completed candles |
| Zero volume | Legal |
| Forming candle | Last row MAY be forming; signalled by `last_candle_complete` |
| Minimum rows | Enforced by consumer (currently 3), not by result object |

### 8.3 Indicator compatibility

```python
result: MarketDataResult = provider.fetch_ohlcv(pi, Timeframe("1h"), 300)
df_with_signals = TechnicalIndicators.apply_all(result.candles, cfg)
```

Indicators and signals never see `MarketDataResult` — only `pd.DataFrame`.

---

## 9. Timestamp and timezone

### 9.1 Invariant

**All internal candle timestamps are timezone-aware UTC.**

| Market | Candle timestamps | `Instrument.timezone` |
|--------|-------------------|----------------------|
| Binance crypto | UTC (exchange uses UTC) | `"UTC"` |
| Borsa Istanbul | UTC converted from `Europe/Istanbul` | `"Europe/Istanbul"` |
| NASDAQ/NYSE | UTC converted from `America/New_York` | `"America/New_York"` |

### 9.2 DST

IANA timezones handle DST transitions. Provider adapters convert exchange-native timestamps to UTC using the instrument's IANA timezone.

### 9.3 Display

Display timezone is a UI-layer decision. The domain layer only guarantees UTC.

---

## 10. Venue session model

### 10.1 VenueSessionInfo

```python
@dataclass(frozen=True)
class VenueSessionInfo:
    """Session template for a venue. Times in venue-local timezone.

    UTC conversion is for concrete timestamps, not the recurring template.
    DST is handled by the IANA timezone.
    """
    venue: str
    timezone: str                                # IANA: "America/New_York"
    is_24_7: bool = False                        # Crypto
    regular_open_local: str | None = None        # "09:30" venue-local
    regular_close_local: str | None = None       # "16:00" venue-local
    trading_days: tuple[int, ...] | None = None  # ISO weekday 1=Mon..7=Sun
```

### 10.2 DST example

NYSE (`America/New_York`): `regular_open_local = "09:30"`, `regular_close_local = "16:00"`.
- Winter (EST, UTC-5): 14:30–21:00 UTC.
- Summer (EDT, UTC-4): 13:30–20:00 UTC.
- The IANA database handles the conversion for any given date.

### 10.3 Deferrals and documented limitation

**Not in Phase 2A:** holiday calendars, half-day schedules, pre-market/after-hours, dynamic session changes.

**Documented limitation:** Because holidays are deferred, the freshness contract cannot determine exact exchange-open state on every holiday. Session templates are advisory for recurring weekday scheduling; holiday closures are not detected. This limitation must be visible in freshness logic.

### 10.4 Closed-market behaviour

When an equity market is closed:
- `fetch_ohlcv` succeeds (returns historical data).
- `last_candle_time` reflects the last actual trading candle.
- Freshness checks must NOT mark data as stale.
- `has_gaps` is `False`.
- `last_candle_complete` is `True`.

---

## 11. Provider capabilities

```python
@dataclass
class ProviderCapabilities:
    """Immutable capability declaration for a MarketDataProvider."""
    provider: str
    asset_classes: frozenset[AssetClass]
    supported_timeframes: frozenset[Timeframe]    # advisory only
    supports_search: bool = False
    supports_intraday: bool = False
    supports_adjusted_ohlcv: bool = False
    supports_streaming: bool = False              # deferred
    max_lookback_candles: int | None = None
    rate_limit_requests_per_second: float | None = None
    max_instruments_per_request: int | None = None
```

`supported_timeframes` is advisory. The authoritative answer is `provider.supported_timeframes(provider_instrument)`.

---

## 12. MarketDataProvider Protocol

```python
from typing import Protocol, runtime_checkable


@runtime_checkable
class MarketDataProvider(Protocol):
    """Read-only market-data provider. No trading, no order execution."""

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
```

### 12.1 InstrumentSearchResult

```python
@dataclass(frozen=True)
class InstrumentSearchResult:
    instrument: Instrument
    provider_instrument: ProviderInstrument
    display_name: str
```

Fields like `asset_class`, `venue`, and `currency` are available on `result.instrument` and `result.provider_instrument` — not duplicated on the search result.

### 12.2 Method contracts

**`search_instruments`**: free-text query, optional `asset_class` filter. Returns results ordered by relevance. Network expected.

**`resolve_instrument`**: accepts canonical `Instrument`, returns `ProviderInstrument | None`. Network not expected (catalog/mapping lookup). Direction: our canonical `Instrument` → provider's `ProviderInstrument`.

**`fetch_ohlcv`**: accepts resolved `ProviderInstrument`, `Timeframe`, optional `limit` and `adjustment`. Returns `MarketDataResult`. Network expected.

**`supported_timeframes`**: authoritative per-provider-instrument answer. Network not expected.

---

## 13. Provider routing

### 13.1 RoutePolicy

Provider selection uses explicit, deterministic `RoutePolicy`. Provider registration order (dict/list iteration) must never become implicit routing policy.

```python
@dataclass(frozen=True)
class RouteRule:
    provider: str
    canonical_id: str | None = None          # exact-instrument override
    asset_class: AssetClass | None = None
    venue: str | None = None


@dataclass(frozen=True)
class RoutePolicy:
    rules: tuple[RouteRule, ...]
    default_provider: str | None = None
```

### 13.2 Precedence

Rules are evaluated in order. The first matching rule selects the provider. Precedence within the rule structure:

1. **Exact `canonical_id` route** — matches a specific instrument.
2. **`asset_class` + `venue` route** — matches all instruments of that class on that venue.
3. **`asset_class` route** — matches all instruments of that class on any venue.
4. **Explicit `default_provider`** — catches unmatched instruments.
5. **No route** — `InstrumentNotFoundError`.

### 13.3 MarketDataService flow

```
Instrument
    ↓
RoutePolicy deterministically selects provider_id
    ↓
MarketDataService obtains provider
    ↓
Lazy mapping cache: (canonical_id, provider_id) → ProviderInstrument?
    ↓
Cache miss → provider.resolve_instrument(instrument)
    ↓
ProviderInstrument (cached)
    ↓
provider.fetch_ohlcv(provider_instrument, ...)
```

### 13.4 Rules

1. **Explicit routing** — provider iteration order is not routing policy.
2. **Lazy resolution + cache** — no eager full-catalog enumeration.
3. **No automatic fallback in Phase 2A** — if the selected provider fails, return the error.
4. **No ticker-similarity routing** — routing never guesses providers from symbol strings.
5. **Instrument does not store preferred provider** — routing configuration lives outside `Instrument`.
6. **Fallback, if later added, must verify exact same canonical instrument.**

---

## 14. MarketDataService

Conceptual contract (implementation in Phase 2A3):

```python
class MarketDataService:
    def __init__(
        self,
        providers: dict[str, MarketDataProvider],
        route_policy: RoutePolicy,
    ): ...

    def fetch_ohlcv(
        self,
        instrument: Instrument,
        timeframe: Timeframe,
        limit: int = 300,
        adjustment: AdjustmentPolicy = AdjustmentPolicy.RAW,
    ) -> MarketDataResult: ...
```

Responsibilities:
- Explicit provider routing (via `RoutePolicy`).
- `ProviderInstrument` mapping cache keyed by `(canonical_id, provider_id)`.
- Market-data result cache (Phase 2A3+).
- Freshness calculation (Phase 2A4+).

Provider adapters do NOT own routing and do NOT import `MarketDataService`.

---

## 15. Watchlists and scan universes

### 15.1 Definitions

| Concept | Runtime type | Persisted as |
|---------|-------------|-------------|
| `DEFAULT_WATCHLIST` | `list[Instrument]` | Module constant |
| User watchlist | `list[Instrument]` | `list[str]` — canonical IDs |
| Scan universe | `list[Instrument]` | `list[str]` — canonical IDs |
| Provider catalog | search endpoint | Runtime only |

### 15.2 Persistence

Persistence stores canonical IDs, not full `Instrument` snapshots. On load:

```
canonical IDs → instrument resolver/catalog → runtime Instrument objects
```

### 15.3 Persistence boundary

| Data | Store |
|------|-------|
| Trade state | `trades.json` (unchanged in 2A) |
| Instrument catalog | Provider runtime + optional local cache |
| User watchlists | Future: separate store as canonical ID lists |
| Scan universe definitions | Future: separate config |
| ProviderInstrument mappings | Runtime lazy-resolved + cached |
| AI analysis | Future: separate SQLite store |

`trades.json` is NOT extended with instrument metadata, watchlists, or catalog entries.

---

## 16. Data freshness

### 16.1 Freshness fields

In `MarketDataResult`: `requested_at`, `received_at`, `last_candle_time`, `last_candle_complete`, `has_gaps`.

### 16.2 Staleness rule

```
now - last_candle_time > expected_interval × staleness_multiplier
```

`staleness_multiplier` is configurable (default 2.0).

### 16.3 Closed-market awareness

A closed equity market is NOT stale. `VenueSessionInfo` informs staleness checks. Because holiday calendars are deferred, the session template may not detect holiday closures — this limitation is documented in §10.3.

### 16.4 Responsibility

`MarketDataService` determines staleness, not the provider adapter and not the UI.

---

## 17. Caching

```
Provider Adapter          → translates API, does NOT cache
MarketDataService         → owns data-result cache (TTL, staleness, invalidation)
Streamlit / UI            → may have short-lived display cache
```

### Cache key

```python
cache_key = (
    instrument.canonical_id,
    provider_id,              # explicit — route config can change providers
    timeframe.value,
    limit,
    adjustment.value,
)
```

`provider_id` must be explicit in the cache key because route configuration can change, and different providers may serve the same canonical instrument. Provider is not safely implied by instrument alone.

---

## 18. Error model

```python
class MarketDataError(Exception):
    """Base for all market-data errors."""

class InstrumentNotFoundError(MarketDataError):
    """Instrument not found or not supported by this provider.
    Non-recoverable via this provider."""

class UnsupportedTimeframeError(MarketDataError):
    """Timeframe not available for this instrument.
    Caller must select a different timeframe."""

class AuthenticationError(MarketDataError):
    """Credentials invalid or missing.
    Do NOT retry blindly — retrying will not fix bad credentials."""

class RateLimitError(MarketDataError):
    """Provider rate limit exceeded.
    Retry with backoff may be appropriate."""

class NetworkError(MarketDataError):
    """Transient network failure.
    Retry may be appropriate."""

class ProviderUnavailableError(MarketDataError):
    """Provider service outage or non-transient unavailability."""

class InvalidResponseError(MarketDataError):
    """Provider returned unparseable or malformed data."""

class InsufficientDataError(MarketDataError):
    """Fewer than minimum required candles returned."""
```

---

## 19. Module-to-package conversion

Current `trade_tool/market_data.py` cannot coexist with `trade_tool/market_data/`. The conversion happens in a single controlled subphase (Phase 2A2).

Backward compatibility via `trade_tool/market_data/__init__.py`:

```python
# Re-export for backward compatibility:
from trade_tool.market_data.providers.ccxt_crypto import CcxtCryptoProvider as _Ccxt

class DataFetcher(_Ccxt):
    """Compatibility shim.  Prefer CcxtCryptoProvider directly."""
    pass
```

`from trade_tool.market_data import DataFetcher` must remain valid throughout migration. The shim preserves the existing class contract (constructor signature, `fetch_ohlcv`, `fetch_all`) so existing characterisation tests continue to pass.

---

## 20. Pipeline migration

### 20.1 Current

```python
def run_scan(symbols: list[str], timeframe: str, limit: int, cfg):
    fetcher = DataFetcher("binance")
    raw_data, errors = fetcher.fetch_all(symbols, timeframe, limit)
    data = {sym: compute_signals(df, cfg) for sym, df in raw_data.items()}
    return data, errors
```

### 20.2 Target (end of Phase 2A3)

```python
def run_scan(instruments: list[Instrument], timeframe: Timeframe,
             limit: int, cfg: StrategyConfig, service: MarketDataService):
    data = {}
    errors = {}
    for inst in instruments:
        try:
            result = service.fetch_ohlcv(inst, timeframe, limit)
            data[inst.canonical_id] = compute_signals(result.candles, cfg)
        except MarketDataError as e:
            errors[inst.canonical_id] = str(e)
    return data, errors
```

During transition, `run_scan` accepts both `list[str]` (backward compatible) and `list[Instrument]`. String→Instrument conversion occurs at a clearly defined compatibility boundary, not hidden throughout the pipeline.

`TradeRecord.symbol` and `PositionRecord.symbol` persistence migration is deferred to Phase 2B.

---

## 21. Future streaming compatibility

No streaming implementation in Phase 2A. A separate `StreamingProvider` Protocol will be introduced later; it must not be mixed into the historical/candle `MarketDataProvider` interface.

---

## 22. Proposed package layout

```
trade_tool/
    __init__.py
    config.py                   # existing
    instruments.py              # NEW — all domain models
    models.py                   # existing — TradeRecord, PositionRecord, Portfolio
    market_data/                # WAS market_data.py; converted in 2A2
        __init__.py             # compat shim for DataFetcher
        provider.py             # Protocol, MarketDataResult,
                                # ProviderCapabilities, error classes
        service.py              # MarketDataService + RoutePolicy (2A3)
        providers/
            __init__.py
            ccxt_crypto.py      # wraps current DataFetcher logic (2A2)
    indicators.py               # existing
    signals.py                  # existing
    execution.py                # existing
    pipeline.py                 # existing — adapted signatures in 2A3
    sentiment.py                # existing
    reporting.py                # existing
    display.py                  # existing
    cli.py                      # existing
    streamlit_app.py            # existing
```

No empty adapter files. No hypothetical equity provider file until Phase 2A5.

---

## 23. Dependency graph

Arrows mean **"imports / depends on"**:

```
trade_tool/config.py
trade_tool/instruments.py        ← no trade_tool imports
trade_tool/models.py
        ↓
trade_tool/market_data/
    provider.py                  ← imports instruments, config
        ↓
    providers/ccxt_crypto.py     ← imports provider (contract), instruments
        ↓
    service.py                   ← imports provider, providers
        ↓
trade_tool/indicators.py         ← unchanged
trade_tool/signals.py            ← unchanged
        ↓
trade_tool/pipeline.py           ← imports market_data.service
trade_tool/execution.py          ← unchanged; does NOT import pipeline
        ↓
trade_tool/display.py
trade_tool/reporting.py
trade_tool/cli.py
trade_tool/streamlit_app.py
```

Key constraints:
- `instruments.py` imports nothing from `trade_tool/`.
- Provider adapters depend on the provider contract; they do NOT import `service.py`.
- `service.py` depends on provider contracts and adapters.
- Pipeline consumes `MarketDataService`.
- Execution does NOT depend on pipeline.
- No circular imports.

---

## 24. Equity-provider selection scorecard

| Criterion | Priority |
|-----------|----------|
| BIST coverage | **Mandatory** |
| US equity coverage (NYSE, NASDAQ) | **Mandatory** |
| Intraday OHLCV (≥1 year) | **Mandatory** |
| **Reliable split-adjusted OHLCV** | **Mandatory** |
| Daily OHLCV (≥10 years) | Preferred |
| Dividend-adjusted OHLCV | Nice-to-have |
| Symbol search API | **Mandatory** |
| Venue/exchange metadata | Preferred |
| Timezone/session metadata | Preferred |
| IANA timezone support | **Mandatory** |
| Streaming / live quotes | Nice-to-have |
| Rate limits acceptable for scanning | **Mandatory** |
| Free tier with sufficient limits | Preferred |
| Python SDK or clean REST API | **Mandatory** |
| Terms allow paper-trading use | **Mandatory** |
| Redistribution restrictions documented | **Mandatory** |
| API reliability | Preferred |
| Delisting / symbol-change handling | Preferred |

Candidates to evaluate in Phase 2A5: Yahoo Finance (yfinance), Alpha Vantage, Polygon.io, Tiingo, local BIST data providers.

### 24.1 Provider decision record (Phase 2A5A — Twelve Data)

**Decision:** Twelve Data was selected as the first equity provider. The decision
record, the official references, and the conservative adapter contract live in
[Issue #8](https://github.com/erenkaracafd/trading-tool/issues/8) and were implemented
in [PR #9](https://github.com/erenkaracafd/trading-tool/pull/9). Official Twelve Data
references recorded there:

* Pricing/plan limits: <https://twelvedata.com/pricing>
* XIST coverage and trial symbol: <https://twelvedata.com/exchanges/xist>
* Time series endpoint: <https://twelvedata.com/docs#time-series>

**Selection rationale (from Issue #8):** start on Twelve Data Basic at **$0** as the
validation runway; validate with US equities and Twelve Data's official XIST trial
symbol `THYAO`; Twelve Data's current zero-cost/free-validation access for XIST is
treated as EOD/daily, never real-time (this is a statement about the current access
tier, not about the exchange itself); any plan upgrade is a later, explicit business
decision.

**Honest deviation from this scorecard:** the original scorecard marked
**Intraday OHLCV (≥1 year) as MANDATORY**. The zero-cost validation runway selected a
**daily-only (`1d`) adapter** instead. The intraday criterion is therefore **NOT met**;
do not claim it was. The implemented boundary is:

* `EQUITY` asset class only; venues `XIST`, `XNAS`, `XNYS` (Twelve Data `BIST`,
  `NASDAQ`, `NYSE`).
* `1d` timeframe only (`UnsupportedTimeframeError` otherwise).
* `RAW` → `adjust=none`, `SPLIT_ADJUSTED` → `adjust=splits`; `TOTAL_RETURN` explicitly
  unsupported (`NotImplementedError`, never a silent fallback).
* Instrument search lives in the provider adapter (`search_instruments`, common stocks
  only, canonical-MIC-filtered) and is exposed through
  `MarketDataService.search_instruments` (2A7A) and the Streamlit equity section
  (2A8C).
* Offline-first: all HTTP calls go through an injected session; the API key travels
  only via the `Authorization` header. Live-provider behavior is not covered by the
  offline CI suite.

---

## 25. Testing contract

> Historical contract numbers (299 tests, `c4d5c48` baseline) refer to the design-time
> baseline and remain historical. The current baseline (1544 tests, `main@54c534a`) is
> maintained in [`PROJECT_STATUS.md`](PROJECT_STATUS.md).

### 25.1 Instrument tests
- Equality and hash based solely on `canonical_id`.
- Metadata-only differences do not change identity.
- Structured identity fields validated for consistency with `canonical_id` generation.
- Crypto SPOT vs PERPETUAL distinction.
- Same ticker, different venue → different instruments.
- `market_type` is `None` for equity/ETF/index.
- `trading_currency` does not affect identity.
- Frozen immutability.

### 25.2 Timeframe tests
- Valid syntax accepted: `Timeframe("15m")`.
- Invalid syntax rejected: `"1x"`, `"h"`, `""`.
- Equality by value.
- Hashability.

### 25.3 Provider contract tests
- Protocol conformance.
- `resolve_instrument` returns `ProviderInstrument | None`.
- `fetch_ohlcv` returns `MarketDataResult`.
- `supported_timeframes` returns `frozenset[Timeframe]`.
- `AdjustmentPolicy` parameter passed through to result.

### 25.4 Routing tests
- Exact `canonical_id` route takes precedence.
- `asset_class` + `venue` route over `asset_class`-only route.
- Default provider catches unmatched instruments.
- Provider registration order does not affect routing.
- No implicit fallback.
- `InstrumentNotFoundError` when no route matches and no default.

### 25.5 Normalisation tests
- UTC index, sorted, deduplicated.
- Correct columns.
- `last_candle_complete` semantics.
- `has_gaps` semantics.
- `adjustment` field reporting.

### 25.6 Session tests
- Venue-local time + IANA DST conversion for a known date.
- `is_24_7` for crypto.
- Trading days tuple.

### 25.7 Error tests
- One test per error class.

### 25.8 Compatibility tests
- All 299 existing tests continue to pass.
- `from trade_tool.market_data import DataFetcher` works.
- `DataFetcher("binance")` constructor signature unchanged.

---

## 26. Migration sequence

> Historical migration plan as approved at `c4d5c48`. Each sub-phase below carries an
> **Implementation status** line verified against `main@54c534a` (2026-08-16).

### Phase 2A1 — Domain models

**Goal:** `Instrument`, `AssetClass`, `MarketType`, `Timeframe`, `ProviderInstrument`, `VenueSessionInfo`, `InstrumentSearchResult`, `AdjustmentPolicy`, error classes in `trade_tool/instruments.py`.

**Files created:** `trade_tool/instruments.py`, `tests/test_instruments.py`.

**Files modified:** None (additive only).

**Behaviour changed:** None.

**Implementation status:** COMPLETE (`0ecb4fe`). `error classes` live in
`trade_tool/market_data/provider.py` (per the provider-contract placement), not in
`instruments.py`.

---

### Phase 2A2 — Provider contract + CCXT adapter + module→package

**Goal:** `MarketDataProvider` Protocol, `MarketDataResult`, `ProviderCapabilities` in `trade_tool/market_data/provider.py`. CCXT adapter wrapping current `DataFetcher` logic. Convert `trade_tool/market_data.py` module into `trade_tool/market_data/` package.

**Files created:** `trade_tool/market_data/__init__.py`, `trade_tool/market_data/provider.py`, `trade_tool/market_data/providers/__init__.py`, `trade_tool/market_data/providers/ccxt_crypto.py`, `tests/market_data/__init__.py`, `tests/market_data/test_provider.py`.

**Files removed:** `trade_tool/market_data.py` (replaced by package).

**Behaviour changed:** `DataFetcher("binance")` continues to work via `__init__.py` compat shim.

**Implementation status:** COMPLETE (`481286f`). Actual test layout is flat:
`tests/test_market_data_provider.py` (no `tests/market_data/` subpackage).

---

### Phase 2A3 — MarketDataService + RoutePolicy + pipeline adaptation

**Goal:** `MarketDataService`, `RoutePolicy` in `trade_tool/market_data/service.py`. `run_scan` adapted for dual string/Instrument acceptance.

**Files created:** `trade_tool/market_data/service.py`, `tests/market_data/test_service.py`.

**Files modified:** `trade_tool/pipeline.py`.

**Behaviour changed:** `run_scan` dual-accepts strings and Instruments.

**Implementation status:** COMPLETE, implemented as slices **2A3A–D**
(`fc3c8c2` service, `2cc33c7` CCXT provider adapter, `be5b4b1` pipeline routing,
`cfd71f3` CLI/Streamlit wiring). Actual `run_scan` keeps its `list[str]` signature and
converts strings to `Instrument` at the compatibility boundary
(`_symbol_to_instrument` in `trade_tool/pipeline.py`) when a `MarketDataService` is
provided; `run_scan` without a service still uses `DataFetcher("binance")` directly.
Actual test files are flat: `tests/test_market_data_service.py`. Note: this sub-phase
covered routing/service/compatibility wiring only — see the 2A3 remainder in §31.

---

### Phase 2A4 — Session-aware freshness

**Goal:** `VenueSessionInfo` used by `MarketDataService` for session-aware staleness.

**Files modified:** `trade_tool/market_data/service.py`.

**Behaviour changed:** Staleness logic for session-based markets.

**Implementation status:** PARTIAL, implemented as slices **2A4A–C**
(`97558fb` timing/freshness contracts in `trade_tool/market_data/timing.py` — a direct
commit; `b79dfe6` + `7382d24` service enrichment via PRs #3/#5; `6ca260b` removal of
CCXT timing guesses via PR #7). The service enriches timing metadata for **known 24/7 venues only**
(`timing.py` is explicitly 24/7-scoped). Session-aware staleness for session-based
(non-24/7) markets, including the holiday limitation from §10.3, is **not implemented**.

---

### Phase 2A5 — First equity provider

**Goal:** Evaluate providers against scorecard. Implement one equity adapter with reliable split-adjusted history.

**Files created:** `trade_tool/market_data/providers/equity.py`, tests.

**Behaviour changed:** Equity instruments become fetchable.

**Implementation status:** PARTIAL, implemented as slices **2A5A–B**
(`a5e617f` Twelve Data daily equity adapter as
`trade_tool/market_data/providers/twelve_data.py` — not `equity.py`; `674d305`
conservative equity session metadata in `trade_tool/market_data/sessions.py`; PRs
#9/#11). See §24.1 for the honest deviation: the adapter is daily (`1d`) only and the
original intraday-mandatory scorecard criterion is not met (the daily-only boundary
is unchanged). `DEFAULT_ROUTE_POLICY` has no equity route; application-level equity
selection now exists in the Streamlit equity section (2A8C), which composes its
service via `build_application_market_data_service` (2A8B) with an
environment-supplied `TWELVE_DATA_API_KEY`.

---

### Phase 2A6 — Search + dynamic watchlists + multi-market characterisation

**Goal:** `search_instruments` integrated into Streamlit. Watchlist persistence via canonical IDs.

**Files modified:** `trade_tool/streamlit_app.py`, watchlist persistence.

**Behaviour changed:** Users search and add instruments without editing code.

**Implementation status:** PARTIAL, implemented as slices **2A6A–B** — offline
multi-market characterization only (`2c14ab3` routing characterization,
`25feef6` discovery/identity/adjustment characterization; PRs #15/#19, 2A6B head
commit `b485445`). Errata: the original 2A6 goals (symbol search integrated into
Streamlit, dynamic watchlist persistence) were **not** delivered by 2A6A–B itself
but were delivered later by the continuation slices — 2A7A (service-level search),
2A7B (canonical-ID watchlist persistence), 2A8A (canonical-ID resolver), 2A8B
(application composition), and 2A8C (Streamlit equity search/watchlist/daily
analysis) — see §31. Remaining 2A6 work: bounded-universe (scan-universe)
selection and chart-only instrument lookup.

---

## 27. Risks and mitigations

| Risk | Severity | Mitigation |
|------|----------|-----------|
| Symbol collision across venues | HIGH | `canonical_id` is venue-qualified and asset-aware |
| Timezone/DST bugs | HIGH | IANA timezones; all timestamps UTC; venue-local session templates |
| Implicit route-order bugs | HIGH | Explicit `RoutePolicy` with deterministic precedence; provider registration order irrelevant |
| Silent provider fallback | HIGH | No automatic fallback; fallback must verify same canonical instrument if later added |
| Adjustment inconsistency | MEDIUM | `AdjustmentPolicy` enum; unsupported policy raises explicit error; never `None` |
| Rate-limit explosion | HIGH | Bounded scan universe; lazy resolution; no eager full-catalog enumeration |
| Breaking existing Binance behaviour | HIGH | 299-test gate; `DataFetcher` compat shim; class contract preserved |
| Module→package collision | MEDIUM | Single controlled subphase (2A2); `__init__.py` re-export |
| Closed-market ≠ stale | MEDIUM | `VenueSessionInfo`; holiday limitation documented |
| Provider mapping staleness | LOW | `is_delisted` flag; periodic re-resolution |
| Over-abstraction | MEDIUM | Protocol justified when second provider added (2A5) |

---

## 28. Architectural decision records

### ADR-1: Canonical instrument identity

**Decision:** `canonical_id` is opaque, asset-aware, venue-qualified. Generated from structured identity fields at construction. Equality and hashing based solely on `canonical_id`.

**Why:** Prevents symbol collisions across venues and asset classes. Opaque format prevents business logic from parsing IDs. Provider-independent.

**Alternatives rejected:** UUID-based IDs (opaque, no semantic value); provider-specific IDs (couples identity to provider); plain ticker strings (ambiguous collisions).

**Consequences:** Pipeline must eventually reference `Instrument` or `canonical_id`. Migration needs compatibility shim.

---

### ADR-2: ProviderInstrument mapping

**Decision:** `ProviderInstrument` separates provider symbol from canonical identity. One instrument may map to multiple providers. Genuinely immutable.

**Why:** Changing provider must not change instrument identity. Multi-provider setups require this separation.

**Alternatives rejected:** Storing provider on `Instrument` (pollutes identity); generic dict mapping (loses type safety); mutable metadata dict in frozen type.

**Consequences:** Every data fetch resolves `Instrument → ProviderInstrument`. One extra lookup.

---

### ADR-3: MarketDataResult boundary

**Decision:** `MarketDataResult` wraps metadata + `pd.DataFrame`. `has_gaps` and `last_candle_complete` are separate fields. Indicators receive only `.candles`.

**Why:** Freshness, source, and adjustment metadata must travel with data. Indicators must not see provider wrappers. `has_gaps` ≠ `last_candle_complete` — a closed-market equity has no gaps and a complete last candle.

**Alternatives rejected:** Bare DataFrame (loses metadata); `df.attrs` (pandas drops attrs silently); single `is_complete` flag (ambiguous).

---

### ADR-4: UTC timestamp policy

**Decision:** All internal timestamps are timezone-aware UTC. Venue-local session templates use IANA timezone + local times.

**Why:** Prevents DST bugs. Simplifies cross-market comparisons. IANA timezones handle DST correctly.

**Alternatives rejected:** Exchange-local timestamps (DST bugs); fixed UTC session strings (cannot represent DST shifts); naive timestamps (ambiguous).

---

### ADR-5: Venue and session model

**Decision:** Venue is a validated string (prefer MIC codes). Session is `VenueSessionInfo` with venue-local times + IANA timezone. Holidays deferred.

**Why:** Validated string prevents enum code-change-per-venue. Venue-local times + IANA handle DST. Holidays deferred because no full calendar engine exists.

**Alternatives rejected:** Venue enum (code change per venue); fixed UTC session times (DST-broken); session on `Instrument` (session is venue property).

---

### ADR-6: Extensible Timeframe

**Decision:** `Timeframe` is a frozen value object with validated syntax. Not a closed enum. Same type in requests and results.

**Why:** New intervals should not require domain-model source edits. Validation prevents malformed values. Provider adapters map to native strings.

**Alternatives rejected:** Closed enum (source change per interval); raw strings (no validation).

---

### ADR-7: Provider Protocol

**Decision:** `MarketDataProvider` is a `Protocol`. `resolve_instrument` direction: `Instrument → ProviderInstrument`. `adjustment` parameter on `fetch_ohlcv`.

**Why:** Protocol enables duck-typing without ABCs. Resolution direction keeps canonical identity as the entry point. `adjustment` parameter makes policy explicit at fetch time.

**Alternatives rejected:** ABC with abstract methods (rigid); resolving by canonical-ID string instead of by Instrument object (wrong direction); implicit adjustment policy.

---

### ADR-8: Explicit RoutePolicy

**Decision:** `RoutePolicy` with ordered rules and explicit precedence. Provider registration order is not routing policy. No automatic fallback.

**Why:** Explicit routing prevents implicit business policy from provider iteration order. Deterministic precedence resolves overlapping rules. Lazy resolution scales.

**Alternatives rejected:** Provider iteration order (implicit, fragile); eager full-catalog mapping (unscalable); automatic fallback (unsafe instrument substitution).

---

### ADR-9: Watchlist vs scan universe

**Decision:** Separate concepts. Runtime: `list[Instrument]`. Persistence: `list[str]` of canonical IDs.

**Why:** "What I monitor" and "what the scanner evaluates" are different concerns. Persisting canonical IDs prevents stale metadata snapshots.

**Alternatives rejected:** Single list (conflates concerns); persisting full `Instrument` objects (stale metadata); storing in `trades.json`.

---

### ADR-10: Freshness ownership

**Decision:** Freshness metadata on `MarketDataResult`. Session-aware staleness in `MarketDataService`. Holiday limitation documented.

**Why:** Closed market ≠ stale. Session awareness needed for equities. Holiday limitation acknowledged.

**Alternatives rejected:** Provider-determined staleness (no session context); UI-determined staleness (scattered logic).

---

### ADR-11: Equity adjustment policy

**Decision:** `AdjustmentPolicy` enum. Technical analysis prefers `SPLIT_ADJUSTED`. Live quotes use `RAW`. Unsupported policy raises explicit error — no silent fallback.

**Why:** RAW data creates artificial split discontinuities. SPLIT_ADJUSTED removes them. Explicit error prevents silent mixing. `None` ambiguity eliminated.

**Alternatives rejected:** Always RAW (distorts multi-year equity indicators); silent RAW fallback (hides capability gap); provider-default (inconsistent).

---

### ADR-12: Backward compatibility

**Decision:** `DataFetcher` compat shim preserving class contract. Gradual 6-sub-phase migration. Module→package in single subphase (2A2). 299-test gate.

**Why:** All-at-once rewrite is high-risk. Gradual migration preserves characterisation tests. Class-contract shim ensures existing constructor calls work.

**Alternatives rejected:** Big-bang rewrite (high risk); permanent dual API (technical debt); function-shim changing constructor contract.

---

### ADR-13: Package structure

**Decision:** Flat `trade_tool/instruments.py` for domain models. `trade_tool/market_data/` sub-package replacing old module.

**Why:** One domain file appropriate for current project size. Sub-package justified by multiple tightly-related files.

**Alternatives rejected:** `trade_tool/instruments/models.py` sub-package (unnecessary nesting); single `market_data.py` (too large with adapters).

---

### ADR-14: First equity provider selection — Twelve Data (amendment, Phase 2A5A)

**Decision:** Twelve Data Basic ($0) is the first equity provider, implemented as a
daily-only adapter (see §24.1 and Issue #8 / PR #9).

**Why:** A zero-cost validation runway with US equities and Twelve Data's official XIST
trial symbol (`THYAO`), with Twelve Data's current zero-cost/free-validation XIST
access treated as EOD/daily (a statement about the access tier, not about the
exchange itself). A paid intraday plan was explicitly deferred to a later business
decision.

**Amendment to the approved scorecard (§24):** the original scorecard marked
**Intraday OHLCV (≥1 year) as MANDATORY**. The implemented adapter is daily (`1d`)
only. This criterion is therefore **not met** and is recorded as a documented
deviation, not as satisfied. `SPLIT_ADJUSTED` (also mandatory) **is** supported via the
`adjust` parameter mapping; `TOTAL_RETURN` is explicitly unsupported.

**Consequences:** Equity intraday history remains outstanding Phase 2A work; the
adapter is not wired into application selection; search lives in the adapter only.

---

## 29. Resolved product decisions

| Question | Resolution |
|----------|-----------|
| `FUTURES` in `MarketType`? | Deferred |
| `DEFAULT_WATCHLIST` format? | Python constant during migration; config later |
| Canonical ID separator? | Colon; IDs are opaque and asset-aware |
| Timeframe representation? | Extensible value object |
| Authoritative timeframe support? | Per-provider-instrument method |
| `TradeRecord.symbol` migration? | Deferred to Phase 2B |

No product-owner questions remain open for Phase 2A1.

---

## 30. Explicit non-goals

Phase 2A does NOT implement: second provider, equity API adapter, WebSockets/streaming, live quotes, new indicators, feature engineering, risk engine, AI integration, backtesting, database migration, real trading, strategy redesign, dynamic scanner, corporate-action engine, holiday calendar, pre-market/after-hours, order book, dated futures, options, forex.

---

## 31. Implementation status and errata (historical checkpoint; reconciled 2026-09-15)

Historical checkpoint (2026-08-16): `main` at
`54c534a0a847d466c94450e69d78d73299460b37`; **1544 tests
passing**; protected `trades.json` hash unchanged
(`4244808462B50B38DAD6B9D66DDE60A71E3BEFF0D7243FBD4649CFB29017A271`);
documentation-only checkpoint (issue #40). The table and the §2 reconciliation below
record what was true at that historical checkpoint; they are not a current backlog.

Current status (2026-09-15): the reviewed merged base is `main@c46d300`; Phase 2D
and Phase 2E are final-closed, while Gate A representative coverage is incomplete and
Phase 3A is not started. Streamlit and CLI now expose bounded daily equity and unified
analysis-only workflows, including CLI search, direct analysis, watchlist management
and watchlist scanning. Original Phase 2A deferrals remain: no authoritative equity
holiday/half-day calendar, no intraday equities, and no ETF/INDEX application support.
For the current baseline, evidence, Gate A dependency order and exact delivered scope,
use [`PROJECT_STATUS.md`](PROJECT_STATUS.md); §§1–30 remain the approved design/ADR
contract and are not reinterpreted by this status note.

| Slice | Commit(s) | Status | Notes |
|-------|-----------|--------|-------|
| 2A0 contract | `1a7a7af` | COMPLETE | This document; design only |
| 2A1 domain | `0ecb4fe` | COMPLETE | `trade_tool/instruments.py`, `tests/test_instruments.py` |
| 2A2 provider boundary + module→package | `481286f` | COMPLETE | `market_data/provider.py`, `ccxt_crypto.py`, `DataFetcher` compat shim in `market_data/__init__.py`; tests flat (`tests/test_market_data_provider.py`) |
| 2A3A–D routing/service/compatibility wiring | `fc3c8c2`, `2cc33c7`, `be5b4b1`, `cfd71f3` | COMPLETE | `RoutePolicy`/`MarketDataService`/`DEFAULT_ROUTE_POLICY`; CLI + Streamlit route through the service with only `CCXT_BINANCE` registered. Dynamic instrument selection landed later via 2A7A–C and 2A8A–C |
| 2A4A–C timing/session foundation | `97558fb` (direct commit), `b79dfe6` (PR #3), `7382d24` (PR #5), `6ca260b` (PR #7) | PARTIAL | `timing.py` (24/7) + service enrichment for known 24/7 venues. Session-aware freshness for non-24/7 venues NOT implemented |
| 2A5A Twelve Data adapter | `a5e617f` (PR #9) | PARTIAL | Daily (`1d`) only — see §24.1 deviation. Application wiring came later via 2A8B/2A8C |
| 2A5B equity session metadata | `674d305` (PR #11) | PARTIAL | Conservative weekday templates for XIST/XNAS/XNYS; holidays/half-days not represented |
| 2A6A–B offline characterization | `2c14ab3` (PR #15), `25feef6` (PR #19, head commit `b485445`) | PARTIAL | `test_multi_market_characterization.py`, `test_multi_market_discovery_characterization.py`; fully offline. Search/watchlist UI integration delivered later by 2A7A/2A7B/2A8C |
| 2A7A service-level search | `69918c5` (PR #27) | COMPLETE | `MarketDataService.search_instruments` — capability-gated delegation, per-result validation, exact-mapping deduplication, deterministic ordering, single global limit |
| 2A7B canonical-ID watchlist persistence | `bd6931a` (PR #28); hardening `340769a` (PR #31) | COMPLETE | `WatchlistStore` in `trade_tool/watchlists.py` — versioned, bounded (100), order-preserving, fail-closed JSON store; hardening adds fail-closed UTF-8/duplicate-JSON-key load and ordered save input |
| 2A7C canonical Instrument analysis scan | `7cfad5a` (PR #30) | COMPLETE | `run_instrument_scan` in `trade_tool/pipeline.py` — bounded duplicate-free canonical-ID scan, explicit per-asset-class adjustment policy, per-instrument error isolation; analysis-only |
| 2A8A canonical-ID resolver | `8555436` (PR #35) | COMPLETE | `instrument_from_canonical_id` in `trade_tool/instruments.py` — single fail-closed persisted-ID → `Instrument` boundary |
| 2A8B application market-data composition | `ed19eaf` (PR #36) | COMPLETE | `build_application_market_data_service` in `trade_tool/market_data/bootstrap.py` — registers `TWELVE_DATA` only when a non-blank API key is supplied; `DEFAULT_ROUTE_POLICY` unchanged |
| 2A8C Streamlit equity search/watchlist/daily analysis | `9abe4e9` (PR #37) | COMPLETE | First user-visible multi-market slice; EQUITY-only, XIST/XNAS/XNYS, daily (`1d`) only, analysis-only (no execution/sentiment/`trades.json` writes) |

**Historical reconciliation of §2 constraints (as of 2026-08-16):**

* §2.4 `DataFetcher("binance")` instantiated directly inside `run_scan` — still true
  for the no-service compatibility path; CLI/Streamlit now pass a `MarketDataService`.
* §2.8 "No market session or timezone metadata exists on any data object" — **no longer
  true**: `VenueSessionInfo` templates and `MarketDataResult` timing/freshness fields
  exist.
* §19/§20 target signatures — the implemented `run_scan` keeps `list[str]` input and
  converts at the boundary instead of accepting `list[Instrument]`; `TradeRecord`/
  `PositionRecord.symbol` migration remains deferred to Phase 2B (unchanged).
* §24.1/ADR-14 consequence wording ("the adapter is not wired into application
  selection; search lives in the adapter only") — **superseded** by 2A7A (service-level
  search delegation) and 2A8B/2A8C (application composition + Streamlit equity
  section). The daily-only deviation itself is unchanged.

**Current scope this design document does NOT expand:**

* Equity application support is limited to venues XIST/XNAS/XNYS and daily (`1d`)
  candles; the Streamlit and CLI equity/unified workflows are analysis-only (no equity
  execution, no equity sentiment, no `trades.json` writes).
* No intraday equities, ETF/INDEX UI, or IPO-calendar coverage exists.
* Offline characterization is not live-provider validation. The separate sanitized
  Gate A run validated THYAO but did not obtain full representative coverage; live
  behavior remains outside the CI suite.
* The delivered application slice does not complete every original Phase 2A target;
  see the retained deferrals and current dependencies in `PROJECT_STATUS.md`.

**Historical baselines preserved:** the design contract (Sections 1–30, `c4d5c48`,
299 tests) remains the approved Phase 2A baseline, except for the explicitly labelled
post-baseline amendments (e.g. §24.1 and ADR-14), which did not exist at `c4d5c48`.
The original wording is historical where it no longer matches the code, and the
current baseline lives in `PROJECT_STATUS.md`.

---

## 32. Conclusion

This document is the single authoritative architectural contract for Phase 2A. Canonical identity is opaque, asset-aware, and provider-independent. Timeframes are extensible value objects. Sessions use venue-local time templates with IANA timezones. Adjustment policy is typed and explicit. The error model distinguishes retry semantics. Routing is deterministic and explicitly configured. Migration is 6 small phases with a 299-test gate (historical). Implementation status and errata are recorded in §31.
