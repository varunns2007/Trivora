"""Unit and async tests for ultra-low-latency recovery optimizations."""

from __future__ import annotations

import asyncio
import time
import uuid
from typing import Any

from fastapi.testclient import TestClient

from backend.db import OperationalDB
from backend.executor import RecoveryExecutor
from backend.fingerprint import compute_fingerprint
from backend.main import SentinelController, create_app
from backend.memory import HierarchicalMemory
from backend.policy import SafetyPolicy
from backend.router import ModelRouter
from backend.schemas import (
    ActionSpec,
    ActionType,
    EvidenceItem,
    Incident,
    IncidentContext,
    IncidentState,
    Plan,
    PlanSource,
    SCHEMA_VERSION,
    utc_now_iso,
)
from backend.verifier import IndependentVerifier, select_verification_profile
from backend.workflow import RecoveryWorkflow
from infra.adapter import InfraAdapter


class _LatencyTestInfra(InfraAdapter):
    """Deterministic async mock adapter for testing readiness, adaptive probes, and relapse."""

    def __init__(self) -> None:
        super().__init__(infra_mode="http", local_executor=self._exec)
        self.inventory_down = False
        self.ready_after_checks = 0
        self.readiness_checks = 0
        self.probe_latencies: list[float] = []
        self.probe_failures: set[int] = set()
        self.probe_call_count = 0
        self.relapse_after_collects: int | None = None
        self.root_collect_count = 0

    async def _exec(self, action: dict[str, Any]) -> dict[str, Any]:
        if action.get("type") == "restart" and action.get("service") == "inventory":
            self.inventory_down = False
        return {"ok": True, "detail": f"Executed {action.get('type')} on {action.get('service')}"}

    async def check_readiness(self, service: str, expected_version: str | None = None) -> dict[str, Any]:
        if service == "inventory" and self.inventory_down:
            return {
                "ready": False,
                "container_running": False,
                "health": "down",
                "version": None,
                "reason": "Container stopped",
            }
        self.readiness_checks += 1
        ready = self.readiness_checks >= self.ready_after_checks
        return {
            "ready": ready,
            "container_running": True,
            "health": "up" if ready else "down",
            "version": expected_version or "v1",
            "reason": "Ready" if ready else "Warming up",
        }

    async def collect(self, service: str, *, include_stats: bool = True) -> dict[str, Any]:
        self.root_collect_count += 1
        down = service == "inventory" and (
            self.inventory_down
            or (
                self.relapse_after_collects is not None
                and self.root_collect_count >= self.relapse_after_collects
            )
        )
        return {
            "schema_version": SCHEMA_VERSION,
            "timestamp": utc_now_iso(),
            "service": service,
            "version": "v1",
            "config_revision": "demo-1",
            "depends_on": ["orders"] if service == "gateway" else (["inventory"] if service == "orders" else []),
            "health": "down" if down else "up",
            "window_seconds": 30,
            "requests": 0 if down else 40,
            "rps": None if down else 4.0,
            "p95_ms": None if down else 12.0,
            "error_rate": None if down else 0.0,
            "cpu_pct": None if down else 3.0,
            "memory_mb": None if down else 42.0,
            "log_signatures": ["health_probe_failed"] if down else [],
            "stale_metadata": down,
        }

    async def probe_work(self, path: str = "/work") -> tuple[bool, float, str | None]:
        idx = self.probe_call_count
        self.probe_call_count += 1
        lat = self.probe_latencies[idx] if idx < len(self.probe_latencies) else 15.0
        ok = (idx not in self.probe_failures) and (not self.inventory_down)
        return ok, lat, None if ok else "injected_probe_failure"


def _sample_incident(
    *,
    service: str = "orders",
    symptom: str = "error_spike",
    version: str = "v1",
    config_revision: str = "demo-1",
    traffic_band: str = "normal",
    sigs: list[str] | None = None,
    vec: list[float] | None = None,
) -> Incident:
    dep_health = {"inventory": "up"} if service == "orders" else {}
    log_sigs = sigs or ["socket_timeout"]
    fp, _ = compute_fingerprint(
        service=service,
        version=version,
        config_revision=config_revision,
        symptom=symptom,
        log_signatures=log_sigs,
        dependency_health=dep_health,
        traffic_band=traffic_band,
    )
    return Incident(
        id=str(uuid.uuid4()),
        created_at=utc_now_iso(),
        root_service=service,  # type: ignore[arg-type]
        affected_services=["gateway", service] if service != "gateway" else ["gateway"],  # type: ignore[list-item]
        symptom=symptom,
        version=version,
        config_revision=config_revision,
        fingerprint=fp,
        evidence=[EvidenceItem(id="e1", kind="metric", detail="Synthetic evidence")],
        context=IncidentContext(
            dependency_health=dep_health,
            traffic_band=traffic_band,  # type: ignore[arg-type]
            log_signatures=log_sigs,
            feature_vector=vec or [4.0, 0.2, 1.0, 0.2, 1.0],
            feature_mask=[1, 1, 1, 1, 1],
        ),
    )


