"""The non-authoritative DISABLED/SHADOW service (issue #147). No test waits."""

import ast
from dataclasses import FrozenInstanceError, fields, replace
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from trade_tool.ai.mock_provider import MockAIProvider
from trade_tool.ai.schemas import AIMode, AIResponse, AIUsage
from trade_tool.ai.service import (
    AIAttempt, AICallRecord, AIOutcome, AIShadowService, OutcomeStatus, ShadowServiceConfig,
)
from trade_tool.decision.models import replay_decision_snapshot
from tests.test_ai_schemas import NOW, baseline, build_ai_request, canonical, request, response


SHADOW = ShadowServiceConfig(mode=AIMode.SHADOW)
USED = AIUsage(input_tokens=900, output_tokens=40)  # what an answer reports


class Time:
    """Clocks that only move when a provider says that its call took long."""

    seconds = 0.0

    def monotonic(self):
        return self.seconds

    def utc(self):
        return NOW + timedelta(seconds=self.seconds)


class Provider:
    """Takes one step of its script per call: (seconds the call takes, answer or error)."""

    provider_id = "test-provider"
    model_id = "test-model"
    model_version = "1"

    def __init__(self, *steps):
        self.steps = list(steps)
        self.time = Time()
        self.calls = []

    def analyze(self, request, *, timeout_seconds):
        self.calls.append((request, timeout_seconds))
        seconds, answer = self.steps.pop(0)
        self.time.seconds += seconds
        if isinstance(answer, BaseException):
            raise answer
        return answer


def shadow(provider, config=SHADOW):
    return AIShadowService(config, provider, clock=provider.time.utc,
                           monotonic=provider.time.monotonic)


class Unreadable(AIResponse):
    def to_dict(self):
        raise RuntimeError("cannot be read")


def unreadable_response():
    answer = replace(response(), usage=USED)
    return Unreadable(**{f.name: getattr(answer, f.name) for f in fields(AIResponse)})


def test_disabled_touches_neither_the_provider_nor_the_records():
    touched = []

    class Untouchable:
        def __getattribute__(self, name):
            touched.append(name)
            raise AttributeError(name)

    service = AIShadowService(ShadowServiceConfig(), Untouchable())

    assert service.observe(request()) == AIOutcome(OutcomeStatus.DISABLED, None, None)
    assert service.records == () and touched == []


def test_a_valid_answer_in_time_ends_the_call():
    req = request()
    answer = response(req)
    provider = Provider((7.0, answer))  # exactly at the timeout is still in time
    service = shadow(provider, ShadowServiceConfig(AIMode.SHADOW, timeout_seconds=7.0))

    outcome = service.observe(req)

    attempt = AIAttempt(1, NOW, 7.0, OutcomeStatus.ACCEPTED, None, None)
    record = AICallRecord(
        request_id="req-1", cycle_id="cycle-1",
        snapshot_fingerprint=req.snapshot_fingerprint, plan_fingerprint=req.plan_fingerprint,
        schema_version=1, prompt_version="prompt-1", provider_id="test-provider",
        model_id="test-model", model_version="1", requested_at=NOW, latency_seconds=7.0,
        attempts=(attempt,), status=OutcomeStatus.ACCEPTED, usage=None,
    )
    assert outcome == AIOutcome(OutcomeStatus.ACCEPTED, answer, record)
    assert provider.calls == [(req, 7.0)] and provider.calls[0][0] is req
    assert service.records == (record,)
    for frozen in (outcome, record, attempt, ShadowServiceConfig()):
        with pytest.raises(FrozenInstanceError):
            setattr(frozen, fields(frozen)[0].name, None)


