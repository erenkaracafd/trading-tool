"""Core pipeline — market-data scan, signal computation, and per-symbol
trade evaluation shared by both terminal and Streamlit modes.

All functions are deterministic for the same inputs. No side effects on
UI, reporting, or sentiment collection.
"""

from __future__ import annotations

from typing import Optional

import pandas as pd

from trade_tool.config import StrategyConfig
from trade_tool.execution import TradeExecutor
from trade_tool.indicators import TechnicalIndicators
from trade_tool.instruments import (
    AdjustmentPolicy,
    AssetClass,
    Instrument,
    MarketType,
    Timeframe,
)
from trade_tool.market_data import DataFetcher
from trade_tool.market_data.provider import MarketDataError
from trade_tool.market_data.service import MarketDataService
from trade_tool.models import TradeRecord
from trade_tool.signals import SignalGenerator, get_confirmed_row, get_live_row


# ---------------------------------------------------------------------------
# Indicator + signal computation (one symbol)
# ---------------------------------------------------------------------------

def compute_signals(raw_df, cfg: StrategyConfig):
    """Indicators + signal columns for a single symbol's OHLCV dataframe."""
    with_indicators = TechnicalIndicators.apply_all(raw_df, cfg)
    return SignalGenerator(cfg).generate(with_indicators)


# ---------------------------------------------------------------------------
# Full watchlist scan
# ---------------------------------------------------------------------------

def run_scan(
    symbols: list[str],
    timeframe: str,
    limit: int,
    cfg: StrategyConfig,
    service: MarketDataService | None = None,
):
    """Fetch + compute indicators/signals for every symbol in the watchlist.

    When *service* is ``None`` (the default), the existing ``DataFetcher``
    path is used — behaviour is identical to the pre-2A3C implementation.

    When *service* is provided, data is fetched through the
    ``MarketDataService`` (Instrument-based provider routing and resolution).
    """
    if service is not None:
        return _run_scan_via_service(symbols, timeframe, limit, cfg, service)

    # Compatibility path — unchanged from pre-2A3C
    fetcher = DataFetcher("binance")
    raw_data, errors = fetcher.fetch_all(symbols, timeframe, limit)
    data = {sym: compute_signals(df, cfg) for sym, df in raw_data.items()}
    return data, errors


# ---------------------------------------------------------------------------
# Internal helpers — string ↔ Instrument conversion (pipeline-private)
# ---------------------------------------------------------------------------


def _symbol_to_instrument(symbol: str) -> Instrument:
    """Convert a compatibility symbol string to a canonical ``Instrument``.

    Supports ``BASE/QUOTE`` crypto pairs (e.g. ``"BTC/USDT"``).
    Equity and other asset-class formats are not yet supported here.
    """
    parts = symbol.split("/")
    if len(parts) != 2:
        raise ValueError(
            f"Expected BASE/QUOTE format, got {symbol!r}"
        )
    base, quote = parts
    if not base or not quote:
        raise ValueError(
            f"Expected non-empty BASE and QUOTE, got {symbol!r}"
        )
    return Instrument.crypto(
        venue="BINANCE",
        symbol=base,
        base_currency=base,
        quote_currency=quote,
        market_type=MarketType.SPOT,
    )


def _instrument_to_compat_symbol(instrument: Instrument) -> str:
    """Map an ``Instrument`` back to the string key used by downstream code.

    Crypto → ``BASE/QUOTE`` (e.g. ``"BTC/USDT"``).
    Non-crypto → ``instrument.symbol``.
    """
    if instrument.asset_class == AssetClass.CRYPTO:
        return f"{instrument.base_currency}/{instrument.quote_currency}"
    return instrument.symbol


def default_crypto_instruments(symbols: list[str] | None = None) -> list[Instrument]:
    """Convert default WATCHLIST (or given crypto symbols) to canonical Instrument objects."""
    from trade_tool.config import WATCHLIST

    target_symbols = symbols if symbols is not None else WATCHLIST
    instruments: list[Instrument] = []
    for sym in target_symbols:
        try:
            instruments.append(_symbol_to_instrument(sym))
        except ValueError:
            continue
    return instruments