def test_verification_profile_selection() -> None:
    inc_v1 = _sample_incident(service="orders", symptom="error_spike", version="v1")
    inc_down = _sample_incident(service="inventory", symptom="service_down", version="v1")
    inc_v2 = _sample_incident(service="orders", symptom="bad_deployment", version="v2")
    inc_unfam = _sample_incident(service="orders", symptom="multivariate_anomaly", version="v1")

    restart_orders = ActionSpec(type=ActionType.RESTART, service="orders")
    restart_inv = ActionSpec(type=ActionType.RESTART, service="inventory")
    rollback_orders = ActionSpec(type=ActionType.ROLLBACK, service="orders", target_version="v1")

    assert select_verification_profile(inc_v1, restart_orders, plan_source=PlanSource.L1) == "fast"
    assert select_verification_profile(inc_v1, restart_orders, plan_source=PlanSource.L2) == "fast"
    assert select_verification_profile(inc_down, restart_inv, plan_source=PlanSource.SPECIALIST) == "fast"
    assert select_verification_profile(inc_v2, rollback_orders, plan_source=PlanSource.SPECIALIST) == "protected"
    assert select_verification_profile(inc_unfam, restart_orders, plan_source=PlanSource.GEMINI) == "standard"


def test_l2_compatible_records_not_shadowed_by_incompatible_l3(tmp_path) -> None:
    """An incompatible higher-cosine L3 row (v2) must not shadow a compatible L2 match (v1)."""
    db = OperationalDB(db_path=str(tmp_path / "l2_shadow.db"))
    mem = HierarchicalMemory(db=db, promotion_policy="mvp")

    # Compatible v1 record with slightly different vector magnitude
    inc_v1 = _sample_incident(
        service="orders",
        version="v1",
        sigs=["socket_timeout"],
        vec=[4.0, 0.2, 1.0, 0.2, 1.0],
    )
    mem.record_outcome(
        inc_v1,
        Plan(
            incident_id=inc_v1.id,
            root_cause="Orders socket timeout",
            evidence_ids=["e1"],
            source=PlanSource.GEMINI,
            action=ActionSpec(type=ActionType.RESTART, service="orders"),
        ),
        success=True,
    )

    # Query incident at v1 with different traffic_band (misses L1) and perturbed vector
    query = _sample_incident(
        service="orders",
        version="v1",
        traffic_band="high",
        sigs=["socket_timeout"],
        vec=[4.1, 0.22, 1.0, 0.2, 1.0],
    )
    # Also insert an incompatible v2 row with an IDENTICAL feature vector to query
    incompat = _sample_incident(
        service="orders",
        version="v2",
        sigs=["socket_timeout"],
        vec=[4.1, 0.22, 1.0, 0.2, 1.0],
    )
    mem.record_outcome(
        incompat,
        Plan(
            incident_id=incompat.id,
            root_cause="v2 release regression",
            evidence_ids=["e1"],
            source=PlanSource.SPECIALIST,
            action=ActionSpec(type=ActionType.ROLLBACK, service="orders", target_version="v1"),
        ),
        success=True,
    )

    res = mem.lookup(query)
    assert res["tier"] == "l2"
    assert res["plan"].action.type == ActionType.RESTART
    db.close()


