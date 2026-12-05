"""Deterministic fallback provider when Gemini is unavailable or times out."""

from __future__ import annotations

from typing import Any, Optional

from backend.intelligence.interfaces import IntelligenceProvider, ModelInstrumentation
from backend.intelligence.specialists.release_analyzer import ReleaseAnalyzerSpecialist
from backend.schemas import ActionSpec, ActionType, Incident, Plan, PlanSource


class DeterministicFallbackProvider(IntelligenceProvider):
    """Safe deterministic fallback when generative AI cannot be reached or fails validation."""

    def __init__(self, release_analyzer: Optional[ReleaseAnalyzerSpecialist] = None) -> None:
        self.release_analyzer = release_analyzer or ReleaseAnalyzerSpecialist()
        self.info = ModelInstrumentation(
            model_id="deterministic_fallback",
            display_name="Deterministic Fallback Provider",
            category="Safe outage/release fallback when LLM unavailable",
            kind="deterministic",
            provider="local_fallback",
            version="1.0.0",
            input_schema="Incident",
            output_schema="Optional[Plan]",
            timeout_seconds=0.5,
            evidence_requirements=["evidence"],
            available=True,
            ready=True,
        )

    def is_available(self) -> bool:
        return True

    def capabilities(self) -> dict[str, Any]:
        return {"provider": "deterministic_fallback", "safe_escalation": True}

    async def diagnose(self, incident: Incident, context: dict[str, Any]) -> Optional[Plan]:
        suppressed: set[str] = set(context.get("suppressed_actions") or [])
        evidence_ids = [ev.id for ev in incident.evidence]

        # Check release regression first
        rel = self.release_analyzer.analyze(incident)
        if rel.get("matched") and rel.get("plan") is not None:
            plan: Plan = rel["plan"]
            return plan.model_copy(update={"source": PlanSource.FALLBACK})

        # Sufficient deterministic evidence for restart if not already suppressed
        if (
            incident.symptom in {"service_down", "latency_spike", "error_spike"}
            and "restart" not in suppressed
        ):
            fallback_action = (
                ActionSpec(
                    type=ActionType.ROLLBACK,
                    service=incident.root_service,
                    target_version="v1",
                )
                if incident.root_service == "orders" and incident.version != "v1"
                else None
            )
            return Plan(
                incident_id=incident.id,
                root_cause=f"Deterministic fallback remediation for {incident.symptom} on {incident.root_service}",
                evidence_ids=evidence_ids,
                source=PlanSource.FALLBACK,
                action=ActionSpec(
                    type=ActionType.RESTART,
                    service=incident.root_service,
                    target_version=None,
                ),
                fallback=fallback_action,
            )

        # Otherwise return None so workflow safely escalates
        return None

    async def recommend(self, incident: Incident, candidates: list[dict[str, Any]]) -> Optional[dict[str, Any]]:
        return candidates[0] if candidates else None
