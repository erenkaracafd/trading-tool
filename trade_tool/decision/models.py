"""Domain models and enumerations for the Deterministic Decision Engine (Phase 2E).

Provides immutable data structures representing evaluated candidates,
ranking metrics, audit-ready decision records, and versioned decision plans.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
import math
from typing import Any, Mapping, Optional

from trade_tool.risk.models import AssetClass, PositionSizingResult


def _check_finite_float(
    val: Any,
    name: str,
    *,
    min_val: Optional[float] = None,
    allow_none: bool = False,
) -> Optional[float]:
    """Strictly validate and return a finite float, rejecting bools, NaN, inf, and out-of-bound values."""
    if val is None:
        if allow_none:
            return None
        raise ValueError(f"{name} cannot be None")
    if isinstance(val, bool) or not isinstance(val, (int, float)) or not math.isfinite(val):
        raise ValueError(f"{name} must be a finite float, got {val!r} ({type(val).__name__})")
    f = float(val)
    if min_val is not None and f < min_val:
        raise ValueError(f"{name} must be >= {min_val}, got {f}")
    return f


def _check_bool(val: Any, name: str, *, allow_none: bool = False) -> Optional[bool]:
    """Strictly validate and return a bool, rejecting string booleans or int coercions."""
    if val is None:
        if allow_none:
            return None
        raise ValueError(f"{name} cannot be None")
    if not isinstance(val, bool):
        raise ValueError(f"{name} must be a bool, got {val!r} ({type(val).__name__})")
    return val


def _check_int_id(val: Any, name: str, *, allow_none: bool = False) -> Optional[int]:
    """Strictly validate and return a positive integer ID, rejecting bools and non-positive ints."""
    if val is None:
        if allow_none:
            return None
        raise ValueError(f"{name} cannot be None")
    if isinstance(val, bool) or not isinstance(val, int) or val < 1:
        raise ValueError(f"{name} must be a positive integer, got {val!r} ({type(val).__name__})")
    return int(val)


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


def map_reasons_to_decision_outcome(reasons: tuple[str, ...] | list[str] | set[str]) -> DecisionOutcome:
    """Deterministic, policy-driven mapping from execution/risk reasons to a DecisionOutcome."""
    r_set = set(reasons or ())
    if not r_set or "OK" in r_set or "ALLOW" in r_set:
        return DecisionOutcome.EXECUTED
    if "BLOCK_STALE_MARKET_DATA" in r_set or any("STALE" in r for r in r_set):
        return DecisionOutcome.BLOCKED_STALE
    if any(r in ("BLOCKED_SENTIMENT", "SENTIMENT_REJECTED", "SENTIMENT_VETO") for r in r_set):
        return DecisionOutcome.BLOCKED_SENTIMENT
    if "BLOCK_MAX_CONCURRENT_POSITIONS" in r_set:
        return DecisionOutcome.SKIPPED_CAPACITY
    if any(
        r in (
            "BLOCK_INSUFFICIENT_CASH",
            "BLOCK_GROSS_EXPOSURE_EXCEEDED",
            "BLOCK_DIRECTIONAL_EXPOSURE_EXCEEDED",
            "BLOCK_MAX_PORTFOLIO_RISK_EXCEEDED",
        )
        for r in r_set
    ):
        return DecisionOutcome.BLOCKED_PORTFOLIO
    if any(r in ("ALREADY_HOLDING_POSITION", "NO_ACTIVE_POSITION", "NOT_TRIGGERED") for r in r_set):
        return DecisionOutcome.NO_ACTION
    return DecisionOutcome.BLOCKED_RISK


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
        _check_finite_float(self.signal_price, "signal_price", min_val=1e-12)
        if not isinstance(self.confirmed_ts, str) or not self.confirmed_ts.strip():
            raise ValueError(f"confirmed_ts must be a non-empty string, got {self.confirmed_ts!r}")
        _check_finite_float(self.score, "score")
        if self.sentiment_score is not None:
            _check_finite_float(self.sentiment_score, "sentiment_score")
        if self.market_data_fresh is not None:
            _check_bool(self.market_data_fresh, "market_data_fresh")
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
        if not isinstance(d, Mapping):
            raise TypeError(f"Expected dict-like mapping for DecisionCandidate, got {type(d).__name__}")
        candidate_type_raw = d.get("candidate_type")
        candidate_type = (
            candidate_type_raw
            if isinstance(candidate_type_raw, CandidateType)
            else CandidateType(str(candidate_type_raw))
        )

        signal_price = _check_finite_float(d.get("signal_price"), "signal_price", min_val=1e-12)
        score = _check_finite_float(d.get("score", 0.0), "score")
        sentiment_score = _check_finite_float(d.get("sentiment_score"), "sentiment_score", allow_none=True)
        market_data_fresh = _check_bool(d.get("market_data_fresh"), "market_data_fresh", allow_none=True)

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
            signal_price=signal_price,  # type: ignore[arg-type]
            confirmed_ts=str(d["confirmed_ts"]),
            score=score,  # type: ignore[arg-type]
            sentiment_score=sentiment_score,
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
        if self.trade_id is not None:
            _check_int_id(self.trade_id, "trade_id")
        if self.position_id is not None:
            _check_int_id(self.position_id, "position_id")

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
        if not isinstance(d, Mapping):
            raise TypeError(f"Expected dict-like mapping for DecisionRecord, got {type(d).__name__}")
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
        trade_id = _check_int_id(d.get("trade_id"), "trade_id", allow_none=True)
        position_id = _check_int_id(d.get("position_id"), "position_id", allow_none=True)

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
            trade_id=trade_id,
            position_id=position_id,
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

    def __post_init__(self) -> None:
        if not isinstance(self.candidate, DecisionCandidate):
            raise TypeError(f"candidate must be DecisionCandidate, got {type(self.candidate).__name__}")
        if not isinstance(self.record, DecisionRecord):
            raise TypeError(f"record must be DecisionRecord, got {type(self.record).__name__}")
        _check_bool(self.approved, "approved")
        _check_finite_float(self.allocated_margin, "allocated_margin", min_val=0.0)
        _check_finite_float(self.allocated_amount, "allocated_amount", min_val=0.0)
        if self.stop_loss_price is not None:
            _check_finite_float(self.stop_loss_price, "stop_loss_price", min_val=1e-12)
        if self.take_profit_price is not None:
            _check_finite_float(self.take_profit_price, "take_profit_price", min_val=1e-12)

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
        if not isinstance(d, Mapping):
            raise TypeError(f"Expected dict-like mapping for PlannedDecision, got {type(d).__name__}")
        candidate = DecisionCandidate.from_dict(d["candidate"])
        record = DecisionRecord.from_dict(d["record"])
        sizing_dict = d.get("sizing_result")
        sizing_result = PositionSizingResult.from_dict(sizing_dict) if sizing_dict is not None else None

        approved = _check_bool(d.get("approved", False), "approved")
        allocated_margin = _check_finite_float(d.get("allocated_margin", 0.0), "allocated_margin", min_val=0.0)
        allocated_amount = _check_finite_float(d.get("allocated_amount", 0.0), "allocated_amount", min_val=0.0)
        stop_loss_price = _check_finite_float(d.get("stop_loss_price"), "stop_loss_price", min_val=1e-12, allow_none=True)
        take_profit_price = _check_finite_float(d.get("take_profit_price"), "take_profit_price", min_val=1e-12, allow_none=True)

        return cls(
            candidate=candidate,
            record=record,
            sizing_result=sizing_result,
            approved=approved,  # type: ignore[arg-type]
            allocated_margin=allocated_margin,  # type: ignore[arg-type]
            allocated_amount=allocated_amount,  # type: ignore[arg-type]
            stop_loss_price=stop_loss_price,
            take_profit_price=take_profit_price,
        )


CURRENT_SCHEMA_VERSION = 1


@dataclass(frozen=True)
class DecisionPlan:
    """Complete batch execution plan produced by the DecisionEngine for an evaluation cycle."""

    decisions: tuple[PlannedDecision, ...] = ()
    cycle_id: Optional[str] = None
    timestamp: Optional[str] = None
    schema_version: int = CURRENT_SCHEMA_VERSION

    def __post_init__(self) -> None:
        if not isinstance(self.decisions, tuple):
            object.__setattr__(self, "decisions", tuple(self.decisions))
        for i, d in enumerate(self.decisions):
            if not isinstance(d, PlannedDecision):
                raise TypeError(f"decisions[{i}] must be PlannedDecision, got {type(d).__name__}")
        if isinstance(self.schema_version, bool) or not isinstance(self.schema_version, int) or self.schema_version != CURRENT_SCHEMA_VERSION:
            raise ValueError(f"Unsupported schema_version: {self.schema_version!r} (expected {CURRENT_SCHEMA_VERSION})")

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
            "schema_version": self.schema_version,
            "cycle_id": self.cycle_id,
            "timestamp": self.timestamp,
            "decisions": [d.to_dict() for d in self.decisions],
        }

    @classmethod
    def from_dict(cls, d: Mapping[str, Any]) -> DecisionPlan:
        if not isinstance(d, Mapping):
            raise TypeError(f"Expected dict-like mapping for DecisionPlan, got {type(d).__name__}")
        version_raw = d.get("schema_version", CURRENT_SCHEMA_VERSION)
        if isinstance(version_raw, bool) or not isinstance(version_raw, int) or version_raw != CURRENT_SCHEMA_VERSION:
            raise ValueError(f"Unsupported schema_version {version_raw!r} in DecisionPlan (supported: {CURRENT_SCHEMA_VERSION})")

        decisions_raw = d.get("decisions", [])
        if not isinstance(decisions_raw, (list, tuple)):
            raise ValueError(f"decisions must be a list, got {type(decisions_raw).__name__}")

        return cls(
            decisions=tuple(PlannedDecision.from_dict(item) for item in decisions_raw),
            cycle_id=str(d["cycle_id"]) if d.get("cycle_id") is not None else None,
            timestamp=str(d["timestamp"]) if d.get("timestamp") is not None else None,
            schema_version=version_raw,
        )
