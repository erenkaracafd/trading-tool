"""Immutable versioned envelopes around authoritative deterministic replay data."""

from dataclasses import dataclass, fields
from datetime import datetime, timedelta
from enum import Enum
import hashlib
import json
import math
from typing import Any, Mapping

from trade_tool.decision.audit import validate_planned_plan_for_audit
from trade_tool.decision.models import (
    DecisionPlan, DecisionReplaySnapshot, replay_decision_snapshot,
)


AI_SCHEMA_VERSION = 1


class AIMode(str, Enum):
    """Whether the shadow service asks its provider; ``--ai-mode`` of the command line."""

    DISABLED = "DISABLED"
    SHADOW = "SHADOW"


class ObservationStatus(str, Enum):
    OBSERVED = "OBSERVED"
    INSUFFICIENT_DATA = "INSUFFICIENT_DATA"


def _text(value: Any, name: str, maximum: int | None = None) -> None:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be a nonblank string")
    if maximum is not None and len(value) > maximum:
        raise ValueError(f"{name} exceeds {maximum} characters")


def _version(value: Any) -> None:
    if type(value) is not int or value != AI_SCHEMA_VERSION:
        raise ValueError("Unsupported AI schema_version")


def _utc(value: Any, name: str) -> datetime:
    if not isinstance(value, datetime) or value.utcoffset() != timedelta(0):
        raise ValueError(f"{name} must be an aware UTC datetime")
    return value


def _parse_utc(value: Any, name: str) -> datetime:
    _text(value, name)
    return _utc(datetime.fromisoformat(value), name)


def _keys(data: Any, model: type) -> dict[str, Any]:
    if not isinstance(data, Mapping):
        raise TypeError(f"{model.__name__} requires a mapping")
    if set(data) != {f.name for f in fields(model)}:
        raise ValueError(f"{model.__name__} has missing or unexpected keys")
    return dict(data)


def _json_values(value: Any) -> None:
    """Reject coercive JSON encodings, including non-string mapping keys."""
    if value is None or type(value) in (str, bool, int):
        return
    if type(value) is float:
        if not math.isfinite(value):
            raise ValueError("JSON numbers must be finite")
        return
    if type(value) is list:
        for item in value:
            _json_values(item)
        return
    if type(value) is dict:
        for key, item in value.items():
            if type(key) is not str:
                raise TypeError("JSON object keys must be strings")
            _json_values(item)
        return
    raise TypeError("Unsupported JSON value")


def _canonical(value: Any) -> str:
    _json_values(value)
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _digest(payload: str) -> str:
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _fingerprint(value: Any) -> None:
    if not isinstance(value, str) or len(value) != 64 or any(c not in "0123456789abcdef" for c in value):
        raise ValueError("Fingerprint must be a lowercase SHA-256 digest")


def _same_structure(original: Any, restored: Any) -> bool:
    # Existing model readers normalize valid integer numerics to floats. Permit
    # numeric equality, but never bool/int equality or dropped/defaulted keys.
    if type(original) is dict and type(restored) is dict:
        return original.keys() == restored.keys() and all(
            _same_structure(original[k], restored[k]) for k in original
        )
    if type(original) is list and type(restored) is list:
        return len(original) == len(restored) and all(
            _same_structure(a, b) for a, b in zip(original, restored)
        )
    if type(original) in (int, float) and type(restored) in (int, float):
        return original == restored
    return type(original) is type(restored) and original == restored


def _payload(payload: Any, fingerprint: Any, model: type) -> Any:
    _text(payload, "payload")
    _fingerprint(fingerprint)
    raw = json.loads(payload)
    if _canonical(raw) != payload or _digest(payload) != fingerprint:
        raise ValueError("Payload is not canonical or fingerprint does not match")
    restored = model.from_dict(raw)
    if not _same_structure(raw, restored.to_dict()):
        raise ValueError("Payload differs from the complete existing model schema")
    return restored


@dataclass(frozen=True)
class AIRequest:
    request_id: str
    cycle_id: str
    prompt_version: str
    requested_at: datetime
    snapshot_json: str
    plan_json: str
    snapshot_fingerprint: str
    plan_fingerprint: str
    schema_version: int = AI_SCHEMA_VERSION

    def __post_init__(self) -> None:
        _version(self.schema_version)
        for name in ("request_id", "cycle_id", "prompt_version"):
            _text(getattr(self, name), name)
        _utc(self.requested_at, "requested_at")
        snapshot = _payload(self.snapshot_json, self.snapshot_fingerprint, DecisionReplaySnapshot)
        plan = _payload(self.plan_json, self.plan_fingerprint, DecisionPlan)
        if snapshot.cycle_id != self.cycle_id or plan.cycle_id != self.cycle_id:
            raise ValueError("Baseline cycle IDs must match request cycle_id")
        if _parse_utc(snapshot.timestamp, "snapshot timestamp") != _parse_utc(plan.timestamp, "plan timestamp"):
            raise ValueError("Baseline timestamps must match")
        validate_planned_plan_for_audit(plan)
        if not _same_structure(replay_decision_snapshot(snapshot).to_dict(), plan.to_dict()):
            raise ValueError("Snapshot replay does not reproduce planned plan")

    def to_dict(self) -> dict[str, Any]:
        data = {f.name: getattr(self, f.name) for f in fields(self)}
        data["requested_at"] = self.requested_at.isoformat()
        return data

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "AIRequest":
        values = _keys(data, cls)
        values["requested_at"] = _parse_utc(values["requested_at"], "requested_at")
        return cls(**values)