def test_docker_event_fast_tracks_confirmed_outage_without_waiting(tmp_path) -> None:
    """Docker die/stop event + confirmed container down triggers detection in one cycle."""
    infra = _LatencyTestInfra()
    infra.inventory_down = True
    ctrl = SentinelController(
        db_path=str(tmp_path / "ev.db"),
        adapter=infra,
        verifier=IndependentVerifier(infra, grace_seconds=0.1, collect_window_seconds=0.05),
        enable_background=False,
    )
    # Normal polling without confirmed_down requires 2 consecutive failed health checks
    asyncio.run(ctrl.poll_once(wait_for_workflow=True))
    assert len(ctrl.db.list_incidents()) == 0

    # Reset down streak and test Docker event-driven confirmation
    ctrl.detector.statistical.reset_streaks()
    asyncio.run(
        ctrl._handle_docker_event(
            {"service": "inventory", "action": "die", "received_mono": time.perf_counter()}
        )
    )
    # _handle_docker_event schedules or awaits poll_once; Wait for workflow task
    async def _drain() -> None:
        if ctrl._active_tasks:
            await asyncio.gather(*list(ctrl._active_tasks), return_exceptions=True)

    asyncio.run(_drain())
    incidents = ctrl.db.list_incidents()
    assert len(incidents) == 1
    assert incidents[0].root_service == "inventory"
    assert incidents[0].symptom == "service_down"
    ctrl.db.close()


def test_readiness_driven_early_exit_and_adaptive_extension(tmp_path) -> None:
    """Readiness exits quickly when ready, and borderline latencies extend fast -> standard."""
    infra = _LatencyTestInfra()
    # 6 initial borderline probes (> 300ms when limit=400ms), then 4 fast healthy probes
    infra.probe_latencies = [320.0] * 6 + [20.0] * 4
    verifier = IndependentVerifier(
        infra,
        p95_limit_ms=400.0,
    )
    # Use small window manually via fast profile? Wait: extension runs when _explicit_window is False.
    # Speed up _PROFILE_DEFAULTS briefly for unit test duration while exercising extension logic.
    from backend import verifier as verifier_mod

    orig_fast = dict(verifier_mod._PROFILE_DEFAULTS["fast"])
    verifier_mod._PROFILE_DEFAULTS["fast"]["collect_window_seconds"] = 0.05
    verifier_mod._PROFILE_DEFAULTS["fast"]["grace_seconds"] = 0.5
    try:
        inc = _sample_incident(service="inventory", symptom="service_down", version="v1")
        action = ActionSpec(type=ActionType.RESTART, service="inventory")
        res = asyncio.run(verifier.verify(inc, action, plan_source=PlanSource.SPECIALIST))
        assert res["ok"] is True
        assert res["extended"] is True
        assert res["profile"] == "fast"
        assert res["effective_profile"] == "standard"
        assert len(res["samples"]) == 10
        assert res["readiness_ms"] < 200.0
    finally:
        verifier_mod._PROFILE_DEFAULTS["fast"].update(orig_fast)


def test_post_recovery_relapse_invalidates_memory_and_records_failure(tmp_path) -> None:
    """Delayed post-recovery failure invalidates L1 and records negative outcome."""
    db = OperationalDB(db_path=str(tmp_path / "relapse.db"))
    infra = _LatencyTestInfra()
    mem = HierarchicalMemory(db=db, promotion_policy="mvp")
    router = ModelRouter()
    policy = SafetyPolicy()
    executor = RecoveryExecutor(adapter=infra, policy=policy)
    verifier = IndependentVerifier(
        infra, grace_seconds=0.05, collect_window_seconds=0.05, min_samples=6
    )
    wf = RecoveryWorkflow(
        db=db,
        memory=mem,
        router=router,
        policy=policy,
        executor=executor,
        verifier=verifier,
        enable_post_recovery_monitor=True,
        post_recovery_monitor_seconds=0.4,
        relapse_check_interval_seconds=0.05,
    )
    inc = _sample_incident(service="inventory", symptom="service_down", version="v1")

    async def _run_and_relapse() -> None:
        state = await wf.run(inc, detection_timing={"trigger": "docker_event", "detection_ms": 12.0})
        assert state == IncidentState.RESOLVED
        assert inc.fingerprint in mem.l1_cache
        # Cause relapses inside the monitoring window
        infra.inventory_down = True
        await asyncio.sleep(0.55)
        await wf.shutdown()

    asyncio.run(_run_and_relapse())

    # L1 must be invalidated and negative failure persisted
    assert inc.fingerprint not in mem.l1_cache
    recs = db.list_knowledge(fingerprint=inc.fingerprint)
    assert recs and recs[0]["failures"] >= 1
    assert recs[0]["last_outcome"] == "failure"
    events = db.get_events(after=0, incident_id=inc.id)
    assert any(ev.type == "post_recovery_relapse_detected" for ev in events)
    assert any(ev.type == "recovery_latency_breakdown" for ev in events)
    db.close()


