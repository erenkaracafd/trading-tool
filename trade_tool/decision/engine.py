"""Deterministic Decision Engine (Phase 2E).

Extracts and ranks actionable candidate opportunities across the universe
prior to execution and portfolio allocation.
"""

from datetime import datetime, timezone
import math
from typing import Any, Mapping, Optional, Sequence

import pandas as pd

from trade_tool.config import StrategyConfig
from trade_tool.decision.models import (
    CandidateType,
    DecisionCandidate,
    DecisionOutcome,
    DecisionPlan,
    DecisionRecord,
    PlannedDecision,
)
from trade_tool.instruments import AssetClass, Instrument, MarketType, instrument_from_canonical_id
from trade_tool.models import Portfolio, PositionRecord
from trade_tool.risk.models import (
    OpenPositionRiskInput,
    PositionSizingResult,
    RiskDecision,
    RiskReason,
)
from trade_tool.signals import (
    TREND_BREAKOUT_STRATEGY_ID,
    SignalGenerator,
    breakout_entry_rank,
    get_confirmed_row,
    get_live_row,
)
from trade_tool.stops import calculate_close_proceeds, check_position_stop_trigger


def _margin_leverage_for(risk_engine: Any, symbol: str, asset_class: Any) -> float:
    """Margin leverage the risk engine applies to a new position (1.0 when it has none)."""
    leverage_for = getattr(risk_engine, "margin_leverage_for", None)
    return float(leverage_for(symbol, asset_class)) if callable(leverage_for) else 1.0


def _resolve_canonical_identity(symbol: str) -> tuple[Optional[str], Optional[AssetClass]]:
    """Determine authoritative canonical_id and asset_class from symbol string."""
    if symbol.startswith(("CRYPTO:", "EQUITY:", "ETF:", "INDEX:")):
        try:
            inst = instrument_from_canonical_id(symbol)
            return inst.canonical_id, inst.asset_class
        except Exception:
            return symbol, None
    elif "/" in symbol:
        parts = symbol.split("/")
        if len(parts) == 2 and parts[0] and parts[1]:
            base, quote = parts[0].upper(), parts[1].upper()
            try:
                inst = Instrument.crypto(
                    venue="BINANCE",
                    symbol=base,
                    base_currency=base,
                    quote_currency=quote,
                    market_type=MarketType.SPOT,
                )
                return inst.canonical_id, inst.asset_class
            except Exception:
                return f"CRYPTO:BINANCE:SPOT:{base}-{quote}", AssetClass.CRYPTO
    return None, None


