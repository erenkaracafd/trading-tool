"""Domain models and enumerations for the Deterministic Decision Engine (Phase 2E).

Provides immutable data structures representing evaluated candidates,
ranking metrics, and audit-ready decision records.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
import math
from typing import Any, Mapping, Optional

from trade_tool.risk.models import AssetClass, PositionSizingResult


class CandidateType(str, Enum):
    """Categorization of actionable market opportunities in priority order."""

    DYNAMIC_STOP = "DYNAMIC_STOP"
    EXIT_SIGNAL = "EXIT_SIGNAL"
    ENTRY_LONG = "ENTRY_LONG"
    ENTRY_SHORT = "ENTRY_SHORT"


class DecisionOutcome(str, Enum):
    """Authoritative outcome classification for an evaluated decision candidate."""

    APPROVED = "APPROVED"
    EXECUTED = "EXECUTED"
    BLOCKED_RISK = "BLOCKED_RISK"
    BLOCKED_PORTFOLIO = "BLOCKED_PORTFOLIO"
    BLOCKED_SENTIMENT = "BLOCKED_SENTIMENT"
    BLOCKED_STALE = "BLOCKED_STALE"
    SKIPPED_CAPACITY = "SKIPPED_CAPACITY"
    NO_ACTION = "NO_ACTION"


@dataclass(frozen=True)
class DecisionCandidate:
    """Immutable representation of an actionable market opportunity.

    Extracted purely from market data and signals across the universe
    prior to any portfolio mutation or trade execution.
    """

    symbol: str
    candidate_type: CandidateType
    action: str
    signal_price: float
    confirmed_ts: str
    score: float = 0.0
    sentiment_score: Optional[float] = None
    market_data_fresh: Optional[bool] = None
    canonical_id: Optional[str] = None
    asset_class: Optional[AssetClass] = None
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not isinstance(self.symbol, str) or not self.symbol.strip():
            raise ValueError(f"symbol must be a non-empty string, got {self.symbol!r}")
        if not isinstance(self.candidate_type, CandidateType):
            raise ValueError(f"candidate_type must be a CandidateType enum, got {self.candidate_type!r}")
        if not isinstance(self.action, str) or not self.action.strip():
            raise ValueError(f"action must be a non-empty string, got {self.action!r}")
        if (
            not isinstance(self.signal_price, (int, float))
            or isinstance(self.signal_price, bool)
            or not math.isfinite(self.signal_price)
            or self.signal_price <= 0
        ):
            raise ValueError(f"signal_price must be a positive finite number, got {self.signal_price!r}")
        if not isinstance(self.confirmed_ts, str) or not self.confirmed_ts.strip():
            raise ValueError(f"confirmed_ts must be a non-empty string, got {self.confirmed_ts!r}")
        if (
            not isinstance(self.score, (int, float))
            or isinstance(self.score, bool)
            or not math.isfinite(self.score)
        ):
            raise ValueError(f"score must be a finite float, got {self.score!r}")
        if self.sentiment_score is not None:
            if (
                not isinstance(self.sentiment_score, (int, float))
                or isinstance(self.sentiment_score, bool)
                or not math.isfinite(self.sentiment_score)
            ):
                raise ValueError(f"sentiment_score must be a finite float or None, got {self.sentiment_score!r}")
        if self.market_data_fresh is not None and not isinstance(self.market_data_fresh, bool):
            raise ValueError(f"market_data_fresh must be a bool or None, got {self.market_data_fresh!r}")
        if self.canonical_id is not None and (not isinstance(self.canonical_id, str) or not self.canonical_id.strip()):
            raise ValueError(f"canonical_id must be a non-empty string or None, got {self.canonical_id!r}")
        if self.asset_class is not None and not isinstance(self.asset_class, AssetClass):
            raise ValueError(f"asset_class must be an AssetClass enum or None, got {self.asset_class!r}")

    def to_dict(self) -> dict[str, Any]:
        return {
            "symbol": self.symbol,
            "candidate_type": self.candidate_type.value,
            "action": self.action,
            "signal_price": self.signal_price,
            "confirmed_ts": self.confirmed_ts,
            "score": float(self.score),
            "sentiment_score": self.sentiment_score,
            "market_data_fresh": self.market_data_fresh,
            "canonical_id": self.canonical_id,
            "asset_class": self.asset_class.value if self.asset_class is not None else None,
            "metadata": dict(self.metadata),
        }

    @classmethod
    def from_dict(cls, d: Mapping[str, Any]) -> DecisionCandidate:
        candidate_type_raw = d.get("candidate_type")
        candidate_type = (
            candidate_type_raw
            if isinstance(candidate_type_raw, CandidateType)
            else CandidateType(str(candidate_type_raw))
        )

        # Strict validation of market_data_fresh
        if "market_data_fresh" in d and d["market_data_fresh"] is not None:
            raw_fresh = d["market_data_fresh"]
            if not isinstance(raw_fresh, bool):
                raise ValueError(f"market_data_fresh must be a bool or None, got {type(raw_fresh).__name__} ({raw_fresh!r})")
            market_data_fresh: Optional[bool] = raw_fresh
        else:
            market_data_fresh = None

        asset_class_raw = d.get("asset_class")
        if asset_class_raw is not None:
            asset_class = (
                asset_class_raw
                if isinstance(asset_class_raw, AssetClass)
                else AssetClass(str(asset_class_raw))
            )
        else:
            asset_class = None

        return cls(
            symbol=str(d["symbol"]),
            candidate_type=candidate_type,
            action=str(d["action"]),
            signal_price=float(d["signal_price"]),
            confirmed_ts=str(d["confirmed_ts"]),
            score=float(d.get("score", 0.0)),
            sentiment_score=float(d["sentiment_score"]) if d.get("sentiment_score") is not None else None,
            market_data_fresh=market_data_fresh,
            canonical_id=str(d["canonical_id"]) if d.get("canonical_id") is not None else None,
            asset_class=asset_class,
            metadata=dict(d.get("metadata", {})),
        )


@dataclass(frozen=True)
class DecisionRecord:
    """Immutable audit record representing the final deterministic decision."""

    decision_id: str
    timestamp: str
    symbol: str
    action: str
    candidate_type: CandidateType
    outcome: DecisionOutcome
    reasons: tuple[str, ...] = ()
    trade_id: Optional[int] = None
    position_id: Optional[int] = None
    risk_result: Optional[PositionSizingResult] = None
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not isinstance(self.decision_id, str) or not self.decision_id.strip():
            raise ValueError(f"decision_id must be a non-empty string, got {self.decision_id!r}")
        if not isinstance(self.timestamp, str) or not self.timestamp.strip():
            raise ValueError(f"timestamp must be a non-empty string, got {self.timestamp!r}")
        if not isinstance(self.symbol, str) or not self.symbol.strip():
            raise ValueError(f"symbol must be a non-empty string, got {self.symbol!r}")
        if not isinstance(self.action, str) or not self.action.strip():
            raise ValueError(f"action must be a non-empty string, got {self.action!r}")
        if not isinstance(self.candidate_type, CandidateType):
            raise ValueError(f"candidate_type must be a CandidateType enum, got {self.candidate_type!r}")
        if not isinstance(self.outcome, DecisionOutcome):
            raise ValueError(f"outcome must be a DecisionOutcome enum, got {self.outcome!r}")
        if not isinstance(self.reasons, tuple):
            object.__setattr__(self, "reasons", tuple(self.reasons))

    def to_dict(self) -> dict[str, Any]:
        return {
            "decision_id": self.decision_id,
            "timestamp": self.timestamp,
            "symbol": self.symbol,
            "action": self.action,
            "candidate_type": self.candidate_type.value,
            "outcome": self.outcome.value,
            "reasons": list(self.reasons),
            "trade_id": self.trade_id,
            "position_id": self.position_id,
            "risk_result": self.risk_result.to_dict() if self.risk_result is not None else None,
            "metadata": dict(self.metadata),
        }

    @classmethod
    def from_dict(cls, d: Mapping[str, Any]) -> DecisionRecord:
        candidate_type_raw = d.get("candidate_type")
        candidate_type = (
            candidate_type_raw
            if isinstance(candidate_type_raw, CandidateType)
            else CandidateType(str(candidate_type_raw))
        )
        outcome_raw = d.get("outcome")
        outcome = (
            outcome_raw
            if isinstance(outcome_raw, DecisionOutcome)
            else DecisionOutcome(str(outcome_raw))
        )
        risk_result_dict = d.get("risk_result")
        risk_result = (
            PositionSizingResult.from_dict(risk_result_dict)
            if risk_result_dict is not None
            else None
        )
        return cls(
            decision_id=str(d["decision_id"]),
            timestamp=str(d["timestamp"]),
            symbol=str(d["symbol"]),
            action=str(d["action"]),
            candidate_type=candidate_type,
            outcome=outcome,
            reasons=tuple(str(r) for r in d.get("reasons", ())),
            trade_id=int(d["trade_id"]) if d.get("trade_id") is not None else None,
            position_id=int(d["position_id"]) if d.get("position_id") is not None else None,
            risk_result=risk_result,
            metadata=dict(d.get("metadata", {})),
        )


@dataclass(frozen=True)
class PlannedDecision:
    """A fully evaluated decision candidate with its outcome and execution sizing."""

    candidate: DecisionCandidate
    record: DecisionRecord
    sizing_result: Optional[PositionSizingResult] = None
    approved: bool = False
    allocated_margin: float = 0.0
    allocated_amount: float = 0.0
    stop_loss_price: Optional[float] = None
    take_profit_price: Optional[float] = None

    @property
    def symbol(self) -> str:
        return self.candidate.symbol

    @property
    def action(self) -> str:
        return self.candidate.action

    def to_dict(self) -> dict[str, Any]:
        return {
            "candidate": self.candidate.to_dict(),
            "record": self.record.to_dict(),
            "sizing_result": self.sizing_result.to_dict() if self.sizing_result is not None else None,
            "approved": self.approved,
            "allocated_margin": self.allocated_margin,
            "allocated_amount": self.allocated_amount,
            "stop_loss_price": self.stop_loss_price,
            "take_profit_price": self.take_profit_price,
        }

    @classmethod
    def from_dict(cls, d: Mapping[str, Any]) -> PlannedDecision:
        candidate = DecisionCandidate.from_dict(d["candidate"])
        record = DecisionRecord.from_dict(d["record"])
        sizing_dict = d.get("sizing_result")
        sizing_result = PositionSizingResult.from_dict(sizing_dict) if sizing_dict is not None else None
        return cls(
            candidate=candidate,
            record=record,
            sizing_result=sizing_result,
            approved=bool(d.get("approved", False)),
            allocated_margin=float(d.get("allocated_margin", 0.0)),
            allocated_amount=float(d.get("allocated_amount", 0.0)),
            stop_loss_price=float(d["stop_loss_price"]) if d.get("stop_loss_price") is not None else None,
            take_profit_price=float(d["take_profit_price"]) if d.get("take_profit_price") is not None else None,
        )


@dataclass(frozen=True)
class DecisionPlan:
    """Complete batch execution plan produced by the DecisionEngine for an evaluation cycle."""

    decisions: tuple[PlannedDecision, ...] = ()
    cycle_id: Optional[str] = None
    timestamp: Optional[str] = None

    @property
    def approved_decisions(self) -> tuple[PlannedDecision, ...]:
        return tuple(d for d in self.decisions if d.approved)

    @property
    def blocked_decisions(self) -> tuple[PlannedDecision, ...]:
        return tuple(d for d in self.decisions if not d.approved)

    @property
    def total_count(self) -> int:
        return len(self.decisions)

    @property
    def approved_count(self) -> int:
        return len(self.approved_decisions)

    def to_dict(self) -> dict[str, Any]:
        return {
            "cycle_id": self.cycle_id,
            "timestamp": self.timestamp,
            "decisions": [d.to_dict() for d in self.decisions],
        }

    @classmethod
    def from_dict(cls, d: Mapping[str, Any]) -> DecisionPlan:
        decisions_list = d.get("decisions", [])
        return cls(
            decisions=tuple(PlannedDecision.from_dict(item) for item in decisions_list),
            cycle_id=str(d["cycle_id"]) if d.get("cycle_id") is not None else None,
            timestamp=str(d["timestamp"]) if d.get("timestamp") is not None else None,
        )
