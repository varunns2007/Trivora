"""Evidence validation and AI diagnosis entrypoint (Developer 2)."""

from __future__ import annotations

from typing import Any, Optional

from backend.intelligence.providers.fallback import DeterministicFallbackProvider
from backend.intelligence.providers.gemini import GeminiProvider
from backend.intelligence.providers.local import LocalSpecialistProvider
from backend.schemas import ALLOWED_SERVICES, ActionSpec, ActionType, Incident, Plan
from infra.adapter import ALLOWED_IMAGE_TAGS


class EvidenceValidator:
    """Validates candidate plans against observed evidence, allowlists, and target rules."""

    def __init__(self, allow_scale: bool = False) -> None:
        self.allow_scale = allow_scale

    def validate(self, plan: Optional[Plan], incident: Incident) -> tuple[bool, str]:
        if plan is None:
            return False, "Plan is None"

        if plan.incident_id != incident.id:
            return False, f"Plan incident_id {plan.incident_id} != {incident.id}"

        valid_ev_ids = {ev.id for ev in incident.evidence}
        if not plan.evidence_ids:
            return False, "Plan must cite at least one observed evidence ID"

        missing = [eid for eid in plan.evidence_ids if eid not in valid_ev_ids]
        if missing:
            return False, f"Plan references unknown/invented evidence IDs: {missing}"

        ok, reason = self._validate_action(plan.action, incident)
        if not ok:
            return False, reason

        if plan.fallback is not None:
            fb_ok, fb_reason = self._validate_action(plan.fallback, incident)
            if not fb_ok:
                return False, f"Invalid fallback action: {fb_reason}"

        return True, "Validated against observed evidence and target service"

    def _validate_action(self, action: ActionSpec, incident: Incident) -> tuple[bool, str]:
        if action.service not in ALLOWED_SERVICES:
            return False, f"Service '{action.service}' not in allowlist"

        allowed_targets = set(incident.affected_services) | {incident.root_service}
        if action.service not in allowed_targets:
            return False, (
                f"Target service '{action.service}' does not match correlated incident "
                f"targets {sorted(allowed_targets)}"
            )

        if action.type == ActionType.SCALE and not self.allow_scale:
            return False, "Scale action is disabled in P0 without real replica scaling"

        if action.type == ActionType.ROLLBACK:
            tags = ALLOWED_IMAGE_TAGS.get(action.service, {})
            if action.target_version not in tags or action.target_version != "v1":
                return False, f"Rollback target_version '{action.target_version}' is not known-good v1"
            if action.target_version == incident.version:
                return False, f"Rollback target '{action.target_version}' equals current version"

        return True, "Action valid"


class AIDiagnostician:
    """Implements Contract C D2 diagnose(incident, history) with Gemini + deterministic fallback."""

    def __init__(
        self,
        gemini: Optional[GeminiProvider] = None,
        local_specialist: Optional[LocalSpecialistProvider] = None,
        fallback_provider: Optional[DeterministicFallbackProvider] = None,
        validator: Optional[EvidenceValidator] = None,
    ) -> None:
        self.gemini = gemini or GeminiProvider()
        self.local_specialist = local_specialist or LocalSpecialistProvider()
        self.fallback_provider = fallback_provider or DeterministicFallbackProvider()
        self.validator = validator or EvidenceValidator()

    async def diagnose(
        self,
        incident: Incident,
        history: Optional[list[dict[str, Any]]] = None,
        suppressed_actions: Optional[set[str]] = None,
    ) -> Optional[Plan]:
        """Run Gemini structured RCA with bounded timeout and strict evidence validation."""
        advisory_history = history or []
        ctx = {
            "history": advisory_history,
            "suppressed_actions": suppressed_actions or set(),
        }

        plan = await self.gemini.diagnose(incident, ctx)
        valid, _ = self.validator.validate(plan, incident)
        if valid and plan is not None:
            if plan.action.type.value not in (suppressed_actions or set()):
                return plan

        fallback_plan = await self.fallback_provider.diagnose(incident, ctx)
        fb_valid, _ = self.validator.validate(fallback_plan, incident)
        if fb_valid:
            return fallback_plan
        return None
