"""Deterministic Decision Engine package (Phase 2E).

Provides candidate extraction, deterministic multi-opportunity ranking,
and auditable decision records.
"""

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
    "DecisionCandidate",
    "DecisionEngine",
    "DecisionOutcome",
    "DecisionPlan",
    "DecisionRecord",
    "PlannedDecision",
]
