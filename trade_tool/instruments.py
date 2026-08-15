"""Trade Tool — provider-independent multi-market instrument domain.

Phase 2A1: domain vocabulary only.  No provider adapters, no market-data
fetching, no pipeline integration.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import Enum

# ---------------------------------------------------------------------------
# Enumerations
# ---------------------------------------------------------------------------


class AssetClass(Enum):
    CRYPTO = "crypto"
    EQUITY = "equity"
    ETF = "etf"
    INDEX = "index"


class MarketType(Enum):
    SPOT = "spot"
    PERPETUAL = "perpetual"


class AdjustmentPolicy(Enum):
    RAW = "RAW"
    SPLIT_ADJUSTED = "SPLIT_ADJUSTED"
    TOTAL_RETURN = "TOTAL_RETURN"


# ---------------------------------------------------------------------------
# Timeframe
# ---------------------------------------------------------------------------

_TIMEFRAME_RE: re.Pattern[str] = re.compile(r"^([1-9]\d*)([mhd])$")


@dataclass(frozen=True)
class Timeframe:
    """Extensible canonical timeframe.  Immutable and hashable."""

    value: str

    def __post_init__(self) -> None:
        if not _TIMEFRAME_RE.match(self.value):
            raise ValueError(
                f"Invalid timeframe {self.value!r}. "
                f"Expected <positive-int><unit> where unit is m, h, or d."
            )

    def __str__(self) -> str:
        return self.value

    def __repr__(self) -> str:
        return f"Timeframe({self.value!r})"


# ---------------------------------------------------------------------------
# Shared validators
# ---------------------------------------------------------------------------

_VENUE_RE: re.Pattern[str] = re.compile(r"^[A-Z][A-Z0-9]*$")
_UPPER_ALNUM_RE: re.Pattern[str] = re.compile(r"^[A-Z][A-Z0-9]*$")
_IANA_TZ_CACHE: dict[str, bool] = {}


def _check(condition: bool, message: str) -> None:
    if not condition:
        raise ValueError(message)


def _validate_venue(venue: str) -> None:
    """Venue must be non-empty, uppercase alphanumeric, no whitespace."""
    _check(isinstance(venue, str) and bool(_VENUE_RE.match(venue)),
           f"venue must be uppercase alphanumeric, got {venue!r}")


def _validate_timezone(tz: str) -> None:
    import zoneinfo
    if tz not in _IANA_TZ_CACHE:
        try:
            zoneinfo.ZoneInfo(tz)
        except Exception:
            raise ValueError(f"invalid IANA timezone: {tz!r}") from None
        _IANA_TZ_CACHE[tz] = True


def _validate_non_empty_no_whitespace_only(value: str, label: str) -> None:
    _check(isinstance(value, str) and value.strip(),
           f"{label} must be a non-empty string (not whitespace-only), "
           f"got {value!r}")


def _validate_required_uppercase(value: str | None, label: str) -> None:
    """Value must be non-empty, uppercase alphanumeric, or None."""
    if value is not None:
        _check(isinstance(value, str) and bool(_UPPER_ALNUM_RE.match(value)),
               f"{label} must be uppercase, got {value!r}")


# ---------------------------------------------------------------------------
# Instrument
# ---------------------------------------------------------------------------


@dataclass(frozen=True, eq=False)
class Instrument:
    """Canonical, provider-independent instrument identity.

    Equality and hashing are based **solely** on ``canonical_id``.
    Metadata differences do not change identity.

    Use the factory classmethods for construction:
        Instrument.crypto(...)
        Instrument.equity(...)
        Instrument.etf(...)
        Instrument.index(...)
    """

    canonical_id: str
    asset_class: AssetClass
    venue: str
    symbol: str

    base_currency: str | None = None
    quote_currency: str | None = None
    trading_currency: str | None = None
    market_type: MarketType | None = None

    display_name: str | None = None
    timezone: str = "UTC"

    # ---- factories --------------------------------------------------------

    @classmethod
    def crypto(
        cls, *, venue: str, symbol: str,
        base_currency: str, quote_currency: str,
        market_type: MarketType,
        display_name: str | None = None,
        timezone: str = "UTC",
    ) -> "Instrument":
        """Build a CRYPTO Instrument.  Normalises inputs to canonical case."""
        _check(market_type in (MarketType.SPOT, MarketType.PERPETUAL),
               f"market_type must be SPOT or PERPETUAL, got {market_type!r}")
        v = venue.upper()
        sym = symbol.upper()
        base = base_currency.upper()
        quote = quote_currency.upper()
        # For crypto, symbol must equal base_currency
        _check(sym == base,
               f"CRYPTO symbol must equal base_currency, "
               f"got symbol={sym!r}, base_currency={base!r}")
        cid = f"CRYPTO:{v}:{market_type.value.upper()}:{base}-{quote}"
        return cls(
            canonical_id=cid,
            asset_class=AssetClass.CRYPTO,
            venue=v, symbol=sym,
            base_currency=base, quote_currency=quote,
            trading_currency=None,
            market_type=market_type,
            display_name=display_name, timezone=timezone,
        )

    @classmethod
    def equity(
        cls, *, venue: str, symbol: str,
        trading_currency: str | None = None,
        display_name: str | None = None,
        timezone: str = "UTC",
    ) -> "Instrument":
        """Build an EQUITY Instrument.  Normalises inputs to canonical case."""
        v = venue.upper()
        sym = symbol.upper()
        tc = trading_currency.upper() if trading_currency else None
        return cls(
            canonical_id=f"EQUITY:{v}:{sym}",
            asset_class=AssetClass.EQUITY,
            venue=v, symbol=sym,
            base_currency=None, quote_currency=None,
            trading_currency=tc,
            market_type=None,
            display_name=display_name, timezone=timezone,
        )

    @classmethod
    def etf(
        cls, *, venue: str, symbol: str,
        trading_currency: str | None = None,
        display_name: str | None = None,
        timezone: str = "UTC",
    ) -> "Instrument":
        """Build an ETF Instrument.  Normalises inputs to canonical case."""
        v = venue.upper()
        sym = symbol.upper()
        tc = trading_currency.upper() if trading_currency else None
        return cls(
            canonical_id=f"ETF:{v}:{sym}",
            asset_class=AssetClass.ETF,
            venue=v, symbol=sym,
            base_currency=None, quote_currency=None,
            trading_currency=tc,
            market_type=None,
            display_name=display_name, timezone=timezone,
        )

    @classmethod
    def index(
        cls, *, venue: str, symbol: str,
        trading_currency: str | None = None,
        display_name: str | None = None,
        timezone: str = "UTC",
    ) -> "Instrument":
        """Build an INDEX Instrument.  Normalises inputs to canonical case."""
        v = venue.upper()
        sym = symbol.upper()
        tc = trading_currency.upper() if trading_currency else None
        return cls(
            canonical_id=f"INDEX:{v}:{sym}",
            asset_class=AssetClass.INDEX,
            venue=v, symbol=sym,
            base_currency=None, quote_currency=None,
            trading_currency=tc,
            market_type=None,
            display_name=display_name, timezone=timezone,
        )

    # ---- validation -------------------------------------------------------

    def __post_init__(self) -> None:
        _check(isinstance(self.canonical_id, str) and self.canonical_id,
               "canonical_id must be a non-empty string")
        _validate_venue(self.venue)
        _check(isinstance(self.symbol, str)
               and bool(_UPPER_ALNUM_RE.match(self.symbol)),
               f"symbol must be uppercase, got {self.symbol!r}")
        # Currency fields must be uppercase when present
        _validate_required_uppercase(self.base_currency, "base_currency")
        _validate_required_uppercase(self.quote_currency, "quote_currency")
        _validate_required_uppercase(self.trading_currency, "trading_currency")
        try:
            _validate_timezone(self.timezone)
        except Exception:
            raise ValueError(
                f"invalid IANA timezone: {self.timezone!r}") from None
        if self.asset_class is AssetClass.CRYPTO:
            self._validate_crypto()
        elif self.asset_class in (AssetClass.EQUITY, AssetClass.ETF,
                                   AssetClass.INDEX):
            self._validate_non_crypto()
        else:
            raise ValueError(f"unknown asset_class: {self.asset_class!r}")
        expected = self._build_canonical_id()
        _check(self.canonical_id == expected,
               f"canonical_id {self.canonical_id!r} does not match "
               f"structured fields (expected {expected!r})")

    def _validate_crypto(self) -> None:
        _check(self.market_type in (MarketType.SPOT, MarketType.PERPETUAL),
               f"CRYPTO requires market_type SPOT or PERPETUAL, "
               f"got {self.market_type!r}")
        _check(isinstance(self.base_currency, str) and self.base_currency,
               f"CRYPTO requires base_currency, got {self.base_currency!r}")
        _check(isinstance(self.quote_currency, str) and self.quote_currency,
               f"CRYPTO requires quote_currency, got {self.quote_currency!r}")
        _check(self.trading_currency is None,
               f"CRYPTO must not have trading_currency, "
               f"got {self.trading_currency!r}")
        # symbol must equal base_currency
        _check(self.symbol == self.base_currency,
               f"CRYPTO symbol must equal base_currency, "
               f"got symbol={self.symbol!r}, base_currency={self.base_currency!r}")

    def _validate_non_crypto(self) -> None:
        ac = self.asset_class.value.upper()
        _check(self.market_type is None,
               f"{ac} requires market_type=None, "
               f"got {self.market_type!r}")
        _check(self.base_currency is None,
               f"{ac} must not have base_currency, got {self.base_currency!r}")
        _check(self.quote_currency is None,
               f"{ac} must not have quote_currency, got {self.quote_currency!r}")

    def _build_canonical_id(self) -> str:
        ac = self.asset_class.value.upper()
        if self.asset_class is AssetClass.CRYPTO:
            mt = self.market_type.value.upper()  # type: ignore[union-attr]
            return f"{ac}:{self.venue}:{mt}:{self.base_currency}-{self.quote_currency}"
        return f"{ac}:{self.venue}:{self.symbol}"

    # ---- equality / hashing -----------------------------------------------

    def __eq__(self, other: object) -> bool:
        if isinstance(other, Instrument):
            return self.canonical_id == other.canonical_id
        return NotImplemented

    def __hash__(self) -> int:
        return hash(self.canonical_id)


# ---------------------------------------------------------------------------
# Canonical-ID resolution
# ---------------------------------------------------------------------------


def instrument_from_canonical_id(canonical_id: str) -> Instrument:
    """Resolve a persisted canonical ID back to an identity-only Instrument.

    Fail-closed conversion boundary between persisted canonical IDs and the
    runtime domain object.  Only the exact canonical spellings produced by
    the factory classmethods are accepted:

        CRYPTO:<VENUE>:SPOT|PERPETUAL:<BASE>-<QUOTE>
        EQUITY:<VENUE>:<SYMBOL>
        ETF:<VENUE>:<SYMBOL>
        INDEX:<VENUE>:<SYMBOL>

    Input is never trimmed, uppercased or otherwise repaired: wrong types,
    wrong segment counts, blank segments, unknown asset/market types,
    non-canonical (e.g. lowercase) spellings, invalid venues/symbols and
    malformed base/quote pairs all raise :class:`ValueError`.  Every segment
    is pre-validated against the module's exact rules before factory
    construction, and the result must round-trip to the input canonical_id.

    The returned Instrument carries identity fields only (``display_name``
    is ``None``, the default ``timezone`` applies); provider facts remain
    unset until provider enrichment.  Deterministic: no network, provider,
    persistence, environment or time-dependent work.
    """
    # isinstance excludes bool and all non-str types (bool is not a str
    # subclass), so True/False raise here like every other non-string.
    _check(isinstance(canonical_id, str),
           f"canonical_id must be a str, got {type(canonical_id).__name__}")
    parts = canonical_id.split(":")
    _check(len(parts) in (3, 4),
           f"canonical_id must have 3 or 4 ':'-separated segments, "
           f"got {canonical_id!r}")
    asset_name = parts[0]
    try:
        asset_class = AssetClass[asset_name]
    except KeyError:
        raise ValueError(
            f"unknown asset class {asset_name!r} in canonical_id "
            f"{canonical_id!r}") from None
    if asset_class is AssetClass.CRYPTO:
        _check(len(parts) == 4,
               f"CRYPTO canonical_id must have exactly 4 segments, "
               f"got {canonical_id!r}")
        venue = parts[1]
        _validate_venue(venue)
        market_type_name = parts[2]
        try:
            market_type = MarketType[market_type_name]
        except KeyError:
            raise ValueError(
                f"unknown market type {market_type_name!r} in canonical_id "
                f"{canonical_id!r}") from None
        sides = parts[3].split("-")
        _check(len(sides) == 2,
               f"CRYPTO canonical_id pair segment must contain exactly "
               f"one '-' (BASE-QUOTE), got {canonical_id!r}")
        base, quote = sides
        _check(bool(_UPPER_ALNUM_RE.match(base)),
               f"base currency must be uppercase alphanumeric, got {base!r}")
        _check(bool(_UPPER_ALNUM_RE.match(quote)),
               f"quote currency must be uppercase alphanumeric, got {quote!r}")
        resolved = Instrument.crypto(
            venue=venue, symbol=base,
            base_currency=base, quote_currency=quote,
            market_type=market_type,
        )
    else:
        _check(len(parts) == 3,
               f"{asset_name} canonical_id must have exactly 3 segments, "
               f"got {canonical_id!r}")
        venue = parts[1]
        _validate_venue(venue)
        symbol = parts[2]
        _check(bool(_UPPER_ALNUM_RE.match(symbol)),
               f"symbol must be uppercase alphanumeric, got {symbol!r}")
        if asset_class is AssetClass.EQUITY:
            resolved = Instrument.equity(venue=venue, symbol=symbol)
        elif asset_class is AssetClass.ETF:
            resolved = Instrument.etf(venue=venue, symbol=symbol)
        else:
            resolved = Instrument.index(venue=venue, symbol=symbol)
    # Fail-closed final assertion: factory construction must reproduce the
    # input exactly (no silent normalisation of anything that slipped past
    # the segment pre-validation).
    _check(resolved.canonical_id == canonical_id,
           f"canonical_id {canonical_id!r} did not round-trip through "
           f"factory construction (resolved {resolved.canonical_id!r})")
    return resolved


# ---------------------------------------------------------------------------
# ProviderInstrument
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class ProviderInstrument:
    """Maps a canonical Instrument to a specific provider's symbol space."""

    instrument: Instrument
    provider: str
    provider_symbol: str
    provider_venue_id: str
    is_delisted: bool = False

    def __post_init__(self) -> None:
        _validate_non_empty_no_whitespace_only(self.provider, "provider")
        _validate_non_empty_no_whitespace_only(self.provider_symbol,
                                                "provider_symbol")
        _validate_non_empty_no_whitespace_only(self.provider_venue_id,
                                                "provider_venue_id")