def test_api_exposes_latency_breakdown(tmp_path) -> None:
    infra = _LatencyTestInfra()
    app = create_app(
        db_path=str(tmp_path / "api_lat.db"),
        adapter=infra,
        verifier=IndependentVerifier(infra, grace_seconds=0.05, collect_window_seconds=0.05),
        enable_background=False,
    )
    ctrl = app.state.controller
    inc = _sample_incident(service="inventory", symptom="service_down", version="v1")
    asyncio.run(ctrl.workflow.run(inc, detection_timing={"trigger": "docker_event", "detection_ms": 18.5}))

    with TestClient(app) as client:
        resp = client.get(f"/api/incidents/{inc.id}")
        assert resp.status_code == 200
        body = resp.json()
        assert body["latency_breakdown"] is not None
        lb = body["latency_breakdown"]
        assert lb["trigger"] == "docker_event"
        assert lb["detection_ms"] == 18.5
        assert lb["verification_profile"] == "fast"
        assert lb["total_recovery_ms"] > 0.0


def test_gateway_residual_historical_errors_ignored_when_recent_healthy() -> None:
    """Historical 30s errors with healthy recent 6s traffic must not trigger false Gateway incident."""
    from backend.detector import IncidentDetector
    from backend.telemetry import TelemetryNormalizer

    norm = TelemetryNormalizer()
    det = IncidentDetector(normalizer=norm)
    det.mark_downstream_recovered("orders", grace_seconds=12.0)

    samples = [
        norm.normalize(
            {
                "service": "gateway",
                "version": "v1",
                "depends_on": ["orders"],
                "health": "up",
                "requests": 100,
                "rps": 3.3,
                "p95_ms": 254.0,
                "error_rate": 0.279,
                "recent_requests": 12,
                "recent_p95_ms": 35.0,
                "recent_error_rate": 0.0,
                "log_signatures": ["downstream_orders_5xx", "downstream_orders_unreachable"],
                "recent_log_signatures": [],
                "consecutive_ok": 12,
            }
        ),
        norm.normalize(
            {
                "service": "orders",
                "version": "v1",
                "depends_on": ["inventory"],
                "health": "up",
                "requests": 12,
                "rps": 4.0,
                "p95_ms": 22.0,
                "error_rate": 0.0,
                "recent_requests": 12,
                "recent_p95_ms": 22.0,
                "recent_error_rate": 0.0,
                "log_signatures": [],
                "recent_log_signatures": [],
                "consecutive_ok": 12,
            }
        ),
        norm.normalize(
            {
                "service": "inventory",
                "version": "v1",
                "depends_on": [],
                "health": "up",
                "requests": 100,
                "rps": 3.3,
                "p95_ms": 12.0,
                "error_rate": 0.0,
                "recent_requests": 12,
                "recent_p95_ms": 12.0,
                "recent_error_rate": 0.0,
                "log_signatures": [],
                "recent_log_signatures": [],
                "consecutive_ok": 12,
            }
        ),
    ]
    assert samples[0].current_health_status == "healthy"
    assert det.detect(samples) is None


def test_auth_verify_and_demo_readiness_endpoints(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("APPROVAL_TOKEN", "test-secret-token-123")
    infra = _LatencyTestInfra()
    app = create_app(
        db_path=str(tmp_path / "readiness.db"),
        adapter=infra,
        verifier=IndependentVerifier(infra, grace_seconds=0.05, collect_window_seconds=0.05),
        enable_background=False,
    )
    with TestClient(app) as client:
        assert client.get("/api/auth/verify").status_code == 403
        assert client.get("/api/auth/verify", headers={"X-Approval-Token": "wrong"}).status_code == 403
        ok_resp = client.get("/api/auth/verify", headers={"X-Approval-Token": "test-secret-token-123"})
        assert ok_resp.status_code == 200
        assert ok_resp.json() == {"authorized": True}

        r_unauth = client.get("/api/demo/readiness").json()
        assert r_unauth["operator_authorized"] is False
        assert r_unauth["all_containers_running"] is True
        assert r_unauth["fresh_probe_ok"] is True

        r_auth = client.get("/api/demo/readiness", headers={"X-Approval-Token": "test-secret-token-123"}).json()
        assert r_auth["operator_authorized"] is True
        assert r_auth["overall_ready"] is True
