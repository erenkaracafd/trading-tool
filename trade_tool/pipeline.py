"""Core pipeline — market-data scan, signal computation, and per-symbol
trade evaluation shared by both terminal and Streamlit modes.

All functions are deterministic for the same inputs. No side effects on
UI, reporting, or sentiment collection.
"""

from __future__ import annotations

from typing import Optional

import pandas as pd

from trade_tool.config import TREND_BREAKOUT, StrategyConfig, TrendBreakoutConfig
from trade_tool.execution import TradeExecutor
from trade_tool.indicators import TechnicalIndicators
from trade_tool.instruments import (
    AdjustmentPolicy,
    AssetClass,
    Instrument,
    MarketType,
    Timeframe,
)
from trade_tool.decision import (
    CandidateType,
    DecisionAuditStore,
    DecisionCycleAudit,
    DecisionEngine,
    DecisionOutcome,
    DecisionPlan,
    DecisionRecord,
    DecisionReplaySnapshot,
    PlannedDecision,
    is_decision_attempt_retryable,
    map_failure_reasons_to_decision_outcome,
)
from trade_tool.market_data import DataFetcher

from trade_tool.market_data.provider import MarketDataError, NetworkError
from trade_tool.market_data.service import MarketDataService
from trade_tool.models import EntryAttemptResult, Portfolio, TradeRecord

from trade_tool.signals import (
    REGIME_TIMEFRAME_OFF,
    REGIME_WARMUP,
    SignalGenerator,
    TrendBreakoutSignalGenerator,
    compute_btc_regime,
    get_confirmed_row,
    get_live_row,
)






# ---------------------------------------------------------------------------
# Indicator + signal computation (one symbol)
# ---------------------------------------------------------------------------

def compute_signals(raw_df, cfg: StrategyConfig):
    """Indicators + signal columns for a single symbol's OHLCV dataframe.

    This is the SMA/RSI/MACD analysis used by the equity and daily analysis
    scans. The crypto paper-trading scan (``run_scan``) uses
    ``compute_trend_breakout_signals`` instead.
    """
    with_indicators = TechnicalIndicators.apply_all(raw_df, cfg)
    return SignalGenerator(cfg).generate(with_indicators)


def compute_trend_breakout_signals(
    raw_df,
    cfg: StrategyConfig,
    regime,
    params: TrendBreakoutConfig = TREND_BREAKOUT,
):
    """Indicators + Phase 1 trend-breakout signal columns for one crypto symbol.

    ``regime`` comes from ``compute_btc_regime`` (or is a single regime
    label / None, which blocks entries).
    """
    with_indicators = TechnicalIndicators.apply_all(raw_df, cfg)
    return TrendBreakoutSignalGenerator(params).generate(with_indicators, regime)


def _scan_regime(symbols, raw_data, timeframe, limit, fetch_regime_frame, params):
    """BTC regime for one crypto scan: ``(regime, error_message)``.

    BTC is fetched separately (and not traded) when it is not one of the
    scanned symbols. Any failure leaves the regime unavailable, which blocks
    new entries but never exits.
    """
    if timeframe != params.timeframe:
        return REGIME_TIMEFRAME_OFF, None
    if params.regime_symbol in raw_data:
        return compute_btc_regime(raw_data[params.regime_symbol], params), None
    if params.regime_symbol in symbols:
        return None, None  # requested but failed; its error is already recorded
    if limit - 1 < params.regime_min_history_bars:
        return REGIME_WARMUP, None  # too little history to ever be ready
    try:
        btc_df = fetch_regime_frame(params.regime_symbol)
    except (MarketDataError, RuntimeError, ValueError) as exc:
        return None, f"BTC regime source unavailable: {exc}"
    return compute_btc_regime(btc_df, params), None


# ---------------------------------------------------------------------------
# Full watchlist scan
# ---------------------------------------------------------------------------

