"""Durable and thread-safe persistence for Decision Engine audit records (Phase 2E).

Persists and retrieves unified DecisionCycleAudit records (replay snapshot, planned intent,
and reconciled runtime truth) independently from trades.json.
Uses FileLock from trade_tool.locking for atomic concurrent-write safety.
"""

from __future__ import annotations

from datetime import datetime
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


def validate_planned_plan_for_audit(planned_plan: DecisionPlan) -> None:
    """Validate that a pre-execution DecisionPlan contains valid pre-execution outcomes."""
    if not isinstance(planned_plan, DecisionPlan):
        raise TypeError(f"Expected DecisionPlan instance, got {type(planned_plan).__name__}")
    if not planned_plan.cycle_id or not planned_plan.timestamp:
        raise DecisionAuditError(
            f"planned_plan must have non-empty cycle_id and timestamp, got cycle_id={planned_plan.cycle_id!r}, timestamp={planned_plan.timestamp!r}"
        )
    for i, dec in enumerate(planned_plan.decisions):
        rec = dec.record
        if rec.outcome is DecisionOutcome.EXECUTED:
            raise DecisionAuditError(
                f"Invalid planned DecisionPlan at index {i} ({rec.symbol}): "
                f"Outcome is EXECUTED in pre-execution planned plan."
            )
        if rec.outcome is DecisionOutcome.APPROVED:
            if not dec.approved:
                raise DecisionAuditError(
                    f"Invalid planned DecisionPlan at index {i} ({rec.symbol}): "
                    f"Outcome is APPROVED but approved is False."
                )
        else:
            if dec.approved:
                raise DecisionAuditError(
                    f"Invalid planned DecisionPlan at index {i} ({rec.symbol}): "
                    f"Outcome is {rec.outcome.value} but approved is True."
                )


def validate_final_plan_for_audit(final_plan: DecisionPlan) -> None:
    """Validate that a final reconciled DecisionPlan contains only truthful runtime execution outcomes.

    Rules:
    1. Pre-execution APPROVED outcomes are forbidden in final runtime plans.
    2. EXECUTED outcomes must contain approved=True and valid positive trade_id and position_id.
    3. Non-EXECUTED outcomes (BLOCKED_*, SKIPPED_*, NO_ACTION) must have approved=False and no execution IDs.
    """
    if not isinstance(final_plan, DecisionPlan):
        raise TypeError(f"Expected DecisionPlan instance, got {type(final_plan).__name__}")
    if not final_plan.cycle_id or not final_plan.timestamp:
        raise DecisionAuditError(
            f"final_plan must have non-empty cycle_id and timestamp, got cycle_id={final_plan.cycle_id!r}, timestamp={final_plan.timestamp!r}"
        )
    for i, dec in enumerate(final_plan.decisions):
        rec = dec.record
        if rec.outcome is DecisionOutcome.APPROVED:
            raise DecisionAuditError(
                f"Invalid final DecisionPlan at index {i} ({rec.symbol}): "
                f"Outcome is still pre-execution APPROVED. Final plan must record actual runtime outcome."
            )
        if rec.outcome is DecisionOutcome.EXECUTED:
            if not dec.approved:
                raise DecisionAuditError(
                    f"Invalid final DecisionPlan at index {i} ({rec.symbol}): "
                    f"Outcome is EXECUTED but approved is False."
                )
            if rec.trade_id is None or rec.position_id is None:
                raise DecisionAuditError(
                    f"Invalid final DecisionPlan at index {i} ({rec.symbol}): "
                    f"Outcome is EXECUTED but trade_id={rec.trade_id} or position_id={rec.position_id} is missing."
                )
        else:
            if dec.approved:
                raise DecisionAuditError(
                    f"Invalid final DecisionPlan at index {i} ({rec.symbol}): "
                    f"Outcome is {rec.outcome.value} but approved is True."
                )
            if rec.trade_id is not None or rec.position_id is not None:
                raise DecisionAuditError(
                    f"Invalid final DecisionPlan at index {i} ({rec.symbol}): "
                    f"Outcome is {rec.outcome.value} but trade_id={rec.trade_id} or position_id={rec.position_id} is present."
                )


