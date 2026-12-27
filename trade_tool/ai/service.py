"""Non-authoritative observation service around one injected ``AIProvider``.

``DISABLED`` does nothing. ``SHADOW`` asks the provider about an already built request,
checks the answer against it and returns a typed outcome. No answer reaches a decision,
a size, a stop, an order, the ledger or the decision audit. The command line runs it for
``--ai-mode shadow`` (``trade_tool.ai.loop``).
"""

from collections import deque
from dataclasses import dataclass
from datetime import datetime, timezone
from enum import Enum
import math
import time
from typing import Callable

from trade_tool.ai.provider import AIProvider
from trade_tool.ai.schemas import (
    AIMode, AIRequest, AIResponse, AIUsage, validate_response_for_request,
)


@dataclass(frozen=True)
class ShadowServiceConfig:
    mode: AIMode = AIMode.DISABLED
    timeout_seconds: float = 20.0
    max_attempts: int = 2
    max_records: int = 1000

    def __post_init__(self) -> None:
        if not isinstance(self.mode, AIMode):
            raise TypeError("mode must be AIMode")
        if (type(self.timeout_seconds) not in (int, float)
                or not math.isfinite(self.timeout_seconds) or self.timeout_seconds <= 0):
            raise ValueError("timeout_seconds must be finite and positive")
        for name in ("max_attempts", "max_records"):
            value = getattr(self, name)
            if type(value) is not int or value <= 0:
                raise ValueError(f"{name} must be a positive whole number")


class OutcomeStatus(str, Enum):
    DISABLED = "DISABLED"
    ACCEPTED = "ACCEPTED"
    PROVIDER_ERROR = "PROVIDER_ERROR"
    INVALID_RESPONSE = "INVALID_RESPONSE"
    TIMEOUT = "TIMEOUT"


@dataclass(frozen=True)
class AIAttempt:
    number: int  # 1 for the first
    started_at: datetime
    latency_seconds: float
    status: OutcomeStatus
    error_type: str | None  # the class name only: an error's text can hold a key
    usage: AIUsage | None  # what this attempt's answer reported, also when it does not count


@dataclass(frozen=True)
class AICallRecord:
    request_id: str
    cycle_id: str
    snapshot_fingerprint: str
    plan_fingerprint: str
    schema_version: int
    prompt_version: str
    provider_id: str | None
    model_id: str | None
    model_version: str | None
    requested_at: datetime
    latency_seconds: float  # all attempts together
    attempts: tuple[AIAttempt, ...]
    status: OutcomeStatus  # that of the last attempt
    usage: AIUsage | None  # what the accepted answer reported, never an estimate


@dataclass(frozen=True)
class AIOutcome:
    status: OutcomeStatus
    response: AIResponse | None  # an accepted one only
    record: AICallRecord | None  # None when disabled


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _identity(provider: AIProvider, name: str) -> str | None:
    try:
        value = getattr(provider, name)
    except Exception:
        return None  # unknown; the call goes on
    return value if isinstance(value, str) and value.strip() else None


def _reported_usage(answer: object) -> AIUsage | None:
    if not isinstance(answer, AIResponse):
        return None
    try:
        return AIResponse.from_dict(answer.to_dict()).usage
    except Exception:
        return None  # an answer that cannot be read


class AIShadowService:
    """Calls the provider and keeps a record of each call in memory, newest last.

    A failed attempt is followed at once by the next one until ``max_attempts`` is
    reached. The timeout is handed to the provider, and an answer that takes longer is
    discarded. This service does **not** interrupt a provider that hangs: a hard
    deadline belongs to the network client of that provider's adapter.
    """

    def __init__(self, config: ShadowServiceConfig, provider: AIProvider | None = None, *,
                 clock: Callable[[], datetime] = _utc_now,
                 monotonic: Callable[[], float] = time.monotonic) -> None:
        if not isinstance(config, ShadowServiceConfig):
            raise TypeError("config must be ShadowServiceConfig")
        if config.mode is AIMode.SHADOW and not isinstance(provider, AIProvider):
            raise TypeError("SHADOW needs a provider")
        self._config = config
        self._provider = provider
        self._clock = clock
        self._monotonic = monotonic
        self._records: deque[AICallRecord] = deque(maxlen=config.max_records)

    @property
    def records(self) -> tuple[AICallRecord, ...]:
        return tuple(self._records)

    def observe(self, request: AIRequest) -> AIOutcome:
        """Ask about *request*. A failure of the provider is returned, not raised."""
        if self._config.mode is AIMode.DISABLED:
            return AIOutcome(OutcomeStatus.DISABLED, None, None)
        if not isinstance(request, AIRequest):
            raise TypeError("request must be AIRequest")
        identity = {name: _identity(self._provider, name)
                    for name in ("provider_id", "model_id", "model_version")}
        attempts: list[AIAttempt] = []
        response = None
        while response is None and len(attempts) < self._config.max_attempts:
            attempt, response = self._attempt(len(attempts) + 1, request)
            attempts.append(attempt)
        record = AICallRecord(
            request_id=request.request_id, cycle_id=request.cycle_id,
            snapshot_fingerprint=request.snapshot_fingerprint,
            plan_fingerprint=request.plan_fingerprint,
            schema_version=request.schema_version, prompt_version=request.prompt_version,
            **identity, requested_at=request.requested_at,
            latency_seconds=sum(a.latency_seconds for a in attempts),
            attempts=tuple(attempts), status=attempts[-1].status,
            usage=response.usage if response is not None else None,
        )
        self._records.append(record)
        return AIOutcome(record.status, response, record)

    def _attempt(self, number: int, request: AIRequest) -> tuple[AIAttempt, AIResponse | None]:
        """One call: what happened, and the answer if it is accepted."""
        timeout = self._config.timeout_seconds
        answer = status = error_type = None
        started_at = self._clock()
        start = self._monotonic()
        try:
            answer = self._provider.analyze(request, timeout_seconds=timeout)
        except Exception as exc:  # an observation must never disturb the caller
            status = (OutcomeStatus.TIMEOUT if isinstance(exc, TimeoutError)
                      else OutcomeStatus.PROVIDER_ERROR)
            error_type = type(exc).__name__
        latency = self._monotonic() - start
        if latency > timeout:
            status = OutcomeStatus.TIMEOUT
        elif status is None:
            try:
                validate_response_for_request(answer, request)
                status = OutcomeStatus.ACCEPTED
            except Exception as exc:
                status, error_type = OutcomeStatus.INVALID_RESPONSE, type(exc).__name__
        response = answer if status is OutcomeStatus.ACCEPTED else None
        attempt = AIAttempt(number, started_at, latency, status, error_type,
                            _reported_usage(answer))
        return attempt, response
