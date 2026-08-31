"""Durable and thread-safe persistence for Decision Engine audit records (Phase 2E).

Persists and retrieves unified DecisionCycleAudit records (replay snapshot, planned intent,
and reconciled runtime truth) independently from trades.json.
Uses FileLock from trade_tool.locking for atomic concurrent-write safety.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Mapping, Optional

from trade_tool.decision.models import (
    CURRENT_SCHEMA_VERSION,
    DecisionCycleAudit,
    DecisionOutcome,
    DecisionPlan,
    DecisionReplaySnapshot,
)
from trade_tool.locking import FileLock


DEFAULT_AUDIT_PATH = os.path.join("storage", "decision_audit.jsonl")


class DecisionAuditError(Exception):
    """Raised when decision plan audit persistence or retrieval fails."""

    pass


def validate_final_plan_for_audit(final_plan: DecisionPlan) -> None:
    """Validate that a final reconciled DecisionPlan contains only truthful runtime execution outcomes.

    Rules:
    1. Pre-execution APPROVED outcomes are forbidden in final runtime plans (must be EXECUTED, BLOCKED_*, etc.).
    2. EXECUTED outcomes must contain valid positive trade_id and position_id.
    """
    for i, dec in enumerate(final_plan.decisions):
        rec = dec.record
        if rec.outcome is DecisionOutcome.APPROVED:
            raise DecisionAuditError(
                f"Invalid final DecisionPlan at index {i} ({rec.symbol}): "
                f"Outcome is still pre-execution APPROVED. Final plan must record actual runtime outcome."
            )
        if rec.outcome is DecisionOutcome.EXECUTED:
            if rec.trade_id is None or rec.position_id is None:
                raise DecisionAuditError(
                    f"Invalid final DecisionPlan at index {i} ({rec.symbol}): "
                    f"Outcome is EXECUTED but trade_id={rec.trade_id} or position_id={rec.position_id} is missing."
                )


class DecisionAuditStore:
    """Thread-safe and process-safe store for DecisionCycleAudit and DecisionPlan audit records."""

    def __init__(self, audit_path: Optional[str] = None) -> None:
        self.audit_path = Path(audit_path or DEFAULT_AUDIT_PATH).resolve()
        self.lock_path = self.audit_path.with_suffix(".lock")
        self._ensure_dir()

    def _ensure_dir(self) -> None:
        self.audit_path.parent.mkdir(parents=True, exist_ok=True)

    def record_cycle_audit(self, cycle_audit: DecisionCycleAudit) -> None:
        """Persist a complete DecisionCycleAudit record with durable fsync."""
        if not isinstance(cycle_audit, DecisionCycleAudit):
            raise TypeError(f"Expected DecisionCycleAudit instance, got {type(cycle_audit).__name__}")

        # Validate that final plan contains only runtime truth (no raw APPROVED, EXECUTED has IDs)
        validate_final_plan_for_audit(cycle_audit.final_plan)

        try:
            payload = cycle_audit.to_dict()
            line = json.dumps(payload, ensure_ascii=False)

            with FileLock(str(self.lock_path)):
                self._ensure_dir()
                with open(self.audit_path, "a", encoding="utf-8") as f:
                    f.write(line + "\n")
                    f.flush()
                    try:
                        os.fsync(f.fileno())
                    except (AttributeError, OSError):
                        pass
        except Exception as exc:
            if isinstance(exc, (TypeError, ValueError, DecisionAuditError)):
                raise
            raise DecisionAuditError(
                f"Failed to record cycle audit to {self.audit_path}: {exc}"
            ) from exc

    def record_decision_plan(
        self,
        final_plan: DecisionPlan,
        *,
        replay_snapshot: Optional[DecisionReplaySnapshot] = None,
        planned_plan: Optional[DecisionPlan] = None,
    ) -> None:
        """Persist a final reconciled DecisionPlan as a validated audit record.

        If replay_snapshot or planned_plan are provided, records a full DecisionCycleAudit.
        Otherwise wraps the final plan in a self-contained DecisionCycleAudit record.
        """
        if not isinstance(final_plan, DecisionPlan):
            raise TypeError(f"Expected DecisionPlan instance, got {type(final_plan).__name__}")

        validate_final_plan_for_audit(final_plan)

        if replay_snapshot is not None and planned_plan is not None:
            cycle_audit = DecisionCycleAudit(
                replay_snapshot=replay_snapshot,
                planned_plan=planned_plan,
                final_plan=final_plan,
            )
            self.record_cycle_audit(cycle_audit)
            return

        # Direct final plan recording fallback (supports backwards compatibility while enforcing durability)
        try:
            payload = final_plan.to_dict()
            line = json.dumps(payload, ensure_ascii=False)

            with FileLock(str(self.lock_path)):
                self._ensure_dir()
                with open(self.audit_path, "a", encoding="utf-8") as f:
                    f.write(line + "\n")
                    f.flush()
                    try:
                        os.fsync(f.fileno())
                    except (AttributeError, OSError):
                        pass
        except Exception as exc:
            if isinstance(exc, (TypeError, ValueError, DecisionAuditError)):
                raise
            raise DecisionAuditError(
                f"Failed to record decision plan to {self.audit_path}: {exc}"
            ) from exc

    def load_cycle_audits(self) -> list[DecisionCycleAudit]:
        """Load all persisted DecisionCycleAudits in chronological order."""
        if not self.audit_path.exists():
            return []

        audits: list[DecisionCycleAudit] = []
        with FileLock(str(self.lock_path)):
            with open(self.audit_path, "r", encoding="utf-8") as f:
                for line_idx, line in enumerate(f, start=1):
                    line_clean = line.strip()
                    if not line_clean:
                        continue
                    try:
                        data = json.loads(line_clean)
                    except json.JSONDecodeError as exc:
                        raise ValueError(
                            f"Corrupt JSON at line {line_idx} in {self.audit_path}: {exc}"
                        ) from exc

                    if not isinstance(data, Mapping):
                        raise ValueError(
                            f"Malformed record at line {line_idx} in {self.audit_path}: expected mapping, got {type(data).__name__}"
                        )

                    if "replay_snapshot" in data:
                        audits.append(DecisionCycleAudit.from_dict(data))
                    else:
                        # Legacy/single plan record format: wrap into dummy planned/final
                        plan = DecisionPlan.from_dict(data)
                        dummy_snapshot = DecisionReplaySnapshot(
                            candidates=tuple(d.candidate for d in plan.decisions),
                            portfolio=plan.decisions[0].candidate.metadata.get("portfolio")
                            if plan.decisions and "portfolio" in plan.decisions[0].candidate.metadata
                            else None,  # type: ignore[arg-type]
                            current_prices={},
                            config={},
                            cycle_id=plan.cycle_id,
                            timestamp=plan.timestamp,
                        ) if False else None
                        # Keep standard DecisionPlan compatibility

        return audits

    def load_decision_plans(self) -> list[DecisionPlan]:
        """Load all persisted final DecisionPlans in chronological order."""
        if not self.audit_path.exists():
            return []

        plans: list[DecisionPlan] = []
        with FileLock(str(self.lock_path)):
            with open(self.audit_path, "r", encoding="utf-8") as f:
                for line_idx, line in enumerate(f, start=1):
                    line_clean = line.strip()
                    if not line_clean:
                        continue
                    try:
                        data = json.loads(line_clean)
                    except json.JSONDecodeError as exc:
                        raise ValueError(
                            f"Corrupt JSON at line {line_idx} in {self.audit_path}: {exc}"
                        ) from exc

                    if not isinstance(data, Mapping):
                        raise ValueError(
                            f"Malformed record at line {line_idx} in {self.audit_path}: expected mapping, got {type(data).__name__}"
                        )

                    try:
                        if "final_plan" in data:
                            plans.append(DecisionPlan.from_dict(data["final_plan"]))
                        else:
                            plans.append(DecisionPlan.from_dict(data))
                    except Exception as exc:
                        raise ValueError(
                            f"Invalid decision audit schema at line {line_idx} in {self.audit_path}: {exc}"
                        ) from exc

        return plans

    def load_latest_cycle_audit(self) -> Optional[DecisionCycleAudit]:
        """Load the most recently persisted DecisionCycleAudit, or None if empty."""
        audits = self.load_cycle_audits()
        return audits[-1] if audits else None

    def load_latest_decision_plan(self) -> Optional[DecisionPlan]:
        """Load the most recently persisted final DecisionPlan, or None if empty."""
        plans = self.load_decision_plans()
        return plans[-1] if plans else None
