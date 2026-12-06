"""Unit tests for detection, dependency RCA, Isolation Forest, Random Forest, Gemini validation, and routing."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from backend.ai import AIDiagnostician
from backend.detector import IncidentDetector
from backend.intelligence.providers.adaption_interface import AdaptionProvider
from backend.intelligence.providers.gemini import GeminiProvider
from backend.intelligence.registry import ModelRegistry
from backend.intelligence.specialists.isolation_forest import IsolationForestSpecialist
from backend.intelligence.specialists.random_forest_rca import RandomForestRCASpecialist
from backend.router import ModelRouter
from backend.schemas import ActionType, PlanSource, Telemetry, utc_now_iso
from training.feature_extraction import FEATURE_NAMES, HealthyBaseline, extract_telemetry_window_features


def _sample(
    service: str,
    *,
    health: str = "up",
    version: str = "v1",
    depends_on: list[str] | None = None,
    requests: int = 60,
    rps: float | None = 2.0,
    p95_ms: float | None = 35.0,
    error_rate: float | None = 0.0,
    cpu_pct: float | None = 5.0,
    memory_mb: float | None = 64.0,
    log_signatures: list[str] | None = None,
) -> Telemetry:
    return Telemetry(
        timestamp=utc_now_iso(),
        service=service,  # type: ignore[arg-type]
        version=version,
        config_revision="demo-1",
        depends_on=depends_on or [],
        health=health,  # type: ignore[arg-type]
        requests=requests,
        rps=rps,
        p95_ms=p95_ms,
        error_rate=error_rate,
        cpu_pct=cpu_pct,
        memory_mb=memory_mb,
        log_signatures=log_signatures or [],
    )


def test_t01_healthy_traffic_produces_no_incident() -> None:
    detector = IncidentDetector()
    samples = [
        _sample("gateway", depends_on=["orders"]),
        _sample("orders", depends_on=["inventory"]),
        _sample("inventory"),
    ]
    assert detector.detect(samples) is None


def test_t02_cascading_outage_identifies_inventory_as_root() -> None:
    detector = IncidentDetector()
    batch = [
        _sample("gateway", depends_on=["orders"], error_rate=0.90, log_signatures=["downstream_orders_5xx"]),
        _sample("orders", depends_on=["inventory"], error_rate=0.95, log_signatures=["downstream_inventory_unreachable"]),
        _sample("inventory", health="down", requests=0, rps=None, p95_ms=None, error_rate=None, log_signatures=["health_probe_failed"]),
    ]
    inc = detector.detect(batch)
    assert inc is not None
    assert inc.root_service == "inventory"
    assert "gateway" in inc.affected_services
    assert "orders" in inc.affected_services


def test_orders_v2_checkout_error_selects_orders_and_rollback_specialist() -> None:
    detector = IncidentDetector()
    samples = [
        _sample("gateway", depends_on=["orders"], error_rate=0.40, log_signatures=["downstream_orders_5xx"]),
        _sample(
            "orders",
            version="v2",
            depends_on=["inventory"],
            error_rate=0.40,
            p95_ms=180.0,
            log_signatures=["checkout_handler_error"],
        ),
        _sample("inventory"),
    ]
    inc = detector.detect(samples)
    assert inc is not None
    assert inc.root_service == "orders"
    assert inc.version == "v2"

    router = ModelRouter(registry=ModelRegistry())
    plan, meta = asyncio.run(
        router.route(inc, {"tier": "miss", "plan": None}, history=[])
    )
    assert plan is not None
    assert plan.source == PlanSource.SPECIALIST
    assert plan.action.type == ActionType.ROLLBACK
    assert plan.action.service == "orders"
    assert plan.action.target_version == "v1"
    assert meta.llm_call_avoided is True


def test_isolation_forest_trains_only_on_healthy_samples() -> None:
    iso = IsolationForestSpecialist(min_training_samples=10)
    assert iso.info.ready is False
    for _ in range(15):
        iso.observe_healthy(_sample("orders", p95_ms=900.0, error_rate=0.5), active_incident=True)
    assert iso.info.ready is False

    for i in range(12):
        iso.observe_healthy(
            _sample("orders", rps=2.0 + (i % 3) * 0.1, p95_ms=30.0 + (i % 4), error_rate=0.0, memory_mb=70.0),
            active_incident=False,
        )
    assert iso.info.ready is True
    res = iso.analyze(_sample("orders", rps=20.0, p95_ms=800.0, error_rate=0.4, memory_mb=240.0))
    assert res["ready"] is True
    assert res["anomalous"] is True


def test_gemini_valid_invalid_and_timeout_handling() -> None:
    detector = IncidentDetector()
    inc = detector.detect(
        [
            _sample("gateway", depends_on=["orders"], error_rate=0.35),
            _sample("orders", depends_on=["inventory"], error_rate=0.35, p95_ms=520.0, log_signatures=["worker_pool_exhausted"]),
            _sample("inventory"),
        ]
    )
    assert inc is not None

    async def _valid_transport(_prompt: str, _timeout: float) -> tuple[str, int]:
        return (
            json.dumps(
                {
                    "root_cause": "Orders worker pool exhausted",
                    "evidence_ids": [inc.evidence[0].id],
                    "action": {"type": "restart", "service": "orders", "target_version": None},
                    "fallback": None,
                }
            ),
            350,
        )

    diag = AIDiagnostician(gemini=GeminiProvider(transport=_valid_transport))
    plan = asyncio.run(diag.diagnose(inc))
    assert plan is not None
    assert plan.source == PlanSource.GEMINI
    assert plan.action.service == "orders"

    async def _invented_ev_transport(_prompt: str, _timeout: float) -> tuple[str, int]:
        return (
            json.dumps(
                {
                    "root_cause": "Hallucinated root cause",
                    "evidence_ids": ["e999"],
                    "action": {"type": "restart", "service": "orders", "target_version": None},
                    "fallback": None,
                }
            ),
            120,
        )

    diag_bad = AIDiagnostician(gemini=GeminiProvider(transport=_invented_ev_transport))
    plan_fb = asyncio.run(diag_bad.diagnose(inc))
    assert plan_fb is not None
    assert plan_fb.source == PlanSource.FALLBACK

    async def _slow_transport(_prompt: str, _timeout: float) -> tuple[str, int]:
        await asyncio.sleep(1.0)
        return "{}", 0

    diag_timeout = AIDiagnostician(
        gemini=GeminiProvider(timeout_seconds=0.05, transport=_slow_transport)
    )
    plan_timeout = asyncio.run(diag_timeout.diagnose(inc))
    assert plan_timeout is not None
    assert plan_timeout.source == PlanSource.FALLBACK


def test_adaption_provider_disabled_by_default(monkeypatch) -> None:
    monkeypatch.delenv("ADAPTION_ENABLED", raising=False)
    monkeypatch.delenv("ADAPTION_API_KEY", raising=False)
    provider = AdaptionProvider()
    assert provider.is_available() is False
    assert provider.capabilities()["advisory_only"] is True


def test_trained_rcaeval_models_load_and_abstention_works() -> None:
    if_path = Path("data/models/isolation_forest.pkl")
    rf_path = Path("data/models/random_forest_rca.pkl")
    if not (if_path.exists() and rf_path.exists()):
        pytest.skip("RCAEval artifacts not generated")

    iso = IsolationForestSpecialist(model_path=str(if_path))
    rf = RandomForestRCASpecialist(model_path=str(rf_path))
    assert iso.info.ready is True
    assert rf.info.ready is True

    # Missing runtime features triggers abstention cleanly
    res_missing = rf.classify_window({k: float("nan") for k in FEATURE_NAMES})
    assert res_missing["abstained"] is True
    assert res_missing["accepted"] is False

    # Contradicting evidence triggers abstention even on high-score prediction
    detector = IncidentDetector()
    inc_v2 = detector.detect(
        [
            _sample("gateway", depends_on=["orders"], error_rate=0.4),
            _sample("orders", version="v2", depends_on=["inventory"], error_rate=0.4, log_signatures=["checkout_handler_error"]),
            _sample("inventory"),
        ]
    )
    assert inc_v2 is not None
    cpu_spike_feats = {k: 1.0 for k in FEATURE_NAMES}
    cpu_spike_feats["cpu_ratio"] = 10.0
    cpu_spike_feats["cpu_mean"] = 90.0
    res_contra = rf.classify_window(cpu_spike_feats, incident=inc_v2)
    assert res_contra["abstained"] is True
    assert "contradicts" in res_contra["reason"] or "threshold" in res_contra["reason"]

    # Shared runtime feature extraction matches schema
    base = HealthyBaseline(cpu_median=5.0, cpu_mad=0.5, mem_median_mb=64.0, mem_mad_mb=1.0, latency_median_ms=30.0, latency_mad_ms=2.0, rps_median=2.0, sample_count=10)
    hist = [_sample("orders", cpu_pct=92.0, p95_ms=40.0) for _ in range(4)]
    live_feats = extract_telemetry_window_features(hist, base)
    assert live_feats is not None
    assert set(live_feats.keys()) == set(FEATURE_NAMES)


def test_gemini_circuit_breaker_daily_vs_per_minute_and_persistence(tmp_path) -> None:
    from datetime import datetime, timedelta, timezone
    from backend.db import OperationalDB

    now = [datetime(2026, 12, 6, 12, 0, 0, tzinfo=timezone.utc)]
    db = OperationalDB(db_path=str(tmp_path / "breaker.db"))
    det = IncidentDetector()
    inc1 = det.detect(
        [_sample("gateway", depends_on=["orders"]), _sample("orders", depends_on=["inventory"], error_rate=0.4, log_signatures=["pool_exhausted"]), _sample("inventory")]
    )
    inc2 = det.detect(
        [_sample("gateway", depends_on=["orders"]), _sample("orders", depends_on=["inventory"], error_rate=0.4, log_signatures=["pool_exhausted"]), _sample("inventory")]
    )
    assert inc1 is not None and inc2 is not None

    calls = {"count": 0}

    def _per_min_fail(_prompt: str, _timeout: float):
        calls["count"] += 1
        raise RuntimeError("429 RESOURCE_EXHAUSTED PerMinute retry in 15s {'retryDelay': '15s'}")

    gp = GeminiProvider(
        transport=_per_min_fail,
        state_loader=lambda: db.load_provider_state("gemini_flash"),
        state_saver=lambda st: db.save_provider_state("gemini_flash", st),
        clock=lambda: now[0],
    )
    assert asyncio.run(gp.diagnose(inc1, {"history": []})) is None
    assert calls["count"] == 1
    assert gp.breaker_status == "rate_limited"
    assert gp.quota_status()["quota_scope"] == "per_minute"
    assert gp.is_available() is False

    # Open breaker prevents second network call until retryDelay expires
    assert asyncio.run(gp.diagnose(inc2, {"history": []})) is None
    assert calls["count"] == 1
    assert gp.blocked_calls_skipped == 1

    # Advance past 15s cooldown -> breaker resets to available
    now[0] = now[0] + timedelta(seconds=20)
    assert gp.is_available() is True

    # Simulate Daily Free Tier exhaustion -> persists across restart
    def _daily_fail(_prompt: str, _timeout: float):
        calls["count"] += 1
        raise RuntimeError(
            "429 RESOURCE_EXHAUSTED GenerateRequestsPerDayPerProjectPerModel-FreeTier retryDelay: '36000s'"
        )

    gp2 = GeminiProvider(
        transport=_daily_fail,
        state_loader=lambda: db.load_provider_state("gemini_flash"),
        state_saver=lambda st: db.save_provider_state("gemini_flash", st),
        clock=lambda: now[0],
    )
    assert asyncio.run(gp2.check_availability_once())["status"] == "daily_quota_exhausted"
    assert calls["count"] == 2

    # Simulated controller restart loads persisted daily exhaustion
    gp_restarted = GeminiProvider(
        transport=_daily_fail,
        state_loader=lambda: db.load_provider_state("gemini_flash"),
        state_saver=lambda st: db.save_provider_state("gemini_flash", st),
        clock=lambda: now[0] + timedelta(minutes=5),
    )
    assert gp_restarted.is_available() is False
    assert gp_restarted.quota_status()["status"] == "daily_quota_exhausted"
    assert gp_restarted.quota_status()["quota_scope"] == "daily"
    db.close()


def test_gemini_max_one_call_per_unresolved_incident_and_fallback(tmp_path) -> None:
    from backend.db import OperationalDB

    det = IncidentDetector()
    inc = det.detect(
        [_sample("gateway", depends_on=["orders"]), _sample("orders", depends_on=["inventory"], error_rate=0.4, log_signatures=["pool_exhausted"]), _sample("inventory")]
    )
    assert inc is not None

    calls = {"count": 0}

    def _invalid_then_fail(_prompt: str, _timeout: float):
        calls["count"] += 1
        return "not-json", 5

    gp = GeminiProvider(transport=_invalid_then_fail)
    router = ModelRouter(gemini=gp)
    plan1, meta1 = asyncio.run(
        router.route(inc, {"tier": "miss", "plan": None}, [], benchmark_mode="memory_adaptive")
    )
    assert plan1 is not None
    assert plan1.source == PlanSource.FALLBACK
    assert meta1.llm_used is True
    assert calls["count"] == 1

    # Second route for the SAME unresolved incident must NOT call Gemini again
    plan2, meta2 = asyncio.run(
        router.route(inc, {"tier": "miss", "plan": None}, [], benchmark_mode="memory_adaptive")
    )
    assert plan2 is not None
    assert plan2.source == PlanSource.FALLBACK
    assert meta2.llm_used is False
    assert meta2.llm_call_avoided is True
    assert calls["count"] == 1

    # Recent ESCALATED fingerprint suppresses 2s polling loop storms
    db = OperationalDB(db_path=str(tmp_path / "escalated.db"))
    db.create_incident(inc)
    from backend.schemas import IncidentState

    db.update_incident_state(inc.id, IncidentState.ESCALATED)
    assert db.has_recent_escalated_fingerprint(inc.fingerprint, cooldown_seconds=60.0) is True
    db.close()


def test_poll_once_suppresses_continuous_escalation_beyond_60s_then_redetects_after_clear(tmp_path) -> None:
    import httpx
    from backend.main import SentinelController
    from infra.adapter import InfraAdapter

    state = {"fault": True}

    async def _collect(svc: str) -> dict:
        if svc == "orders" and state["fault"]:
            return {
                "service": "orders",
                "version": "v1",
                "config_revision": "demo-1",
                "depends_on": ["inventory"],
                "health": "up",
                "requests": 20,
                "rps": 2.0,
                "p95_ms": 950.0,
                "error_rate": 0.45,
                "cpu_pct": 2.0,
                "memory_mb": 50.0,
                "log_signatures": ["worker_pool_exhausted"],
            }
        return {
            "service": svc,
            "version": "v1",
            "config_revision": "demo-1",
            "depends_on": ["orders"] if svc == "gateway" else (["inventory"] if svc == "orders" else []),
            "health": "up",
            "requests": 20,
            "rps": 2.0,
            "p95_ms": 20.0,
            "error_rate": 0.0,
            "cpu_pct": 0.5,
            "memory_mb": 50.0,
            "log_signatures": [],
        }

    class _MockAdapter(InfraAdapter):
        async def collect(self, service: str):
            return await _collect(service)

        async def execute(self, action, attempt_id: str):
            return {"ok": False, "detail": "Simulated failure for escalation"}

    ctrl = SentinelController(
        db_path=str(tmp_path / "storm.db"),
        adapter=_MockAdapter(infra_mode="http"),
        enable_background=False,
    )
    # Disable fallback & Gemini so incident escalates cleanly
    ctrl.router.gemini._api_key = ""  # type: ignore[attr-defined]
    ctrl.router.gemini.api_key = ""
    ctrl.router.gemini._transport = None
    ctrl.router.fallback_provider.diagnose = lambda *_a, **_kw: asyncio.sleep(0, result=None)  # type: ignore[method-assign]

    async def _run() -> None:
        # Warm healthy baseline first
        state["fault"] = False
        for _ in range(5):
            await ctrl.poll_once(wait_for_workflow=True)
        assert len(ctrl.db.list_incidents()) == 0

        # Persistent fault creates 1 ESCALATED incident and never storms on subsequent polls
        state["fault"] = True
        for _ in range(5):
            await ctrl.poll_once(wait_for_workflow=True)
        incs_during = ctrl.db.list_incidents()
        assert len(incs_during) == 1
        assert incs_during[0].state.value == "ESCALATED"

        # Fault clears cleanly -> healthy poll resets suppression
        state["fault"] = False
        ctrl.detector.statistical.reset_streaks()
        await ctrl.poll_once(wait_for_workflow=True)

        # New genuinely recurring fault after healthy period IS detected immediately
        state["fault"] = True
        for _ in range(3):
            await ctrl.poll_once(wait_for_workflow=True)
        assert len(ctrl.db.list_incidents()) == 2

    asyncio.run(_run())
    ctrl.db.close()


def test_service_down_recovers_deterministically_despite_stale_negative_memory() -> None:
    from backend.router import ModelRouter
    from backend.schemas import ActionType, EvidenceItem, Incident, IncidentContext, PlanSource, utc_now_iso

    gemini_called = {"n": 0}

    async def _gemini(_prompt: str, _timeout: float) -> tuple[str, int]:
        gemini_called["n"] += 1
        return "{}", 0

    router = ModelRouter(gemini=GeminiProvider(transport=_gemini))
    inc = Incident(
        id="inc-down-neg-mem",
        created_at=utc_now_iso(),
        root_service="inventory",
        affected_services=["gateway", "orders", "inventory"],
        symptom="service_down",
        version="v1",
        config_revision="demo-1",
        fingerprint="a" * 64,
        evidence=[EvidenceItem(id="e1", kind="health", detail="inventory health probe failed 2 consecutive times")],
        context=IncidentContext(
            dependency_health={},
            traffic_band="unknown",
            log_signatures=["health_probe_failed"],
        ),
    )

    async def _run() -> None:
        plan, meta = await router.route(
            inc,
            {"tier": "miss", "plan": None, "reason": "Negative memory blocked cache"},
            [],
            suppressed_actions={"restart"},
        )
        assert plan is not None
        assert plan.action.type == ActionType.RESTART
        assert plan.action.service == "inventory"
        assert meta.selected_model == "local_specialist_provider"
        assert meta.source_enum == PlanSource.SPECIALIST
        assert meta.llm_used is False
        assert gemini_called["n"] == 0

    asyncio.run(_run())


def test_detector_defers_upstream_error_while_dependency_recovery_active() -> None:
    det = IncidentDetector()
    # Warm orders healthy baseline first
    for _ in range(3):
        inv = det.normalizer.normalize(
            {
                "service": "inventory",
                "version": "v1",
                "config_revision": "demo-1",
                "depends_on": [],
                "health": "up",
                "requests": 60,
                "rps": 2.0,
                "p95_ms": 15.0,
                "error_rate": 0.0,
                "log_signatures": [],
                "timestamp": utc_now_iso(),
            }
        )
        orders = det.normalizer.normalize(
            {
                "service": "orders",
                "version": "v1",
                "config_revision": "demo-1",
                "depends_on": ["inventory"],
                "health": "up",
                "requests": 60,
                "rps": 2.0,
                "p95_ms": 30.0,
                "error_rate": 0.0,
                "log_signatures": [],
                "timestamp": utc_now_iso(),
            }
        )
        det.detect([inv, orders], active_root_services=set())

    # While inventory is active (EXECUTING/VERIFYING), lingering errors on upstream orders must defer
    inv_recovered = det.normalizer.normalize(
        {
            "service": "inventory",
            "version": "v1",
            "config_revision": "demo-1",
            "depends_on": [],
            "health": "up",
            "requests": 10,
            "rps": 0.3,
            "p95_ms": 15.0,
            "error_rate": 0.0,
            "log_signatures": [],
            "timestamp": utc_now_iso(),
        }
    )
    orders_stale_err = det.normalizer.normalize(
        {
            "service": "orders",
            "version": "v1",
            "config_revision": "demo-1",
            "depends_on": ["inventory"],
            "health": "up",
            "requests": 60,
            "rps": 2.0,
            "p95_ms": 30.0,
            "error_rate": 0.40,
            "log_signatures": ["downstream_inventory_unreachable"],
            "timestamp": utc_now_iso(),
        }
    )
    assert det.detect([inv_recovered, orders_stale_err], active_root_services={"inventory"}) is None
