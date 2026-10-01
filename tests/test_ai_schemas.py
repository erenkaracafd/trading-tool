"""Offline validation of the non-authoritative AI boundary."""

from dataclasses import FrozenInstanceError, replace
from datetime import datetime, timedelta, timezone
import hashlib
import json

import pytest

from trade_tool.ai.schemas import (
    AIMode, AIObservation, AIRequest, AIResponse, AIUsage, ObservationStatus,
    build_ai_request, validate_response_for_request,
)
from trade_tool.config import StrategyConfig
from trade_tool.decision.models import (
    CandidateType, DecisionCandidate, DecisionReplaySnapshot, replay_decision_snapshot,
)
from trade_tool.models import Portfolio
from trade_tool.risk.config import RiskConfig


NOW = datetime(2026, 9, 28, 12, tzinfo=timezone.utc)


def baseline(empty=False):
    portfolio = Portfolio(cash=10000.0, active_positions={})
    config = StrategyConfig()
    candidates = () if empty else tuple(
        DecisionCandidate(symbol=symbol, candidate_type=CandidateType.ENTRY_LONG,
                          action="OPEN_LONG", signal_price=100.0,
                          confirmed_ts=NOW.isoformat(), score=score, market_data_fresh=True,
                          metadata={"atr": 2.0, "nested": {"values": [1, 2]}})
        for symbol, score in (("ETH/USDT", 60.0), ("BTC/USDT", 80.0))
    )
    snapshot = DecisionReplaySnapshot(
        candidates=candidates, portfolio=portfolio, config=config.to_dict(),
        current_prices={c.symbol: 100.0 for c in candidates},
        risk_config=RiskConfig().to_dict(), starting_day_equity=10000.0,
        cycle_id="cycle-1", timestamp=NOW.isoformat(),
    )
    return snapshot, replay_decision_snapshot(snapshot), portfolio, config


def request(empty=False):
    snapshot, plan, _, _ = baseline(empty)
    return build_ai_request(snapshot, plan, request_id="req-1",
                            prompt_version="prompt-1", requested_at=NOW)


def response(req=None):
    req = req or request()
    return AIResponse(
        request_id=req.request_id, cycle_id=req.cycle_id,
        snapshot_fingerprint=req.snapshot_fingerprint,
        plan_fingerprint=req.plan_fingerprint, provider_id="test-provider",
        model_id="test-model", model_version="1", prompt_version=req.prompt_version,
        received_at=NOW, observation=AIObservation(
            ObservationStatus.OBSERVED, "Offline observation", ("TEST",)),
    )


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def repackage(req, field, payload):
    encoded = canonical(payload)
    digest_field = "snapshot_fingerprint" if field == "snapshot_json" else "plan_fingerprint"
    return replace(req, **{field: encoded, digest_field: hashlib.sha256(encoded.encode()).hexdigest()})


@pytest.mark.parametrize("empty", [False, True])
def test_request_roundtrip_detachment_and_baseline_invariance(empty):
    snapshot, plan, portfolio, config = baseline(empty)
    before = canonical([snapshot.to_dict(), plan.to_dict(), config.to_dict(), portfolio.cash])
    req = build_ai_request(snapshot, plan, request_id="r", prompt_version="p", requested_at=NOW)
    assert AIRequest.from_dict(req.to_dict()) == req
    assert req.snapshot_json == canonical(snapshot.to_dict())
    assert req.plan_json == canonical(plan.to_dict())
    assert req.snapshot_fingerprint == hashlib.sha256(req.snapshot_json.encode()).hexdigest()
    decoded = json.loads(req.snapshot_json)
    decoded["portfolio"]["cash"] = 0
    detached = req.to_dict()
    detached["request_id"] = "changed"
    with pytest.raises(FrozenInstanceError):
        req.cycle_id = "changed"
    assert req.request_id == "r"
    assert canonical([snapshot.to_dict(), plan.to_dict(), config.to_dict(), portfolio.cash]) == before
    assert replay_decision_snapshot(snapshot).to_dict() == plan.to_dict()


@pytest.mark.parametrize("field,value", [
    ("schema_version", True), ("schema_version", 2), ("schema_version", 1.0),
    ("request_id", " "), ("cycle_id", "wrong"), ("prompt_version", ""),
    ("requested_at", NOW.replace(tzinfo=None)),
    ("requested_at", NOW.astimezone(timezone(timedelta(hours=3)))),
    ("requested_at", "invalid"), ("snapshot_fingerprint", "0" * 64),
    ("plan_fingerprint", "bad"), ("snapshot_json", "{}"),
    ("snapshot_json", "NaN"), ("plan_json", "{"),
])
def test_invalid_request_constructor(field, value):
    with pytest.raises((TypeError, ValueError)):
        replace(request(), **{field: value})
    data = request().to_dict()
    data[field] = value.isoformat() if isinstance(value, datetime) else value
    with pytest.raises((TypeError, ValueError)):
        AIRequest.from_dict(data)