class DecisionEngine:
    """Pure domain orchestrator for extracting and deterministically ranking trade candidates."""

    @staticmethod
    def _category_priority(candidate_type: CandidateType) -> int:
        """Lower number indicates higher execution priority."""
        if candidate_type is CandidateType.DYNAMIC_STOP:
            return 0
        if candidate_type is CandidateType.EXIT_SIGNAL:
            return 1
        if candidate_type in (CandidateType.ENTRY_LONG, CandidateType.ENTRY_SHORT):
            return 2
        return 3

    @classmethod
    def sort_candidates(
        cls, candidates: Sequence[DecisionCandidate]
    ) -> list[DecisionCandidate]:
        """Sort candidates in strict deterministic priority order.

        1. Priority category (DYNAMIC_STOP -> EXIT_SIGNAL -> ENTRY_LONG / ENTRY_SHORT)
        2. Score descending (-score); for Phase 1 breakout entries the score is
           the negated ATR distance past the broken level (freshest first)
        3. Phase 1 breakout entries only: volume ratio descending, then the
           fixed liquidity order (see ``breakout_entry_rank``)
        4. Symbol ascending (alphabetical tie-breaker)
        5. Action ascending (tie-breaker)
        """
        return sorted(
            candidates,
            key=lambda c: (
                cls._category_priority(c.candidate_type),
                -float(c.score),
                -float(c.metadata.get("breakout_volume_ratio", 0.0)),
                int(c.metadata.get("breakout_liquidity_rank", 0)),
                c.symbol,
                c.action,
            ),
        )

    @classmethod
    def extract_candidates(
        cls,
        data: Mapping[str, pd.DataFrame],
        portfolio: Portfolio,
        *,
        cfg: Optional[StrategyConfig] = None,
        sentiment_data: Optional[Mapping[str, Mapping[str, Any]]] = None,
        freshness_by_symbol: Optional[Mapping[str, bool]] = None,
        scanner_scores: Optional[Mapping[str, float]] = None,
        last_processed_ts: Optional[Mapping[str, str]] = None,
        enable_sentiment_filter: bool = True,
        sentiment_reject_threshold: float = 0.2,
        timeframe: str = "1h",
        now: Optional[datetime] = None,
        max_entry_delay_minutes: Optional[int] = None,
        entries_enabled: bool = True,
    ) -> list[DecisionCandidate]:
        """Pure candidate extraction across the given market data universe.

        Inspects the live row and confirmed row of each symbol to produce
        unambiguous candidate descriptors without mutating portfolio state
        or executing trades. The ``signal_price`` of an entry is the live
        price: an entry is booked at a price that is available now.

        When ``max_entry_delay_minutes`` is given, an entry whose signal
        candle (``timeframe`` long) closed more than that many minutes before
        ``now`` is marked as expired, and ``plan_decisions`` blocks it.
        When ``entries_enabled`` is False, every entry is marked as disabled,
        and ``plan_decisions`` refuses it.
        """
        candidates: list[DecisionCandidate] = []
        processed_map = dict(last_processed_ts or {})
        scores_map = dict(scanner_scores or {})
        sentiment_map = dict(sentiment_data or {})

        for symbol, df in data.items():
            if not isinstance(df, pd.DataFrame) or df.empty:
                continue

            live_row = get_live_row(df)
            live_price = float(live_row["close"])
            confirmed_row = get_confirmed_row(df)
            confirmed_ts = (
                confirmed_row.name.isoformat()
                if hasattr(confirmed_row.name, "isoformat")
                else str(confirmed_row.name)
            )

            is_fresh = (
                None
                if freshness_by_symbol is None
                else freshness_by_symbol.get(symbol) is True
            )

            sent_info = sentiment_map.get(symbol, {})
            sentiment_score = sent_info.get("sentiment_score")

            canonical_id, asset_class = _resolve_canonical_identity(symbol)

            # Score calculation: authoritative Phase 2C score if scanner_scores not supplied.
            # The Phase 1 breakout strategy never uses that RSI/MACD/SMA200 score; its
            # entries are ranked below, once the entry side is known.
            rank_as_breakout = (
                scanner_scores is None
                and confirmed_row.get("strategy_id") == TREND_BREAKOUT_STRATEGY_ID
            )
            scoring_failed = False
            scoring_error = None
            if rank_as_breakout:
                score = 0.0
            elif scanner_scores is None:
                try:
                    from trade_tool.scanner import score_candidate
                    cand_res = score_candidate(df, canonical_id=symbol, use_confirmed=True)
                    if cand_res is not None and math.isfinite(cand_res.composite_score):
                        score = float(cand_res.composite_score)
                    else:
                        score = 0.0
                        scoring_failed = True
                        scoring_error = "Scanner returned invalid score"
                except Exception as exc:
                    score = 0.0
                    scoring_failed = True
                    scoring_error = str(exc)
            else:
                score = float(scores_map.get(symbol, 0.0))

            pos = portfolio.active_positions.get(symbol)

            # 1. Dynamic / Legacy SL / TP check on live price for active positions
            if pos is not None:
                stop_trigger = check_position_stop_trigger(pos, live_price, cfg)
                if stop_trigger is not None:
                    trigger_reason, note, pnl_pct, target_price = stop_trigger
                    candidates.append(
                        DecisionCandidate(
                            symbol=symbol,
                            candidate_type=CandidateType.DYNAMIC_STOP,
                            action=trigger_reason,
                            signal_price=live_price,
                            confirmed_ts=confirmed_ts,
                            score=score,
                            sentiment_score=sentiment_score,
                            market_data_fresh=is_fresh,
                            canonical_id=canonical_id,
                            asset_class=asset_class,
                            metadata={
                                "trigger_reason": trigger_reason,
                                "pnl_pct": pnl_pct,
                                "target_price": target_price,
                                "note": note,
                            },
                        )
                    )
                    continue

            # 2. Confirmed candle signals (exits or new entries)
            status = SignalGenerator.evaluate(
                confirmed_row,
                pos.position_side if pos else None,
                sentiment_score=sentiment_score,
                sentiment_reject_threshold=sentiment_reject_threshold,
                enable_sentiment_filter=enable_sentiment_filter,
            )


            action = status.get("action", "NONE")
            label = status.get("label", "")
            if "BLOCKED (SENTIMENT)" in label:
                raw_action = "OPEN_LONG" if "LONG" in label else "OPEN_SHORT"
            else:
                raw_action = action
            close_price = float(confirmed_row["close"])

            meta: dict[str, Any] = {
                "rsi": float(confirmed_row.get("rsi", 50.0)),
                "macd": float(confirmed_row.get("macd", 0.0)),
                "macd_signal": float(confirmed_row.get("macd_signal", 0.0)),
                "sma200": float(confirmed_row.get("sma200", close_price)),
                "atr": float(confirmed_row.get("atr", confirmed_row.get("atr_14", 0.0))),
                "status_label": label,
            }
            if rank_as_breakout and raw_action in ("OPEN_LONG", "OPEN_SHORT"):
                side = "LONG" if raw_action == "OPEN_LONG" else "SHORT"
                rank = breakout_entry_rank(confirmed_row, side, symbol)
                if rank is None:
                    scoring_failed = True
                    scoring_error = "Breakout distance unavailable (ATR or breakout level missing)"
                else:
                    score = -rank["breakout_atr_dist"]
                    meta.update(rank)
            if scoring_failed:
                meta["scoring_failed"] = True
                meta["scoring_error"] = scoring_error

            if not entries_enabled and raw_action in ("OPEN_LONG", "OPEN_SHORT"):
                meta["entries_disabled"] = True

            if max_entry_delay_minutes is not None and raw_action in ("OPEN_LONG", "OPEN_SHORT"):
                # Counted from the close of the signal candle itself: after a gap
                # of the exchange the next candle opens later than that.
                opened_at = pd.Timestamp(confirmed_row.name)
                if opened_at.tzinfo is None:
                    opened_at = opened_at.tz_localize("UTC")
                closed_at = opened_at + pd.Timedelta(timeframe)
                if now - closed_at > pd.Timedelta(minutes=max_entry_delay_minutes):
                    meta["entry_window_expired"] = True

            if action in ("CLOSE_LONG", "CLOSE_SHORT"):
                candidates.append(
                    DecisionCandidate(
                        symbol=symbol,
                        candidate_type=CandidateType.EXIT_SIGNAL,
                        action=action,
                        signal_price=close_price,
                        confirmed_ts=confirmed_ts,
                        score=score,
                        sentiment_score=sentiment_score,
                        market_data_fresh=is_fresh,
                        canonical_id=canonical_id,
                        asset_class=asset_class,
                        metadata=meta,
                    )
                )
            elif action == "OPEN_LONG":
                if confirmed_ts != processed_map.get(symbol):
                    candidates.append(
                        DecisionCandidate(
                            symbol=symbol,
                            candidate_type=CandidateType.ENTRY_LONG,
                            action=action,
                            signal_price=live_price,
                            confirmed_ts=confirmed_ts,
                            score=score,
                            sentiment_score=sentiment_score,
                            market_data_fresh=is_fresh,
                            canonical_id=canonical_id,
                            asset_class=asset_class,
                            metadata=meta,
                        )
                    )
            elif action == "OPEN_SHORT":
                if confirmed_ts != processed_map.get(symbol):
                    candidates.append(
                        DecisionCandidate(
                            symbol=symbol,
                            candidate_type=CandidateType.ENTRY_SHORT,
                            action=action,
                            signal_price=live_price,
                            confirmed_ts=confirmed_ts,
                            score=score,
                            sentiment_score=sentiment_score,
                            market_data_fresh=is_fresh,
                            canonical_id=canonical_id,
                            asset_class=asset_class,
                            metadata=meta,
                        )
                    )
            elif (
                enable_sentiment_filter
                and raw_action in ("OPEN_LONG", "OPEN_SHORT")
                and action == "NONE"
                and "BLOCKED (SENTIMENT)" in label
            ):
                # Auditable sentiment veto: technical entry existed but was vetoed by sentiment
                if confirmed_ts != processed_map.get(symbol):
                    cand_type = (
                        CandidateType.ENTRY_LONG
                        if raw_action == "OPEN_LONG"
                        else CandidateType.ENTRY_SHORT
                    )
                    candidates.append(
                        DecisionCandidate(
                            symbol=symbol,
                            candidate_type=cand_type,
                            action=raw_action,
                            signal_price=live_price,
                            confirmed_ts=confirmed_ts,
                            score=score,
                            sentiment_score=sentiment_score,
                            market_data_fresh=is_fresh,
                            canonical_id=canonical_id,
                            asset_class=asset_class,
                            metadata={
                                **meta,
                                "sentiment_veto": True,
                                "sentiment_reason": "SENTIMENT_REJECTED",
                            },
                        )
                    )


        return cls.sort_candidates(candidates)

    @classmethod
    def plan_decisions(
        cls,
        candidates: Sequence[DecisionCandidate],
        portfolio: Portfolio,
        *,
        cfg: Optional[Any] = None,
        risk_engine: Optional[Any] = None,
        current_prices: Optional[Mapping[str, float]] = None,
        starting_day_equity: Optional[float] = None,
        net_external_cashflow_today: float = 0.0,
        asset_class: Optional[Any] = None,
        now: Optional[datetime] = None,
        cycle_id: Optional[str] = None,
        realized_pnl_today: Optional[float] = None,
    ) -> DecisionPlan:
        """Evaluate sorted candidates against portfolio constraints and risk engine.

        Maintains a working portfolio projection across candidates so that
        exits free capacity and earlier approved entries consume cash/slots.
        Planned exits also add their realized PnL to ``realized_pnl_today``
        before later entries meet the daily realized-loss kill switch.
        Pre-execution approved decisions are assigned DecisionOutcome.APPROVED.
        """
        sorted_candidates = cls.sort_candidates(candidates)
        working_cash = float(portfolio.cash)
        working_positions = dict(portfolio.active_positions)
        working_portfolio = Portfolio(cash=working_cash, active_positions=working_positions)
        # Realized PnL today (USDT), including exits planned earlier in this cycle
        working_realized_pnl = float(realized_pnl_today) if realized_pnl_today is not None else 0.0

        max_concurrent = int(cfg.max_concurrent_positions) if cfg is not None else 4
        allocation_per_trade = float(cfg.allocation_per_trade) if cfg is not None else 1000.0
        live_prices = dict(current_prices or {})

        eval_dt = now or datetime.now(timezone.utc)
        eval_ts = eval_dt.isoformat()
        cycle_prefix = cycle_id if cycle_id is not None else f"plan_{int(eval_dt.timestamp() * 1000)}"

        planned_decisions: list[PlannedDecision] = []

        for idx, cand in enumerate(sorted_candidates, start=1):
            cand_id = f"{cycle_prefix}_{idx:02d}_{cand.symbol}_{cand.action}"

            # 1. Exits & Dynamic Stops: always prioritized, release cash/positions in projection
            if cand.candidate_type in (CandidateType.DYNAMIC_STOP, CandidateType.EXIT_SIGNAL):
                if cand.symbol in working_positions:
                    pos = working_positions[cand.symbol]
                    exit_price = cand.signal_price

                    pnl_pct, proceeds = calculate_close_proceeds(
                        pos.position_side, pos.entry_price, exit_price, pos.amount, pos.margin,
                        leverage=getattr(pos, "leverage", 1.0),
                    )
                    working_cash += proceeds
                    working_realized_pnl += proceeds - pos.margin
                    del working_positions[cand.symbol]
                    working_portfolio = Portfolio(cash=working_cash, active_positions=working_positions)

                    rec = DecisionRecord(
                        decision_id=cand_id,
                        timestamp=eval_ts,
                        symbol=cand.symbol,
                        action=cand.action,
                        candidate_type=cand.candidate_type,
                        outcome=DecisionOutcome.APPROVED,
                        reasons=(cand.action,),
                        position_id=pos.position_id,
                    )
                    planned_decisions.append(
                        PlannedDecision(candidate=cand, record=rec, approved=True)
                    )
                else:
                    rec = DecisionRecord(
                        decision_id=cand_id,
                        timestamp=eval_ts,
                        symbol=cand.symbol,
                        action=cand.action,
                        candidate_type=cand.candidate_type,
                        outcome=DecisionOutcome.NO_ACTION,
                        reasons=("NO_ACTIVE_POSITION",),
                    )
                    planned_decisions.append(
                        PlannedDecision(candidate=cand, record=rec, approved=False)
                    )
                continue

            # 2. Entries switched off (DEC-1). Checked before every other block, so
            # the reason is this one also for a vetoed or a too old signal.
            if cand.metadata.get("entries_disabled") is True:
                rec = DecisionRecord(
                    decision_id=cand_id,
                    timestamp=eval_ts,
                    symbol=cand.symbol,
                    action=cand.action,
                    candidate_type=cand.candidate_type,
                    outcome=DecisionOutcome.NO_ACTION,
                    reasons=("BLOCK_ENTRIES_DISABLED",),
                )
                planned_decisions.append(
                    PlannedDecision(candidate=cand, record=rec, approved=False)
                )
                continue

            # 3. Entry window over. Checked before every later block: a sentiment
            # veto, for one, would be tried again on the same candle.
            if cand.metadata.get("entry_window_expired") is True:
                rec = DecisionRecord(
                    decision_id=cand_id,
                    timestamp=eval_ts,
                    symbol=cand.symbol,
                    action=cand.action,
                    candidate_type=cand.candidate_type,
                    outcome=DecisionOutcome.BLOCKED_STALE,
                    reasons=("BLOCK_STALE_SIGNAL",),
                )
                planned_decisions.append(
                    PlannedDecision(candidate=cand, record=rec, approved=False)
                )
                continue

            # 4. Sentiment Veto Candidate: auditable record, no execution
            if cand.metadata.get("sentiment_veto") is True:
                rec = DecisionRecord(
                    decision_id=cand_id,
                    timestamp=eval_ts,
                    symbol=cand.symbol,
                    action=cand.action,
                    candidate_type=cand.candidate_type,
                    outcome=DecisionOutcome.BLOCKED_SENTIMENT,
                    reasons=(cand.metadata.get("sentiment_reason", "SENTIMENT_REJECTED"),),
                )
                planned_decisions.append(
                    PlannedDecision(candidate=cand, record=rec, approved=False)
                )
                continue

            # 5. Scanner score failure: fail closed, do not allow alphabetical entry winner
            if cand.metadata.get("scoring_failed") is True:
                rec = DecisionRecord(
                    decision_id=cand_id,
                    timestamp=eval_ts,
                    symbol=cand.symbol,
                    action=cand.action,
                    candidate_type=cand.candidate_type,
                    outcome=DecisionOutcome.BLOCKED_DATA,
                    reasons=("BLOCK_SCANNER_SCORING_FAILED",),
                )
                planned_decisions.append(
                    PlannedDecision(candidate=cand, record=rec, approved=False)
                )
                continue


            # 6. Entry candidates: evaluate against working portfolio capacity and risk limits
            side = "LONG" if cand.action == "OPEN_LONG" else "SHORT"

            if cand.symbol in working_positions:
                rec = DecisionRecord(
                    decision_id=cand_id,
                    timestamp=eval_ts,
                    symbol=cand.symbol,
                    action=cand.action,
                    candidate_type=cand.candidate_type,
                    outcome=DecisionOutcome.NO_ACTION,
                    reasons=("ALREADY_HOLDING_POSITION",),
                )
                planned_decisions.append(
                    PlannedDecision(candidate=cand, record=rec, approved=False)
                )
                continue

            if risk_engine is not None:
                fresh_allowed = cand.market_data_fresh is True
            else:
                fresh_allowed = True if cand.market_data_fresh is None else bool(cand.market_data_fresh)

            if not fresh_allowed:
                rec = DecisionRecord(
                    decision_id=cand_id,
                    timestamp=eval_ts,
                    symbol=cand.symbol,
                    action=cand.action,
                    candidate_type=cand.candidate_type,
                    outcome=DecisionOutcome.BLOCKED_STALE,
                    reasons=(RiskReason.BLOCK_STALE_MARKET_DATA.value,),
                )
                planned_decisions.append(
                    PlannedDecision(candidate=cand, record=rec, approved=False)
                )
                continue

            if len(working_positions) >= max_concurrent:
                rec = DecisionRecord(
                    decision_id=cand_id,
                    timestamp=eval_ts,
                    symbol=cand.symbol,
                    action=cand.action,
                    candidate_type=cand.candidate_type,
                    outcome=DecisionOutcome.SKIPPED_CAPACITY,
                    reasons=("BLOCK_MAX_CONCURRENT_POSITIONS",),
                )
                planned_decisions.append(
                    PlannedDecision(candidate=cand, record=rec, approved=False)
                )
                continue

            if risk_engine is not None:
                missing_stops = False
                active_open_risk = {}
                for pos_sym, pos in working_positions.items():
                    if pos.stop_loss_price is None:
                        missing_stops = True
                    else:
                        active_open_risk[pos_sym] = OpenPositionRiskInput(
                            symbol=pos.symbol,
                            side=pos.position_side,
                            stop_loss_price=pos.stop_loss_price,
                        )
                constructed_open_risk = None if missing_stops else active_open_risk

                atr_val = cand.metadata.get("atr")
                if atr_val is None or (isinstance(atr_val, float) and pd.isna(atr_val)):
                    atr_val = cand.metadata.get("atr_14", 0.0)
                atr = float(atr_val) if atr_val is not None and not (isinstance(atr_val, float) and pd.isna(atr_val)) else 0.0

                sym_prices = dict(live_prices)
                if cand.symbol not in sym_prices:
                    sym_prices[cand.symbol] = cand.signal_price

                cand_asset_class = cand.asset_class or asset_class

                sizing_result = risk_engine.evaluate_entry(
                    symbol=cand.symbol,
                    side=side,
                    entry_price=cand.signal_price,
                    atr=atr,
                    portfolio=working_portfolio,
                    current_prices=sym_prices,
                    open_positions_risk=constructed_open_risk,
                    starting_day_equity=starting_day_equity,
                    net_external_cashflow_today=net_external_cashflow_today,
                    asset_class=cand_asset_class,
                    realized_pnl_today=working_realized_pnl,
                )

                if (
                    sizing_result.decision is RiskDecision.BLOCK
                    or sizing_result.decision.value == "BLOCK"
                    or sizing_result.amount <= 0
                    or sizing_result.margin <= 0
                ):
                    rec = DecisionRecord(
                        decision_id=cand_id,
                        timestamp=eval_ts,
                        symbol=cand.symbol,
                        action=cand.action,
                        candidate_type=cand.candidate_type,
                        outcome=DecisionOutcome.BLOCKED_RISK,
                        reasons=sizing_result.reasons,
                        risk_result=sizing_result,
                    )
                    planned_decisions.append(
                        PlannedDecision(
                            candidate=cand,
                            record=rec,
                            sizing_result=sizing_result,
                            approved=False,
                        )
                    )
                else:
                    sl = sizing_result.stop_levels.stop_loss_price if sizing_result.stop_levels else None
                    tp = sizing_result.stop_levels.take_profit_price if sizing_result.stop_levels else None
                    rec = DecisionRecord(
                        decision_id=cand_id,
                        timestamp=eval_ts,
                        symbol=cand.symbol,
                        action=cand.action,
                        candidate_type=cand.candidate_type,
                        outcome=DecisionOutcome.APPROVED,
                        reasons=sizing_result.reasons,
                        risk_result=sizing_result,
                    )
                    planned_decisions.append(
                        PlannedDecision(
                            candidate=cand,
                            record=rec,
                            sizing_result=sizing_result,
                            approved=True,
                            allocated_margin=sizing_result.margin,
                            allocated_amount=sizing_result.amount,
                            stop_loss_price=sl,
                            take_profit_price=tp,
                        )
                    )
                    # Update working portfolio projection
                    working_cash -= sizing_result.margin
                    working_positions[cand.symbol] = PositionRecord(
                        symbol=cand.symbol,
                        position_side=side,
                        amount=sizing_result.amount,
                        entry_price=cand.signal_price,
                        margin=sizing_result.margin,
                        position_id=0,
                        entry_time=eval_ts,
                        entry_rsi=cand.metadata.get("rsi", 50.0),
                        entry_macd=cand.metadata.get("macd", 0.0),
                        entry_sma200=cand.metadata.get("sma200", cand.signal_price),
                        stop_loss_price=sl,
                        take_profit_price=tp,
                        leverage=_margin_leverage_for(risk_engine, cand.symbol, cand_asset_class),
                    )
                    working_portfolio = Portfolio(cash=working_cash, active_positions=working_positions)
            else:
                # Legacy allocation without RiskEngine
                if working_cash < allocation_per_trade:
                    rec = DecisionRecord(
                        decision_id=cand_id,
                        timestamp=eval_ts,
                        symbol=cand.symbol,
                        action=cand.action,
                        candidate_type=cand.candidate_type,
                        outcome=DecisionOutcome.BLOCKED_PORTFOLIO,
                        reasons=("BLOCK_INSUFFICIENT_CASH",),
                    )
                    planned_decisions.append(
                        PlannedDecision(candidate=cand, record=rec, approved=False)
                    )
                else:
                    coin_amount = allocation_per_trade / cand.signal_price
                    rec = DecisionRecord(
                        decision_id=cand_id,
                        timestamp=eval_ts,
                        symbol=cand.symbol,
                        action=cand.action,
                        candidate_type=cand.candidate_type,
                        outcome=DecisionOutcome.APPROVED,
                        reasons=("OK",),
                    )
                    planned_decisions.append(
                        PlannedDecision(
                            candidate=cand,
                            record=rec,
                            approved=True,
                            allocated_margin=allocation_per_trade,
                            allocated_amount=coin_amount,
                        )
                    )
                    working_cash -= allocation_per_trade
                    working_positions[cand.symbol] = PositionRecord(
                        symbol=cand.symbol,
                        position_side=side,
                        amount=coin_amount,
                        entry_price=cand.signal_price,
                        margin=allocation_per_trade,
                        position_id=0,
                        entry_time=eval_ts,
                        entry_rsi=cand.metadata.get("rsi", 50.0),
                        entry_macd=cand.metadata.get("macd", 0.0),
                        entry_sma200=cand.metadata.get("sma200", cand.signal_price),
                    )
                    working_portfolio = Portfolio(cash=working_cash, active_positions=working_positions)

        return DecisionPlan(
            decisions=tuple(planned_decisions),
            cycle_id=cycle_prefix,
            timestamp=eval_ts,
        )