def bound_scan_universe(
    primary_instruments: list[Instrument],
    secondary_instruments: list[Instrument] | None = None,
    max_instruments: int = 100,
) -> tuple[list[Instrument], int]:
    """Combine and bound instruments to max_instruments preserving order and uniqueness.

    Primary instruments take precedence over secondary instruments.
    Returns (bounded_instruments_list, excluded_count).
    """
    seen: set[str] = set()
    combined: list[Instrument] = []

    all_inputs = list(primary_instruments) + (
        list(secondary_instruments) if secondary_instruments else []
    )
    for inst in all_inputs:
        if inst.canonical_id not in seen:
            seen.add(inst.canonical_id)
            combined.append(inst)

    if len(combined) > max_instruments:
        excluded_count = len(combined) - max_instruments
        return combined[:max_instruments], excluded_count
    return combined, 0


def _run_scan_via_service(
    symbols: list[str],
    timeframe_str: str,
    limit: int,
    cfg: StrategyConfig,
    service: MarketDataService,
):
    """Internal path: fetch through ``MarketDataService`` and return
    compatibility-format data and errors dicts.
    """
    tf = Timeframe(timeframe_str)
    instruments = [_symbol_to_instrument(s) for s in symbols]

    data: dict[str, pd.DataFrame] = {}
    errors: dict[str, str] = {}

    for inst in instruments:
        try:
            result = service.fetch_ohlcv(inst, tf, limit)
            key = _instrument_to_compat_symbol(inst)
            data[key] = compute_signals(result.candles, cfg)
        except MarketDataError as e:
            key = _instrument_to_compat_symbol(inst)
            errors[key] = str(e)

    return data, errors


# ---------------------------------------------------------------------------
# Canonical Instrument analysis scan (Phase 2A7C) — analysis foundation only
# ---------------------------------------------------------------------------

_SCAN_MIN_INSTRUMENTS = 1
_SCAN_MAX_INSTRUMENTS = 100