@pytest.mark.parametrize("model", [request, response])
def test_envelope_strict_required_and_allowed_keys(model):
    instance = model()
    for key in instance.to_dict():
        data = instance.to_dict()
        del data[key]
        with pytest.raises((TypeError, ValueError)):
            type(instance).from_dict(data)
    data = instance.to_dict()
    data["api_key"] = "forbidden-extra"
    with pytest.raises((TypeError, ValueError)):
        type(instance).from_dict(data)


@pytest.mark.parametrize("field", ["snapshot_json", "plan_json"])
@pytest.mark.parametrize("mutation", ["extra", "missing", "bool_version", "cycle", "timestamp"])
def test_recomputed_digest_cannot_bypass_baseline_contract(field, mutation):
    req = request()
    data = json.loads(getattr(req, field))
    if mutation == "extra":
        data["unexpected"] = True
    elif mutation == "missing":
        del data["schema_version"]
    elif mutation == "bool_version":
        data["schema_version"] = True
    elif mutation == "cycle":
        data["cycle_id"] = "other"
    else:
        data["timestamp"] = "2026-09-28T12:00:00"
    with pytest.raises((TypeError, ValueError)):
        repackage(req, field, data)


def test_nested_unknown_keys_and_forged_plan_rejected():
    req = request()
    for field, path in [("snapshot_json", "candidates"), ("plan_json", "decisions")]:
        data = json.loads(getattr(req, field))
        data[path][0]["unknown"] = 1
        with pytest.raises((TypeError, ValueError)):
            repackage(req, field, data)
    data = json.loads(req.plan_json)
    data["decisions"].reverse()
    with pytest.raises(ValueError):
        repackage(req, "plan_json", data)
    with pytest.raises(ValueError):
        replace(req, snapshot_json=json.dumps(json.loads(req.snapshot_json)))


@pytest.mark.parametrize("value", [float("nan"), float("inf"), object()])
def test_factory_rejects_unserializable_metadata(value):
    snapshot, plan, _, _ = baseline()
    snapshot.candidates[0].metadata["nested"]["values"].append(value)
    with pytest.raises((TypeError, ValueError)):
        build_ai_request(snapshot, plan, request_id="r", prompt_version="p", requested_at=NOW)


def test_factory_rejects_wrong_plan_and_timestamp():
    snapshot, plan, _, _ = baseline()
    for changed in [replace(plan, cycle_id="other"), replace(plan, decisions=()),
                    replace(plan, timestamp="bad")]:
        with pytest.raises(ValueError):
            build_ai_request(snapshot, changed, request_id="r", prompt_version="p", requested_at=NOW)


def test_response_roundtrip_usage_and_detached_observation():
    req = request()
    res = replace(response(req), usage=AIUsage(100, 20, 50, 0.002, "USD"))
    validate_response_for_request(res, req)
    assert AIResponse.from_dict(res.to_dict()) == res
    data = res.to_dict()
    data["observation"]["reason_codes"].append("MUTATED")
    assert res.observation.reason_codes == ("TEST",)
    assert response().usage is None
    assert AIUsage().to_dict() == dict(input_tokens=None, output_tokens=None,
                                      cache_tokens=None, cost=None, currency=None)
    assert {m.value for m in AIMode} == {"DISABLED", "SHADOW"}


@pytest.mark.parametrize("field,value", [
    ("request_id", "other"), ("cycle_id", "other"), ("prompt_version", "other"),
    ("snapshot_fingerprint", "0" * 64), ("plan_fingerprint", "0" * 64),
    ("received_at", NOW - timedelta(seconds=1)),
])
def test_response_linkage(field, value):
    with pytest.raises(ValueError):
        validate_response_for_request(replace(response(), **{field: value}), request())


@pytest.mark.parametrize("field,value", [
    ("provider_id", ""), ("model_id", " "), ("model_version", ""),
    ("schema_version", True), ("schema_version", 2),
    ("received_at", NOW.replace(tzinfo=None)), ("observation", {}), ("usage", {}),
])
def test_invalid_response_constructor(field, value):
    with pytest.raises((TypeError, ValueError)):
        replace(response(), **{field: value})
    data = response().to_dict()
    data[field] = value.isoformat() if isinstance(value, datetime) else value
    with pytest.raises((TypeError, ValueError)):
        AIResponse.from_dict(data)


