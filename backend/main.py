"""SentinelLoop FastAPI Controller & Shared API Server (Developer 4 integration).

Single-worker in-process memory and workflow coordinator exposing Contract C HTTP APIs
and additive intelligence/memory/benchmark/demo endpoints.
"""

from __future__ import annotations

import asyncio
import hmac
import inspect
import os
import threading
import time
from contextlib import asynccontextmanager
from typing import Any, AsyncIterator, Optional

from dotenv import dotenv_values, load_dotenv
from fastapi import Depends, FastAPI, Header, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

from backend.db import OperationalDB
from backend.detector import IncidentDetector
from backend.executor import RecoveryExecutor
from backend.intelligence.adaption.adaptation_runner import AdaptationRunner
from backend.intelligence.adaption.client import AdaptionClientWrapper
from backend.intelligence.adaption.evaluation import evaluate_adaption_contribution
from backend.intelligence.adaption.feedback_exporter import export_sanitized_feedback
from backend.intelligence.adaption.knowledge_store import AdaptionKnowledgeStore
from backend.intelligence.cloud_client import CloudMLClient
from backend.intelligence.providers.adaption_interface import AdaptionProvider
from backend.intelligence.providers.gemini import GeminiProvider
from backend.intelligence.registry import ModelRegistry
from backend.intelligence.specialists.isolation_forest import (
    DEFAULT_IF_MODEL_PATH,
    IsolationForestSpecialist,
)
from backend.intelligence.specialists.random_forest_rca import (
    DEFAULT_RF_MODEL_PATH,
    RandomForestRCASpecialist,
)
from backend.memory import HierarchicalMemory
from backend.policy import SafetyPolicy
from backend.router import ModelRouter
from backend.schemas import (
    ALLOWED_SERVICES,
    ApprovalRequest,
    ApprovalResponse,
    EventsResponse,
    FaultInjectionRequest,
    FaultInjectionResponse,
    HealthResponse,
    IncidentDetailResponse,
    IncidentsResponse,
    ServicesResponse,
    StatsResponse,
)
from backend.telemetry import TelemetryNormalizer
from backend.verifier import IndependentVerifier
from backend.workflow import ApprovalConflictError, IncidentNotFoundError, RecoveryWorkflow
from benchmarks.runner import run_controlled_benchmark, summarize_benchmarks
from infra.adapter import InfraAdapter
from infra.fault_injector import FaultInjector
from infra.load_generator import LoadGenerator

load_dotenv(override=False)
for _k, _v in dotenv_values().items():
    if _v and not os.getenv(_k, "").strip():
        os.environ[_k] = _v


class SettingsUpdateRequest(BaseModel):
    promotion_policy: Optional[str] = None
    benchmark_mode: Optional[str] = None


