"""Domain models and enumerations for the Deterministic Decision Engine (Phase 2E).

Provides immutable data structures representing evaluated candidates,
ranking metrics, audit-ready decision records, versioned decision plans,
and replay snapshots.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
import math
from typing import Any, Iterable, Mapping, Optional

from trade_tool.instruments import AssetClass
from trade_tool.models import Portfolio, PositionRecord
from trade_tool.risk.models import PositionSizingResult


CURRENT_SCHEMA_VERSION = 1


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


def _check_non_empty_str(val: Any, name: str, *, allow_none: bool = False) -> Optional[str]:
    """Strictly validate and return a non-empty string, rejecting non-strings and blank strings."""
    if val is None:
        if allow_none:
            return None
        raise ValueError(f"{name} cannot be None")
    if not isinstance(val, str) or not val.strip():
        raise ValueError(f"{name} must be a non-empty string, got {val!r} ({type(val).__name__})")
    return val


def _check_schema_version(d: Mapping[str, Any], expected: int = CURRENT_SCHEMA_VERSION) -> int:
    """Strictly validate that schema_version is an explicit integer equal to expected version."""
    if "schema_version" not in d:
        raise ValueError("Missing required schema_version")
    v = d["schema_version"]
    if isinstance(v, bool) or not isinstance(v, int):
        raise ValueError(f"Invalid schema_version type: {type(v).__name__}")
    if v != expected:
        raise ValueError(f"Unsupported schema_version {v!r} (expected {expected})")
    return v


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
    BLOCKED_DATA = "BLOCKED_DATA"
    SKIPPED_CAPACITY = "SKIPPED_CAPACITY"
    NO_ACTION = "NO_ACTION"


def map_failure_reasons_to_decision_outcome(
    reasons: tuple[str, ...] | list[str] | set[str] | Iterable[str],
) -> DecisionOutcome:
    """Deterministic, policy-driven mapping from execution failure reasons to a DecisionOutcome.

    CRITICAL INVARIANT:
    This function MUST NEVER return DecisionOutcome.EXECUTED under any circumstances.
    DecisionOutcome.EXECUTED is strictly reserved for pipeline branches where an actual
    TradeRecord exists.
    """
    r_set = set(reasons or ())
    if not r_set or "OK" in r_set or "ALLOW" in r_set:
        # Empty or OK failure reasons fail closed to BLOCKED_RISK; never EXECUTED without a trade
        return DecisionOutcome.BLOCKED_RISK
    if "BLOCK_SCANNER_SCORING_FAILED" in r_set:
        return DecisionOutcome.BLOCKED_DATA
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
            "BLOCK_DAILY_LOSS_LIMIT",
        )
        for r in r_set
    ):
        return DecisionOutcome.BLOCKED_PORTFOLIO
    if any(r in ("ALREADY_HOLDING_POSITION", "NO_ACTIVE_POSITION", "NOT_TRIGGERED") for r in r_set):
        return DecisionOutcome.NO_ACTION
    return DecisionOutcome.BLOCKED_RISK


# Backwards compatibility alias
map_reasons_to_decision_outcome = map_failure_reasons_to_decision_outcome


def is_decision_attempt_retryable(reasons: Iterable[str]) -> bool:
    """Authoritative decision/application-level retryability classifier.

    Combines:
    - Sentiment decision veto reasons (retryable on same candle)
    - Stale market data blocks (retryable on same candle)
    - Dynamic capacity/portfolio limits (retryable on same candle)
    - Risk engine dynamic reasons (via is_risk_reason_retryable)

    Terminal risk/model setup errors return False.
    Unknown reasons fail closed to False.
    """
    from trade_tool.risk.models import is_risk_reason_retryable

    reason_set = set(reasons or ())
    if not reason_set:
        return False

    # 1. Decision-level sentiment veto
    if any(r in ("BLOCKED_SENTIMENT", "SENTIMENT_REJECTED", "SENTIMENT_VETO") for r in reason_set):
        return True

    # 2. Decision-level stale market data
    if "BLOCK_STALE_MARKET_DATA" in reason_set or "STALE_DATA" in reason_set:
        return True

    # 3. Dynamic capacity limits
    if any(
        r in (
            "BLOCK_MAX_CONCURRENT_POSITIONS",
            "BLOCK_INSUFFICIENT_CASH",
            "BLOCK_DAILY_LOSS_LIMIT",
            "BLOCK_DAILY_LOSS_EXCEEDED",
            "BLOCK_MAX_PORTFOLIO_RISK_EXCEEDED",
        )
        for r in reason_set
    ):
        return True

    # 4. Delegate to pure risk retry classifier for risk engine reasons
    return is_risk_reason_retryable(reason_set)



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
        _check_non_empty_str(self.symbol, "symbol")
        if not isinstance(self.candidate_type, CandidateType):
            raise ValueError(f"candidate_type must be a CandidateType enum, got {self.candidate_type!r}")
        _check_non_empty_str(self.action, "action")
        _check_finite_float(self.signal_price, "signal_price", min_val=1e-12)
        _check_non_empty_str(self.confirmed_ts, "confirmed_ts")
        _check_finite_float(self.score, "score")
        if self.sentiment_score is not None:
            _check_finite_float(self.sentiment_score, "sentiment_score")
        if self.market_data_fresh is not None:
            _check_bool(self.market_data_fresh, "market_data_fresh")
        if self.canonical_id is not None:
            _check_non_empty_str(self.canonical_id, "canonical_id")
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
        symbol = _check_non_empty_str(d.get("symbol"), "symbol")
        action = _check_non_empty_str(d.get("action"), "action")
        confirmed_ts = _check_non_empty_str(d.get("confirmed_ts"), "confirmed_ts")

        candidate_type_raw = d.get("candidate_type")
        if isinstance(candidate_type_raw, CandidateType):
            candidate_type = candidate_type_raw
        elif isinstance(candidate_type_raw, str):
            try:
                candidate_type = CandidateType(candidate_type_raw)
            except ValueError:
                raise ValueError(f"Unknown candidate_type: {candidate_type_raw!r}")
        else:
            raise ValueError(f"candidate_type must be CandidateType or string, got {candidate_type_raw!r}")

        signal_price = _check_finite_float(d.get("signal_price"), "signal_price", min_val=1e-12)
        score = _check_finite_float(d.get("score", 0.0), "score")
        sentiment_score = _check_finite_float(d.get("sentiment_score"), "sentiment_score", allow_none=True)
        market_data_fresh = _check_bool(d.get("market_data_fresh"), "market_data_fresh", allow_none=True)

        canonical_id = _check_non_empty_str(d.get("canonical_id"), "canonical_id", allow_none=True)

        asset_class_raw = d.get("asset_class")
        if asset_class_raw is not None:
            if isinstance(asset_class_raw, AssetClass):
                asset_class = asset_class_raw
            elif isinstance(asset_class_raw, str):
                try:
                    asset_class = AssetClass(asset_class_raw)
                except ValueError:
                    raise ValueError(f"Unknown asset_class: {asset_class_raw!r}")
            else:
                raise ValueError(f"asset_class must be AssetClass or string, got {asset_class_raw!r}")
        else:
            asset_class = None

        meta = d.get("metadata", {})
        if not isinstance(meta, Mapping):
            raise ValueError(f"metadata must be a mapping, got {type(meta).__name__}")

        return cls(
            symbol=symbol,  # type: ignore[arg-type]
            candidate_type=candidate_type,
            action=action,  # type: ignore[arg-type]
            signal_price=signal_price,  # type: ignore[arg-type]
            confirmed_ts=confirmed_ts,  # type: ignore[arg-type]
            score=score,  # type: ignore[arg-type]
            sentiment_score=sentiment_score,
            market_data_fresh=market_data_fresh,
            canonical_id=canonical_id,
            asset_class=asset_class,
            metadata=dict(meta),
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
        _check_non_empty_str(self.decision_id, "decision_id")
        _check_non_empty_str(self.timestamp, "timestamp")
        _check_non_empty_str(self.symbol, "symbol")
        _check_non_empty_str(self.action, "action")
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
        decision_id = _check_non_empty_str(d.get("decision_id"), "decision_id")
        timestamp = _check_non_empty_str(d.get("timestamp"), "timestamp")
        symbol = _check_non_empty_str(d.get("symbol"), "symbol")
        action = _check_non_empty_str(d.get("action"), "action")

        candidate_type_raw = d.get("candidate_type")
        if isinstance(candidate_type_raw, CandidateType):
            candidate_type = candidate_type_raw
        elif isinstance(candidate_type_raw, str):
            try:
                candidate_type = CandidateType(candidate_type_raw)
            except ValueError:
                raise ValueError(f"Unknown candidate_type: {candidate_type_raw!r}")
        else:
            raise ValueError(f"candidate_type must be CandidateType or string, got {candidate_type_raw!r}")

        outcome_raw = d.get("outcome")
        if isinstance(outcome_raw, DecisionOutcome):
            outcome = outcome_raw
        elif isinstance(outcome_raw, str):
            try:
                outcome = DecisionOutcome(outcome_raw)
            except ValueError:
                raise ValueError(f"Unknown outcome: {outcome_raw!r}")
        else:
            raise ValueError(f"outcome must be DecisionOutcome or string, got {outcome_raw!r}")

        trade_id = _check_int_id(d.get("trade_id"), "trade_id", allow_none=True)
        position_id = _check_int_id(d.get("position_id"), "position_id", allow_none=True)

        reasons_raw = d.get("reasons", ())
        if not isinstance(reasons_raw, (list, tuple)):
            raise ValueError(f"reasons must be list or tuple, got {type(reasons_raw).__name__}")

        risk_result_dict = d.get("risk_result")
        risk_result = (
            PositionSizingResult.from_dict(risk_result_dict)
            if risk_result_dict is not None
            else None
        )
        meta = d.get("metadata", {})
        if not isinstance(meta, Mapping):
            raise ValueError(f"metadata must be a mapping, got {type(meta).__name__}")

        return cls(
            decision_id=decision_id,  # type: ignore[arg-type]
            timestamp=timestamp,  # type: ignore[arg-type]
            symbol=symbol,  # type: ignore[arg-type]
            action=action,  # type: ignore[arg-type]
            candidate_type=candidate_type,
            outcome=outcome,
            reasons=tuple(str(r) for r in reasons_raw),
            trade_id=trade_id,
            position_id=position_id,
            risk_result=risk_result,
            metadata=dict(meta),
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
        if self.cycle_id is not None:
            _check_non_empty_str(self.cycle_id, "cycle_id")
        if self.timestamp is not None:
            _check_non_empty_str(self.timestamp, "timestamp")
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
        version_raw = _check_schema_version(d, CURRENT_SCHEMA_VERSION)

        decisions_raw = d.get("decisions", [])
        if not isinstance(decisions_raw, (list, tuple)):
            raise ValueError(f"decisions must be a list, got {type(decisions_raw).__name__}")

        cycle_id = _check_non_empty_str(d.get("cycle_id"), "cycle_id", allow_none=True)
        timestamp = _check_non_empty_str(d.get("timestamp"), "timestamp", allow_none=True)

        return cls(
            decisions=tuple(PlannedDecision.from_dict(item) for item in decisions_raw),
            cycle_id=cycle_id,
            timestamp=timestamp,
            schema_version=version_raw,
        )


@dataclass(frozen=True)
class DecisionReplaySnapshot:
    """Immutable snapshot of deterministic planning inputs at the DecisionEngine boundary.

    Captures everything required to reconstruct and reproduce the baseline
    pre-execution DecisionPlan without re-polling market data or re-running scanners.
    """

    candidates: tuple[DecisionCandidate, ...]
    portfolio: Portfolio
    current_prices: dict[str, float]
    config: dict[str, Any]
    cycle_id: Optional[str] = None
    timestamp: Optional[str] = None
    risk_config: Optional[dict[str, Any]] = None
    starting_day_equity: Optional[float] = None
    net_external_cashflow_today: float = 0.0
    schema_version: int = CURRENT_SCHEMA_VERSION

    def __post_init__(self) -> None:
        if not isinstance(self.candidates, tuple):
            object.__setattr__(self, "candidates", tuple(self.candidates))
        for i, c in enumerate(self.candidates):
            if not isinstance(c, DecisionCandidate):
                raise TypeError(f"candidates[{i}] must be DecisionCandidate, got {type(c).__name__}")
        if not isinstance(self.portfolio, Portfolio):
            raise TypeError(f"portfolio must be Portfolio, got {type(self.portfolio).__name__}")
        if not isinstance(self.current_prices, dict):
            raise TypeError(f"current_prices must be a dict, got {type(self.current_prices).__name__}")
        for k, v in self.current_prices.items():
            _check_non_empty_str(k, "current_prices key")
            _check_finite_float(v, f"current_prices[{k}]", min_val=0.0)
        if not isinstance(self.config, dict):
            raise TypeError(f"config must be a dict, got {type(self.config).__name__}")
        if self.cycle_id is not None:
            _check_non_empty_str(self.cycle_id, "cycle_id")
        if self.timestamp is not None:
            _check_non_empty_str(self.timestamp, "timestamp")
        if self.risk_config is not None and not isinstance(self.risk_config, dict):
            raise TypeError(f"risk_config must be a dict or None, got {type(self.risk_config).__name__}")
        if self.starting_day_equity is not None:
            _check_finite_float(self.starting_day_equity, "starting_day_equity", min_val=0.0)
        _check_finite_float(self.net_external_cashflow_today, "net_external_cashflow_today")
        if isinstance(self.schema_version, bool) or not isinstance(self.schema_version, int) or self.schema_version != CURRENT_SCHEMA_VERSION:
            raise ValueError(f"Unsupported schema_version: {self.schema_version!r} (expected {CURRENT_SCHEMA_VERSION})")

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "cycle_id": self.cycle_id,
            "timestamp": self.timestamp,
            "candidates": [c.to_dict() for c in self.candidates],
            "portfolio": {
                "cash": self.portfolio.cash,
                "active_positions": {
                    sym: pos.to_dict() for sym, pos in self.portfolio.active_positions.items()
                },
            },
            "current_prices": dict(self.current_prices),
            "config": dict(self.config),
            "risk_config": dict(self.risk_config) if self.risk_config is not None else None,
            "starting_day_equity": self.starting_day_equity,
            "net_external_cashflow_today": self.net_external_cashflow_today,
        }

    @classmethod
    def from_dict(cls, d: Mapping[str, Any]) -> DecisionReplaySnapshot:
        if not isinstance(d, Mapping):
            raise TypeError(f"Expected dict-like mapping for DecisionReplaySnapshot, got {type(d).__name__}")
        version_raw = _check_schema_version(d, CURRENT_SCHEMA_VERSION)

        candidates_raw = d.get("candidates", [])
        if not isinstance(candidates_raw, (list, tuple)):
            raise ValueError(f"candidates must be a list, got {type(candidates_raw).__name__}")
        candidates = tuple(DecisionCandidate.from_dict(c) for c in candidates_raw)

        port_dict = d.get("portfolio")
        if not isinstance(port_dict, Mapping):
            raise ValueError(f"portfolio must be a mapping, got {type(port_dict).__name__}")
        port_cash = _check_finite_float(port_dict.get("cash"), "portfolio.cash", min_val=0.0)
        positions_raw = port_dict.get("active_positions", {})
        if not isinstance(positions_raw, Mapping):
            raise ValueError(f"active_positions must be a mapping, got {type(positions_raw).__name__}")
        active_positions = {
            _check_non_empty_str(sym, "position symbol"): PositionRecord.from_dict(pos_d)
            for sym, pos_d in positions_raw.items()
        }
        portfolio = Portfolio(cash=port_cash, active_positions=active_positions)  # type: ignore[arg-type]

        prices_dict = d.get("current_prices", {})
        if not isinstance(prices_dict, Mapping):
            raise ValueError(f"current_prices must be a mapping, got {type(prices_dict).__name__}")
        current_prices = {
            _check_non_empty_str(k, "current_prices key"): _check_finite_float(v, f"current_prices[{k}]", min_val=0.0)  # type: ignore[misc]
            for k, v in prices_dict.items()
        }

        config = d.get("config")
        if not isinstance(config, Mapping):
            raise ValueError(f"config must be a mapping, got {type(config).__name__}")

        risk_config = d.get("risk_config")
        if risk_config is not None and not isinstance(risk_config, Mapping):
            raise ValueError(f"risk_config must be a mapping or None, got {type(risk_config).__name__}")

        starting_day_equity = _check_finite_float(d.get("starting_day_equity"), "starting_day_equity", min_val=0.0, allow_none=True)
        net_cashflow = _check_finite_float(d.get("net_external_cashflow_today", 0.0), "net_external_cashflow_today")
        cycle_id = _check_non_empty_str(d.get("cycle_id"), "cycle_id", allow_none=True)
        timestamp = _check_non_empty_str(d.get("timestamp"), "timestamp", allow_none=True)

        return cls(
            candidates=candidates,
            portfolio=portfolio,
            current_prices=current_prices,  # type: ignore[arg-type]
            config=dict(config),
            cycle_id=cycle_id,
            timestamp=timestamp,
            risk_config=dict(risk_config) if risk_config is not None else None,
            starting_day_equity=starting_day_equity,
            net_external_cashflow_today=net_cashflow,  # type: ignore[arg-type]
            schema_version=version_raw,
        )


@dataclass(frozen=True)
class DecisionCycleAudit:
    """Complete audit record for a decision cycle, pairing planning inputs with runtime truth.

    Contains:
    1. replay_snapshot: deterministic planning inputs for replay / shadow evaluation.
    2. planned_plan: pre-execution DecisionPlan produced by DecisionEngine.plan_decisions.
    3. final_plan: reconciled runtime DecisionPlan produced after TradeExecutor execution.
    """

    replay_snapshot: DecisionReplaySnapshot
    planned_plan: DecisionPlan
    final_plan: DecisionPlan
    schema_version: int = CURRENT_SCHEMA_VERSION

    def __post_init__(self) -> None:
        if not isinstance(self.replay_snapshot, DecisionReplaySnapshot):
            raise TypeError(f"replay_snapshot must be DecisionReplaySnapshot, got {type(self.replay_snapshot).__name__}")
        if not isinstance(self.planned_plan, DecisionPlan):
            raise TypeError(f"planned_plan must be DecisionPlan, got {type(self.planned_plan).__name__}")
        if not isinstance(self.final_plan, DecisionPlan):
            raise TypeError(f"final_plan must be DecisionPlan, got {type(self.final_plan).__name__}")
        if isinstance(self.schema_version, bool) or not isinstance(self.schema_version, int) or self.schema_version != CURRENT_SCHEMA_VERSION:
            raise ValueError(f"Unsupported schema_version: {self.schema_version!r} (expected {CURRENT_SCHEMA_VERSION})")

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "replay_snapshot": self.replay_snapshot.to_dict(),
            "planned_plan": self.planned_plan.to_dict(),
            "final_plan": self.final_plan.to_dict(),
        }

    @classmethod
    def from_dict(cls, d: Mapping[str, Any]) -> DecisionCycleAudit:
        if not isinstance(d, Mapping):
            raise TypeError(f"Expected dict-like mapping for DecisionCycleAudit, got {type(d).__name__}")
        version_raw = _check_schema_version(d, CURRENT_SCHEMA_VERSION)

        snapshot_raw = d.get("replay_snapshot")
        if not isinstance(snapshot_raw, Mapping):
            raise ValueError(f"replay_snapshot must be a mapping, got {type(snapshot_raw).__name__}")
        replay_snapshot = DecisionReplaySnapshot.from_dict(snapshot_raw)

        planned_raw = d.get("planned_plan")
        if not isinstance(planned_raw, Mapping):
            raise ValueError(f"planned_plan must be a mapping, got {type(planned_raw).__name__}")
        planned_plan = DecisionPlan.from_dict(planned_raw)

        final_raw = d.get("final_plan")
        if not isinstance(final_raw, Mapping):
            raise ValueError(f"final_plan must be a mapping, got {type(final_raw).__name__}")
        final_plan = DecisionPlan.from_dict(final_raw)

        return cls(
            replay_snapshot=replay_snapshot,
            planned_plan=planned_plan,
            final_plan=final_plan,
            schema_version=version_raw,
        )
