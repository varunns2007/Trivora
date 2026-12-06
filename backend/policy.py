"""Independent deterministic safety policy engine (Developer 3).

Governs every primary and fallback recovery action regardless of whether it came
from L1 memory, L2 similarity, a local specialist, Gemini, or fallback rules.
"""

from __future__ import annotations

import asyncio
import os
import time
from dataclasses import dataclass
from typing import Optional

from backend.schemas import ALLOWED_SERVICES, ActionSpec, ActionType, Incident
from infra.adapter import ALLOWED_IMAGE_TAGS


@dataclass
class PolicyDecision:
    allowed: bool
    requires_approval: bool
    reason: str


class SafetyPolicy:
    """Enforces allowlists, cooldowns, retry limits, approval rules, and execution locks."""

    def __init__(
        self,
        max_attempts_per_incident: int = 2,
        cooldown_seconds: Optional[float] = None,
        approval_ttl_seconds: Optional[int] = None,
        allow_scale: bool = False,
    ) -> None:
        self.max_attempts_per_incident = max_attempts_per_incident
        self.cooldown_seconds = (
            cooldown_seconds
            if cooldown_seconds is not None
            else float(os.getenv("COOLDOWN_SECONDS", "30"))
        )
        self.approval_ttl_seconds = (
            approval_ttl_seconds
            if approval_ttl_seconds is not None
            else int(os.getenv("APPROVAL_TTL_SECONDS", "120"))
        )
        self.allow_scale = allow_scale
        self._last_action_ts: dict[str, float] = {}
        self._service_locks: dict[str, asyncio.Lock] = {
            svc: asyncio.Lock() for svc in ALLOWED_SERVICES
        }

    def lock_for(self, service: str) -> asyncio.Lock:
        if service not in self._service_locks:
            self._service_locks[service] = asyncio.Lock()
        return self._service_locks[service]

    def record_execution(self, service: str) -> None:
        self._last_action_ts[service] = time.monotonic()

    def cooldown_remaining(self, service: str) -> float:
        """Return remaining per-service cooldown seconds (0.0 if ready)."""
        last_ts = self._last_action_ts.get(service)
        if last_ts is None:
            return 0.0
        return round(max(0.0, self.cooldown_seconds - (time.monotonic() - last_ts)), 1)

    def all_cooldowns(self) -> dict[str, float]:
        """Return remaining cooldown seconds for every allowlisted service."""
        return {svc: self.cooldown_remaining(svc) for svc in ALLOWED_SERVICES}

    @staticmethod
    def action_signature(action: ActionSpec) -> str:
        return f"{action.type.value}:{action.service}:{action.target_version or ''}"

    def evaluate(
        self,
        incident: Incident,
        action: ActionSpec,
        prior_attempts: list[ActionSpec],
        *,
        is_fallback: bool = False,
    ) -> PolicyDecision:
        if action.service not in ALLOWED_SERVICES:
            return PolicyDecision(
                allowed=False,
                requires_approval=False,
                reason=f"Service '{action.service}' is not in fixed allowlist {ALLOWED_SERVICES}",
            )

        if action.type == ActionType.SCALE and not self.allow_scale:
            return PolicyDecision(
                allowed=False,
                requires_approval=False,
                reason="Scale action is disabled in P0 without real replicas",
            )

        if action.type not in {ActionType.RESTART, ActionType.ROLLBACK, ActionType.SCALE}:
            return PolicyDecision(
                allowed=False,
                requires_approval=False,
                reason=f"Action '{action.type}' is not allowlisted",
            )

        if len(prior_attempts) >= self.max_attempts_per_incident:
            return PolicyDecision(
                allowed=False,
                requires_approval=False,
                reason=f"Retry limit reached ({self.max_attempts_per_incident} attempts per incident)",
            )

        # No repeated identical action within one incident
        sig = self.action_signature(action)
        if any(self.action_signature(prev) == sig for prev in prior_attempts):
            return PolicyDecision(
                allowed=False,
                requires_approval=False,
                reason=f"Repeated identical action '{sig}' blocked within single incident",
            )

        # Target service must match correlated incident
        valid_targets = set(incident.affected_services) | {incident.root_service}
        if action.service not in valid_targets:
            return PolicyDecision(
                allowed=False,
                requires_approval=False,
                reason=f"Target '{action.service}' is outside correlated incident services {sorted(valid_targets)}",
            )

        # Cooldown check (fallback after verified failure in same incident may proceed if policy allows)
        last_ts = self._last_action_ts.get(action.service)
        if last_ts is not None and not is_fallback:
            elapsed = time.monotonic() - last_ts
            if elapsed < self.cooldown_seconds:
                remaining = round(self.cooldown_seconds - elapsed, 1)
                return PolicyDecision(
                    allowed=False,
                    requires_approval=False,
                    reason=f"Per-service cooldown active for {action.service} ({remaining}s remaining)",
                )

        # Rollback rules: always explicit approval, known-good v1, different from current version
        if action.type == ActionType.ROLLBACK:
            tags = ALLOWED_IMAGE_TAGS.get(action.service, {})
            if action.target_version not in tags or action.target_version != "v1":
                return PolicyDecision(
                    allowed=False,
                    requires_approval=True,
                    reason=f"Rollback target '{action.target_version}' must be known-good v1",
                )
            if action.target_version == incident.version:
                return PolicyDecision(
                    allowed=False,
                    requires_approval=True,
                    reason=f"Rollback target '{action.target_version}' equals current version",
                )
            return PolicyDecision(
                allowed=True,
                requires_approval=True,
                reason="Rollback allowed with mandatory explicit human approval",
            )

        # Auto-approved restart for allowlisted service with matching evidence
        if not incident.evidence:
            return PolicyDecision(
                allowed=False,
                requires_approval=False,
                reason="Cannot authorize restart without observed evidence",
            )

        return PolicyDecision(
            allowed=True,
            requires_approval=False,
            reason=f"Auto-authorized {action.type.value} on allowlisted service {action.service}",
        )
