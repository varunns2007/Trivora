"""Unit tests for detection, dependency RCA, specialist models, Gemini validation, and routing."""

from __future__ import annotations

import asyncio
import json

import pytest

from backend.ai import AIDiagnostician, EvidenceValidator
from backend.detector import IncidentDetector
from backend.intelligence.providers.adaption_interface import AdaptionProvider
from backend.intelligence.providers.gemini import GeminiProvider
from backend.intelligence.registry import ModelRegistry
from backend.intelligence.specialists.isolation_forest import IsolationForestSpecialist
from backend.intelligence.specialists.trend_predictor import ResourceTrendPredictor
from backend.router import ModelRouter
from backend.schemas import ActionType, PlanSource, Telemetry, utc_now_iso
from backend.telemetry import TelemetryNormalizer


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
    # First down probe should not yet trigger 2-consecutive-probe outage on inventory alone,
    # Wait: gateway/orders have error_rate > 0.10 immediately; on second probe inventory is down 2x
    inc1 = detector.detect(batch)
    detector.statistical.reset_streaks()
    # Simulate two probes
    detector.detect([_sample("inventory", health="down", requests=0, rps=None, p95_ms=None, error_rate=None)])
    inc2 = detector.detect(batch)
    assert inc2 is not None
    assert inc2.root_service == "inventory"
    assert "gateway" in inc2.affected_services
    assert "orders" in inc2.affected_services
    assert inc1 is not None  # error_rate rule still detects upstream if inventory only 1 probe down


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
    # Incident samples must NOT train the model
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


def test_trend_predictor_detects_memory_growth() -> None:
    predictor = ResourceTrendPredictor(memory_threshold_mb=150.0, min_points=8)
    history = [_sample("orders", memory_mb=80.0 + i * 5.0) for i in range(10)]
    res = predictor.analyze(history)
    assert res["ready"] is True
    assert res["warning"] is True
    assert res["slope_mb_per_sample"] > 4.0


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

    # Valid Gemini structured response
    async def _valid_transport(_prompt: str, _timeout: float) -> tuple[str, int]:
        return (
            json.dumps(
                {
                    "root_cause": "Orders worker pool saturated",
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

    # Invalid Gemini response (invented evidence ID) -> rejected -> deterministic fallback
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

    # T09: Gemini timeout -> deterministic fallback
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
    assert provider.enabled is False
    assert provider.is_available() is False
    assert provider.capabilities()["implemented_live"] is False


def test_train_isolation_and_random_forest_from_dataset(tmp_path) -> None:
    import csv
    from backend.intelligence.specialists.random_forest_rca import RandomForestRCASpecialist
    from scripts.train_models import train_with_progress

    csv_path = tmp_path / "ops_dataset.csv"
    with csv_path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow(["service", "version", "health", "rps", "p95_ms", "error_rate", "cpu_pct", "memory_mb", "dep_down_count", "root_cause", "action"])
        for i in range(15):
            writer.writerow(["orders", "v1", "up", 2.0, 30.0 + (i % 5), 0.0, 12.0, 70.0, 0, "healthy", ""])
        for i in range(15):
            writer.writerow(["orders", "v1", "up", 2.0, 520.0 + i, 0.35, 88.0, 140.0, 0, "worker_pool_exhaustion", "restart"])
        for i in range(15):
            writer.writerow(["orders", "v2", "up", 2.0, 190.0 + i, 0.45, 30.0, 95.0, 0, "checkout_regression_v2", "rollback"])

    if_out = tmp_path / "if.pkl"
    rf_out = tmp_path / "rf.pkl"
    summary = train_with_progress(
        csv_path,
        if_out=if_out,
        rf_out=rf_out,
        if_trees=20,
        rf_trees=20,
        tick_seconds=0.05,
    )
    assert summary["healthy_rows"] == 15
    assert summary["labeled_incident_rows"] == 30
    assert if_out.exists()
    assert rf_out.exists()

    iso_loaded = IsolationForestSpecialist(model_path=str(if_out))
    assert iso_loaded.info.ready is True

    rf_loaded = RandomForestRCASpecialist(model_path=str(rf_out))
    assert rf_loaded.info.ready is True

    detector = IncidentDetector()
    inc = detector.detect(
        [
            _sample("gateway", depends_on=["orders"], error_rate=0.35),
            _sample("orders", depends_on=["inventory"], error_rate=0.35, p95_ms=540.0, memory_mb=140.0, log_signatures=["worker_pool_exhausted"]),
            _sample("inventory"),
        ]
    )
    assert inc is not None

    reg = ModelRegistry()
    reg.register_specialist(rf_loaded)
    router = ModelRouter(registry=reg)
    plan, meta = asyncio.run(router.route(inc, {"tier": "miss", "plan": None}, history=[]))
    assert plan is not None
    assert meta.selected_model == "random_forest_rca"
    assert plan.action.type == ActionType.RESTART
    assert plan.action.service == "orders"
