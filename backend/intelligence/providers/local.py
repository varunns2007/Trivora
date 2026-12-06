"""Local specialist intelligence provider (outage + release rules)."""

from __future__ import annotations

from typing import Any, Optional

from backend.intelligence.interfaces import IntelligenceProvider, ModelInstrumentation
from backend.intelligence.specialists.release_analyzer import ReleaseAnalyzerSpecialist
from backend.schemas import ActionSpec, ActionType, Incident, Plan, PlanSource


class LocalSpecialistProvider(IntelligenceProvider):
    """Applies deterministic local specialist rules before escalating to external LLM."""

    def __init__(self, release_analyzer: Optional[ReleaseAnalyzerSpecialist] = None) -> None:
        self.release_analyzer = release_analyzer or ReleaseAnalyzerSpecialist()
        self.info = ModelInstrumentation(
            model_id="local_specialist_provider",
            display_name="Local Specialist Provider",
            category="Deterministic outage & release remediation",
            kind="deterministic",
            provider="local",
            version="1.0.0",
            input_schema="Incident",
            output_schema="Optional[Plan]",
            timeout_seconds=0.5,
            evidence_requirements=["symptom", "version", "evidence"],
            available=True,
            ready=True,
        )

    def is_available(self) -> bool:
        return True

    def capabilities(self) -> dict[str, Any]:
        return {
            "provider": "local_specialist",
            "handles": ["bad_deployment", "service_down", "latency_spike"],
        }

    async def diagnose(self, incident: Incident, context: dict[str, Any]) -> Optional[Plan]:
        # 1. Faulty release correlation (e.g., orders v2 checkout regression)
        rel = self.release_analyzer.analyze(incident)
        if rel.get("matched") and rel.get("plan") is not None:
            return rel["plan"]

        evidence_ids = [ev.id for ev in incident.evidence]
        suppressed: set[str] = set(context.get("suppressed_actions") or [])

        # 2. Clear container outage -> start/restart stopped service regardless of stale negative history
        if incident.symptom == "service_down":
            return Plan(
                incident_id=incident.id,
                root_cause=f"Service {incident.root_service} health probes failed (container stopped or unresponsive)",
                evidence_ids=evidence_ids,
                source=PlanSource.SPECIALIST,
                action=ActionSpec(
                    type=ActionType.RESTART,
                    service=incident.root_service,
                    target_version=None,
                ),
                fallback=None,
            )

        # 3. Latency spike on v1 without ambiguous error code -> restart clears transient fault
        if incident.symptom == "latency_spike" and incident.version == "v1" and "restart" not in suppressed:
            return Plan(
                incident_id=incident.id,
                root_cause=f"Sustained latency spike detected on {incident.root_service}",
                evidence_ids=evidence_ids,
                source=PlanSource.SPECIALIST,
                action=ActionSpec(
                    type=ActionType.RESTART,
                    service=incident.root_service,
                    target_version=None,
                ),
                fallback=None,
            )

        return None

    async def recommend(self, incident: Incident, candidates: list[dict[str, Any]]) -> Optional[dict[str, Any]]:
        return candidates[0] if candidates else None