@pytest.mark.parametrize("instance", [AIUsage(), AIObservation(ObservationStatus.OBSERVED, "s")])
def test_nested_strict_serialization(instance):
    for key in instance.to_dict():
        data = instance.to_dict()
        del data[key]
        with pytest.raises((TypeError, ValueError)):
            type(instance).from_dict(data)
    data = instance.to_dict() | {"action": "OPEN_LONG"}
    with pytest.raises((TypeError, ValueError)):
        type(instance).from_dict(data)


def test_source_nested_mutations_cannot_change_request_payloads():
    snapshot, plan, portfolio, config = baseline()
    req = build_ai_request(snapshot, plan, request_id="r", prompt_version="p", requested_at=NOW)
    before = req.to_dict()
    snapshot.candidates[0].metadata["nested"]["values"].append(3)
    plan.decisions[0].candidate.metadata["nested"]["values"].append(4)
    portfolio.cash = 1
    assert req.to_dict() == before
    assert AIRequest.from_dict(before) == req


def test_integer_prices_are_supported_without_payload_replacement():
    snapshot, _, _, _ = baseline()
    snapshot = replace(snapshot, candidates=tuple(replace(c, signal_price=100) for c in snapshot.candidates))
    plan = replay_decision_snapshot(snapshot)
    req = build_ai_request(snapshot, plan, request_id="r", prompt_version="p", requested_at=NOW)
    assert req.snapshot_json == canonical(snapshot.to_dict())
    assert req.plan_json == canonical(plan.to_dict())


@pytest.mark.parametrize("field", ["snapshot_json", "plan_json"])
def test_nested_versions_and_nonfinite_json_rejected(field):
    req = request()
    data = json.loads(getattr(req, field))
    target = data["candidates"][0] if field == "snapshot_json" else data["decisions"][0]["record"]
    target["schema_version"] = True
    with pytest.raises(ValueError):
        repackage(req, field, data)
    data = json.loads(getattr(req, field))
    data["extra"] = float("nan")
    encoded = json.dumps(data, sort_keys=True, separators=(",", ":"))
    digest_name = "snapshot_fingerprint" if field == "snapshot_json" else "plan_fingerprint"
    with pytest.raises(ValueError):
        replace(req, **{field: encoded, digest_name: hashlib.sha256(encoded.encode()).hexdigest()})


@pytest.mark.parametrize("entrypoint", ["constructor", "from_dict", "factory"])
def test_boolean_metadata_cannot_impersonate_numeric_baseline(entrypoint):
    req = request()
    data = json.loads(req.plan_json)
    data["decisions"][0]["candidate"]["metadata"]["nested"]["values"][0] = True
    encoded = canonical(data)
    with pytest.raises(ValueError):
        if entrypoint == "constructor":
            repackage(req, "plan_json", data)
        elif entrypoint == "from_dict":
            AIRequest.from_dict(req.to_dict() | {
                "plan_json": encoded,
                "plan_fingerprint": hashlib.sha256(encoded.encode()).hexdigest(),
            })
        else:
            snapshot, _, _, _ = baseline()
            from trade_tool.decision.models import DecisionPlan
            build_ai_request(snapshot, DecisionPlan.from_dict(data), request_id="r",
                             prompt_version="p", requested_at=NOW)


@pytest.mark.parametrize("kwargs", [
    {"input_tokens": True}, {"output_tokens": -1}, {"cache_tokens": 1.5},
    {"input_tokens": 1, "cache_tokens": 2}, {"cost": float("nan"), "currency": "USD"},
    {"cost": float("inf"), "currency": "USD"}, {"cost": True, "currency": "USD"},
    {"cost": -1, "currency": "USD"}, {"cost": 1}, {"currency": " "},
])
def test_invalid_usage(kwargs):
    with pytest.raises((TypeError, ValueError)):
        AIUsage(**kwargs)


@pytest.mark.parametrize("kwargs", [
    {"summary": " "}, {"summary": "a" * 2001}, {"reason_codes": ("",)},
    {"reason_codes": ("x" * 65,)}, {"reason_codes": ("r",) * 21},
    {"reason_codes": ["r"]}, {"status": "OBSERVED"},
])
def test_invalid_observation(kwargs):
    defaults = dict(status=ObservationStatus.OBSERVED, summary="s", reason_codes=())
    with pytest.raises((TypeError, ValueError)):
        AIObservation(**(defaults | kwargs))
