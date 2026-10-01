"""Offline mock behavior and zero-authority dependency checks."""

import ast
from dataclasses import replace
from pathlib import Path

import pytest

from trade_tool.ai.mock_provider import MockAIProvider
from trade_tool.ai.provider import AIProvider
from trade_tool.ai.schemas import ObservationStatus, validate_response_for_request
from trade_tool.decision.models import DecisionCycleAudit, DecisionOutcome, replay_decision_snapshot
from trade_tool.decision.audit import validate_decision_cycle_audit
from tests.test_ai_schemas import baseline, build_ai_request, canonical, NOW, request


@pytest.mark.parametrize("empty", [True, False])
def test_deterministic_mock_and_no_baseline_mutation(empty):
    snapshot, plan, portfolio, config = baseline(empty)
    before = canonical([snapshot.to_dict(), plan.to_dict(), portfolio.cash, config.to_dict()])
    if not empty:
        assert plan.approved_count > 0
        assert plan.decisions[0].allocated_margin > 0
        assert plan.decisions[0].sizing_result is not None
    final_plan = replace(plan, decisions=tuple(
        replace(d, record=replace(d.record, outcome=DecisionOutcome.EXECUTED,
                                 trade_id=i + 1, position_id=i + 1)) if d.approved else d
        for i, d in enumerate(plan.decisions)
    ))
    audit = DecisionCycleAudit(snapshot, plan, final_plan)
    validate_decision_cycle_audit(audit)
    audit_before = canonical(audit.to_dict())
    req = build_ai_request(snapshot, plan, request_id="r", prompt_version="p", requested_at=NOW)
    provider = MockAIProvider()
    assert isinstance(provider, AIProvider)
    first = provider.analyze(req, timeout_seconds=1)
    assert first == provider.analyze(req, timeout_seconds=2)
    assert first == MockAIProvider().analyze(req, timeout_seconds=1)
    validate_response_for_request(first, req)
    assert first.observation.status is ObservationStatus.INSUFFICIENT_DATA
    assert "mock" in first.observation.summary.lower()
    assert first.provider_id == first.model_id == "mock"
    assert first.model_version == "mock-v1"
    assert first.received_at == req.requested_at
    assert first.usage is None
    assert canonical([snapshot.to_dict(), plan.to_dict(), portfolio.cash, config.to_dict()]) == before
    assert canonical(audit.to_dict()) == audit_before
    assert replay_decision_snapshot(snapshot).to_dict() == plan.to_dict()


@pytest.mark.parametrize("timeout", [True, 0, -1, float("nan"), float("inf"), "1", None])
def test_invalid_timeout(timeout):
    with pytest.raises((TypeError, ValueError)):
        MockAIProvider().analyze(request(), timeout_seconds=timeout)


def test_invalid_request():
    with pytest.raises(TypeError):
        MockAIProvider().analyze({}, timeout_seconds=1)


def test_dependency_direction_and_mock_has_no_io_imports():
    root = Path(__file__).resolve().parents[1] / "trade_tool"
    for path in [*root.joinpath("decision").glob("*.py"), *root.joinpath("risk").glob("*.py"),
                 root / "execution.py", root / "pipeline.py"]:
        assert "trade_tool.ai" not in path.read_text(encoding="utf-8")
    for path in root.joinpath("ai").glob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                assert not (node.module or "").startswith("trade_tool.execution")
        if path.name == "mock_provider.py":
            names = [n.id for n in ast.walk(tree) if isinstance(n, ast.Name)]
            assert not set(names) & {"open", "sleep", "os", "environ", "time", "socket"}