def run_instrument_scan(
    instruments: list[Instrument],
    timeframe: Timeframe,
    limit: int,
    cfg: StrategyConfig,
    service: MarketDataService,
) -> tuple[dict[str, pd.DataFrame], dict[str, str]]:
    """Provider-independent analysis scan over canonical ``Instrument`` objects.

    Foundation analysis path only: no trade execution, no sentiment, no
    persistence, no UI.  Fetches OHLCV through ``MarketDataService`` for each
    instrument in caller order and computes signals from the candles.

    Per asset class, the adjustment policy is explicit (ADR-11):

    * ``AssetClass.CRYPTO`` → ``AdjustmentPolicy.RAW``
    * ``AssetClass.EQUITY`` → ``AdjustmentPolicy.SPLIT_ADJUSTED``
    * ``AssetClass.ETF``, ``AssetClass.INDEX`` and any other class → a
      deterministic per-instrument error keyed by ``canonical_id``; the
      service is never called (asset classes are never silently
      reinterpreted as equity or crypto).

    Result and error keys are exclusively the instrument's opaque
    ``canonical_id`` — never ticker or venue strings.

    ``MarketDataError`` raised by the service for one instrument is recorded
    as plain ``str(exc)`` under that instrument's ``canonical_id`` and the
    scan continues with the next instrument.  Any other exception from
    ``service.fetch_ohlcv`` (programming error) or from ``compute_signals``
    propagates immediately and is never converted into a per-instrument
    error.

    Args:
        instruments: Canonical instruments to scan (1..100, no duplicate
            ``canonical_id``).
        timeframe: Candle interval for every fetch.
        limit: Positive int — maximum candles per fetch.
        cfg: Strategy configuration for signal computation.
        service: Routing/resolution/fetch service.

    Returns:
        ``(data, errors)`` — ``data`` maps ``canonical_id`` to the
        ``compute_signals`` output DataFrame; ``errors`` maps ``canonical_id``
        to a deterministic error string.

    Raises:
        TypeError: wrong argument types (instruments list elements,
            timeframe, cfg, service).
        ValueError: instruments count outside 1..100, duplicate
            ``canonical_id``, or a non-positive/non-int ``limit``.
    """
    # -- strict fail-fast validation (before any service call) ---------------
    if not isinstance(instruments, list):
        raise TypeError(
            f"instruments must be a list, got {type(instruments).__name__!r}"
        )
    for i, inst in enumerate(instruments):
        if not isinstance(inst, Instrument):
            raise TypeError(
                f"instruments[{i}] must be Instrument, "
                f"got {type(inst).__name__!r}"
            )
    if not (_SCAN_MIN_INSTRUMENTS <= len(instruments) <= _SCAN_MAX_INSTRUMENTS):
        raise ValueError(
            f"instruments must contain {_SCAN_MIN_INSTRUMENTS}.."
            f"{_SCAN_MAX_INSTRUMENTS} entries, got {len(instruments)}"
        )
    seen_canonical_ids: set[str] = set()
    for inst in instruments:
        if inst.canonical_id in seen_canonical_ids:
            raise ValueError(
                f"duplicate canonical_id {inst.canonical_id!r} in instruments"
            )
        seen_canonical_ids.add(inst.canonical_id)
    if not isinstance(timeframe, Timeframe):
        raise TypeError(
            f"timeframe must be Timeframe, got {type(timeframe).__name__!r}"
        )
    if isinstance(limit, bool) or not isinstance(limit, int) or limit <= 0:
        raise ValueError(
            f"limit must be a positive int, got {limit!r}"
        )
    if not isinstance(cfg, StrategyConfig):
        raise TypeError(
            f"cfg must be StrategyConfig, got {type(cfg).__name__!r}"
        )
    if not isinstance(service, MarketDataService):
        raise TypeError(
            f"service must be MarketDataService, "
            f"got {type(service).__name__!r}"
        )

    # -- bounded scan in caller order -----------------------------------------
    data: dict[str, pd.DataFrame] = {}
    errors: dict[str, str] = {}

    for inst in instruments:
        if inst.asset_class is AssetClass.CRYPTO:
            adjustment = AdjustmentPolicy.RAW
        elif inst.asset_class is AssetClass.EQUITY:
            adjustment = AdjustmentPolicy.SPLIT_ADJUSTED
        else:
            errors[inst.canonical_id] = (
                f"Instrument {inst.canonical_id!r} has unsupported asset "
                f"class {inst.asset_class.value!r} for canonical analysis scan"
            )
            continue

        try:
            result = service.fetch_ohlcv(inst, timeframe, limit, adjustment)
        except MarketDataError as exc:
            errors[inst.canonical_id] = str(exc)
            continue

        data[inst.canonical_id] = compute_signals(result.candles, cfg)

    return data, errors


# ---------------------------------------------------------------------------
# Per-symbol evaluation (one confirmed candle, one symbol, at most one action)
# ---------------------------------------------------------------------------

