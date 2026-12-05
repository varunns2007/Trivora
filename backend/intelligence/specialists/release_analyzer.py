"""Model F — Release-aware deployment correlation specialist."""

from __future__ import annotations

from typing import Any, Optional

from backend.intelligence.interfaces import BaseSpecialist, ModelInstrumentation
from backend.schemas import ActionSpec, ActionType, Incident, Plan, PlanSource


class ReleaseAnalyzerSpecialist(BaseSpecialist):
    """Detects faulty deployments by correlating version changes and checkout error signatures."""

    KNOWN_GOOD_VERSION = "v1"

    def __init__(self) -> None:
        self.info = ModelInstrumentation(
            model_id="release_correlation",
            display_name="Model F: Release-Aware Diagnosis Specialist",
            category="Deployment regression correlation & rollback recommendation",
            kind="deterministic",
            provider="local_release_rules",
            version="1.0.0",
            input_schema="Incident",
            output_schema="Optional[Plan]",
            timeout_seconds=0.5,
            evidence_requirements=["version", "log_signatures", "symptom"],
            available=True,
            ready=True,
            readiness_detail="Release regression correlation active (v2 -> v1 rollback guard)",
        )

    def analyze(self, incident: Incident) -> dict[str, Any]:
        return self.timed_call(self._analyze_impl, incident)

    def _analyze_impl(self, incident: Incident) -> dict[str, Any]:
        sigs = set(incident.context.log_signatures)
        is_bad_release = (
            incident.root_service == "orders"
            and incident.version != self.KNOWN_GOOD_VERSION
            and ("checkout_handler_error" in sigs or incident.symptom == "error_spike")
        )
        if not is_bad_release:
            return {"matched": False, "plan": None, "reason": "No deployment regression detected"}

        evidence_ids = [ev.id for ev in incident.evidence]
        plan = Plan(
            incident_id=incident.id,
            root_cause=f"Faulty deployment {incident.root_service}:{incident.version} causing checkout errors",
            evidence_ids=evidence_ids,
            source=PlanSource.SPECIALIST,
            action=ActionSpec(
                type=ActionType.ROLLBACK,
                service=incident.root_service,
                target_version=self.KNOWN_GOOD_VERSION,
            ),
            fallback=None,
        )
        return {
            "matched": True,
            "plan": plan,
            "reason": (
                f"Correlated {incident.root_service} version={incident.version} with "
                f"signatures={sorted(sigs)}; recommending rollback to {self.KNOWN_GOOD_VERSION}"
            ),
        }
