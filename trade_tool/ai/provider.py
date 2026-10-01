"""Provider-independent observation call contract."""

from typing import Protocol, runtime_checkable

from trade_tool.ai.schemas import AIRequest, AIResponse


@runtime_checkable
class AIProvider(Protocol):
    @property
    def provider_id(self) -> str: ...

    @property
    def model_id(self) -> str: ...

    @property
    def model_version(self) -> str: ...

    def analyze(self, request: AIRequest, *, timeout_seconds: float) -> AIResponse:
        """Return an observation; runtime deadline enforcement is deferred."""
        ...
