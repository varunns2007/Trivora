"""Future Adaption AI provider extension interface (disabled by default via ADAPTION_ENABLED=false).

Prepared as an integration hook without fabricating SDK behavior or credentials.
"""

from __future__ import annotations

import os
from typing import Any, Optional

from backend.intelligence.interfaces import IntelligenceProvider, ModelInstrumentation
from backend.schemas import Incident, Plan


class AdaptionProvider(IntelligenceProvider):
    """Extension stub for future Adaption AI integration.

    Remains inactive unless ADAPTION_ENABLED=true and verified credentials/endpoints are supplied.
    """

    def __init__(self, enabled: Optional[bool] = None) -> None:
        env_flag = os.getenv("ADAPTION_ENABLED", "false").strip().lower() == "true"
        self.enabled = enabled if enabled is not None else env_flag
        self.info = ModelInstrumentation(
            model_id="adaption_ai_future",
            display_name="Adaption AI Provider (Extension Interface)",
            category="Adaptive selection & contextual diagnosis (future)",
            kind="future_adapter",
            provider="adaption_ai",
            version="interface-v1",
            input_schema="Incident + context",
            output_schema="Optional[Plan]",
            timeout_seconds=6.0,
            evidence_requirements=["ADAPTION_ENABLED=true", "verified_credentials"],
            available=False,
            ready=False,
            readiness_detail="Disabled (ADAPTION_ENABLED=false; future extension interface)",
        )

    def is_available(self) -> bool:
        # Never claim availability without explicit enablement and verified configuration
        return False

    def capabilities(self) -> dict[str, Any]:
        return {
            "provider": "adaption_ai",
            "enabled": self.enabled,
            "intended_roles": [
                "adaptive_model_selection",
                "contextual_diagnosis",
                "recovery_candidate_ranking",
                "operational_feedback_analysis",
            ],
            "implemented_live": False,
        }

    async def diagnose(self, incident: Incident, context: dict[str, Any]) -> Optional[Plan]:
        return None

    async def recommend(self, incident: Incident, candidates: list[dict[str, Any]]) -> Optional[dict[str, Any]]:
        return None