def _is_retryable(status: dict, executed: Optional[TradeRecord], entry_attempt: Optional[object] = None) -> bool:
    """Classify a signal-evaluation outcome for the current confirmed candle.

    Returns True only when the candle must NOT be marked as processed, i.e.
    the outcome can become actionable on the SAME closed candle once the
    blocking condition clears:

    * a valid LONG/SHORT entry signal (``OPEN_LONG`` / ``OPEN_SHORT``) that
      produced no trade — it was blocked only by insufficient shared cash or
      the concurrent-position cap, both of which can clear without a new
      confirmed candle;
    * an entry vetoed by sentiment (action ``NONE`` with the
      ``"BLOCKED (SENTIMENT)"`` label) — a later, better sentiment reading on
      the same candle may allow the entry.

    Every terminal outcome returns False: a trade already happened this
    candle (``executed`` is not None), a neutral or hold no-action state,
    an exit signal, and any unknown/unlisted state (fail closed toward
    terminal — such a state cannot become actionable without a new
    confirmed candle).

    Terminal risk blocks (e.g. invalid ATR, low R:R, lot size 0, min notional)
    fail closed and return False so the candle is marked processed and does
    not loop forever. Dynamic conditions (insufficient cash, daily loss limit,
    risk capacity, stale data) return True so they can clear during the candle.
    """
    if executed is not None:
        return False
    action = status.get("action")
    if action in ("OPEN_LONG", "OPEN_SHORT"):
        if entry_attempt is not None:
            if entry_attempt.risk_result is not None:
                terminal_reasons = {
                    "BLOCK_INVALID_PRICE",
                    "BLOCK_INVALID_ATR",
                    "BLOCK_INVALID_SIDE",
                    "BLOCK_RR_TOO_LOW",
                    "BLOCK_STOP_OUT_OF_BOUNDS",
                    "BLOCK_LOT_SIZE_ZERO",
                    "BLOCK_MIN_NOTIONAL",
                    "BLOCK_INVALID_ASSET_TYPE",
                    "BLOCK_UNSUPPORTED_ASSET_CLASS",
                    "BLOCK_INVALID_PORTFOLIO_RISK_STATE",
                }
                dynamic_reasons = {
                    "BLOCK_INSUFFICIENT_CASH",
                    "BLOCK_MAX_CONCURRENT_POSITIONS",
                    "BLOCK_DAILY_BASELINE_UNAVAILABLE",
                    "BLOCK_PORTFOLIO_VALUATION_INCOMPLETE",
                    "BLOCK_MISSING_OPEN_POSITION_RISK_DATA",
                    "BLOCK_DAILY_LOSS_EXCEEDED",
                    "BLOCK_MAX_PORTFOLIO_RISK_EXCEEDED",
                    "BLOCK_GROSS_EXPOSURE_EXCEEDED",
                    "BLOCK_DIRECTIONAL_EXPOSURE_EXCEEDED",
                    "BLOCK_STALE_MARKET_DATA",
                }
                reasons = entry_attempt.reasons or ()
                if any(r in terminal_reasons for r in reasons):
                    return False
                if any(r in dynamic_reasons for r in reasons):
                    return True
                return False  # unknown risk reasons fail-closed to terminal
            if any(
                r in ("BLOCK_INSUFFICIENT_CASH", "BLOCK_MAX_CONCURRENT_POSITIONS", "BLOCK_STALE_MARKET_DATA")
                for r in entry_attempt.reasons
            ):
                return True
            return False
        return True
    if action == "NONE" and "BLOCKED (SENTIMENT)" in status.get("label", ""):
        return True
    return False


