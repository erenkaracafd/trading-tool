"""Deterministic Decision Engine package (Phase 2E).

Provides candidate extraction, deterministic multi-opportunity ranking,
auditable decision records, durable decision audit storage, and replay snapshots.
"""

from trade_tool.decision.audit import (
    DEFAULT_AUDIT_PATH,
    DecisionAuditError,
    DecisionAuditStore,
    validate_decision_cycle_audit,
    validate_final_plan_for_audit,
    validate_planned_plan_for_audit,
)
from trade_tool.decision.engine import DecisionEngine
from trade_tool.decision.models import (
    CURRENT_SCHEMA_VERSION,
    CandidateType,
    DecisionCandidate,
    DecisionCycleAudit,
    DecisionOutcome,
    DecisionPlan,
    DecisionRecord,
    DecisionReplaySnapshot,
    FrozenReplayPortfolio,
    FrozenReplayPosition,
    PlannedDecision,
    is_decision_attempt_retryable,
    map_failure_reasons_to_decision_outcome,
    map_reasons_to_decision_outcome,
    replay_decision_snapshot,
)

__all__ = [
    "CURRENT_SCHEMA_VERSION",
    "CandidateType",
    "DecisionAuditError",
    "DecisionAuditStore",
    "DecisionCandidate",
    "DecisionCycleAudit",
    "DecisionEngine",
    "DecisionOutcome",
    "DecisionPlan",
    "DecisionRecord",
    "DecisionReplaySnapshot",
    "DEFAULT_AUDIT_PATH",
    "FrozenReplayPortfolio",
    "FrozenReplayPosition",
    "PlannedDecision",
    "is_decision_attempt_retryable",
    "map_failure_reasons_to_decision_outcome",
    "map_reasons_to_decision_outcome",
    "replay_decision_snapshot",
    "validate_decision_cycle_audit",
    "validate_final_plan_for_audit",
    "validate_planned_plan_for_audit",
]
