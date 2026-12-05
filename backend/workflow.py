"""Central recovery state machine & closed-loop Verify-or-Pivot workflow (Developer 3).

Only this module transitions IncidentState, persisting every transition and attempt
before returning or broadcasting.
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from backend.db import OperationalDB
from backend.executor import RecoveryExecutor
from backend.memory import HierarchicalMemory
from backend.policy import SafetyPolicy
from backend.router import ModelRouter
from backend.schemas import (
    ALLOWED_STATE_TRANSITIONS,
    ActionSpec,
    ApprovalStatus,
    AttemptRecord,
    AttemptStatus,
    Incident,
    IncidentState,
    Plan,
    PlanSource,
    RoutingDecisionMetadata,
    utc_now_iso,
)
from backend.verifier import IndependentVerifier


class ApprovalConflictError(Exception):
    """Raised when an approval request is stale, expired, or invalid for current state (HTTP 409)."""


class IncidentNotFoundError(Exception):
    """Raised when an incident ID does not exist (HTTP 404)."""


class RecoveryWorkflow:
    """Orchestrates Monitor -> Remember -> Diagnose -> Authorize -> Recover -> Verify -> Learn."""

    def __init__(
        self,
        db: OperationalDB,
        memory: HierarchicalMemory,
        router: ModelRouter,
        policy: SafetyPolicy,
        executor: RecoveryExecutor,
        verifier: IndependentVerifier,
        benchmark_mode: str = "memory_adaptive",
    ) -> None:
        self.db = db
        self.memory = memory
        self.router = router
        self.policy = policy
        self.executor = executor
        self.verifier = verifier
        self.benchmark_mode = benchmark_mode
        self._incident_locks: dict[str, asyncio.Lock] = {}

    def _lock_for_incident(self, incident_id: str) -> asyncio.Lock:
        if incident_id not in self._incident_locks:
            self._incident_locks[incident_id] = asyncio.Lock()
        return self._incident_locks[incident_id]

    def _transition(self, incident: Incident, target: IncidentState, detail: Any = None) -> Incident:
        allowed = ALLOWED_STATE_TRANSITIONS.get(incident.state, frozenset())
        if target not in allowed:
            raise ValueError(f"Invalid transition {incident.state.value} -> {target.value}")
        prev = incident.state
        incident.state = target
        self.db.update_incident_state(incident.id, target)
        self.db.add_event(
            incident.id,
            "state_transition",
            {"from": prev.value, "to": target.value, "detail": detail},
        )
        return incident

    async def run(self, incident: Incident) -> IncidentState:
        """Contract C D3 run(incident) -> persisted state; pauses on AWAITING_APPROVAL."""
        lock = self._lock_for_incident(incident.id)
        async with lock:
            existing = self.db.get_incident(incident.id)
            if existing is None:
                self.db.create_incident(incident)
                self.db.add_event(
                    incident.id,
                    "incident_detected",
                    {
                        "root_service": incident.root_service,
                        "affected_services": incident.affected_services,
                        "symptom": incident.symptom,
                        "fingerprint": incident.fingerprint,
                    },
                )
            else:
                incident = existing

            if incident.state == IncidentState.DETECTED:
                self._transition(incident, IncidentState.INVESTIGATING, "Starting investigation")

            return await self._investigate_and_act(incident, prior_plan=None, is_pivot=False)

    async def _investigate_and_act(
        self,
        incident: Incident,
        *,
        prior_plan: Optional[Plan],
        is_pivot: bool,
    ) -> IncidentState:
        attempts = self.db.list_attempts(incident.id)
        prior_actions = [a.action for a in attempts]
        suppressed = self.memory.suppressed_actions(incident)
        for act in prior_actions:
            suppressed.add(act.type.value)

        plan: Optional[Plan] = None
        routing: Optional[RoutingDecisionMetadata] = None

        # On Verify-or-Pivot: check safe fallback from prior plan before re-routing
        if is_pivot and prior_plan is not None and prior_plan.fallback is not None:
            fb_action = prior_plan.fallback
            if fb_action.type.value not in suppressed:
                plan = prior_plan.model_copy(
                    update={
                        "action": fb_action,
                        "fallback": None,
                        "source": PlanSource.FALLBACK,
                        "root_cause": f"Pivot after failed attempt: {prior_plan.root_cause}",
                    }
                )
                routing = RoutingDecisionMetadata(
                    selected_model="verify_or_pivot_fallback",
                    model_version="1.0.0",
                    reason="Selected plan fallback action after failed primary verification",
                    inference_duration_ms=0.1,
                    historical_memory_used=False,
                    llm_call_avoided=True,
                    llm_used=False,
                    source_enum=PlanSource.FALLBACK,
                )

        if plan is None:
            if self.benchmark_mode == "llm_first":
                lookup = {"tier": "miss", "plan": None, "reason": "Memory disabled in llm_first mode"}
            else:
                lookup = self.memory.lookup(incident)
                self.db.add_event(
                    incident.id,
                    "memory_lookup",
                    {
                        "tier": lookup.get("tier"),
                        "reason": lookup.get("reason"),
                        "similarity_score": lookup.get("similarity_score"),
                    },
                )

            history = self.db.list_knowledge(service=incident.root_service)
            already_called_gemini = (
                is_pivot
                or self.db.has_gemini_called_for_incident(incident.id)
                or self.router.gemini.has_attempted_incident(incident.id)
            )
            plan, routing = await self.router.route(
                incident,
                lookup,
                history,
                suppressed_actions=suppressed,
                benchmark_mode=self.benchmark_mode,
                allow_gemini=not already_called_gemini,
            )

            if routing.llm_used:
                self.db.increment_counter("llm_calls", 1)

            self.db.add_event(
                incident.id,
                "intelligence_routed",
                routing.model_dump(mode="json"),
            )

        if plan is None:
            self._transition(incident, IncidentState.ESCALATED, "No safe automated plan available")
            return incident.state

        if routing is not None:
            self.db.save_incident_plan(incident.id, plan, routing)

        # Independent deterministic safety policy check
        policy_decision = self.policy.evaluate(
            incident,
            plan.action,
            prior_actions,
            is_fallback=is_pivot,
        )
        self.db.add_event(
            incident.id,
            "policy_evaluated",
            {
                "action": plan.action.model_dump(mode="json"),
                "allowed": policy_decision.allowed,
                "requires_approval": policy_decision.requires_approval,
                "reason": policy_decision.reason,
            },
        )

        if not policy_decision.allowed:
            self._transition(incident, IncidentState.ESCALATED, policy_decision.reason)
            return incident.state

        attempt_num = len(attempts) + 1
        attempt_id = str(uuid.uuid4())
        now_dt = datetime.now(timezone.utc).replace(microsecond=0)

        if policy_decision.requires_approval:
            expires_at = (
                (now_dt + timedelta(seconds=self.policy.approval_ttl_seconds))
                .isoformat()
                .replace("+00:00", "Z")
            )
            attempt = AttemptRecord(
                id=attempt_id,
                incident_id=incident.id,
                attempt_number=attempt_num,
                action=plan.action,
                source=plan.source,
                status=AttemptStatus.AWAITING_APPROVAL,
                approval=ApprovalStatus.PENDING,
                approval_expires_at=expires_at,
                started_at=now_dt.isoformat().replace("+00:00", "Z"),
                routing_metadata=routing,
            )
            self.db.create_attempt(attempt)
            self._transition(
                incident,
                IncidentState.AWAITING_APPROVAL,
                {"attempt_id": attempt_id, "action": plan.action.model_dump(mode="json")},
            )
            return incident.state

        # Auto-authorized low-risk execution
        attempt = AttemptRecord(
            id=attempt_id,
            incident_id=incident.id,
            attempt_number=attempt_num,
            action=plan.action,
            source=plan.source,
            status=AttemptStatus.EXECUTING,
            approval=ApprovalStatus.NOT_REQUIRED,
            started_at=now_dt.isoformat().replace("+00:00", "Z"),
            routing_metadata=routing,
        )
        self.db.create_attempt(attempt)
        return await self._execute_and_verify(incident, plan, attempt)

    async def _execute_and_verify(
        self,
        incident: Incident,
        plan: Plan,
        attempt: AttemptRecord,
    ) -> IncidentState:
        self._transition(
            incident,
            IncidentState.EXECUTING,
            {"attempt_id": attempt.id, "action": plan.action.model_dump(mode="json")},
        )

        exec_res = await self.executor.execute(plan.action, attempt.id)
        self.db.add_event(
            incident.id,
            "action_executed",
            {"attempt_id": attempt.id, **exec_res},
        )

        if not exec_res.get("ok"):
            self.db.update_attempt(
                attempt.id,
                status=AttemptStatus.FAILED,
                ended_at=utc_now_iso(),
                execution_detail=str(exec_res.get("detail")),
                verification={"ok": False, "reason": "Execution failed prior to verification", "samples": []},
            )
            self.memory.record_outcome(incident, plan, success=False)
            self._transition(incident, IncidentState.RECOVERY_FAILED, exec_res.get("detail"))
            return await self._handle_failure_or_pivot(incident, plan)

        self.db.update_attempt(
            attempt.id,
            status=AttemptStatus.VERIFYING,
            execution_detail=str(exec_res.get("detail")),
        )
        self._transition(incident, IncidentState.VERIFYING, {"attempt_id": attempt.id})

        verify_res = await self.verifier.verify(incident, plan.action)
        self.db.add_event(
            incident.id,
            "verification_completed",
            {"attempt_id": attempt.id, **verify_res},
        )

        if verify_res.get("ok"):
            self.db.update_attempt(
                attempt.id,
                status=AttemptStatus.SUCCEEDED,
                ended_at=utc_now_iso(),
                verification=verify_res,
            )
            self.memory.record_outcome(incident, plan, success=True)
            self._transition(incident, IncidentState.RESOLVED, verify_res.get("reason"))
            return incident.state

        # Verification failed -> record negative memory, invalidate L1, pivot or escalate
        self.db.update_attempt(
            attempt.id,
            status=AttemptStatus.FAILED,
            ended_at=utc_now_iso(),
            verification=verify_res,
        )
        self.memory.record_outcome(incident, plan, success=False)
        self._transition(incident, IncidentState.RECOVERY_FAILED, verify_res.get("reason"))
        return await self._handle_failure_or_pivot(incident, plan)

    async def _handle_failure_or_pivot(self, incident: Incident, failed_plan: Plan) -> IncidentState:
        attempts = self.db.list_attempts(incident.id)
        if len(attempts) >= self.policy.max_attempts_per_incident:
            self._transition(
                incident,
                IncidentState.ESCALATED,
                f"Exhausted max attempts ({self.policy.max_attempts_per_incident})",
            )
            return incident.state

        self._transition(incident, IncidentState.INVESTIGATING, "Pivoting to safe alternative")
        return await self._investigate_and_act(incident, prior_plan=failed_plan, is_pivot=True)

    async def approve(self, incident_id: str, attempt_id: str, decision: str) -> IncidentState:
        """Contract C D3 approve(id, attempt_id, decision) -> state or conflict."""
        lock = self._lock_for_incident(incident_id)
        async with lock:
            incident = self.db.get_incident(incident_id)
            if incident is None:
                raise IncidentNotFoundError(f"Incident {incident_id} not found")

            if incident.state != IncidentState.AWAITING_APPROVAL:
                raise ApprovalConflictError(
                    f"Incident {incident_id} is in state {incident.state.value}, not AWAITING_APPROVAL"
                )

            attempts = self.db.list_attempts(incident_id)
            target_attempt = next((a for a in attempts if a.id == attempt_id), None)
            if target_attempt is None:
                raise ApprovalConflictError(f"Attempt {attempt_id} does not belong to incident {incident_id}")

            if target_attempt.approval != ApprovalStatus.PENDING:
                raise ApprovalConflictError(
                    f"Attempt {attempt_id} already decided ({target_attempt.approval.value})"
                )

            # Check expiration (120 seconds)
            if target_attempt.approval_expires_at:
                exp = datetime.fromisoformat(
                    target_attempt.approval_expires_at.replace("Z", "+00:00")
                )
                if datetime.now(timezone.utc) > exp:
                    self.db.update_attempt(
                        attempt_id,
                        status=AttemptStatus.EXPIRED,
                        approval=ApprovalStatus.EXPIRED,
                        ended_at=utc_now_iso(),
                        execution_detail="Approval expired after TTL",
                    )
                    self._transition(incident, IncidentState.ESCALATED, "Approval expired")
                    raise ApprovalConflictError("Approval request expired")

            if decision == "deny":
                self.db.update_attempt(
                    attempt_id,
                    status=AttemptStatus.DENIED,
                    approval=ApprovalStatus.DENIED,
                    ended_at=utc_now_iso(),
                    execution_detail="Denied by operator",
                )
                self.db.add_event(
                    incident.id,
                    "approval_denied",
                    {"attempt_id": attempt_id, "action": target_attempt.action.model_dump(mode="json")},
                )
                self._transition(incident, IncidentState.ESCALATED, "Human operator denied recovery action")
                return incident.state

            if decision != "approve":
                raise ValueError(f"Invalid decision '{decision}'")

            plan, _ = self.db.get_incident_plan_and_routing(incident_id)
            if plan is None:
                raise ApprovalConflictError("Missing persisted plan for approval")

            # Bound check: plan action must match exact approved attempt action
            if (
                plan.action.type != target_attempt.action.type
                or plan.action.service != target_attempt.action.service
                or plan.action.target_version != target_attempt.action.target_version
            ):
                raise ApprovalConflictError("Plan changed since approval request; new approval required")

            self.db.update_attempt(
                attempt_id,
                status=AttemptStatus.EXECUTING,
                approval=ApprovalStatus.APPROVED,
            )
            self.db.add_event(
                incident.id,
                "approval_granted",
                {"attempt_id": attempt_id, "action": target_attempt.action.model_dump(mode="json")},
            )
            return await self._execute_and_verify(incident, plan, target_attempt)

    def expire_stale_approvals(self) -> list[str]:
        """Expire any AWAITING_APPROVAL attempts past their 120s TTL."""
        expired_ids: list[str] = []
        now = datetime.now(timezone.utc)
        for inc in self.db.list_incidents():
            if inc.state != IncidentState.AWAITING_APPROVAL:
                continue
            for att in self.db.list_attempts(inc.id):
                if att.approval == ApprovalStatus.PENDING and att.approval_expires_at:
                    exp = datetime.fromisoformat(att.approval_expires_at.replace("Z", "+00:00"))
                    if now > exp:
                        self.db.update_attempt(
                            att.id,
                            status=AttemptStatus.EXPIRED,
                            approval=ApprovalStatus.EXPIRED,
                            ended_at=utc_now_iso(),
                            execution_detail="Approval TTL expired",
                        )
                        self._transition(inc, IncidentState.ESCALATED, "Approval expired (120s TTL)")
                        expired_ids.append(inc.id)
        return expired_ids