def run_scan(
    symbols: list[str],
    timeframe: str,
    limit: int,
    cfg: StrategyConfig,
    service: MarketDataService | None = None,
    params: TrendBreakoutConfig = TREND_BREAKOUT,
):
    """Fetch + compute indicators/signals for every symbol in the watchlist.

    Signals follow the Phase 1 crypto trend-breakout strategy, gated by the
    BTC regime of the same scan.

    When *service* is ``None`` (the default), the ``DataFetcher`` path is
    used. When *service* is provided, data is fetched through the
    ``MarketDataService`` (Instrument-based provider routing and resolution).
    """
    if service is not None:
        return _run_scan_via_service(symbols, timeframe, limit, cfg, service, params)

    fetcher = DataFetcher("binance")
    raw_data, errors = fetcher.fetch_all(symbols, timeframe, limit)
    regime, regime_error = _scan_regime(
        symbols, raw_data, timeframe, limit,
        lambda sym: fetcher.fetch_ohlcv(sym, timeframe, limit),
        params,
    )
    if regime_error is not None:
        errors[params.regime_symbol] = regime_error
    data = {
        sym: compute_trend_breakout_signals(df, cfg, regime, params)
        for sym, df in raw_data.items()
    }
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


# After this many network errors in a row the exchange counts as unreachable:
# the scan does not call it again, and the next scan starts a new count.
NETWORK_ERRORS_TO_GIVE_UP = 2
_NOT_FETCHED = (
    f"Not fetched: {NETWORK_ERRORS_TO_GIVE_UP} network errors in a row, "
    "so the exchange was not asked again in this scan"
)


def _run_scan_via_service(
    symbols: list[str],
    timeframe_str: str,
    limit: int,
    cfg: StrategyConfig,
    service: MarketDataService,
    params: TrendBreakoutConfig = TREND_BREAKOUT,
):
    """Internal path: fetch through ``MarketDataService`` and return
    compatibility-format data and errors dicts.

    After ``NETWORK_ERRORS_TO_GIVE_UP`` network errors in a row no further
    pair is fetched, the regime pair included; each gets an error text.
    """
    tf = Timeframe(timeframe_str)
    instruments = [_symbol_to_instrument(s) for s in symbols]

    raw_data: dict[str, pd.DataFrame] = {}
    errors: dict[str, str] = {}
    network_errors = 0  # in a row, in the order of the loop

    for inst in instruments:
        key = _instrument_to_compat_symbol(inst)
        if network_errors >= NETWORK_ERRORS_TO_GIVE_UP:
            errors[key] = _NOT_FETCHED
            continue
        try:
            raw_data[key] = service.fetch_ohlcv(inst, tf, limit).candles
            network_errors = 0
        except NetworkError as e:
            network_errors += 1
            errors[key] = str(e)
        except MarketDataError as e:
            network_errors = 0  # the exchange answered
            errors[key] = str(e)

    def fetch_regime_frame(symbol: str) -> pd.DataFrame:
        if network_errors >= NETWORK_ERRORS_TO_GIVE_UP:
            raise NetworkError(_NOT_FETCHED)
        return service.fetch_ohlcv(_symbol_to_instrument(symbol), tf, limit).candles

    regime, regime_error = _scan_regime(
        symbols, raw_data, timeframe_str, limit, fetch_regime_frame, params,
    )
    if regime_error is not None:
        errors[params.regime_symbol] = regime_error

    data = {
        key: compute_trend_breakout_signals(df, cfg, regime, params)
        for key, df in raw_data.items()
    }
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

def _is_retryable(
    status: dict,
    executed: Optional[TradeRecord],
    entry_attempt: Optional[object] = None,
    symbol: Optional[str] = None,
) -> bool:
    """Classify a signal-evaluation outcome for the current confirmed candle.

    Returns True only when the candle must NOT be marked as processed, i.e.
    the outcome can become actionable on the SAME closed candle once the
    blocking condition clears.
    """
    if executed is not None:
        return False
    action = status.get("action")
    if action in ("OPEN_LONG", "OPEN_SHORT"):
        if entry_attempt is not None:
            # Check symbol identity to guarantee attempts from other symbols never leak
            if symbol is not None and getattr(entry_attempt, "symbol", None) is not None:
                if entry_attempt.symbol != symbol:
                    return False
            if hasattr(entry_attempt, "retryable"):
                return bool(entry_attempt.retryable)
            reasons = getattr(entry_attempt, "reasons", ())
            return is_decision_attempt_retryable(reasons)
        return False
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
        executor.mark_processed(symbol, confirmed_ts)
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
    if risk_engine is not None:
        active_freshness = market_data_fresh is True
    else:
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

    if _is_retryable(status, executed, entry_attempt=executor.last_entry_attempt, symbol=symbol):
        # The same candle may still become actionable: mark nothing and
        # persist nothing (open_position/close_position only saved on success).
        return None

    executor.mark_processed(symbol, confirmed_ts)
    return executed


