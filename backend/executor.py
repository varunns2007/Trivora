"""Restricted recovery executor invoking InfraAdapter under per-service locks (Developer 3)."""

from __future__ import annotations

from typing import Any

from backend.policy import SafetyPolicy
from backend.schemas import ActionSpec
from infra.adapter import InfraAdapter


class RecoveryExecutor:
    """Executes policy-approved recovery actions through InfraAdapter."""

    def __init__(self, adapter: InfraAdapter, policy: SafetyPolicy) -> None:
        self.adapter = adapter
        self.policy = policy

    async def execute(self, action: ActionSpec, attempt_id: str) -> dict[str, Any]:
        lock = self.policy.lock_for(action.service)
        async with lock:
            result = await self.adapter.execute(action.model_dump(mode="json"), attempt_id)
            self.policy.record_execution(action.service)
            return result