class SentinelController:
    """Container holding all wired SentinelLoop subsystems."""

    def __init__(
        self,
        *,
        db_path: Optional[str] = None,
        adapter: Optional[InfraAdapter] = None,
        fault_injector: Optional[FaultInjector] = None,
        verifier: Optional[IndependentVerifier] = None,
        enable_background: bool = True,
    ) -> None:
        self.db = OperationalDB(db_path=db_path)
        self.adapter = adapter or InfraAdapter()
        self.fault_injector = fault_injector or FaultInjector()
        self.normalizer = TelemetryNormalizer()
        self.cloud_ml = CloudMLClient()
        self.registry = ModelRegistry()
        self.registry.register_specialist(
            IsolationForestSpecialist(
                model_path=DEFAULT_IF_MODEL_PATH,
                cloud_client=self.cloud_ml,
            )
        )
        self.registry.register_specialist(
            RandomForestRCASpecialist(
                model_path=DEFAULT_RF_MODEL_PATH,
                cloud_client=self.cloud_ml,
            )
        )
        self.adaption_client = AdaptionClientWrapper()
        self.adaption_store = AdaptionKnowledgeStore()
        self.adaption_provider = AdaptionProvider(
            client=self.adaption_client, store=self.adaption_store
        )
        self.adaptation_runner = AdaptationRunner(
            client=self.adaption_client, store=self.adaption_store
        )
        gemini = GeminiProvider(
            state_loader=lambda: self.db.load_provider_state("gemini_flash"),
            state_saver=lambda st: self.db.save_provider_state("gemini_flash", st),
        )
        self.router = ModelRouter(
            registry=self.registry,
            gemini=gemini,
            adaption_provider=self.adaption_provider,
            adaption_store=self.adaption_store,
        )
        self.detector = IncidentDetector(
            normalizer=self.normalizer,
            isolation_forest=self.registry.get_specialist("isolation_forest"),  # type: ignore[arg-type]
            active_services_provider=self.db.active_root_services,
        )
        # Share the exact same specialist instances with the ModelRegistry
        self.registry.register_specialist(self.detector.statistical)
        self.registry.register_specialist(self.detector.isolation_forest)
        self.registry.register_specialist(self.detector.dependency_rca)

        self.memory = HierarchicalMemory(
            db=self.db,
            similarity=self.registry.get_specialist("l2_cosine_similarity"),  # type: ignore[arg-type]
        )
        self.policy = SafetyPolicy()
        self.executor = RecoveryExecutor(adapter=self.adapter, policy=self.policy)
        self.verifier = verifier or IndependentVerifier(adapter=self.adapter)
        self.workflow = RecoveryWorkflow(
            db=self.db,
            memory=self.memory,
            router=self.router,
            policy=self.policy,
            executor=self.executor,
            verifier=self.verifier,
            cloud_ml=self.cloud_ml,
            enable_post_recovery_monitor=enable_background,
        )
        self.load_generator = LoadGenerator(
            rps=float(os.getenv("LOAD_RPS", "4.0")),
        )
        self.enable_background = enable_background
        self.telemetry_interval = float(os.getenv("TELEMETRY_INTERVAL_SECONDS", "0.75"))
        self._poll_task: Optional[asyncio.Task[None]] = None
        self._poll_lock = asyncio.Lock()
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._docker_event_stop = threading.Event()
        self._docker_event_thread: Optional[threading.Thread] = None
        self._recent_docker_event_at: dict[str, float] = {}
        self._active_tasks: set[asyncio.Task[Any]] = set()
        self._running = False
        self._last_healthy_at: dict[str, str] = {}
        self._suppressed_escalated: dict[str, str] = {}
        self._suppressed_until: dict[str, float] = {}
        self._cooldown_escalated_fps: set[str] = set()

    def startup(self) -> None:
        reconciled = self.db.reconcile_interrupted_executions()
        rebuilt = self.memory.rebuild_l1_from_db()
        if reconciled or rebuilt:
            self.db.add_event(
                "system",
                "controller_startup",
                {"reconciled_incidents": reconciled, "rebuilt_l1_entries": rebuilt},
            )
        if self.enable_background:
            if self.cloud_ml.cloud_url:
                self.cloud_ml.probe_health()
            self._running = True
            self._docker_event_stop.clear()
            try:
                self._loop = asyncio.get_running_loop()
            except RuntimeError:
                self._loop = None
            self.load_generator.start()
            self._poll_task = asyncio.create_task(
                self._telemetry_loop(), name="sentinelloop-telemetry-loop"
            )
            if self.adapter.infra_mode == "docker" and hasattr(self.adapter, "watch_docker_events"):
                self._docker_event_thread = threading.Thread(
                    target=self.adapter.watch_docker_events,
                    args=(self._on_docker_event_threadsafe, self._docker_event_stop),
                    name="sentinelloop-docker-events",
                    daemon=True,
                )
                self._docker_event_thread.start()

    def _on_docker_event_threadsafe(self, event: dict[str, Any]) -> None:
        action = str(event.get("action") or "")
        base_action = action.split(":", 1)[0]
        if base_action not in {"stop", "die", "oom"} and action != "health_status: unhealthy":
            return
        svc = str(event.get("service") or "")
        if svc not in ALLOWED_SERVICES:
            return
        now = time.monotonic()
        if (now - self._recent_docker_event_at.get(svc, 0.0)) < 1.5:
            return
        event["received_mono"] = time.perf_counter()
        if self._loop is not None and not self._loop.is_closed():
            self._loop.call_soon_threadsafe(self._schedule_docker_event, event)

    def _schedule_docker_event(self, event: dict[str, Any]) -> None:
        if not self._running:
            return
        task = asyncio.create_task(
            self._handle_docker_event(event),
            name=f"docker-event-{event.get('service')}",
        )
        self._active_tasks.add(task)
        task.add_done_callback(self._active_tasks.discard)

    async def _collect_service(self, service: str, *, include_stats: bool = True) -> dict[str, Any]:
        fn = self.adapter.collect
        try:
            sig = inspect.signature(fn)
            if "include_stats" in sig.parameters:
                return await fn(service, include_stats=include_stats)
        except Exception:
            pass
        return await fn(service)

    async def _handle_docker_event(self, event: dict[str, Any]) -> None:
        svc = str(event.get("service") or "")
        action = str(event.get("action") or "")
        ev_mono = float(event.get("received_mono") or time.perf_counter())
        active_roots = self.db.active_root_services()
        if svc in active_roots:
            # Expected stop/die during our own recovery restart/rollback
            return

        # Confirm container state + live /health before fast-tracking detection
        readiness = await self.adapter.check_readiness(svc)
        if readiness.get("ready"):
            return

        now = time.monotonic()
        if (now - self._recent_docker_event_at.get(svc, 0.0)) < 1.5:
            return
        self._recent_docker_event_at[svc] = now

        self.db.add_event(
            "system",
            "docker_event_detected",
            {
                "service": svc,
                "action": action,
                "container_running": readiness.get("container_running"),
                "health": readiness.get("health"),
            },
        )
        await self.poll_once(
            confirmed_down_services={svc},
            trigger="docker_event",
            trigger_started_mono=ev_mono,
        )

    async def shutdown(self) -> None:
        self._running = False
        self._docker_event_stop.set()
        await self.load_generator.stop()
        await self.workflow.shutdown()
        if self._poll_task is not None:
            self._poll_task.cancel()
            try:
                await self._poll_task
            except asyncio.CancelledError:
                pass
            self._poll_task = None
        for task in list(self._active_tasks):
            task.cancel()
        if hasattr(self.adapter, "aclose"):
            await self.adapter.aclose()
        self.cloud_ml.close()
        self.db.close()

    async def _reassess_upstream_gateway(self, trigger_incident_id: str) -> None:
        """Immediately reassess Gateway using fresh /work probes after downstream recovery."""
        try:
            probe_results = [await self.adapter.probe_work("/work") for _ in range(3)]
            passed = sum(1 for ok, _, _ in probe_results if ok)
            gw_tel = await self._collect_service("gateway", include_stats=False)
            all_ok = passed == 3 and gw_tel.get("health") == "up"
            self.db.add_event(
                trigger_incident_id,
                "gateway_reassessed",
                {
                    "ok": all_ok,
                    "probes_passed": passed,
                    "total_probes": 3,
                    "gateway_health": gw_tel.get("health"),
                    "recent_error_rate": gw_tel.get("recent_error_rate"),
                    "historical_error_rate": gw_tel.get("error_rate"),
                },
            )
            if not all_ok and not self._poll_lock.locked():
                await self.poll_once()
        except Exception as exc:
            self.db.add_event(
                trigger_incident_id,
                "gateway_reassessed",
                {"ok": False, "error": str(exc)},
            )

    async def poll_once(
        self,
        *,
        wait_for_workflow: bool = False,
        confirmed_down_services: Optional[set[str]] = None,
        trigger: str = "polling",
        trigger_started_mono: Optional[float] = None,
    ) -> None:
        """Collect one telemetry cycle, detect incidents, and launch recovery workflow."""
        async with self._poll_lock:
            cycle_started = trigger_started_mono or time.perf_counter()
            cloud_before = int(getattr(self.cloud_ml, "request_count", 0))
            self.workflow.expire_stale_approvals()
            active_roots = self.db.active_root_services()
            has_active = len(active_roots) > 0

            raw_list = await asyncio.gather(
                *(
                    self._collect_service(svc, include_stats=(trigger != "docker_event"))
                    for svc in ALLOWED_SERVICES
                )
            )
            samples = [
                self.normalizer.normalize(raw, active_incident=has_active)
                for raw in raw_list
            ]

            detect_t0 = time.perf_counter()
            incident = await asyncio.to_thread(
                self.detector.detect,
                samples,
                active_root_services=active_roots,
                confirmed_down_services=confirmed_down_services,
            )
            detect_done = time.perf_counter()
            dependency_correlation_ms = round((detect_done - detect_t0) * 1000.0, 2)
            detection_ms = round((detect_done - cycle_started) * 1000.0, 2)
            detection_cloud_requests = max(
                0, int(getattr(self.cloud_ml, "request_count", 0)) - cloud_before
            )

            for s in samples:
                if (
                    s.service not in self.detector.last_anomalous_services
                    and s.health == "up"
                    and s.current_health_status == "healthy"
                ):
                    self._last_healthy_at[s.service] = s.timestamp
                    for fp, fp_svc in list(self._suppressed_escalated.items()):
                        if fp_svc == s.service:
                            self._suppressed_escalated.pop(fp, None)
                            self._suppressed_until.pop(fp, None)
                            self._cooldown_escalated_fps.discard(fp)

            if incident is not None:
                escalation_cooldown = float(os.getenv("ESCALATION_SUPPRESSION_SECONDS", "60.0"))
                since_healthy = self._last_healthy_at.get(incident.root_service)
                now_mono = time.monotonic()
                if incident.fingerprint in self._suppressed_escalated:
                    exp = self._suppressed_until.get(incident.fingerprint)
                    if exp is not None and now_mono >= exp:
                        self._suppressed_escalated.pop(incident.fingerprint, None)
                        self._suppressed_until.pop(incident.fingerprint, None)
                    else:
                        return
                elif (
                    incident.fingerprint not in self._cooldown_escalated_fps
                    and self.db.has_recent_escalated_fingerprint(
                        incident.fingerprint,
                        cooldown_seconds=escalation_cooldown,
                        since_iso=since_healthy,
                    )
                ):
                    return

                detection_timing = {
                    "trigger": trigger,
                    "detection_ms": detection_ms,
                    "dependency_correlation_ms": dependency_correlation_ms,
                    "detection_cloud_requests": detection_cloud_requests,
                }

                async def _run_workflow() -> None:
                    from backend.schemas import IncidentState

                    final_state = await self.workflow.run(
                        incident,
                        detection_timing=detection_timing,
                    )
                    if final_state == IncidentState.RESOLVED:
                        self._cooldown_escalated_fps.discard(incident.fingerprint)
                        if incident.root_service in {"inventory", "orders"}:
                            self.detector.mark_downstream_recovered(
                                incident.root_service, grace_seconds=12.0
                            )
                            await self._reassess_upstream_gateway(incident.id)
                    elif final_state == IncidentState.ESCALATED:
                        self._suppressed_escalated[incident.fingerprint] = incident.root_service
                        events = self.db.get_events(after=0, incident_id=incident.id)
                        last_det = str(events[-1].detail) if events else ""
                        if "cooldown active" in last_det.lower():
                            rem = self.policy.cooldown_remaining(incident.root_service)
                            wait_s = min(max(rem + 1.5, 2.0), escalation_cooldown)
                            self._suppressed_until[incident.fingerprint] = time.monotonic() + wait_s
                            self._cooldown_escalated_fps.add(incident.fingerprint)
                        else:
                            self._suppressed_until[incident.fingerprint] = (
                                time.monotonic() + escalation_cooldown
                            )
                            self._cooldown_escalated_fps.discard(incident.fingerprint)

                if wait_for_workflow:
                    await _run_workflow()
                else:
                    task = asyncio.create_task(_run_workflow())
                    self._active_tasks.add(task)
                    task.add_done_callback(self._active_tasks.discard)

    async def _telemetry_loop(self) -> None:
        while self._running:
            try:
                await self.poll_once()
            except Exception as exc:
                self.db.add_event("system", "telemetry_loop_error", {"error": str(exc)})
            await asyncio.sleep(self.telemetry_interval)


