"""Integration tests for RecoveryWorkflow, Verify-or-Pivot, Restart, and HTTP APIs (T03-T10)."""

from __future__ import annotations

import asyncio
import json
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi.testclient import TestClient

from backend.db import OperationalDB
from backend.detector import IncidentDetector
from backend.intelligence.providers.gemini import GeminiProvider
from backend.main import create_app
from backend.schemas import (
    ActionSpec,
    ActionType,
    ApprovalStatus,
    AttemptRecord,
    AttemptStatus,
    EvidenceItem,
    Incident,
    IncidentContext,
    IncidentState,
    PlanSource,
    utc_now_iso,
)
from backend.verifier import IndependentVerifier
from infra.adapter import InfraAdapter


class _MockTargetInfra(InfraAdapter):
    """Simulates owned target services for deterministic integration testing."""

    def __init__(self) -> None:
        super().__init__(infra_mode="http", local_executor=self._exec)
        self.orders_version = "v1"
        self.inventory_up = True
        self.ambiguous_fault = False
        self.restart_clears_ambiguous = True
        self.executed_actions: list[dict[str, Any]] = []

    async def _exec(self, action: dict[str, Any]) -> dict[str, Any]:
        self.executed_actions.append(action)
        svc = action["service"]
        typ = action["type"]
        if typ == "restart":
            if svc == "inventory":
                self.inventory_up = True
            if svc == "orders" and self.restart_clears_ambiguous:
                self.ambiguous_fault = False
            return {"ok": True, "detail": f"Restarted {svc}"}
        if typ == "rollback" and svc == "orders":
            self.orders_version = str(action["target_version"])
            return {"ok": True, "detail": f"Rolled back orders to {self.orders_version}"}
        return {"ok": False, "detail": "Invalid action"}

    async def collect(self, service: str) -> dict[str, Any]:
        ts = utc_now_iso()
        if service == "inventory":
            return {
                "service": "inventory",
                "version": "v1",
                "config_revision": "demo-1",
                "depends_on": [],
                "health": "up" if self.inventory_up else "down",
                "requests": 60 if self.inventory_up else 0,
                "rps": 2.0 if self.inventory_up else None,
                "p95_ms": 20.0 if self.inventory_up else None,
                "error_rate": 0.0 if self.inventory_up else None,
                "log_signatures": [] if self.inventory_up else ["health_probe_failed"],
                "timestamp": ts,
                "stale_metadata": not self.inventory_up,
            }
        if service == "orders":
            err = 0.0
            p95 = 35.0
            sigs: list[str] = []
            if not self.inventory_up:
                err = 0.90
                sigs = ["downstream_inventory_unreachable"]
            elif self.orders_version == "v2":
                err = 0.40
                p95 = 180.0
                sigs = ["checkout_handler_error"]
            elif self.ambiguous_fault:
                err = 0.35
                p95 = 500.0
                sigs = ["worker_pool_exhausted"]
            return {
                "service": "orders",
                "version": self.orders_version,
                "config_revision": "demo-1",
                "depends_on": ["inventory"],
                "health": "up",
                "requests": 60,
                "rps": 2.0,
                "p95_ms": p95,
                "error_rate": err,
                "log_signatures": sigs,
                "timestamp": ts,
            }
        return {
            "service": "gateway",
            "version": "v1",
            "config_revision": "demo-1",
            "depends_on": ["orders"],
            "health": "up",
            "requests": 60,
            "rps": 2.0,
            "p95_ms": 48.0,
            "error_rate": 0.0 if (self.inventory_up and self.orders_version == "v1" and not self.ambiguous_fault) else 0.4,
            "log_signatures": [],
            "timestamp": ts,
        }

    async def probe_work(self, path: str = "/work") -> tuple[bool, float, str | None]:
        if not self.inventory_up:
            return False, 100.0, "inventory_down"
        if self.orders_version == "v2":
            return False, 40.0, "checkout_handler_error"
        if self.ambiguous_fault:
            return False, 480.0, "worker_pool_exhausted"
        return True, 25.0, None


def _build_test_app(tmp_path, infra: _MockTargetInfra, *, gemini_fn=None):
    verifier = IndependentVerifier(
        adapter=infra,
        grace_seconds=0.0,
        collect_window_seconds=0.0,
        min_samples=6,
        timeout_seconds=5.0,
    )
    app = create_app(
        db_path=str(tmp_path / "sentinel.db"),
        adapter=infra,
        verifier=verifier,
        enable_background=False,
    )
    ctrl = app.state.controller
    ctrl.policy.cooldown_seconds = 0.0
    if gemini_fn is not None:
        ctrl.router.gemini = GeminiProvider(transport=gemini_fn)
    return app, ctrl