def test_a_later_attempt_can_succeed():
    answer = response()
    provider = Provider((1.0, RuntimeError("boom")), (2.0, answer))

    outcome = shadow(provider).observe(request())

    assert (outcome.status, outcome.response) == (OutcomeStatus.ACCEPTED, answer)
    assert (outcome.record.status, outcome.record.latency_seconds) == (OutcomeStatus.ACCEPTED, 3.0)
    assert outcome.record.attempts == (
        AIAttempt(1, NOW, 1.0, OutcomeStatus.PROVIDER_ERROR, "RuntimeError", None),
        AIAttempt(2, NOW + timedelta(seconds=1), 2.0, OutcomeStatus.ACCEPTED, None, None),
    )


@pytest.mark.parametrize("seconds, answer, status, error_type, usage", [
    (1.0, RuntimeError("boom"), OutcomeStatus.PROVIDER_ERROR, "RuntimeError", None),
    (1.0, TimeoutError(), OutcomeStatus.TIMEOUT, "TimeoutError", None),
    (1.0, SimpleNamespace(to_dict=lambda: replace(response(), usage=USED).to_dict()),
     OutcomeStatus.INVALID_RESPONSE, "TypeError", None),
    (1.0, replace(response(), cycle_id="cycle-2", usage=USED),
     OutcomeStatus.INVALID_RESPONSE, "ValueError", USED),
    (1.0, unreadable_response(), OutcomeStatus.INVALID_RESPONSE, "RuntimeError", None),
    (20.5, replace(response(), usage=USED), OutcomeStatus.TIMEOUT, None, USED),
    (30.0, ConnectionError(), OutcomeStatus.TIMEOUT, "ConnectionError", None),
], ids=["provider-error", "timeout-signal", "not-a-response", "another-cycle", "unreadable",
        "late-but-valid", "late-error"])
def test_a_failure_is_tried_again_and_reported(seconds, answer, status, error_type, usage):
    provider = Provider((seconds, answer), (seconds, answer))
    service = shadow(provider)

    outcome = service.observe(request())

    assert (outcome.status, outcome.response) == (status, None)
    assert len(provider.calls) == 2
    assert [(a.status, a.error_type, a.usage) for a in outcome.record.attempts] == (
        [(status, error_type, usage)] * 2)
    assert outcome.record.usage is None and service.records == (outcome.record,)


@pytest.mark.parametrize("allowed", [1, 3])
def test_no_more_attempts_than_configured(allowed):
    provider = Provider(*[(0.0, RuntimeError())] * 5)

    outcome = shadow(provider, ShadowServiceConfig(AIMode.SHADOW, max_attempts=allowed)
                     ).observe(request())

    assert len(provider.calls) == allowed
    assert [a.number for a in outcome.record.attempts] == list(range(1, allowed + 1))


@pytest.mark.parametrize("interrupt", [KeyboardInterrupt, SystemExit])
def test_an_interrupt_passes(interrupt):
    service = shadow(Provider((0.0, interrupt())))

    with pytest.raises(interrupt):
        service.observe(request())


def test_no_text_of_an_error_is_kept():
    provider = Provider(
        (0.0, RuntimeError("GET https://api.invalid?key=sk-made-up-1 failed")),
        (0.0, ValueError("key sk-made-up-2 rejected")),
    )
    service = shadow(provider)

    outcome = service.observe(request())

    assert outcome.status is OutcomeStatus.PROVIDER_ERROR
    assert "sk-made-up" not in repr(outcome) + repr(service.records)


def test_an_identity_that_cannot_be_read_is_unknown():
    class Unnamed(Provider):
        model_version = 7

        @property
        def model_id(self):
            raise RuntimeError("no model")

    outcome = shadow(Unnamed((0.0, response()))).observe(request())

    record = outcome.record
    assert outcome.status is OutcomeStatus.ACCEPTED
    assert (record.provider_id, record.model_id, record.model_version) == ("test-provider", None, None)


def test_reported_usage_is_recorded():
    usage = AIUsage(input_tokens=900, output_tokens=40, cost=0.002, currency="USD")

    outcome = shadow(Provider((1.0, replace(response(), usage=usage)))).observe(request())

    assert outcome.record.usage == outcome.record.attempts[0].usage == usage


