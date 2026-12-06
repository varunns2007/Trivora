"""Central recovery state machine & closed-loop Verify-or-Pivot workflow (Developer 3).

Only this module transitions IncidentState, persisting every transition and attempt
before returning or broadcasting.
"""

from __future__ import annotations

import asyncio
import inspect
import os
import time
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
        cloud_ml: Optional[Any] = None,
        enable_post_recovery_monitor: bool = False,
        post_recovery_monitor_seconds: Optional[float] = None,
        relapse_check_interval_seconds: Optional[float] = None,
    ) -> None:
        self.db = db
        self.memory = memory
        self.router = router
        self.policy = policy
        self.executor = executor
        self.verifier = verifier
        self.benchmark_mode = benchmark_mode
        self.cloud_ml = cloud_ml
        self.enable_post_recovery_monitor = enable_post_recovery_monitor
        self.post_recovery_monitor_seconds = (
            post_recovery_monitor_seconds
            if post_recovery_monitor_seconds is not None
            else float(os.getenv("POST_RECOVERY_MONITOR_SECONDS", "35.0"))
        )
        self.relapse_check_interval_seconds = (
            relapse_check_interval_seconds
            if relapse_check_interval_seconds is not None
            else float(os.getenv("POST_RECOVERY_INTERVAL_SECONDS", "2.0"))
        )
        self._incident_locks: dict[str, asyncio.Lock] = {}
        self._monitor_tasks: set[asyncio.Task[Any]] = set()

    async def shutdown(self) -> None:
        """Cancel any active post-recovery monitoring background tasks."""
        tasks = list(self._monitor_tasks)
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self._monitor_tasks.clear()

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

    async def run(
        self,
        incident: Incident,
        *,
        detection_timing: Optional[dict[str, Any]] = None,
    ) -> IncidentState:
        """Contract C D3 run(incident) -> persisted state; pauses on AWAITING_APPROVAL."""
        lock = self._lock_for_incident(incident.id)
        async with lock:
            workflow_started = time.perf_counter()
            timing_ctx: dict[str, Any] = dict(detection_timing or {})
            timing_ctx.setdefault("workflow_started", workflow_started)
            timing_ctx.setdefault(
                "cloud_reqs_before",
                int(getattr(self.cloud_ml, "request_count", 0)) if self.cloud_ml else 0,
            )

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
                        "trigger": timing_ctx.get("trigger", "polling"),
                        "detection_ms": timing_ctx.get("detection_ms", 0.0),
                    },
                )
            else:
                incident = existing

            if incident.state == IncidentState.DETECTED:
                self._transition(incident, IncidentState.INVESTIGATING, "Starting investigation")

            return await self._investigate_and_act(
                incident,
                prior_plan=None,
                is_pivot=False,
                timing_ctx=timing_ctx,
            )

    async def _investigate_and_act(
        self,
        incident: Incident,
        *,
        prior_plan: Optional[Plan],
        is_pivot: bool,
        timing_ctx: Optional[dict[str, Any]] = None,
    ) -> IncidentState:
        tctx = timing_ctx if timing_ctx is not None else {"workflow_started": time.perf_counter()}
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
            mem_t0 = time.perf_counter()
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
            tctx["memory_lookup_ms"] = round((time.perf_counter() - mem_t0) * 1000.0, 2)

            history = self.db.list_knowledge(service=incident.root_service)
            already_called_gemini = (
                is_pivot
                or self.db.has_gemini_called_for_incident(incident.id)
                or self.router.gemini.has_attempted_incident(incident.id)
            )
            rca_t0 = time.perf_counter()
            plan, routing = await self.router.route(
                incident,
                lookup,
                history,
                suppressed_actions=suppressed,
                benchmark_mode=self.benchmark_mode,
                allow_gemini=not already_called_gemini,
            )
            tctx["rca_ms"] = round((time.perf_counter() - rca_t0) * 1000.0, 2)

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
        pol_t0 = time.perf_counter()
        policy_decision = self.policy.evaluate(
            incident,
            plan.action,
            prior_actions,
            is_fallback=is_pivot,
        )
        tctx["policy_ms"] = round((time.perf_counter() - pol_t0) * 1000.0, 2)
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
        return await self._execute_and_verify(
            incident, plan, attempt, routing=routing, timing_ctx=tctx
        )

    async def _verify_with_profile(
        self, incident: Incident, action: ActionSpec, plan_source: PlanSource
    ) -> dict[str, Any]:
        fn = self.verifier.verify
        try:
            sig = inspect.signature(fn)
            if "plan_source" in sig.parameters:
                return await fn(incident, action, plan_source=plan_source)
        except Exception:
            pass
        return await fn(incident, action)

    async def _execute_and_verify(
        self,
        incident: Incident,
        plan: Plan,
        attempt: AttemptRecord,
        *,
        routing: Optional[RoutingDecisionMetadata] = None,
        timing_ctx: Optional[dict[str, Any]] = None,
    ) -> IncidentState:
        tctx = timing_ctx if timing_ctx is not None else {"workflow_started": time.perf_counter()}
        self._transition(
            incident,
            IncidentState.EXECUTING,
            {"attempt_id": attempt.id, "action": plan.action.model_dump(mode="json")},
        )

        exec_t0 = time.perf_counter()
        exec_res = await self.executor.execute(plan.action, attempt.id)
        execution_ms = round((time.perf_counter() - exec_t0) * 1000.0, 2)
        self.db.add_event(
            incident.id,
            "action_executed",
            {"attempt_id": attempt.id, "execution_ms": execution_ms, **exec_res},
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
            return await self._handle_failure_or_pivot(incident, plan, timing_ctx=tctx)

        self.db.update_attempt(
            attempt.id,
            status=AttemptStatus.VERIFYING,
            execution_detail=str(exec_res.get("detail")),
        )
        self._transition(incident, IncidentState.VERIFYING, {"attempt_id": attempt.id})

        pre_verify_workflow_ms = round(
            (time.perf_counter() - float(tctx.get("workflow_started", time.perf_counter()))) * 1000.0,
            2,
        )
        verify_t0 = time.perf_counter()
        verify_res = await self._verify_with_profile(incident, plan.action, plan.source)
        verification_ms = round((time.perf_counter() - verify_t0) * 1000.0, 2)
        self.db.add_event(
            incident.id,
            "verification_completed",
            {"attempt_id": attempt.id, "verification_ms": verification_ms, **verify_res},
        )

        if verify_res.get("ok"):
            pers_t0 = time.perf_counter()
            self.db.update_attempt(
                attempt.id,
                status=AttemptStatus.SUCCEEDED,
                ended_at=utc_now_iso(),
                verification=verify_res,
            )
            self.memory.record_outcome(incident, plan, success=True)
            self._transition(incident, IncidentState.RESOLVED, verify_res.get("reason"))
            persistence_ms = round((time.perf_counter() - pers_t0) * 1000.0, 2)

            detection_ms = float(tctx.get("detection_ms", 0.0))
            workflow_elapsed_ms = round(
                (time.perf_counter() - float(tctx.get("workflow_started", time.perf_counter()))) * 1000.0,
                2,
            )
            total_recovery_ms = round(detection_ms + workflow_elapsed_ms, 2)
            readiness_ms = float(verify_res.get("readiness_ms") or 0.0)
            service_restoration_ms = round(detection_ms + pre_verify_workflow_ms + readiness_ms, 2)

            cloud_after = int(getattr(self.cloud_ml, "request_count", 0)) if self.cloud_ml else 0
            cloud_before = int(tctx.get("cloud_reqs_before", cloud_after))
            cloud_reqs = int(tctx.get("detection_cloud_requests", 0)) + max(0, cloud_after - cloud_before)

            rmeta = routing
            if rmeta is None:
                _, rmeta = self.db.get_incident_plan_and_routing(incident.id)

            breakdown = {
                "trigger": tctx.get("trigger", "polling"),
                "detection_ms": detection_ms,
                "dependency_correlation_ms": float(tctx.get("dependency_correlation_ms", 0.0)),
                "memory_lookup_ms": float(tctx.get("memory_lookup_ms", 0.0)),
                "rca_ms": float(tctx.get("rca_ms", rmeta.inference_duration_ms if rmeta else 0.0)),
                "policy_ms": float(tctx.get("policy_ms", 0.0)),
                "execution_ms": execution_ms,
                "readiness_ms": readiness_ms,
                "probe_window_ms": float(verify_res.get("probe_window_ms") or 0.0),
                "verification_ms": verification_ms,
                "persistence_ms": persistence_ms,
                "service_restoration_ms": service_restoration_ms,
                "total_recovery_ms": total_recovery_ms,
                "intelligence_source": (rmeta.selected_model if rmeta else plan.source.value),
                "memory_tier": rmeta.memory_tier if rmeta else None,
                "llm_calls": 1 if (rmeta and rmeta.llm_used) else 0,
                "llm_calls_avoided": 1 if (rmeta and rmeta.llm_call_avoided) else 0,
                "tokens_used": rmeta.tokens_used if rmeta else 0,
                "cloud_inference_requests": cloud_reqs,
                "verification_profile": str(verify_res.get("effective_profile") or verify_res.get("profile") or "standard"),
                "extended_verification": bool(verify_res.get("extended", False)),
                "post_recovery_status": "monitoring" if self.enable_post_recovery_monitor else "disabled",
            }
            self.db.add_event(incident.id, "recovery_latency_breakdown", breakdown)

            if self.enable_post_recovery_monitor and self.post_recovery_monitor_seconds > 0:
                task = asyncio.create_task(
                    self._monitor_post_recovery(incident, plan, total_recovery_ms),
                    name=f"post-recovery-monitor-{incident.id[:8]}",
                )
                self._monitor_tasks.add(task)
                task.add_done_callback(self._monitor_tasks.discard)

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
        return await self._handle_failure_or_pivot(incident, plan, timing_ctx=tctx)

    async def _monitor_post_recovery(
        self,
        incident: Incident,
        plan: Plan,
        initial_resolution_ms: float,
    ) -> None:
        """Observe resolved service for 30-60s to catch delayed relapse without blocking RESOLVED."""
        window_s = self.post_recovery_monitor_seconds
        interval_s = max(0.05, self.relapse_check_interval_seconds)
        self.db.add_event(
            incident.id,
            "post_recovery_monitoring",
            {
                "status": "monitoring",
                "window_seconds": window_s,
                "root_service": incident.root_service,
            },
        )
        started = time.monotonic()
        relapse_streak = 0
        last_reason = ""
        try:
            while (time.monotonic() - started) < window_s:
                remaining = window_s - (time.monotonic() - started)
                await asyncio.sleep(min(interval_s, max(0.05, remaining)))
                tel = await self.verifier._collect_fast(incident.root_service)
                if tel.get("health") != "up":
                    relapse_streak += 1
                    last_reason = f"{incident.root_service} health became '{tel.get('health')}'"
                elif (tel.get("error_rate") or 0.0) > 0.25:
                    # Verify against a fresh /work request so stale 30s error metrics never trigger false relapse
                    ok, _, err = await self.verifier.adapter.probe_work("/work")
                    if not ok:
                        relapse_streak += 1
                        last_reason = f"Live /work probe failed during post-recovery monitoring ({err})"
                    else:
                        relapse_streak = 0
                else:
                    relapse_streak = 0

                if relapse_streak >= 2:
                    elapsed_ms = round((time.monotonic() - started) * 1000.0, 2)
                    self.memory.invalidate(
                        incident.fingerprint,
                        reason=f"Post-recovery relapse: {last_reason}",
                        incident_id=incident.id,
                    )
                    self.memory.record_outcome(incident, plan, success=False)
                    self.db.add_event(
                        incident.id,
                        "post_recovery_relapse_detected",
                        {
                            "status": "relapsed",
                            "reason": last_reason,
                            "elapsed_ms": elapsed_ms,
                        },
                    )
                    return

            self.db.add_event(
                incident.id,
                "post_recovery_confirmed",
                {
                    "status": "sustained",
                    "window_seconds": window_s,
                    "sustained_confirmation_ms": round(initial_resolution_ms + window_s * 1000.0, 2),
                },
            )
        except asyncio.CancelledError:
            return
        except Exception as exc:
            self.db.add_event(
                incident.id,
                "post_recovery_monitoring_error",
                {"status": "error", "error": str(exc)},
            )

    async def _handle_failure_or_pivot(
        self,
        incident: Incident,
        failed_plan: Plan,
        *,
        timing_ctx: Optional[dict[str, Any]] = None,
    ) -> IncidentState:
        attempts = self.db.list_attempts(incident.id)
        if len(attempts) >= self.policy.max_attempts_per_incident:
            self._transition(
                incident,
                IncidentState.ESCALATED,
                f"Exhausted max attempts ({self.policy.max_attempts_per_incident})",
            )
            return incident.state

        self._transition(incident, IncidentState.INVESTIGATING, "Pivoting to safe alternative")
        return await self._investigate_and_act(
            incident, prior_plan=failed_plan, is_pivot=True, timing_ctx=timing_ctx
        )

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
