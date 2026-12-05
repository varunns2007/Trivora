"""Base abstractions for specialist AI models and external intelligence providers."""

from __future__ import annotations

import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Optional

from backend.schemas import Incident, Plan, utc_now_iso


@dataclass
class ModelInstrumentation:
    model_id: str
    display_name: str
    category: str
    kind: str  # "deterministic" | "trained_ml" | "similarity" | "llm" | "future_adapter"
    provider: str
    version: str
    input_schema: str
    output_schema: str
    timeout_seconds: float
    evidence_requirements: list[str]
    available: bool = True
    ready: bool = True
    readiness_detail: str = "Ready"
    invocation_count: int = 0
    total_latency_ms: float = 0.0
    last_latency_ms: Optional[float] = None
    last_executed_at: Optional[str] = None
    last_error: Optional[str] = None
    metadata: dict[str, Any] = field(default_factory=dict)

    def record_execution(self, duration_ms: float, error: Optional[str] = None) -> None:
        self.invocation_count += 1
        self.total_latency_ms += duration_ms
        self.last_latency_ms = round(duration_ms, 2)
        self.last_executed_at = utc_now_iso()
        self.last_error = error

    def to_dict(self) -> dict[str, Any]:
        avg = (
            round(self.total_latency_ms / self.invocation_count, 2)
            if self.invocation_count > 0
            else None
        )
        return {
            "model_id": self.model_id,
            "display_name": self.display_name,
            "category": self.category,
            "kind": self.kind,
            "provider": self.provider,
            "version": self.version,
            "input_schema": self.input_schema,
            "output_schema": self.output_schema,
            "timeout_seconds": self.timeout_seconds,
            "evidence_requirements": self.evidence_requirements,
            "available": self.available,
            "ready": self.ready,
            "readiness_detail": self.readiness_detail,
            "invocation_count": self.invocation_count,
            "avg_latency_ms": avg,
            "last_latency_ms": self.last_latency_ms,
            "last_executed_at": self.last_executed_at,
            "last_error": self.last_error,
            "metadata": self.metadata,
        }


class BaseSpecialist(ABC):
    """Interface implemented by specialist models A-F."""

    info: ModelInstrumentation

    @abstractmethod
    def analyze(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
        """Run specialist inference and return structured output."""

    def timed_call(self, fn: Any, *args: Any, **kwargs: Any) -> Any:
        started = time.perf_counter()
        try:
            res = fn(*args, **kwargs)
            self.info.record_execution((time.perf_counter() - started) * 1000.0)
            return res
        except Exception as exc:
            self.info.record_execution((time.perf_counter() - started) * 1000.0, error=str(exc))
            raise


class IntelligenceProvider(ABC):
    """Provider interface prepared for Gemini, Local Specialists, Fallback, and future Adaption AI."""

    @abstractmethod
    def is_available(self) -> bool:
        """Whether the provider is currently configured and reachable."""

    @abstractmethod
    def capabilities(self) -> dict[str, Any]:
        """Declare supported intelligence capabilities without fabricating unverified features."""

    @abstractmethod
    async def diagnose(self, incident: Incident, context: dict[str, Any]) -> Optional[Plan]:
        """Produce a candidate Plan or None for the given incident and sanitized context."""

    @abstractmethod
    async def recommend(self, incident: Incident, candidates: list[dict[str, Any]]) -> Optional[dict[str, Any]]:
        """Rank or select among candidate historical recoveries."""
