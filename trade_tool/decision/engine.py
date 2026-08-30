"""Deterministic Decision Engine (Phase 2E).

Extracts and ranks actionable candidate opportunities across the universe
prior to execution and portfolio allocation.
"""

from __future__ import annotations

from typing import Any, Mapping, Optional, Sequence

import pandas as pd

from trade_tool.decision.models import CandidateType, DecisionCandidate
from trade_tool.models import Portfolio
from trade_tool.signals import SignalGenerator, get_confirmed_row, get_live_row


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
        2. Score descending (-score)
        3. Symbol ascending (alphabetical tie-breaker)
        4. Action ascending (tie-breaker)
        """
        return sorted(
            candidates,
            key=lambda c: (
                cls._category_priority(c.candidate_type),
                -float(c.score),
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
        sentiment_data: Optional[Mapping[str, Mapping[str, Any]]] = None,
        freshness_by_symbol: Optional[Mapping[str, bool]] = None,
        scanner_scores: Optional[Mapping[str, float]] = None,
        last_processed_ts: Optional[Mapping[str, str]] = None,
        enable_sentiment_filter: bool = True,
        sentiment_reject_threshold: float = 0.2,
    ) -> list[DecisionCandidate]:
        """Pure candidate extraction across the given market data universe.

        Inspects the live row and confirmed row of each symbol to produce
        unambiguous candidate descriptors without mutating portfolio state
        or executing trades.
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
                True
                if freshness_by_symbol is None
                else freshness_by_symbol.get(symbol) is True
            )
            sent_info = sentiment_map.get(symbol, {})
            sentiment_score = sent_info.get("sentiment_score")
            score = float(scores_map.get(symbol, 0.0))

            pos = portfolio.active_positions.get(symbol)

            # 1. Dynamic SL / TP check on live price for active positions
            if pos is not None:
                if pos.position_side == "LONG":
                    if pos.stop_loss_price is not None and live_price <= pos.stop_loss_price:
                        candidates.append(
                            DecisionCandidate(
                                symbol=symbol,
                                candidate_type=CandidateType.DYNAMIC_STOP,
                                action="STOP_LOSS",
                                signal_price=live_price,
                                confirmed_ts=confirmed_ts,
                                score=9999.0,
                                sentiment_score=sentiment_score,
                                market_data_fresh=is_fresh,
                                metadata={"trigger": "STOP_LOSS", "stop_price": pos.stop_loss_price},
                            )
                        )
                        continue
                    if pos.take_profit_price is not None and live_price >= pos.take_profit_price:
                        candidates.append(
                            DecisionCandidate(
                                symbol=symbol,
                                candidate_type=CandidateType.DYNAMIC_STOP,
                                action="TAKE_PROFIT",
                                signal_price=live_price,
                                confirmed_ts=confirmed_ts,
                                score=9999.0,
                                sentiment_score=sentiment_score,
                                market_data_fresh=is_fresh,
                                metadata={"trigger": "TAKE_PROFIT", "take_profit_price": pos.take_profit_price},
                            )
                        )
                        continue
                elif pos.position_side == "SHORT":
                    if pos.stop_loss_price is not None and live_price >= pos.stop_loss_price:
                        candidates.append(
                            DecisionCandidate(
                                symbol=symbol,
                                candidate_type=CandidateType.DYNAMIC_STOP,
                                action="STOP_LOSS",
                                signal_price=live_price,
                                confirmed_ts=confirmed_ts,
                                score=9999.0,
                                sentiment_score=sentiment_score,
                                market_data_fresh=is_fresh,
                                metadata={"trigger": "STOP_LOSS", "stop_price": pos.stop_loss_price},
                            )
                        )
                        continue
                    if pos.take_profit_price is not None and live_price <= pos.take_profit_price:
                        candidates.append(
                            DecisionCandidate(
                                symbol=symbol,
                                candidate_type=CandidateType.DYNAMIC_STOP,
                                action="TAKE_PROFIT",
                                signal_price=live_price,
                                confirmed_ts=confirmed_ts,
                                score=9999.0,
                                sentiment_score=sentiment_score,
                                market_data_fresh=is_fresh,
                                metadata={"trigger": "TAKE_PROFIT", "take_profit_price": pos.take_profit_price},
                            )
                        )
                        continue

            # 2. Strategy signal evaluation on confirmed closed candle
            current_side = portfolio.side_of(symbol)
            status = SignalGenerator.evaluate(
                confirmed_row,
                current_side,
                sentiment_score=sentiment_score,
                sentiment_reject_threshold=sentiment_reject_threshold,
                enable_sentiment_filter=enable_sentiment_filter,
            )
            action = status.get("action")
            close_price = float(confirmed_row["close"])

            if action in ("CLOSE_LONG", "CLOSE_SHORT"):
                candidates.append(
                    DecisionCandidate(
                        symbol=symbol,
                        candidate_type=CandidateType.EXIT_SIGNAL,
                        action=action,
                        signal_price=close_price,
                        confirmed_ts=confirmed_ts,
                        score=9000.0,
                        sentiment_score=sentiment_score,
                        market_data_fresh=is_fresh,
                        metadata={"signal_status": status},
                    )
                )
            elif action == "OPEN_LONG":
                if confirmed_ts != processed_map.get(symbol):
                    candidates.append(
                        DecisionCandidate(
                            symbol=symbol,
                            candidate_type=CandidateType.ENTRY_LONG,
                            action=action,
                            signal_price=close_price,
                            confirmed_ts=confirmed_ts,
                            score=score,
                            sentiment_score=sentiment_score,
                            market_data_fresh=is_fresh,
                            metadata={"signal_status": status},
                        )
                    )
            elif action == "OPEN_SHORT":
                if confirmed_ts != processed_map.get(symbol):
                    candidates.append(
                        DecisionCandidate(
                            symbol=symbol,
                            candidate_type=CandidateType.ENTRY_SHORT,
                            action=action,
                            signal_price=close_price,
                            confirmed_ts=confirmed_ts,
                            score=score,
                            sentiment_score=sentiment_score,
                            market_data_fresh=is_fresh,
                            metadata={"signal_status": status},
                        )
                    )

        return cls.sort_candidates(candidates)