def build_ai_request(snapshot: DecisionReplaySnapshot, plan: DecisionPlan, *,
                     request_id: str, prompt_version: str, requested_at: datetime) -> AIRequest:
    """Detach and verify existing baseline values without changing the supplied plan."""
    if not isinstance(snapshot, DecisionReplaySnapshot) or not isinstance(plan, DecisionPlan):
        raise TypeError("Expected DecisionReplaySnapshot and DecisionPlan")
    snapshot_json = _canonical(snapshot.to_dict())
    plan_json = _canonical(plan.to_dict())
    return AIRequest(request_id, snapshot.cycle_id, prompt_version, requested_at,
                     snapshot_json, plan_json, _digest(snapshot_json), _digest(plan_json))


@dataclass(frozen=True)
class AIObservation:
    status: ObservationStatus
    summary: str
    reason_codes: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not isinstance(self.status, ObservationStatus):
            raise TypeError("status must be ObservationStatus")
        _text(self.summary, "summary", 2000)
        if type(self.reason_codes) is not tuple or len(self.reason_codes) > 20:
            raise ValueError("reason_codes must be a tuple of at most 20 codes")
        for code in self.reason_codes:
            _text(code, "reason code", 64)

    def to_dict(self) -> dict[str, Any]:
        return dict(status=self.status.value, summary=self.summary, reason_codes=list(self.reason_codes))

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "AIObservation":
        values = _keys(data, cls)
        if type(values["reason_codes"]) is not list:
            raise ValueError("Serialized reason_codes must be a list")
        values["reason_codes"] = tuple(values["reason_codes"])
        values["status"] = ObservationStatus(values["status"])
        return cls(**values)


@dataclass(frozen=True)
class AIUsage:
    input_tokens: int | None = None
    output_tokens: int | None = None
    cache_tokens: int | None = None
    cost: float | int | None = None
    currency: str | None = None

    def __post_init__(self) -> None:
        for name in ("input_tokens", "output_tokens", "cache_tokens"):
            value = getattr(self, name)
            if value is not None and (type(value) is not int or value < 0):
                raise ValueError(f"{name} must be a non-negative integer or None")
        if self.cache_tokens is not None and self.input_tokens is not None and self.cache_tokens > self.input_tokens:
            raise ValueError("cache_tokens exceeds input_tokens")
        if self.cost is not None:
            if type(self.cost) not in (int, float) or not math.isfinite(self.cost) or self.cost < 0:
                raise ValueError("cost must be finite and non-negative")
            _text(self.currency, "currency")
        if self.currency is not None:
            _text(self.currency, "currency")

    def to_dict(self) -> dict[str, Any]:
        return {f.name: getattr(self, f.name) for f in fields(self)}

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "AIUsage":
        return cls(**_keys(data, cls))


@dataclass(frozen=True)
class AIResponse:
    request_id: str
    cycle_id: str
    snapshot_fingerprint: str
    plan_fingerprint: str
    provider_id: str
    model_id: str
    model_version: str
    prompt_version: str
    received_at: datetime
    observation: AIObservation
    usage: AIUsage | None = None
    schema_version: int = AI_SCHEMA_VERSION

    def __post_init__(self) -> None:
        _version(self.schema_version)
        for name in ("request_id", "cycle_id", "provider_id", "model_id", "model_version", "prompt_version"):
            _text(getattr(self, name), name)
        _fingerprint(self.snapshot_fingerprint)
        _fingerprint(self.plan_fingerprint)
        _utc(self.received_at, "received_at")
        if not isinstance(self.observation, AIObservation):
            raise TypeError("observation must be AIObservation")
        if self.usage is not None and not isinstance(self.usage, AIUsage):
            raise TypeError("usage must be AIUsage or None")

    def to_dict(self) -> dict[str, Any]:
        data = {f.name: getattr(self, f.name) for f in fields(self)}
        data["received_at"] = self.received_at.isoformat()
        data["observation"] = self.observation.to_dict()
        data["usage"] = self.usage.to_dict() if self.usage is not None else None
        return data

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "AIResponse":
        values = _keys(data, cls)
        values["received_at"] = _parse_utc(values["received_at"], "received_at")
        values["observation"] = AIObservation.from_dict(values["observation"])
        if values["usage"] is not None:
            values["usage"] = AIUsage.from_dict(values["usage"])
        return cls(**values)


def validate_response_for_request(response: AIResponse, request: AIRequest) -> None:
    """Validate linkage explicitly before a caller treats an observation as accepted."""
    if not isinstance(response, AIResponse) or not isinstance(request, AIRequest):
        raise TypeError("Expected AIResponse and AIRequest")
    # Revalidate even instances altered through low-level object manipulation.
    AIRequest.from_dict(request.to_dict())
    AIResponse.from_dict(response.to_dict())
    for name in ("request_id", "cycle_id", "snapshot_fingerprint", "plan_fingerprint",
                 "prompt_version", "schema_version"):
        if getattr(response, name) != getattr(request, name):
            raise ValueError(f"Response {name} does not match request")
    if response.received_at < request.requested_at:
        raise ValueError("Response precedes request")
