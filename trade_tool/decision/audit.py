"""Durable and thread-safe persistence for Decision Engine audit records (Phase 2E).

Persists and retrieves reconciled DecisionPlan snapshots independently from trades.json.
Uses FileLock from trade_tool.locking for atomic concurrent-write safety.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Optional

from trade_tool.decision.models import DecisionPlan
from trade_tool.locking import FileLock


DEFAULT_AUDIT_PATH = os.path.join("storage", "decision_audit.jsonl")


class DecisionAuditError(Exception):
    """Raised when decision plan audit persistence or retrieval fails."""
    pass


class DecisionAuditStore:
    """Thread-safe and process-safe store for DecisionPlan audit records."""

    def __init__(self, audit_path: Optional[str] = None) -> None:
        self.audit_path = Path(audit_path or DEFAULT_AUDIT_PATH).resolve()
        self.lock_path = self.audit_path.with_suffix(".lock")
        self._ensure_dir()

    def _ensure_dir(self) -> None:
        self.audit_path.parent.mkdir(parents=True, exist_ok=True)

    def record_decision_plan(self, plan: DecisionPlan) -> None:
        """Persist a reconciled DecisionPlan as an immutable audit record."""
        if not isinstance(plan, DecisionPlan):
            raise TypeError(f"Expected DecisionPlan instance, got {type(plan).__name__}")

        try:
            payload = plan.to_dict()
            line = json.dumps(payload, ensure_ascii=False)

            with FileLock(str(self.lock_path)):
                self._ensure_dir()
                with open(self.audit_path, "a", encoding="utf-8") as f:
                    f.write(line + "\n")
                    f.flush()
        except Exception as exc:
            if isinstance(exc, (TypeError, ValueError)):
                raise
            raise DecisionAuditError(
                f"Failed to record decision plan to {self.audit_path}: {exc}"
            ) from exc

    def load_decision_plans(self) -> list[DecisionPlan]:
        """Load all persisted DecisionPlans in chronological order."""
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

                    if not isinstance(data, dict):
                        raise ValueError(
                            f"Malformed record at line {line_idx} in {self.audit_path}: expected dict, got {type(data).__name__}"
                        )

                    try:
                        plan = DecisionPlan.from_dict(data)
                        plans.append(plan)
                    except Exception as exc:
                        raise ValueError(
                            f"Invalid decision plan schema at line {line_idx} in {self.audit_path}: {exc}"
                        ) from exc

        return plans

    def load_latest_decision_plan(self) -> Optional[DecisionPlan]:
        """Load the most recently persisted DecisionPlan, or None if empty."""
        plans = self.load_decision_plans()
        return plans[-1] if plans else None
