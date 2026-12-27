"""Shadow mode in the scan loop: one question to the AI provider for each cycle with an entry signal.

The cycle is over when it is asked about, and the answer only goes into the AI audit: it has
no effect on a decision, a trade, the ledger or the decision audit.
"""

from datetime import datetime, timezone

from trade_tool.ai.audit import AIAuditStore
from trade_tool.ai.schemas import build_ai_request
from trade_tool.ai.service import AIShadowService
from trade_tool.decision.audit import DecisionCycleAudit
from trade_tool.decision.models import CandidateType

_ENTRIES = (CandidateType.ENTRY_LONG, CandidateType.ENTRY_SHORT)


class CycleObserver:
    """Asks *service* about a finished cycle and records the outcome in *store*."""

    def __init__(self, service: AIShadowService, store: AIAuditStore, prompt_version: str) -> None:
        self._service = service
        self._store = store
        self._prompt_version = prompt_version

    def observe(self, cycle: DecisionCycleAudit | None) -> str | None:
        """The line for the console, or ``None`` when there was nothing to ask.

        It asks about a cycle whose planned plan holds an entry candidate, approved or not.
        It never raises an ``Exception``; ``KeyboardInterrupt`` passes. Of an error the line
        shows only the class name.
        """
        try:
            if cycle is None:
                return None
            plan = cycle.planned_plan
            if not any(item.candidate.candidate_type in _ENTRIES for item in plan.decisions):
                return None
            request = build_ai_request(
                cycle.replay_snapshot, plan, request_id=f"ai_{plan.cycle_id}",
                prompt_version=self._prompt_version, requested_at=datetime.now(timezone.utc),
            )
            outcome = self._service.observe(request)
            self._store.append(outcome)
            if outcome.record is None:
                return None  # the service is disabled: nothing was asked
            error = outcome.record.attempts[-1].error_type
        except Exception as exc:  # an observation must never disturb the scan
            return f"AI shadow: not recorded ({type(exc).__name__}). Trades are not affected."
        cause = f" ({error})" if error else ""
        return (f"AI shadow: {outcome.status.value}{cause} for {plan.cycle_id}, recorded. "
                "Trades are not affected.")