def _require_auth(
    authorization: Optional[str] = Header(default=None),
    x_approval_token: Optional[str] = Header(default=None),
) -> None:
    expected = os.getenv("APPROVAL_TOKEN", "change-me-local-dev-token").strip()
    candidate = ""
    if authorization and authorization.lower().startswith("bearer "):
        candidate = authorization[7:].strip()
    elif x_approval_token:
        candidate = x_approval_token.strip()

    if not expected or not candidate or not hmac.compare_digest(candidate, expected):
        raise HTTPException(status_code=403, detail="Unauthorized: invalid or missing approval token")


def create_app(
    *,
    db_path: Optional[str] = None,
    adapter: Optional[InfraAdapter] = None,
    fault_injector: Optional[FaultInjector] = None,
    verifier: Optional[IndependentVerifier] = None,
    enable_background: Optional[bool] = None,
) -> FastAPI:
    bg = (
        enable_background
        if enable_background is not None
        else os.getenv("ENABLE_BACKGROUND_LOOPS", "true").lower() == "true"
    )
    controller = SentinelController(
        db_path=db_path,
        adapter=adapter,
        fault_injector=fault_injector,
        verifier=verifier,
        enable_background=bg,
    )

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        controller.startup()
        try:
            yield
        finally:
            await controller.shutdown()

    application = FastAPI(
        title="SentinelLoop Autonomous Cloud Operations API",
        version="1.0.0",
        description="Memory-Adaptive Autonomous Cloud Operations Controller",
        lifespan=lifespan,
    )
    application.state.controller = controller

    application.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_methods=["GET", "POST"],
        allow_headers=["*"],
    )

    # ------------------------------------------------------------------
    # Contract C — Frozen HTTP Endpoints
    # ------------------------------------------------------------------

    @application.get("/api/health", response_model=HealthResponse)
    async def get_health() -> HealthResponse:
        return HealthResponse(status="ok")

    @application.get("/api/services", response_model=ServicesResponse)
    async def get_services() -> ServicesResponse:
        return ServicesResponse(services=controller.normalizer.latest_all())

    @application.get("/api/incidents", response_model=IncidentsResponse)
    async def get_incidents() -> IncidentsResponse:
        return IncidentsResponse(incidents=controller.db.list_incidents())

    @application.get("/api/incidents/{incident_id}", response_model=IncidentDetailResponse)
    async def get_incident_detail(incident_id: str) -> IncidentDetailResponse:
        inc = controller.db.get_incident(incident_id)
        if inc is None:
            raise HTTPException(status_code=404, detail=f"Incident {incident_id} not found")
        plan, routing = controller.db.get_incident_plan_and_routing(incident_id)
        attempts = controller.db.list_attempts(incident_id)
        timeline = controller.db.get_events(after=0, incident_id=incident_id)
        breakdown: Optional[dict[str, Any]] = None
        post_status: Optional[str] = None
        sustained_ms: Optional[float] = None
        for ev in timeline:
            if ev.type == "recovery_latency_breakdown" and isinstance(ev.detail, dict):
                breakdown = dict(ev.detail)
            elif ev.type == "post_recovery_monitoring" and isinstance(ev.detail, dict):
                post_status = str(ev.detail.get("status") or "monitoring")
            elif ev.type in {"post_recovery_confirmed", "post_recovery_relapse_detected"} and isinstance(ev.detail, dict):
                post_status = str(ev.detail.get("status") or post_status)
                if ev.detail.get("sustained_confirmation_ms") is not None:
                    sustained_ms = float(ev.detail["sustained_confirmation_ms"])
        if breakdown is not None:
            if post_status is not None:
                breakdown["post_recovery_status"] = post_status
            if sustained_ms is not None:
                breakdown["sustained_confirmation_ms"] = sustained_ms
        return IncidentDetailResponse(
            incident=inc,
            plan=plan,
            attempts=attempts,
            timeline=timeline,
            routing=routing,
            latency_breakdown=breakdown,
        )

    @application.post(
        "/api/incidents/{incident_id}/approval",
        response_model=ApprovalResponse,
        dependencies=[Depends(_require_auth)],
    )
    async def post_incident_approval(
        incident_id: str, body: ApprovalRequest
    ) -> ApprovalResponse:
        try:
            new_state = await controller.workflow.approve(
                incident_id, body.attempt_id, body.decision
            )
            return ApprovalResponse(
                incident_id=incident_id,
                attempt_id=body.attempt_id,
                decision=body.decision,
                state=new_state,
            )
        except IncidentNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ApprovalConflictError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @application.get("/api/stats", response_model=StatsResponse)
    async def get_stats() -> StatsResponse:
        summary = controller.db.summary_stats()
        latest_svcs = controller.normalizer.latest_all()
        healthy_count = sum(1 for s in latest_svcs if s.current_health_status == "healthy")
        unhealthy_count = len(latest_svcs) - healthy_count
        return StatsResponse(
            l1_hits=summary.get("l1_hits", 0),
            l2_hits=summary.get("l2_hits", 0),
            llm_calls=summary.get("llm_calls", 0),
            incidents=summary.get("incidents", 0),
            resolved=summary.get("resolved", 0),
            l1_misses=summary.get("l1_misses", 0),
            l2_misses=summary.get("l2_misses", 0),
            llm_calls_avoided=summary.get("llm_calls_avoided", 0),
            active_incidents=summary.get("active_incidents", 0),
            escalated=summary.get("escalated", 0),
            mttr_ms=summary.get("mttr_ms"),
            verified_success_rate=summary.get("verified_success_rate"),
            promotion_policy=controller.memory.promotion_policy,
            benchmark_mode=controller.workflow.benchmark_mode,
            healthy_services=healthy_count,
            unhealthy_services=unhealthy_count,
        )

    @application.get("/api/events", response_model=EventsResponse)
    async def get_events(
        after: int = Query(default=0, ge=0),
        limit: Optional[int] = Query(default=None, ge=1, le=500),
    ) -> EventsResponse:
        return EventsResponse(events=controller.db.get_events(after=after, limit=limit))

    # ------------------------------------------------------------------
    # Additive Endpoints (Models, Memory, Benchmarks, Demo Faults, Settings)
    # ------------------------------------------------------------------

    @application.get("/api/models")
    async def get_models() -> dict[str, Any]:
        snap = controller.registry.snapshot()
        snap["adaption"] = controller.adaption_provider.snapshot()
        snap["gemini_quota"] = controller.router.gemini.refresh_status()
        snap["cloud_ml"] = controller.cloud_ml.snapshot()
        return snap

    @application.get("/api/adaption/status")
    async def get_adaption_status() -> dict[str, Any]:
        return controller.adaption_provider.snapshot()

    @application.post("/api/adaption/prepare", dependencies=[Depends(_require_auth)])
    async def post_adaption_prepare(max_rows: int = Query(default=100, ge=10, le=500)) -> dict[str, Any]:
        try:
            prov = controller.adaptation_runner.prepare_datasets(max_rows=max_rows)
            return {"ok": True, "provenance": prov, "status": controller.adaption_provider.snapshot()}
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @application.post("/api/adaption/estimate", dependencies=[Depends(_require_auth)])
    async def post_adaption_estimate(dataset_id: str = Query(..., min_length=1)) -> dict[str, Any]:
        try:
            return controller.adaption_client.estimate_job(dataset_id)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @application.post("/api/adaption/run", dependencies=[Depends(_require_auth)])
    async def post_adaption_run(
        approved: bool = Query(default=False),
        max_rows: int = Query(default=100, ge=1, le=100),
    ) -> dict[str, Any]:
        if not approved:
            raise HTTPException(
                status_code=403,
                detail="Explicit approved=true query confirmation is required for paid Adaption runs",
            )
        try:
            res = controller.adaptation_runner.execute_adaptation(approved=True, max_rows=max_rows)
            return {"ok": True, "run": res, "status": controller.adaption_provider.snapshot()}
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @application.post("/api/adaption/feedback/export", dependencies=[Depends(_require_auth)])
    async def post_adaption_feedback_export() -> dict[str, Any]:
        return export_sanitized_feedback(controller.db)

    @application.get("/api/memory")
    async def get_memory() -> dict[str, Any]:
        return controller.memory.snapshot()

    @application.get("/api/benchmarks")
    async def get_benchmarks() -> dict[str, Any]:
        import json
        from pathlib import Path

        rows = controller.db.list_benchmarks()
        bench_a: dict[str, Any] = {}
        for key, path in (
            ("isolation_forest", Path("reports/isolation_forest_evaluation.json")),
            ("random_forest_rca", Path("reports/random_forest_evaluation.json")),
        ):
            if path.exists():
                try:
                    bench_a[key] = json.loads(path.read_text(encoding="utf-8"))
                except Exception:
                    pass

        bench_c: dict[str, Any] = {}
        adapt_eval = Path("reports/adaption_evaluation.json")
        if adapt_eval.exists():
            try:
                bench_c["dataset_validation"] = json.loads(adapt_eval.read_text(encoding="utf-8"))
            except Exception:
                pass

        latency_opt: Optional[dict[str, Any]] = None
        lat_path = Path("reports/latency_benchmark_summary.json")
        if lat_path.exists():
            try:
                latency_opt = json.loads(lat_path.read_text(encoding="utf-8"))
            except Exception:
                pass

        return {
            "rows": rows,
            "summary": summarize_benchmarks(rows) if rows else None,
            "benchmark_a_ml": bench_a or None,
            "benchmark_c_adaption": bench_c or None,
            "latency_optimization": latency_opt,
        }

    @application.post("/api/benchmarks/run", dependencies=[Depends(_require_auth)])
    async def post_run_benchmarks(
        repetitions: int = Query(default=2, ge=1, le=10),
        use_live_gemini: bool = Query(default=False),
    ) -> dict[str, Any]:
        transport = None
        if use_live_gemini and controller.router.gemini.is_available():
            transport = controller.router.gemini._transport
        result = await run_controlled_benchmark(
            repetitions=repetitions,
            output_csv="benchmarks/results/latest_benchmark.csv",
            gemini_transport=transport,
            live_gemini=use_live_gemini and controller.router.gemini.is_available(),
        )
        for row in result["rows"]:
            controller.db.insert_benchmark(row)
        return result

    @application.get("/api/auth/verify", dependencies=[Depends(_require_auth)])
    async def verify_auth() -> dict[str, bool]:
        return {"authorized": True}

    @application.get("/api/demo/readiness")
    async def get_demo_readiness(
        authorization: Optional[str] = Header(default=None),
        x_approval_token: Optional[str] = Header(default=None),
    ) -> dict[str, Any]:
        expected = os.getenv("APPROVAL_TOKEN", "change-me-local-dev-token").strip()
        candidate = ""
        if authorization and authorization.lower().startswith("bearer "):
            candidate = authorization[7:].strip()
        elif x_approval_token:
            candidate = x_approval_token.strip()
        operator_authorized = bool(expected and candidate and hmac.compare_digest(candidate, expected))

        readiness_list, probe_res = await asyncio.gather(
            asyncio.gather(*(controller.adapter.check_readiness(svc) for svc in ALLOWED_SERVICES)),
            controller.adapter.probe_work("/work"),
        )
        containers: dict[str, bool] = {}
        for svc, info in zip(ALLOWED_SERVICES, readiness_list):
            containers[svc] = bool(info.get("container_running") and info.get("health") == "up")
        all_containers_running = all(containers.values())

        probe_ok, probe_lat_ms, probe_err = probe_res
        summary = controller.db.summary_stats()
        active_incidents = int(summary.get("active_incidents", 0))
        cooldowns = controller.policy.all_cooldowns()
        max_cooldown_s = max(cooldowns.values()) if cooldowns else 0.0

        mem_snap = controller.memory.snapshot()
        l1_orders_entry = next(
            (
                e
                for e in (mem_snap.get("l1_entries") or [])
                if e.get("service") == "orders" and e.get("symptom") == "error_spike"
            ),
            None,
        )
        l1_orders_socket = next(
            (
                e
                for e in (mem_snap.get("l1_entries") or [])
                if e.get("service") == "orders"
                and e.get("symptom") == "error_spike"
                and "socket_connection_failed" in ((e.get("plan") or {}).get("root_cause", "") or str(e.get("log_signatures", [])))
            ),
            l1_orders_entry,
        )
        cloud_snap = controller.cloud_ml.snapshot()
        gemini_snap = controller.router.gemini.refresh_status()

        blockers: list[str] = []
        if not operator_authorized:
            blockers.append("Operator authorization token missing or invalid")
        if not all_containers_running:
            down = [s for s, up in containers.items() if not up]
            blockers.append(f"Service container(s) not ready: {', '.join(down)}")
        if not probe_ok:
            blockers.append(f"Fresh /work probe failed ({probe_err})")
        if active_incidents > 0:
            blockers.append(f"{active_incidents} active incident(s) currently running")
        if max_cooldown_s > 0.0:
            busy = [f"{s} ({v}s)" for s, v in cooldowns.items() if v > 0]
            blockers.append(f"Recovery cooldown active: {', '.join(busy)}")

        return {
            "overall_ready": len(blockers) == 0,
            "containers": containers,
            "all_containers_running": all_containers_running,
            "fresh_probe_ok": probe_ok,
            "fresh_probe_latency_ms": probe_lat_ms,
            "fresh_probe_error": probe_err,
            "active_incidents": active_incidents,
            "cooldowns": cooldowns,
            "max_cooldown_remaining_s": max_cooldown_s,
            "operator_authorized": operator_authorized,
            "l1_socket_failure_ready": l1_orders_socket is not None,
            "l1_cached_action": (
                ((l1_orders_socket.get("plan") or {}).get("action") or {})
                if l1_orders_socket
                else None
            ),
            "l1_cached_root_cause": (
                (l1_orders_socket.get("plan") or {}).get("root_cause")
                if l1_orders_socket
                else None
            ),
            "cloud_ml_connected": bool(cloud_snap.get("connected")),
            "gemini_available": bool(gemini_snap.get("available")),
            "gemini_status": gemini_snap.get("status"),
            "blockers": blockers,
        }

    @application.post(
        "/api/demo/faults",
        response_model=FaultInjectionResponse,
        dependencies=[Depends(_require_auth)],
    )
    async def post_demo_fault(req: FaultInjectionRequest) -> FaultInjectionResponse:
        if os.getenv("DEMO_MODE", "true").lower() != "true":
            raise HTTPException(status_code=403, detail="Demo fault injection disabled")
        res = await controller.fault_injector.inject(req)
        controller.db.add_event(
            "demo",
            "fault_injected",
            res.model_dump(mode="json"),
        )
        return res

    @application.get("/api/settings")
    async def get_settings() -> dict[str, Any]:
        gemini_quota = controller.router.gemini.refresh_status()
        return {
            "promotion_policy": controller.memory.promotion_policy,
            "benchmark_mode": controller.workflow.benchmark_mode,
            "demo_mode": os.getenv("DEMO_MODE", "true").lower() == "true",
            "adaption_enabled": os.getenv("ADAPTION_ENABLED", "false").lower() == "true",
            "infra_mode": controller.adapter.infra_mode,
            "gemini_configured": bool(gemini_quota.get("available")),
            "gemini_status": gemini_quota.get("status"),
            "gemini_quota": gemini_quota,
            "gemini_model": controller.router.gemini.model_name,
            "l1_maxsize": controller.memory.l1_maxsize,
            "l1_ttl_seconds": controller.memory.l1_ttl,
            "l2_threshold": controller.memory.similarity.threshold,
            "cooldown_seconds": controller.policy.cooldown_seconds,
            "approval_ttl_seconds": controller.policy.approval_ttl_seconds,
        }

    @application.post("/api/settings", dependencies=[Depends(_require_auth)])
    async def update_settings(body: SettingsUpdateRequest) -> dict[str, Any]:
        if body.promotion_policy is not None:
            if body.promotion_policy not in {"mvp", "enhanced"}:
                raise HTTPException(status_code=422, detail="promotion_policy must be 'mvp' or 'enhanced'")
            controller.memory.promotion_policy = body.promotion_policy
            controller.memory.rebuild_l1_from_db()
        if body.benchmark_mode is not None:
            if body.benchmark_mode not in {"memory_adaptive", "llm_first"}:
                raise HTTPException(status_code=422, detail="benchmark_mode must be 'memory_adaptive' or 'llm_first'")
            controller.workflow.benchmark_mode = body.benchmark_mode
        return await get_settings()

    return application


app = create_app()
