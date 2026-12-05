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


def test_adaption_provider_disabled_by_default() -> None:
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