def test_only_the_newest_records_are_kept():
    requests = [replace(request(), request_id=name) for name in ("r1", "r2", "r3")]
    service = shadow(Provider(*[(0.0, response(r)) for r in requests]),
                     ShadowServiceConfig(AIMode.SHADOW, max_records=2))
    service.observe(requests[0])
    read_early = service.records

    service.observe(requests[1])
    service.observe(requests[2])

    assert [r.request_id for r in service.records] == ["r2", "r3"]
    assert [r.request_id for r in read_early] == ["r1"]


def test_the_mock_is_observed_and_the_baseline_stays_as_it_was():
    snapshot, plan, portfolio, config = baseline()
    before = canonical([snapshot.to_dict(), plan.to_dict(), portfolio.cash, config.to_dict()])
    req = build_ai_request(snapshot, plan, request_id="r", prompt_version="p", requested_at=NOW)

    outcome = AIShadowService(SHADOW, MockAIProvider()).observe(req)

    assert outcome.status is OutcomeStatus.ACCEPTED
    assert (outcome.record.provider_id, outcome.record.usage) == ("mock", None)
    assert outcome.record.attempts[0].started_at.utcoffset() == timedelta(0)
    assert canonical([snapshot.to_dict(), plan.to_dict(), portfolio.cash, config.to_dict()]) == before
    assert replay_decision_snapshot(snapshot).to_dict() == plan.to_dict()


def test_wrong_arguments_are_refused():
    for config, provider in ((SHADOW, None), (SHADOW, object()), (None, Provider())):
        with pytest.raises(TypeError):
            AIShadowService(config, provider)
    provider = Provider()
    with pytest.raises(TypeError):
        shadow(provider).observe({"cycle_id": "cycle-1"})
    assert provider.calls == []


def test_default_configuration():
    assert ShadowServiceConfig() == ShadowServiceConfig(AIMode.DISABLED, 20.0, 2, 1000)


@pytest.mark.parametrize("values", [
    {"mode": "SHADOW"}, {"timeout_seconds": 0}, {"timeout_seconds": -1.0},
    {"timeout_seconds": float("inf")}, {"timeout_seconds": float("nan")},
    {"timeout_seconds": True}, {"timeout_seconds": "20"},
    {"max_attempts": 0}, {"max_attempts": 1.5}, {"max_attempts": True},
    {"max_records": 0}, {"max_records": 10.0}, {"max_records": None},
])
def test_invalid_configuration(values):
    with pytest.raises((TypeError, ValueError)):
        ShadowServiceConfig(**values)


def _imported(path: Path, root: Path):
    package = path.relative_to(root).parts[:-1]
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            yield from (alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            base = package[:len(package) - node.level + 1] if node.level else ()
            module = ".".join([*base, *([node.module] if node.module else [])])
            yield from (f"{module}.{alias.name}" for alias in node.names)


def test_nothing_in_the_app_imports_the_ai_package(tmp_path):
    root = Path(__file__).resolve().parents[1]
    package = root / "trade_tool"
    files = [root / "app.py",
             *(p for p in package.rglob("*.py") if package / "ai" not in p.parents)]

    assert {"cli.py", "streamlit_app.py", "pipeline.py", "execution.py"} <= {p.name for p in files}
    for path in files:
        source, top = path, root
        if path == package / "cli.py":  # may import it, but only inside a function (--ai-mode)
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    node.body = [ast.Pass()]  # what is left runs when the module is imported
            source, top = tmp_path / "trade_tool" / "cli.py", tmp_path
            source.parent.mkdir()
            source.write_text(ast.unparse(tree), encoding="utf-8")
        imported = [n for n in _imported(source, top) if f"{n}.".startswith("trade_tool.ai.")]
        assert not imported, f"{path}: {imported}"