# ---------------------------------------------------------------------------
def evaluate_and_trade_all(
    data,
    executor: TradeExecutor,
    sentiment_data: Optional[dict[str, dict]] = None,
    risk_engine: Optional[object] = None,
    timeframe: str = "1h",
    freshness_by_symbol: Optional[dict[str, bool]] = None,
    scanner_scores: Optional[dict[str, float]] = None,
    audit_store: Optional[DecisionAuditStore] = None,
    net_external_cashflow_today: float = 0.0,
    trailing_stop: Optional[TrendBreakoutConfig] = None,
    entries_enabled: bool = True,
) -> list[TradeRecord]:

    """Run deterministic decision engine and execution across the whole watchlist.

    1. Pure candidate extraction across all symbols (stops, exits, and ranked entries).
    2. Deterministic execution planning: dynamic stops and exits release cash/positions
       in a working projection; entry candidates are evaluated in strict score order.
    3. Sequential execution of approved trades via TradeExecutor.
    4. Post-execution reconciliation: final DecisionPlan records actual runtime outcomes,
       trade IDs, and position IDs.
    5. Exact retry/persistence tracking: executed trades and terminal blocks advance
       last_processed_ts; retryable blocks remain retryable on the same closed candle.
    6. Durable audit persistence of the final reconciled DecisionPlan.

    When *trailing_stop* is given and *timeframe* is its timeframe, each closed
    candle that is new since the last check is first compared with the stops of
    the open positions (``TradeExecutor.check_closed_candle_stops``): a stop it
    reached closes the position before anything is planned, and the other stops
    are trailed candle by candle, so this cycle's checks already use them.
    Those exits are part of the returned trades. With *trailing_stop*, only
    that check moves ``last_processed_ts`` of a held pair. Its
    ``max_entry_delay_minutes`` also limits entries: one whose signal candle
    closed longer ago than that, by the executor's clock, is refused. Entries
    are booked at the live price of this cycle.

    With ``entries_enabled`` False no position is opened: an entry signal is
    still ranked and audited, refused with ``BLOCK_ENTRIES_DISABLED`` and not
    tried again on the same candle. Exits are the same as with entries on.

    ``executor.last_cycle_audit`` is left with the audit of this cycle, and with
    None when there was none.
    """
    executor.last_cycle_audit = None  # a scan without data must leave no older cycle behind
    if not data:
        return []

    stop_exits: list[TradeRecord] = []
    if trailing_stop is not None and timeframe == trailing_stop.timeframe:
        stop_exits = executor.check_closed_candle_stops(
            data, atr_multiplier=trailing_stop.trailing_atr_multiplier, timeframe=timeframe
        )

    def held_under_stop_check(symbol: str) -> bool:
        """True when only the stop check may move the pair's last processed candle."""
        return trailing_stop is not None and executor.portfolio.is_holding(symbol)

    # One clock reading per cycle: the entry window and the plan use the same moment.
    now = executor.utc_now()

    # 1. Candidate Extraction (pure, non-mutating)
    candidates = DecisionEngine.extract_candidates(
        data,
        executor.portfolio,
        cfg=executor.cfg,
        sentiment_data=sentiment_data,
        freshness_by_symbol=freshness_by_symbol,
        last_processed_ts=executor.last_processed_ts,
        scanner_scores=scanner_scores,
        sentiment_reject_threshold=executor.cfg.sentiment_reject_threshold,
        enable_sentiment_filter=executor.cfg.enable_sentiment_filter,
        timeframe=timeframe,
        now=now,
        max_entry_delay_minutes=(
            trailing_stop.max_entry_delay_minutes if trailing_stop is not None else None
        ),
        entries_enabled=entries_enabled,
    )

    live_prices = {sym: float(get_live_row(df)["close"]) for sym, df in data.items()}

    # Authoritative daily baseline from persisted state (public thread-safe locking)
    starting_baseline = (
        executor.ensure_daily_risk_baseline(current_prices=live_prices)
        if risk_engine is not None
        else None
    )

    # Realized PnL of today's closed trades feeds the daily loss kill switch
    realized_pnl_today = (
        executor.realized_pnl_today() if risk_engine is not None else None
    )

    # Capture immutable starting portfolio snapshot for replay
    portfolio_snapshot = Portfolio(
        cash=float(executor.portfolio.cash),
        active_positions={
            sym: pos for sym, pos in executor.portfolio.active_positions.items()
        },
    )

    # 2. Decision Planning (exit-first capacity recycling, score ranking, sequential projection)
    plan = DecisionEngine.plan_decisions(
        candidates,
        executor.portfolio,
        cfg=executor.cfg,
        risk_engine=risk_engine,
        current_prices=live_prices,
        starting_day_equity=starting_baseline,
        net_external_cashflow_today=net_external_cashflow_today,
        realized_pnl_today=realized_pnl_today,
        now=now,
    )

    # Replay Snapshot capturing exact inputs at the planning boundary
    replay_snapshot = DecisionReplaySnapshot(
        candidates=tuple(candidates),
        portfolio=portfolio_snapshot,
        current_prices=dict(live_prices),
        config=executor.cfg.to_dict(),
        risk_config=risk_engine.config.to_dict() if risk_engine is not None and hasattr(risk_engine, "config") else None,
        starting_day_equity=starting_baseline,
        net_external_cashflow_today=float(net_external_cashflow_today),
        cycle_id=plan.cycle_id,
        timestamp=plan.timestamp,
        realized_pnl_today=realized_pnl_today,
    )



    executed: list[TradeRecord] = list(stop_exits)
    reconciled_decisions: list[PlannedDecision] = []
    processed_symbols = set()

    # 3. Sequential Execution of Planned Decisions with Post-Execution Reconciliation
    for decision in plan.decisions:
        cand = decision.candidate
        symbol = cand.symbol
        processed_symbols.add(symbol)
        df = data[symbol]
        live_row = get_live_row(df)
        confirmed_row = get_confirmed_row(df)
        confirmed_ts = cand.confirmed_ts

        executor.last_entry_attempt = None

        if cand.candidate_type is CandidateType.DYNAMIC_STOP:
            sl_tp_trade = executor.check_stop_loss_take_profit(
                symbol, cand.signal_price, live_row
            )
            if sl_tp_trade is not None:
                executor.mark_processed(symbol, confirmed_ts)
                executed.append(sl_tp_trade)
                live_prices[symbol] = float(get_live_row(df)["close"])
                reconciled_rec = DecisionRecord(
                    decision_id=decision.record.decision_id,
                    timestamp=decision.record.timestamp,
                    symbol=decision.record.symbol,
                    action=decision.record.action,
                    candidate_type=decision.record.candidate_type,
                    outcome=DecisionOutcome.EXECUTED,
                    reasons=decision.record.reasons,
                    trade_id=sl_tp_trade.id,
                    position_id=sl_tp_trade.position_id,
                    risk_result=decision.record.risk_result,
                    metadata=decision.record.metadata,
                )
                reconciled_decisions.append(
                    PlannedDecision(
                        candidate=cand,
                        record=reconciled_rec,
                        sizing_result=decision.sizing_result,
                        approved=True,
                        allocated_margin=decision.allocated_margin,
                        allocated_amount=decision.allocated_amount,
                        stop_loss_price=decision.stop_loss_price,
                        take_profit_price=decision.take_profit_price,
                    )
                )
            else:
                reconciled_rec = DecisionRecord(
                    decision_id=decision.record.decision_id,
                    timestamp=decision.record.timestamp,
                    symbol=decision.record.symbol,
                    action=decision.record.action,
                    candidate_type=decision.record.candidate_type,
                    outcome=DecisionOutcome.NO_ACTION,
                    reasons=("NOT_TRIGGERED",),
                    risk_result=decision.record.risk_result,
                    metadata=decision.record.metadata,
                )
                reconciled_decisions.append(
                    PlannedDecision(
                        candidate=cand,
                        record=reconciled_rec,
                        sizing_result=decision.sizing_result,
                        approved=False,
                    )
                )

        elif cand.candidate_type is CandidateType.EXIT_SIGNAL:
            trade = executor.close_position(
                symbol,
                cand.signal_price,
                confirmed_row,
                note="Strategy signal (closed candle)",
                reason="SIGNAL",
                sentiment_score=cand.sentiment_score,
            )
            if trade is not None:
                executor.mark_processed(symbol, confirmed_ts)
                executed.append(trade)
                live_prices[symbol] = float(get_live_row(df)["close"])
                reconciled_rec = DecisionRecord(
                    decision_id=decision.record.decision_id,
                    timestamp=decision.record.timestamp,
                    symbol=decision.record.symbol,
                    action=decision.record.action,
                    candidate_type=decision.record.candidate_type,
                    outcome=DecisionOutcome.EXECUTED,
                    reasons=decision.record.reasons,
                    trade_id=trade.id,
                    position_id=trade.position_id,
                    risk_result=decision.record.risk_result,
                    metadata=decision.record.metadata,
                )
                reconciled_decisions.append(
                    PlannedDecision(
                        candidate=cand,
                        record=reconciled_rec,
                        sizing_result=decision.sizing_result,
                        approved=True,
                        allocated_margin=decision.allocated_margin,
                        allocated_amount=decision.allocated_amount,
                        stop_loss_price=decision.stop_loss_price,
                        take_profit_price=decision.take_profit_price,
                    )
                )
            else:
                executor.mark_processed(symbol, confirmed_ts)
                reconciled_rec = DecisionRecord(
                    decision_id=decision.record.decision_id,
                    timestamp=decision.record.timestamp,
                    symbol=decision.record.symbol,
                    action=decision.record.action,
                    candidate_type=decision.record.candidate_type,
                    outcome=DecisionOutcome.NO_ACTION,
                    reasons=("NO_ACTIVE_POSITION",),
                    risk_result=decision.record.risk_result,
                    metadata=decision.record.metadata,
                )
                reconciled_decisions.append(
                    PlannedDecision(
                        candidate=cand,
                        record=reconciled_rec,
                        sizing_result=decision.sizing_result,
                        approved=False,
                    )
                )

        elif cand.candidate_type in (CandidateType.ENTRY_LONG, CandidateType.ENTRY_SHORT):
            side = "LONG" if cand.action == "OPEN_LONG" else "SHORT"
            if decision.approved:
                if risk_engine is not None:
                    active_freshness = cand.market_data_fresh is True
                else:
                    active_freshness = True if cand.market_data_fresh is None else bool(cand.market_data_fresh)

                trade = executor.open_position(
                    symbol,
                    side,
                    cand.signal_price,
                    confirmed_row,
                    note="Strategy signal (closed candle)",
                    sentiment_score=cand.sentiment_score,
                    risk_engine=risk_engine,
                    current_prices=live_prices,
                    starting_day_equity=starting_baseline,
                    net_external_cashflow_today=net_external_cashflow_today,
                    asset_class=cand.asset_class,
                    market_data_fresh=active_freshness,
                )

                if trade is not None:
                    executor.mark_processed(symbol, confirmed_ts)
                    executed.append(trade)
                    live_prices[symbol] = float(get_live_row(df)["close"])
                    runtime_risk_res = (
                        executor.last_entry_attempt.risk_result
                        if executor.last_entry_attempt and executor.last_entry_attempt.risk_result is not None
                        else decision.record.risk_result
                    )
                    runtime_reasons = (
                        executor.last_entry_attempt.reasons
                        if executor.last_entry_attempt and executor.last_entry_attempt.reasons
                        else decision.record.reasons
                    )
                    reconciled_rec = DecisionRecord(
                        decision_id=decision.record.decision_id,
                        timestamp=decision.record.timestamp,
                        symbol=decision.record.symbol,
                        action=decision.record.action,
                        candidate_type=decision.record.candidate_type,
                        outcome=DecisionOutcome.EXECUTED,
                        reasons=runtime_reasons,
                        trade_id=trade.id,
                        position_id=trade.position_id,
                        risk_result=runtime_risk_res,
                        metadata=decision.record.metadata,
                    )
                    pos_margin = (
                        executor.portfolio.active_positions[symbol].margin
                        if symbol in executor.portfolio.active_positions
                        else decision.allocated_margin
                    )
                    reconciled_decisions.append(
                        PlannedDecision(
                            candidate=cand,
                            record=reconciled_rec,
                            sizing_result=runtime_risk_res,
                            approved=True,
                            allocated_margin=pos_margin,
                            allocated_amount=trade.amount,
                            stop_loss_price=trade.stop_loss_price,
                            take_profit_price=trade.take_profit_price,
                        )
                    )

                else:
                    attempt = executor.last_entry_attempt
                    reasons = attempt.reasons if attempt is not None else decision.record.reasons
                    outcome = map_failure_reasons_to_decision_outcome(reasons)
                    runtime_risk_res = attempt.risk_result if attempt is not None else decision.record.risk_result

                    reconciled_rec = DecisionRecord(
                        decision_id=decision.record.decision_id,
                        timestamp=decision.record.timestamp,
                        symbol=decision.record.symbol,
                        action=decision.record.action,
                        candidate_type=decision.record.candidate_type,
                        outcome=outcome,
                        reasons=reasons,
                        risk_result=runtime_risk_res,
                        metadata=decision.record.metadata,
                    )
                    reconciled_decisions.append(
                        PlannedDecision(
                            candidate=cand,
                            record=reconciled_rec,
                            sizing_result=runtime_risk_res,
                            approved=False,
                        )
                    )

                    status = cand.metadata.get("signal_status") or {"action": cand.action, "label": ""}
                    if not (
                        _is_retryable(status, None, entry_attempt=executor.last_entry_attempt, symbol=symbol)
                        or held_under_stop_check(symbol)
                    ):
                        executor.mark_processed(symbol, confirmed_ts)
            else:
                reconciled_decisions.append(decision)
                is_retry = is_decision_attempt_retryable(decision.record.reasons)
                executor.last_entry_attempt = EntryAttemptResult(
                    symbol=symbol,
                    side=side,
                    action=cand.action,
                    executed=False,
                    risk_result=decision.sizing_result,
                    reasons=decision.record.reasons,
                    retryable=is_retry,
                )
                status = cand.metadata.get("signal_status") or {"action": cand.action, "label": ""}
                if not (
                    _is_retryable(status, None, entry_attempt=executor.last_entry_attempt, symbol=symbol)
                    or held_under_stop_check(symbol)
                ):
                    executor.mark_processed(symbol, confirmed_ts)


    # 4. Advance confirmed candles for neutral/hold symbols without actionable candidates
    for symbol, df in data.items():
        if symbol in processed_symbols or held_under_stop_check(symbol):
            continue
        confirmed_row = get_confirmed_row(df)
        confirmed_ts = (
            confirmed_row.name.isoformat()
            if hasattr(confirmed_row.name, "isoformat")
            else str(confirmed_row.name)
        )
        if confirmed_ts == executor.last_processed_ts.get(symbol):
            continue
        current_side = executor.portfolio.side_of(symbol)
        sent = (sentiment_data or {}).get(symbol, {})
        status = SignalGenerator.evaluate(
            confirmed_row,
            current_side,
            sentiment_score=sent.get("sentiment_score"),
            sentiment_reject_threshold=executor.cfg.sentiment_reject_threshold,
            enable_sentiment_filter=executor.cfg.enable_sentiment_filter,
        )
        if not _is_retryable(status, None, symbol=symbol):
            executor.mark_processed(symbol, confirmed_ts)

    # 5. Build final reconciled immutable DecisionPlan
    final_plan = DecisionPlan(
        decisions=tuple(reconciled_decisions),
        cycle_id=plan.cycle_id,
        timestamp=plan.timestamp,
    )
    executor.last_decision_plan = final_plan

    # 6. Durable Decision Cycle Audit Persistence (isolated from trades.json)
    executor.last_decision_audit_error = None
    cycle_audit = DecisionCycleAudit(
        replay_snapshot=replay_snapshot,
        planned_plan=plan,
        final_plan=final_plan,
    )
    executor.last_cycle_audit = cycle_audit
    store_to_use = audit_store
    if store_to_use is None and hasattr(executor, "storage_path") and executor.storage_path:
        try:
            import os
            audit_dir = os.path.dirname(executor.storage_path) or "storage"
            audit_file = os.path.join(audit_dir, "decision_audit.jsonl")
            store_to_use = DecisionAuditStore(audit_file)
        except Exception as exc:
            executor.last_decision_audit_error = f"Decision audit persistence failed: {exc}"

    if store_to_use is not None:
        try:
            store_to_use.record_cycle_audit(cycle_audit)
        except Exception as exc:
            executor.last_decision_audit_error = f"Decision audit persistence failed: {exc}"
    return executed