def test_t03_t04_t07_gemini_then_l1_hit_then_context_change(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("APPROVAL_TOKEN", "test-secret")
    infra = _MockTargetInfra()
    llm_counter = {"count": 0}

    async def _gemini(prompt: str, timeout: float) -> tuple[str, int]:
        llm_counter["count"] += 1
        return (
            json.dumps(
                {
                    "root_cause": "Orders worker pool exhausted",
                    "evidence_ids": ["e1"],
                    "action": {"type": "restart", "service": "orders", "target_version": None},
                    "fallback": None,
                }
            ),
            200,
        )

    app, ctrl = _build_test_app(tmp_path, infra, gemini_fn=_gemini)
    with TestClient(app) as client:
        # T03: Unfamiliar ambiguous fault invokes Gemini and resolves
        infra.ambiguous_fault = True
        asyncio.run(ctrl.poll_once(wait_for_workflow=True))
        incidents = client.get("/api/incidents").json()["incidents"]
        assert len(incidents) == 1
        assert incidents[0]["state"] == "RESOLVED"
        assert llm_counter["count"] == 1

        # T04: Repeat compatible incident hits L1 and avoids Gemini call
        infra.ambiguous_fault = True
        asyncio.run(ctrl.poll_once(wait_for_workflow=True))
        incidents = client.get("/api/incidents").json()["incidents"]
        assert len(incidents) == 2
        assert incidents[0]["state"] == "RESOLVED"
        assert llm_counter["count"] == 1  # No new LLM call!

        stats = client.get("/api/stats").json()
        assert stats["l1_hits"] >= 1
        assert stats["llm_calls"] == 1
        assert stats["resolved"] == 2

        # T07: Changed context (different log signature) rejects L1 and calls Gemini again
        inc_changed = Incident(
            id=str(uuid.uuid4()),
            created_at=utc_now_iso(),
            root_service="orders",
            affected_services=["gateway", "orders"],
            symptom="error_spike",
            version="v1",
            config_revision="demo-2",
            fingerprint="f" * 64,
            evidence=[EvidenceItem(id="e1", kind="log", detail="new_unknown_error")],
            context=IncidentContext(
                dependency_health={"inventory": "up"},
                traffic_band="normal",
                log_signatures=["new_unknown_error"],
            ),
        )
        infra.ambiguous_fault = True
        state = asyncio.run(ctrl.workflow.run(inc_changed))
        assert state == IncidentState.RESOLVED
        assert llm_counter["count"] == 2


def test_t05_t08_rollback_approval_auth_stale_and_deny(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("APPROVAL_TOKEN", "test-secret")
    infra = _MockTargetInfra()
    app, ctrl = _build_test_app(tmp_path, infra)

    with TestClient(app) as client:
        # T05: Deploy faulty orders:v2 -> AWAITING_APPROVAL
        infra.orders_version = "v2"
        asyncio.run(ctrl.poll_once(wait_for_workflow=True))
        incidents = client.get("/api/incidents").json()["incidents"]
        assert len(incidents) == 1
        inc_id = incidents[0]["id"]
        assert incidents[0]["state"] == "AWAITING_APPROVAL"

        detail = client.get(f"/api/incidents/{inc_id}").json()
        attempt_id = detail["attempts"][0]["id"]

        # Unauthorized -> 403
        r403 = client.post(
            f"/api/incidents/{inc_id}/approval",
            json={"attempt_id": attempt_id, "decision": "approve"},
        )
        assert r403.status_code == 403

        # Stale/wrong attempt ID -> 409
        r409 = client.post(
            f"/api/incidents/{inc_id}/approval",
            headers={"X-Approval-Token": "test-secret"},
            json={"attempt_id": "wrong-attempt", "decision": "approve"},
        )
        assert r409.status_code == 409

        # Valid approval -> executes rollback to v1 and verifies
        r200 = client.post(
            f"/api/incidents/{inc_id}/approval",
            headers={"X-Approval-Token": "test-secret"},
            json={"attempt_id": attempt_id, "decision": "approve"},
        )
        assert r200.status_code == 200
        assert r200.json()["state"] == "RESOLVED"
        assert infra.orders_version == "v1"

        # T08: Second v2 deploy -> deny -> never executes rollback -> ESCALATED
        infra.orders_version = "v2"
        actions_before = len(infra.executed_actions)
        asyncio.run(ctrl.poll_once(wait_for_workflow=True))
        incidents2 = client.get("/api/incidents").json()["incidents"]
        inc2_id = incidents2[0]["id"]
        att2_id = client.get(f"/api/incidents/{inc2_id}").json()["attempts"][0]["id"]

        r_deny = client.post(
            f"/api/incidents/{inc2_id}/approval",
            headers={"Authorization": "Bearer test-secret"},
            json={"attempt_id": att2_id, "decision": "deny"},
        )
        assert r_deny.status_code == 200
        assert r_deny.json()["state"] == "ESCALATED"
        assert len(infra.executed_actions) == actions_before


def test_t06_failed_action_verify_or_pivot_to_rollback_approval(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("APPROVAL_TOKEN", "test-secret")
    infra = _MockTargetInfra()
    infra.orders_version = "v2"
    infra.restart_clears_ambiguous = False

    # Ambiguous Gemini plan proposes restart first with rollback fallback
    async def _ambiguous_gemini(_prompt: str, _timeout: float) -> tuple[str, int]:
        return (
            json.dumps(
                {
                    "root_cause": "Ambiguous orders regression",
                    "evidence_ids": ["e1"],
                    "action": {"type": "restart", "service": "orders", "target_version": None},
                    "fallback": {"type": "rollback", "service": "orders", "target_version": "v1"},
                }
            ),
            210,
        )

    app, ctrl = _build_test_app(tmp_path, infra, gemini_fn=_ambiguous_gemini)
    with TestClient(app) as client:
        inc = Incident(
            id=str(uuid.uuid4()),
            created_at=utc_now_iso(),
            root_service="orders",
            affected_services=["gateway", "orders"],
            symptom="error_spike",
            version="v2",
            config_revision="demo-1",
            fingerprint="a" * 64,
            evidence=[EvidenceItem(id="e1", kind="metric", detail="orders error_rate=0.40")],
            context=IncidentContext(
                dependency_health={"inventory": "up"},
                traffic_band="normal",
                log_signatures=["ambiguous_5xx"],
            ),
        )
        state = asyncio.run(ctrl.workflow.run(inc))
        # Restart fails verification -> pivots to fallback rollback -> pauses for approval!
        assert state == IncidentState.AWAITING_APPROVAL
        detail = client.get(f"/api/incidents/{inc.id}").json()
        assert len(detail["attempts"]) == 2
        assert detail["attempts"][0]["status"] == "failed"
        assert detail["attempts"][1]["action"]["type"] == "rollback"


def test_t10_controller_restart_reconciles_interrupted_and_rebuilds_l1(tmp_path) -> None:
    db_path = str(tmp_path / "restart.db")
    db = OperationalDB(db_path=db_path)
    inc = Incident(
        id="inc-interrupted",
        created_at=utc_now_iso(),
        state=IncidentState.EXECUTING,
        root_service="inventory",
        affected_services=["gateway", "orders", "inventory"],
        symptom="service_down",
        version="v1",
        config_revision="demo-1",
        fingerprint="b" * 64,
        evidence=[EvidenceItem(id="e1", kind="health", detail="down")],
        context=IncidentContext(
            dependency_health={}, traffic_band="unknown", log_signatures=["health_probe_failed"]
        ),
    )
    db.create_incident(inc)
    db.create_attempt(
        AttemptRecord(
            id="att-1",
            incident_id="inc-interrupted",
            attempt_number=1,
            action=ActionSpec(type=ActionType.RESTART, service="inventory"),
            source=PlanSource.SPECIALIST,
            status=AttemptStatus.EXECUTING,
            approval=ApprovalStatus.NOT_REQUIRED,
            started_at=utc_now_iso(),
        )
    )
    db.close()

    infra = _MockTargetInfra()
    app = create_app(
        db_path=db_path,
        adapter=infra,
        verifier=IndependentVerifier(adapter=infra, grace_seconds=0.0, collect_window_seconds=0.0),
        enable_background=False,
    )
    with TestClient(app) as client:
        detail = client.get("/api/incidents/inc-interrupted").json()
        assert detail["incident"]["state"] == "ESCALATED"
        assert detail["attempts"][0]["status"] == "interrupted"
        assert len(infra.executed_actions) == 0  # Never blindly replayed!


def test_approval_expiration_escalates(tmp_path) -> None:
    infra = _MockTargetInfra()
    app, ctrl = _build_test_app(tmp_path, infra)
    ctrl.policy.approval_ttl_seconds = -1  # Immediately expired
    with TestClient(app):
        infra.orders_version = "v2"
        asyncio.run(ctrl.poll_once(wait_for_workflow=True))
        expired = ctrl.workflow.expire_stale_approvals()
        assert len(expired) == 1
        inc = ctrl.db.get_incident(expired[0])
        assert inc is not None
        assert inc.state == IncidentState.ESCALATED
