"""Keyless deterministic offline mock; no market conclusions or side effects."""

from dataclasses import dataclass
import math
from typing import ClassVar

from trade_tool.ai.schemas import AIObservation, AIRequest, AIResponse, ObservationStatus


@dataclass(frozen=True)
class MockAIProvider:
    provider_id: ClassVar[str] = "mock"
    model_id: ClassVar[str] = "mock"
    model_version: ClassVar[str] = "mock-v1"

    def analyze(self, request: AIRequest, *, timeout_seconds: float) -> AIResponse:
        if type(timeout_seconds) not in (int, float) or not math.isfinite(timeout_seconds) or timeout_seconds <= 0:
            raise ValueError("timeout_seconds must be finite and positive")
        if not isinstance(request, AIRequest):
            raise TypeError("request must be AIRequest")
        AIRequest.from_dict(request.to_dict())
        return AIResponse(
            request_id=request.request_id, cycle_id=request.cycle_id,
            snapshot_fingerprint=request.snapshot_fingerprint,
            plan_fingerprint=request.plan_fingerprint, provider_id=self.provider_id,
            model_id=self.model_id, model_version=self.model_version,
            prompt_version=request.prompt_version, schema_version=request.schema_version,
            received_at=request.requested_at,
            observation=AIObservation(ObservationStatus.INSUFFICIENT_DATA,
                                      "Offline mock: no market analysis performed.", ("MOCK_ONLY",)),
        )
