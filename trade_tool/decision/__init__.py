"""Deterministic Decision Engine package (Phase 2E).

Provides candidate extraction, deterministic multi-opportunity ranking,
auditable decision records, and durable decision audit storage.
"""

from trade_tool.decision.audit import (
    DEFAULT_AUDIT_PATH,
    DecisionAuditError,
    DecisionAuditStore,
)
from trade_tool.decision.engine import DecisionEngine
from trade_tool.decision.models import (
    CandidateType,
    DecisionCandidate,
    DecisionOutcome,
    DecisionPlan,
    DecisionRecord,
    PlannedDecision,
)

__all__ = [
    "CandidateType",
    "DecisionAuditError",
    "DecisionAuditStore",
    "DecisionCandidate",
    "DecisionEngine",
    "DecisionOutcome",
    "DecisionPlan",
    "DecisionRecord",
    "DEFAULT_AUDIT_PATH",
    "PlannedDecision",
]