# ---------------------------------------------------------------------------
# VenueSessionInfo
# ---------------------------------------------------------------------------

_HHMM_RE: re.Pattern[str] = re.compile(r"^(?:[01]\d|2[0-3]):[0-5]\d$")


def _validate_hhmm(value: str, label: str) -> None:
    _check(bool(_HHMM_RE.match(value)),
           f"invalid HH:MM {label}: {value!r}")


def _validate_trading_days(td: tuple[int, ...] | None) -> None:
    if td is None:
        return
    _check(isinstance(td, tuple),
           f"trading_days must be a tuple, got {type(td).__name__}")
    _check(len(td) > 0, "trading_days must not be empty if provided")
    seen: set[int] = set()
    for d in td:
        _check(isinstance(d, int) and not isinstance(d, bool),
               f"trading day must be int (not bool), got {d!r}")
        _check(1 <= d <= 7, f"trading day out of range 1-7: {d}")
        _check(d not in seen, f"duplicate trading day: {d}")
        seen.add(d)


@dataclass(frozen=True)
class VenueSessionInfo:
    """Session template for a venue.  Times are in venue-local timezone."""

    venue: str
    timezone: str
    is_24_7: bool = False
    regular_open_local: str | None = None
    regular_close_local: str | None = None
    trading_days: tuple[int, ...] | None = None

    def __post_init__(self) -> None:
        _validate_venue(self.venue)
        _validate_timezone(self.timezone)
        _validate_trading_days(self.trading_days)
        # Validate HH:MM on supplied session times regardless of is_24_7
        if self.regular_open_local is not None:
            _validate_hhmm(self.regular_open_local, "regular_open_local")
        if self.regular_close_local is not None:
            _validate_hhmm(self.regular_close_local, "regular_close_local")


# ---------------------------------------------------------------------------
# InstrumentSearchResult
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class InstrumentSearchResult:
    """A provider search result linking an Instrument to a ProviderInstrument."""

    instrument: Instrument
    provider_instrument: ProviderInstrument
    display_name: str

    def __post_init__(self) -> None:
        _check(self.provider_instrument.instrument == self.instrument,
               "provider_instrument.instrument must equal instrument")
        _validate_non_empty_no_whitespace_only(self.display_name,
                                                "display_name")
