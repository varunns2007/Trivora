"""Adaption AI Labs provider integrating AdaptionClientWrapper and AdaptionKnowledgeStore."""

from __future__ import annotations

from typing import Any, Optional

from backend.intelligence.adaption.client import AdaptionClientWrapper
from backend.intelligence.adaption.knowledge_store import AdaptionKnowledgeStore
from backend.intelligence.interfaces import IntelligenceProvider, ModelInstrumentation
from backend.schemas import Incident, Plan


class AdaptionProvider(IntelligenceProvider):
    """Adaptive Data knowledge preparation, evaluation & retrieval provider."""

    def __init__(
        self,
        client: Optional[AdaptionClientWrapper] = None,
        store: Optional[AdaptionKnowledgeStore] = None,
    ) -> None:
        self.client = client or AdaptionClientWrapper()
        self.store = store or AdaptionKnowledgeStore()
        self.info = ModelInstrumentation(
            model_id="adaption_ai_labs",
            display_name="Adaption AI Labs (Adaptive Data)",
            category="Adaptive diagnostic knowledge preparation & retrieval",
            kind="future_adapter",
            provider="adaption_ai_labs",
            version="0.20.0",
            input_schema="RCAEval training records & L3 sanitized feedback",
            output_schema="Advisory diagnostic knowledge entries (JSONL)",
            timeout_seconds=10.0,
            evidence_requirements=["ADAPTION_ENABLED=true", "ADAPTION_API_KEY"],
            available=self.is_available(),
            ready=self.store.status_summary()["approved_entries"] > 0,
            readiness_detail=self._readiness_text(),
        )

    def _readiness_text(self) -> str:
        summary = self.store.status_summary()
        entries = summary["approved_entries"]
        if not self.client.enabled:
            return f"Disabled (ADAPTION_ENABLED=false); {entries} local reviewed records"
        if not self.client.api_key:
            return f"Awaiting ADAPTION_API_KEY; {entries} local reviewed records"
        return f"Connected ({entries} approved knowledge entries)"

    def is_available(self) -> bool:
        return self.client.is_configured()

    def capabilities(self) -> dict[str, Any]:
        return {
            "provider": "adaption_ai_labs",
            "sdk_version": "0.20.0",
            "enabled": self.client.enabled,
            "configured": self.is_available(),
            "roles": [
                "dataset_deduplication",
                "prompt_rephrasing",
                "controlled_augmentation",
                "preference_preparation",
                "knowledge_evaluation",
                "l3_feedback_export",
            ],
            "advisory_only": True,
        }

    async def diagnose(self, incident: Incident, context: dict[str, Any]) -> Optional[Plan]:
        # Adaption enhances advisory diagnostic knowledge for Gemini;
        # it does not introduce a third trained inference model or bypass policy.
        return None

    async def recommend(self, incident: Incident, candidates: list[dict[str, Any]]) -> Optional[dict[str, Any]]:
        return candidates[0] if candidates else None

    def snapshot(self) -> dict[str, Any]:
        self.info.available = self.is_available()
        self.info.readiness_detail = self._readiness_text()
        return {
            "connection": self.client.check_connection(),
            "store": self.store.status_summary(),
            "max_rows": self.client.max_rows,
        }