def evaluate_and_trade_symbol(
    df: pd.DataFrame,
    executor: TradeExecutor,
    symbol: str,
    sentiment_score: Optional[float] = None,
    risk_engine: Optional[object] = None,
    current_prices: Optional[dict[str, float]] = None,
    asset_class: Optional[AssetClass] = None,
    timeframe: str = "1h",
    market_data_fresh: Optional[bool] = None,
) -> Optional[TradeRecord]:
    """Single decision step for ONE symbol, called once per polling cycle. No-repaint safe.

    1. Stop-Loss / Take-Profit are checked first, against the live price
       (sentiment is never consulted here — see `check_stop_loss_take_profit`).
       When SL/TP fires, the current confirmed candle is marked processed so
       the same candle cannot immediately re-open the symbol.
    2. If no SL/TP fired, evaluate the strategy signal (entry or exit,
       whichever is contextually relevant given the current position side —
       or lack thereof) on the last CLOSED candle, applying the sentiment
       veto to NEW entries only, and act at most once per distinct closed
       candle for THIS symbol.

    Terminal outcomes mark the confirmed candle in ``last_processed_ts`` and
    persist it. Retryable outcomes (sentiment veto, or an entry blocked only
    by insufficient shared cash / the concurrent-position cap / dynamic risk limits)
    do NOT mark the candle, so the same closed candle can be retried once the blocking
    condition clears; a successful retry is then deduplicated by the
    existing per-candle check.
    """
    live_row = get_live_row(df)
    current_price = float(live_row["close"])

    confirmed_row = get_confirmed_row(df)
    confirmed_ts = confirmed_row.name.isoformat() if hasattr(confirmed_row.name, "isoformat") else str(confirmed_row.name)

    sl_tp_trade = executor.check_stop_loss_take_profit(symbol, current_price, live_row)
    if sl_tp_trade is not None:
        # SL/TP consumed this candle: mark it before returning so the same
        # confirmed candle cannot immediately re-open the symbol.
        executor.last_processed_ts[symbol] = confirmed_ts
        executor._save()
        return sl_tp_trade

    if confirmed_ts == executor.last_processed_ts.get(symbol):
        return None  # already acted on this closed candle for this symbol

    current_side = executor.portfolio.side_of(symbol)
    status = SignalGenerator.evaluate(
        confirmed_row, current_side,
        sentiment_score=sentiment_score,
        sentiment_reject_threshold=executor.cfg.sentiment_reject_threshold,
        enable_sentiment_filter=executor.cfg.enable_sentiment_filter,
    )

    executed = None
    close_price = float(confirmed_row["close"])
    active_freshness = True if market_data_fresh is None else bool(market_data_fresh)

    if status["action"] == "OPEN_LONG":
        executed = executor.open_position(
            symbol, "LONG", close_price, confirmed_row,
            note="Strategy signal (closed candle)", sentiment_score=sentiment_score,
            risk_engine=risk_engine, current_prices=current_prices,
            asset_class=asset_class, market_data_fresh=active_freshness,
        )
    elif status["action"] == "OPEN_SHORT":
        executed = executor.open_position(
            symbol, "SHORT", close_price, confirmed_row,
            note="Strategy signal (closed candle)", sentiment_score=sentiment_score,
            risk_engine=risk_engine, current_prices=current_prices,
            asset_class=asset_class, market_data_fresh=active_freshness,
        )
    elif status["action"] in ("CLOSE_LONG", "CLOSE_SHORT"):
        executed = executor.close_position(
            symbol, close_price, confirmed_row,
            note="Strategy signal (closed candle)", reason="SIGNAL",
            sentiment_score=sentiment_score,
        )


    if _is_retryable(status, executed, entry_attempt=executor.last_entry_attempt):
        # The same candle may still become actionable: mark nothing and
        # persist nothing (open_position/close_position only saved on success).
        return None

    executor.last_processed_ts[symbol] = confirmed_ts
    executor._save()
    return executed


# ---------------------------------------------------------------------------
# Full-watchlist evaluation
# ---------------------------------------------------------------------------

def evaluate_and_trade_all(
    data,
    executor: TradeExecutor,
    sentiment_data: Optional[dict[str, dict]] = None,
    risk_engine: Optional[object] = None,
    timeframe: str = "1h",
):
    """Run the per-symbol decision step across the whole watchlist."""
    live_prices = {sym: float(get_live_row(df)["close"]) for sym, df in data.items()}
    executed = []
    for symbol, df in data.items():
        sent = (sentiment_data or {}).get(symbol, {})
        trade = evaluate_and_trade_symbol(
            df,
            executor,
            symbol,
            sentiment_score=sent.get("sentiment_score"),
            risk_engine=risk_engine,
            current_prices=live_prices,
            timeframe=timeframe,
        )
        if trade is not None:
            executed.append(trade)
            # Update live price map with latest trades if relevant
            live_prices[symbol] = float(get_live_row(df)["close"])
    return executed
