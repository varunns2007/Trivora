"""Central ModelRegistry tracking specialists (Models A-F) and intelligence providers (Model G / Adaption)."""

from __future__ import annotations

from collections import deque
from typing import Any, Optional

from backend.intelligence.interfaces import BaseSpecialist, IntelligenceProvider, ModelInstrumentation
from backend.schemas import RoutingDecisionMetadata


class ModelRegistry:
    """Registry of independent specialist models, providers, and recent routing decisions."""

    def __init__(self, max_decisions: int = 100) -> None:
        self._specialists: dict[str, BaseSpecialist] = {}
        self._providers: dict[str, tuple[IntelligenceProvider, ModelInstrumentation]] = {}
        self._recent_decisions: deque[dict[str, Any]] = deque(maxlen=max_decisions)

    def register_specialist(self, specialist: BaseSpecialist) -> None:
        self._specialists[specialist.info.model_id] = specialist

    def register_provider(
        self, provider_id: str, provider: IntelligenceProvider, info: ModelInstrumentation
    ) -> None:
        info.available = provider.is_available()
        self._providers[provider_id] = (provider, info)

    def get_specialist(self, model_id: str) -> Optional[BaseSpecialist]:
        return self._specialists.get(model_id)

    def get_provider(self, provider_id: str) -> Optional[tuple[IntelligenceProvider, ModelInstrumentation]]:
        entry = self._providers.get(provider_id)
        if entry is not None:
            provider, info = entry
            refresh = getattr(provider, "refresh_status", None)
            if callable(refresh):
                refresh()
            info.available = provider.is_available()
        return entry

    def record_decision(self, incident_id: str, decision: RoutingDecisionMetadata) -> None:
        self._recent_decisions.appendleft(
            {
                "incident_id": incident_id,
                **decision.model_dump(mode="json"),
            }
        )

    def snapshot(self) -> dict[str, Any]:
        models: list[dict[str, Any]] = []
        for spec in self._specialists.values():
            models.append(spec.info.to_dict())
        for provider, info in self._providers.values():
            refresh = getattr(provider, "refresh_status", None)
            if callable(refresh):
                refresh()
            info.available = provider.is_available()
            models.append(info.to_dict())
        return {
            "models": models,
            "recent_decisions": list(self._recent_decisions),
        }