def validate_decision_cycle_audit(cycle_audit: DecisionCycleAudit) -> None:
    """Authoritative cycle-audit validator enforcing complete Phase 2E audit invariants.

    Enforces:
    1. Supported schema versions.
    2. Replay snapshot validity: non-null cycle_id/timestamp and strict config validation.
    3. Planned plan validity and outcome/approved consistency.
    4. Final plan validity and outcome/approved consistency.
    5. Identity and timestamp cross-record alignment.
    6. Replay snapshot reproduces planned_plan exactly.
    """
    from trade_tool.config import StrategyConfig
    from trade_tool.decision.models import replay_decision_snapshot
    from trade_tool.risk.config import RiskConfig

    if not isinstance(cycle_audit, DecisionCycleAudit):
        raise TypeError(f"Expected DecisionCycleAudit instance, got {type(cycle_audit).__name__}")

    snap = cycle_audit.replay_snapshot
    planned = cycle_audit.planned_plan
    final = cycle_audit.final_plan

    if cycle_audit.schema_version != CURRENT_SCHEMA_VERSION:
        raise ValueError(f"Unsupported schema_version: {cycle_audit.schema_version} (expected {CURRENT_SCHEMA_VERSION})")

    if not snap.cycle_id or not snap.timestamp:
        raise DecisionAuditError(
            f"replay_snapshot must have non-empty cycle_id and timestamp, got cycle_id={snap.cycle_id!r}, timestamp={snap.timestamp!r}"
        )

    # Validate snapshot configurations against complete strict schema
    StrategyConfig.from_dict(snap.config)
    if snap.risk_config is not None:
        RiskConfig.from_dict(snap.risk_config)

    # Validate planned and final plans
    validate_planned_plan_for_audit(planned)
    validate_final_plan_for_audit(final)

    # Cross-object identity consistency
    if snap.cycle_id != planned.cycle_id or planned.cycle_id != final.cycle_id:
        raise DecisionAuditError(
            f"Cycle ID mismatch across audit components: snapshot={snap.cycle_id!r}, "
            f"planned={planned.cycle_id!r}, final={final.cycle_id!r}"
        )
    def _canon_ts(ts_val: str) -> str:
        try:
            return datetime.fromisoformat(ts_val).isoformat()
        except Exception:
            return ts_val

    if _canon_ts(snap.timestamp) != _canon_ts(planned.timestamp) or _canon_ts(planned.timestamp) != _canon_ts(final.timestamp):
        raise DecisionAuditError(
            f"Timestamp mismatch across audit components: snapshot={snap.timestamp!r}, "
            f"planned={planned.timestamp!r}, final={final.timestamp!r}"
        )

    if len(planned.decisions) != len(final.decisions):
        raise DecisionAuditError(
            f"Decision count mismatch between planned ({len(planned.decisions)}) and final ({len(final.decisions)}) plans"
        )

    for i, (d_planned, d_final) in enumerate(zip(planned.decisions, final.decisions)):
        if d_planned.record.decision_id != d_final.record.decision_id:
            raise DecisionAuditError(
                f"Decision ID mismatch at index {i}: planned={d_planned.record.decision_id!r}, "
                f"final={d_final.record.decision_id!r}"
            )
        if d_planned.symbol != d_final.symbol:
            raise DecisionAuditError(
                f"Decision symbol mismatch at index {i}: planned={d_planned.symbol!r}, "
                f"final={d_final.symbol!r}"
            )
        if d_planned.record.action != d_final.record.action:
            raise DecisionAuditError(
                f"Decision action mismatch at index {i}: planned={d_planned.record.action!r}, "
                f"final={d_final.record.action!r}"
            )
        if d_planned.candidate.candidate_type != d_final.candidate.candidate_type:
            raise DecisionAuditError(
                f"Decision candidate_type mismatch at index {i}: planned={d_planned.candidate.candidate_type!r}, "
                f"final={d_final.candidate.candidate_type!r}"
            )

    # Prove replay_snapshot reproduces planned_plan exactly
    replayed = replay_decision_snapshot(snap)
    if replayed.to_dict() != planned.to_dict():
        raise DecisionAuditError(
            f"Replay plan verification failed: replay_snapshot does not reproduce planned_plan (cycle_id={snap.cycle_id!r})"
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

        # Run authoritative cycle audit validation before touching disk or lock
        validate_decision_cycle_audit(cycle_audit)

        try:
            payload = cycle_audit.to_dict()
            line = json.dumps(payload, ensure_ascii=False)

            with FileLock(str(self.lock_path)):
                self._ensure_dir()
                with open(self.audit_path, "a", encoding="utf-8") as f:
                    f.write(line + "\n")
                    f.flush()
                    os.fsync(f.fileno())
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

        If replay_snapshot and planned_plan are provided, records a full DecisionCycleAudit.
        Otherwise writes a legacy bare DecisionPlan record for test/caller compatibility.
        """
        if not isinstance(final_plan, DecisionPlan):
            raise TypeError(f"Expected DecisionPlan instance, got {type(final_plan).__name__}")

        if replay_snapshot is not None and planned_plan is not None:
            cycle_audit = DecisionCycleAudit(
                replay_snapshot=replay_snapshot,
                planned_plan=planned_plan,
                final_plan=final_plan,
            )
            self.record_cycle_audit(cycle_audit)
            return

        validate_final_plan_for_audit(final_plan)

        # Direct legacy final plan recording fallback (enforces durability and truth validation)
        try:
            payload = final_plan.to_dict()
            line = json.dumps(payload, ensure_ascii=False)

            with FileLock(str(self.lock_path)):
                self._ensure_dir()
                with open(self.audit_path, "a", encoding="utf-8") as f:
                    f.write(line + "\n")
                    f.flush()
                    os.fsync(f.fileno())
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
                        raise ValueError(
                            f"Line {line_idx} in {self.audit_path} is a legacy bare DecisionPlan, "
                            f"not a complete DecisionCycleAudit record."
                        )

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
                        if "replay_snapshot" in data:
                            # Complete cycle records must go through full cycle audit validation
                            audit = DecisionCycleAudit.from_dict(data)
                            plans.append(audit.final_plan)
                        elif "final_plan" in data:
                            plan = DecisionPlan.from_dict(data["final_plan"])
                            validate_final_plan_for_audit(plan)
                            plans.append(plan)
                        else:
                            plan = DecisionPlan.from_dict(data)
                            validate_final_plan_for_audit(plan)
                            plans.append(plan)
                    except Exception as exc:
                        if isinstance(exc, (ValueError, TypeError, DecisionAuditError)):
                            raise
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
