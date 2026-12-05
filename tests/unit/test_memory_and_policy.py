"""Unit tests for hierarchical memory (L1/L2/L3), trust scoring, negative memory, and safety policy."""

from __future__ import annotations

import uuid

from backend.db import OperationalDB, compute_trust_score
from backend.fingerprint import compute_fingerprint
from backend.memory import HierarchicalMemory
from backend.policy import SafetyPolicy
from backend.schemas import (
    ActionSpec,
    ActionType,
    EvidenceItem,
    Incident,
    IncidentContext,
    Plan,
    PlanSource,
    utc_now_iso,
)


def _make_incident(
    *,
    service: str = "orders",
    version: str = "v1",
    config_revision: str = "demo-1",
    symptom: str = "latency_spike",
    sigs: list[str] | None = None,
    dep_health: dict[str, str] | None = None,
    traffic_band: str = "normal",
    vec: list[float | None] | None = None,
    mask: list[int] | None = None,
) -> Incident:
    log_sigs = sigs if sigs is not None else ["high_latency_detected"]
    deps = dep_health if dep_health is not None else {"inventory": "up"}
    fp, _ = compute_fingerprint(
        service=service,
        version=version,
        config_revision=config_revision,
        symptom=symptom,
        log_signatures=log_sigs,
        dependency_health=deps,  # type: ignore[arg-type]
        traffic_band=traffic_band,  # type: ignore[arg-type]
    )
    return Incident(
        id=str(uuid.uuid4()),
        created_at=utc_now_iso(),
        root_service=service,  # type: ignore[arg-type]
        affected_services=[service],  # type: ignore[arg-type]
        symptom=symptom,
        version=version,
        config_revision=config_revision,
        fingerprint=fp,
        evidence=[EvidenceItem(id="e1", kind="metric", detail="p95=800ms")],
        context=IncidentContext(
            dependency_health=deps,  # type: ignore[arg-type]
            traffic_band=traffic_band,  # type: ignore[arg-type]
            log_signatures=log_sigs,
            feature_vector=vec or [4.0, 0.05, 1.0, 0.2, 1.0],
            feature_mask=mask or [1, 1, 1, 1, 1],
        ),
    )


def _restart_plan(incident: Incident, source: PlanSource = PlanSource.GEMINI) -> Plan:
    return Plan(
        incident_id=incident.id,
        root_cause="Transient overload",
        evidence_ids=["e1"],
        source=source,
        action=ActionSpec(type=ActionType.RESTART, service=incident.root_service),
        fallback=None,
    )


def test_fingerprint_excludes_timestamps_and_exact_metrics() -> None:
    fp1, canonical1 = compute_fingerprint(
        "orders", "v1", "demo-1", "latency_spike", ["b", "a"], {"inventory": "up"}, "normal"
    )
    fp2, canonical2 = compute_fingerprint(
        "orders", "v1", "demo-1", "latency_spike", ["a", "b"], {"inventory": "up"}, "normal"
    )
    assert fp1 == fp2
    assert canonical1 == canonical2


def test_trust_score_and_promotion_policies(tmp_path) -> None:
    assert compute_trust_score(0, 0) == 0.5
    assert compute_trust_score(3, 0) == 0.8

    db = OperationalDB(db_path=str(tmp_path / "mem.db"))
    mem_mvp = HierarchicalMemory(db=db, promotion_policy="mvp")
    inc = _make_incident()
    plan = _restart_plan(inc)

    mem_mvp.record_outcome(inc, plan, success=True)
    hit = mem_mvp.lookup(inc)
    assert hit["tier"] == "l1"

    # Enhanced policy requires >=3 successes and trust >= 0.80
    mem_enh = HierarchicalMemory(db=db, promotion_policy="enhanced")
    assert mem_enh.lookup(_make_incident())["tier"] != "l1"
    mem_enh.record_outcome(inc, plan, success=True)  # 2
    assert len(mem_enh.l1_cache) == 0
    mem_enh.record_outcome(inc, plan, success=True)  # 3 -> T=(3+1)/(3+2)=0.80
    assert len(mem_enh.l1_cache) == 1
    db.close()


def test_l2_similarity_and_context_mismatch_rejection(tmp_path) -> None:
    db = OperationalDB(db_path=str(tmp_path / "l2.db"))
    mem = HierarchicalMemory(db=db, promotion_policy="mvp")

    inc1 = _make_incident(traffic_band="normal", vec=[4.0, 0.2, 1.0, 0.2, 1.0])
    mem.record_outcome(inc1, _restart_plan(inc1), success=True)

    # Different traffic band -> L1 miss, L2 similarity match with identical causal context
    inc2 = _make_incident(traffic_band="high", vec=[4.1, 0.21, 1.05, 0.22, 1.0])
    res_l2 = mem.lookup(inc2)
    assert res_l2["tier"] == "l2"
    assert res_l2["similarity_score"] >= 0.90

    # T11: Similar metrics but different config_revision / log signature -> rejected!
    inc_mismatch = _make_incident(
        config_revision="demo-2",
        sigs=["different_error_sig"],
        vec=[4.0, 0.2, 1.0, 0.2, 1.0],
    )
    res_miss = mem.lookup(inc_mismatch)
    assert res_miss["tier"] == "miss"
    db.close()


def test_negative_memory_suppresses_equivalent_context_only(tmp_path) -> None:
    db = OperationalDB(db_path=str(tmp_path / "neg.db"))
    mem = HierarchicalMemory(db=db, promotion_policy="mvp")

    inc_v2 = _make_incident(version="v2", sigs=["checkout_handler_error"])
    plan = _restart_plan(inc_v2)

    mem.record_outcome(inc_v2, plan, success=False)
    assert "restart" in mem.suppressed_actions(inc_v2)
    assert mem.lookup(inc_v2)["tier"] == "miss"

    # Must NOT globally blacklist restart for unrelated v1 context
    inc_v1 = _make_incident(version="v1", sigs=["high_latency_detected"])
    assert "restart" not in mem.suppressed_actions(inc_v1)
    db.close()


def test_safety_policy_rules() -> None:
    policy = SafetyPolicy(max_attempts_per_incident=2, cooldown_seconds=30.0)
    inc = _make_incident(version="v2")

    # Scale disabled in P0
    scale_dec = policy.evaluate(
        inc, ActionSpec(type=ActionType.SCALE, service="orders"), prior_attempts=[]
    )
    assert scale_dec.allowed is False

    # Rollback requires explicit approval
    rb_dec = policy.evaluate(
        inc,
        ActionSpec(type=ActionType.ROLLBACK, service="orders", target_version="v1"),
        prior_attempts=[],
    )
    assert rb_dec.allowed is True
    assert rb_dec.requires_approval is True

    # Repeated identical action blocked within one incident
    restart_act = ActionSpec(type=ActionType.RESTART, service="orders")
    rep_dec = policy.evaluate(inc, restart_act, prior_attempts=[restart_act])
    assert rep_dec.allowed is False

    # Cooldown enforced for new action on same service
    policy.record_execution("orders")
    cd_dec = policy.evaluate(
        _make_incident(version="v1"),
        ActionSpec(type=ActionType.RESTART, service="orders"),
        prior_attempts=[],
        is_fallback=False,
    )
    assert cd_dec.allowed is False
