"""L3 Central Operational Memory backed by persistent SQLite in WAL mode (Developer 3)."""

from __future__ import annotations

import json
import os
import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator, Optional

from backend.schemas import (
    ActionSpec,
    ApprovalStatus,
    AttemptRecord,
    AttemptStatus,
    EventRecord,
    EvidenceItem,
    Incident,
    IncidentContext,
    IncidentState,
    Plan,
    PlanSource,
    RoutingDecisionMetadata,
    utc_now_iso,
)


def compute_trust_score(successes: int, failures: int) -> float:
    """Compute bounded operational reliability score T = (S + 1) / (S + F + 2).

    Note: This is an operational reliability score, not a calibrated probability.
    """
    return round((successes + 1) / float(successes + failures + 2), 4)


class OperationalDB:
    """Thread-safe parameterized SQLite persistence for incidents, attempts, knowledge, and events."""

    def __init__(self, db_path: Optional[str] = None) -> None:
        self.db_path = db_path or os.getenv("DB_PATH", "./data/sentinel.db")
        if self.db_path != ":memory:":
            Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(self.db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Cursor]:
        with self._lock:
            cur = self._conn.cursor()
            try:
                cur.execute("BEGIN IMMEDIATE")
                yield cur
                self._conn.commit()
            except Exception:
                self._conn.rollback()
                raise
            finally:
                cur.close()

    def _init_schema(self) -> None:
        with self._lock:
            cur = self._conn.cursor()
            cur.execute("PRAGMA journal_mode=WAL;")
            cur.execute("PRAGMA synchronous=NORMAL;")
            cur.execute("PRAGMA foreign_keys=ON;")

            cur.executescript(
                """
                CREATE TABLE IF NOT EXISTS incidents (
                    id TEXT PRIMARY KEY,
                    fingerprint TEXT NOT NULL,
                    state TEXT NOT NULL,
                    root_service TEXT NOT NULL,
                    affected_services_json TEXT NOT NULL,
                    symptom TEXT NOT NULL,
                    version TEXT NOT NULL,
                    config_revision TEXT NOT NULL,
                    context_json TEXT NOT NULL,
                    evidence_json TEXT NOT NULL,
                    plan_json TEXT,
                    routing_json TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS attempts (
                    id TEXT PRIMARY KEY,
                    incident_id TEXT NOT NULL,
                    attempt_number INTEGER NOT NULL,
                    action_json TEXT NOT NULL,
                    source TEXT NOT NULL,
                    status TEXT NOT NULL,
                    approval TEXT NOT NULL,
                    approval_expires_at TEXT,
                    started_at TEXT NOT NULL,
                    ended_at TEXT,
                    execution_detail TEXT,
                    verification_json TEXT,
                    routing_json TEXT,
                    FOREIGN KEY (incident_id) REFERENCES incidents(id)
                );

                CREATE TABLE IF NOT EXISTS knowledge (
                    fingerprint TEXT NOT NULL,
                    action_key TEXT NOT NULL,
                    service TEXT NOT NULL,
                    version TEXT NOT NULL,
                    config_revision TEXT NOT NULL,
                    context_json TEXT NOT NULL,
                    plan_json TEXT NOT NULL,
                    successes INTEGER NOT NULL DEFAULT 0,
                    failures INTEGER NOT NULL DEFAULT 0,
                    last_outcome TEXT NOT NULL DEFAULT 'unknown',
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY (fingerprint, action_key)
                );

                CREATE TABLE IF NOT EXISTS events (
                    seq INTEGER PRIMARY KEY AUTOINCREMENT,
                    incident_id TEXT NOT NULL,
                    timestamp TEXT NOT NULL,
                    type TEXT NOT NULL,
                    detail_json TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS counters (
                    key TEXT PRIMARY KEY,
                    value INTEGER NOT NULL DEFAULT 0
                );

                CREATE TABLE IF NOT EXISTS benchmarks (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    timestamp TEXT NOT NULL,
                    mode TEXT NOT NULL,
                    scenario TEXT NOT NULL,
                    cache_tier TEXT NOT NULL,
                    llm_calls INTEGER NOT NULL,
                    tokens_used INTEGER NOT NULL DEFAULT 0,
                    diagnosis_ms REAL NOT NULL,
                    recovery_ms REAL NOT NULL,
                    approval_wait_ms REAL NOT NULL DEFAULT 0.0,
                    attempts INTEGER NOT NULL,
                    verified INTEGER NOT NULL,
                    unsafe_rejected INTEGER NOT NULL DEFAULT 0,
                    policy TEXT NOT NULL DEFAULT 'mvp'
                );

                CREATE TABLE IF NOT EXISTS provider_state (
                    provider_id TEXT PRIMARY KEY,
                    state_json TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                """
            )
            for k in ("l1_hits", "l1_misses", "l2_hits", "l2_misses", "llm_calls", "llm_calls_avoided"):
                cur.execute("INSERT OR IGNORE INTO counters(key, value) VALUES (?, 0)", (k,))
            self._conn.commit()
            cur.close()

    # ------------------------------------------------------------------
    # Counters & Events
    # ------------------------------------------------------------------

    def increment_counter(self, key: str, delta: int = 1) -> None:
        with self.transaction() as cur:
            cur.execute(
                """
                INSERT INTO counters(key, value) VALUES (?, ?)
                ON CONFLICT(key) DO UPDATE SET value = value + excluded.value
                """,
                (key, delta),
            )

    def get_counters(self) -> dict[str, int]:
        with self._lock:
            rows = self._conn.execute("SELECT key, value FROM counters").fetchall()
        return {row["key"]: int(row["value"]) for row in rows}

    def add_event(self, incident_id: str, event_type: str, detail: Any) -> EventRecord:
        ts = utc_now_iso()
        detail_str = json.dumps(detail) if not isinstance(detail, str) else json.dumps({"message": detail})
        with self.transaction() as cur:
            cur.execute(
                "INSERT INTO events(incident_id, timestamp, type, detail_json) VALUES (?, ?, ?, ?)",
                (incident_id, ts, event_type, detail_str),
            )
            seq = int(cur.lastrowid)
        return EventRecord(
            seq=seq,
            timestamp=ts,
            incident_id=incident_id,
            type=event_type,
            detail=json.loads(detail_str),
        )

    def get_events(
        self,
        after: int = 0,
        incident_id: Optional[str] = None,
        limit: Optional[int] = None,
    ) -> list[EventRecord]:
        with self._lock:
            if incident_id:
                rows = self._conn.execute(
                    "SELECT seq, timestamp, incident_id, type, detail_json FROM events WHERE seq > ? AND incident_id = ? ORDER BY seq ASC",
                    (after, incident_id),
                ).fetchall()
            elif limit is not None and after == 0:
                rows = list(
                    reversed(
                        self._conn.execute(
                            "SELECT seq, timestamp, incident_id, type, detail_json FROM events ORDER BY seq DESC LIMIT ?",
                            (limit,),
                        ).fetchall()
                    )
                )
            else:
                rows = self._conn.execute(
                    "SELECT seq, timestamp, incident_id, type, detail_json FROM events WHERE seq > ? ORDER BY seq ASC",
                    (after,),
                ).fetchall()
        if limit is not None and len(rows) > limit:
            rows = rows[-limit:]
        return [
            EventRecord(
                seq=int(r["seq"]),
                timestamp=r["timestamp"],
                incident_id=r["incident_id"],
                type=r["type"],
                detail=json.loads(r["detail_json"]),
            )
            for r in rows
        ]

    # ------------------------------------------------------------------
    # Incidents & Attempts
    # ------------------------------------------------------------------

    def create_incident(self, incident: Incident) -> None:
        now = utc_now_iso()
        with self.transaction() as cur:
            cur.execute(
                """
                INSERT INTO incidents(
                    id, fingerprint, state, root_service, affected_services_json,
                    symptom, version, config_revision, context_json, evidence_json,
                    plan_json, routing_json, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    incident.id,
                    incident.fingerprint,
                    incident.state.value,
                    incident.root_service,
                    json.dumps(incident.affected_services),
                    incident.symptom,
                    incident.version,
                    incident.config_revision,
                    incident.context.model_dump_json(),
                    json.dumps([ev.model_dump(mode="json") for ev in incident.evidence]),
                    None,
                    None,
                    incident.created_at,
                    now,
                ),
            )

    def update_incident_state(self, incident_id: str, new_state: IncidentState) -> None:
        with self.transaction() as cur:
            cur.execute(
                "UPDATE incidents SET state = ?, updated_at = ? WHERE id = ?",
                (new_state.value, utc_now_iso(), incident_id),
            )

    def save_incident_plan(
        self,
        incident_id: str,
        plan: Plan,
        routing: Optional[RoutingDecisionMetadata] = None,
    ) -> None:
        with self.transaction() as cur:
            cur.execute(
                "UPDATE incidents SET plan_json = ?, routing_json = ?, updated_at = ? WHERE id = ?",
                (
                    plan.model_dump_json(),
                    routing.model_dump_json() if routing else None,
                    utc_now_iso(),
                    incident_id,
                ),
            )

    def save_incident_routing(self, incident_id: str, routing: RoutingDecisionMetadata) -> None:
        with self.transaction() as cur:
            cur.execute(
                "UPDATE incidents SET routing_json = ?, updated_at = ? WHERE id = ?",
                (routing.model_dump_json(), utc_now_iso(), incident_id),
            )

    def _row_to_incident(self, row: sqlite3.Row) -> Incident:
        return Incident(
            id=row["id"],
            created_at=row["created_at"],
            state=IncidentState(row["state"]),
            root_service=row["root_service"],
            affected_services=json.loads(row["affected_services_json"]),
            symptom=row["symptom"],
            version=row["version"],
            config_revision=row["config_revision"],
            fingerprint=row["fingerprint"],
            evidence=[EvidenceItem.model_validate(x) for x in json.loads(row["evidence_json"])],
            context=IncidentContext.model_validate_json(row["context_json"]),
        )

    def get_incident(self, incident_id: str) -> Optional[Incident]:
        with self._lock:
            row = self._conn.execute("SELECT * FROM incidents WHERE id = ?", (incident_id,)).fetchone()
        return self._row_to_incident(row) if row else None

    def get_incident_plan_and_routing(
        self, incident_id: str
    ) -> tuple[Optional[Plan], Optional[RoutingDecisionMetadata]]:
        with self._lock:
            row = self._conn.execute(
                "SELECT plan_json, routing_json FROM incidents WHERE id = ?", (incident_id,)
            ).fetchone()
        if not row:
            return None, None
        plan = Plan.model_validate_json(row["plan_json"]) if row["plan_json"] else None
        routing = (
            RoutingDecisionMetadata.model_validate_json(row["routing_json"])
            if row["routing_json"]
            else None
        )
        return plan, routing

    def list_incidents(self, limit: int = 100) -> list[Incident]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM incidents ORDER BY created_at DESC, rowid DESC LIMIT ?", (limit,)
            ).fetchall()
        return [self._row_to_incident(r) for r in rows]

    def active_root_services(self) -> set[str]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT DISTINCT root_service FROM incidents WHERE state NOT IN ('RESOLVED', 'ESCALATED')"
            ).fetchall()
        return {r["root_service"] for r in rows}

    def has_recent_escalated_fingerprint(
        self,
        fingerprint: str,
        cooldown_seconds: float = 60.0,
        *,
        since_iso: Optional[str] = None,
    ) -> bool:
        """Return True if this fingerprint escalated continuously since healthy or within cooldown."""
        if cooldown_seconds <= 0 and not since_iso:
            return False
        with self._lock:
            row = self._conn.execute(
                "SELECT updated_at FROM incidents WHERE fingerprint = ? AND state = 'ESCALATED' ORDER BY updated_at DESC LIMIT 1",
                (fingerprint,),
            ).fetchone()
        if not row or not row["updated_at"]:
            return False
        from datetime import datetime, timezone

        try:
            ts = datetime.fromisoformat(str(row["updated_at"]).replace("Z", "+00:00"))
            if since_iso is not None:
                since_dt = datetime.fromisoformat(str(since_iso).replace("Z", "+00:00"))
                return ts > since_dt
            return (datetime.now(timezone.utc) - ts).total_seconds() < cooldown_seconds
        except Exception:
            return False

    def has_gemini_called_for_incident(self, incident_id: str) -> bool:
        """Return True if Gemini already executed during diagnosis for this incident."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT detail_json FROM events WHERE incident_id = ? AND type = 'intelligence_routed'",
                (incident_id,),
            ).fetchall()
        for row in rows:
            try:
                detail = json.loads(row["detail_json"])
                if detail.get("llm_used") is True:
                    return True
            except Exception:
                continue
        return False

    def save_provider_state(self, provider_id: str, state: dict[str, Any]) -> None:
        now = utc_now_iso()
        payload = json.dumps(state, default=str)
        with self.transaction() as cur:
            cur.execute(
                """
                INSERT INTO provider_state(provider_id, state_json, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(provider_id) DO UPDATE SET
                    state_json = excluded.state_json,
                    updated_at = excluded.updated_at
                """,
                (provider_id, payload, now),
            )

    def load_provider_state(self, provider_id: str) -> Optional[dict[str, Any]]:
        with self._lock:
            row = self._conn.execute(
                "SELECT state_json FROM provider_state WHERE provider_id = ?",
                (provider_id,),
            ).fetchone()
        if not row:
            return None
        try:
            data = json.loads(row["state_json"])
            return data if isinstance(data, dict) else None
        except Exception:
            return None

    def create_attempt(self, attempt: AttemptRecord) -> None:
        with self.transaction() as cur:
            cur.execute(
                """
                INSERT INTO attempts(
                    id, incident_id, attempt_number, action_json, source, status,
                    approval, approval_expires_at, started_at, ended_at,
                    execution_detail, verification_json, routing_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    attempt.id,
                    attempt.incident_id,
                    attempt.attempt_number,
                    attempt.action.model_dump_json(),
                    attempt.source.value,
                    attempt.status.value,
                    attempt.approval.value,
                    attempt.approval_expires_at,
                    attempt.started_at,
                    attempt.ended_at,
                    attempt.execution_detail,
                    json.dumps(attempt.verification) if attempt.verification is not None else None,
                    attempt.routing_metadata.model_dump_json() if attempt.routing_metadata else None,
                ),
            )

    def update_attempt(
        self,
        attempt_id: str,
        *,
        status: Optional[AttemptStatus] = None,
        approval: Optional[ApprovalStatus] = None,
        ended_at: Optional[str] = None,
        execution_detail: Optional[str] = None,
        verification: Optional[dict[str, Any]] = None,
    ) -> None:
        fields: list[str] = []
        values: list[Any] = []
        if status is not None:
            fields.append("status = ?")
            values.append(status.value)
        if approval is not None:
            fields.append("approval = ?")
            values.append(approval.value)
        if ended_at is not None:
            fields.append("ended_at = ?")
            values.append(ended_at)
        if execution_detail is not None:
            fields.append("execution_detail = ?")
            values.append(execution_detail)
        if verification is not None:
            fields.append("verification_json = ?")
            values.append(json.dumps(verification))
        if not fields:
            return
        values.append(attempt_id)
        with self.transaction() as cur:
            cur.execute(f"UPDATE attempts SET {', '.join(fields)} WHERE id = ?", tuple(values))

    def list_attempts(self, incident_id: str) -> list[AttemptRecord]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM attempts WHERE incident_id = ? ORDER BY attempt_number ASC",
                (incident_id,),
            ).fetchall()
        results: list[AttemptRecord] = []
        for r in rows:
            results.append(
                AttemptRecord(
                    id=r["id"],
                    incident_id=r["incident_id"],
                    attempt_number=int(r["attempt_number"]),
                    action=ActionSpec.model_validate_json(r["action_json"]),
                    source=PlanSource(r["source"]),
                    status=AttemptStatus(r["status"]),
                    approval=ApprovalStatus(r["approval"]),
                    approval_expires_at=r["approval_expires_at"],
                    started_at=r["started_at"],
                    ended_at=r["ended_at"],
                    execution_detail=r["execution_detail"],
                    verification=json.loads(r["verification_json"]) if r["verification_json"] else None,
                    routing_metadata=(
                        RoutingDecisionMetadata.model_validate_json(r["routing_json"])
                        if r["routing_json"]
                        else None
                    ),
                )
            )
        return results

    def reconcile_interrupted_executions(self) -> list[str]:
        """On controller restart, mark any interrupted EXECUTING/VERIFYING incidents for manual reconciliation.

        Never blindly replays interrupted infrastructure actions.
        """
        reconciled: list[str] = []
        now = utc_now_iso()
        with self.transaction() as cur:
            rows = cur.execute(
                "SELECT id, state FROM incidents WHERE state IN ('EXECUTING', 'VERIFYING')"
            ).fetchall()
            for r in rows:
                inc_id = r["id"]
                reconciled.append(inc_id)
                cur.execute(
                    "UPDATE attempts SET status = ?, ended_at = ?, execution_detail = ? WHERE incident_id = ? AND status IN ('executing', 'verifying')",
                    (
                        AttemptStatus.INTERRUPTED.value,
                        now,
                        "Interrupted by controller restart; marked for manual reconciliation",
                        inc_id,
                    ),
                )
                cur.execute(
                    "UPDATE incidents SET state = ?, updated_at = ? WHERE id = ?",
                    (IncidentState.ESCALATED.value, now, inc_id),
                )
        for inc_id in reconciled:
            self.add_event(
                inc_id,
                "controller_restart_reconcile",
                {"reason": "Interrupted execution marked ESCALATED on restart; no blind replay"},
            )
        return reconciled

    # ------------------------------------------------------------------
    # L3 Knowledge Base (Positive & Negative Operational Memory)
    # ------------------------------------------------------------------

    def upsert_knowledge(
        self,
        *,
        fingerprint: str,
        action_key: str,
        service: str,
        version: str,
        config_revision: str,
        context: IncidentContext,
        plan: Plan,
        success: bool,
    ) -> dict[str, Any]:
        now = utc_now_iso()
        s_inc = 1 if success else 0
        f_inc = 0 if success else 1
        outcome = "success" if success else "failure"
        with self.transaction() as cur:
            cur.execute(
                """
                INSERT INTO knowledge(
                    fingerprint, action_key, service, version, config_revision,
                    context_json, plan_json, successes, failures, last_outcome, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(fingerprint, action_key) DO UPDATE SET
                    context_json = excluded.context_json,
                    plan_json = excluded.plan_json,
                    successes = knowledge.successes + ?,
                    failures = knowledge.failures + ?,
                    last_outcome = excluded.last_outcome,
                    updated_at = excluded.updated_at
                """,
                (
                    fingerprint,
                    action_key,
                    service,
                    version,
                    config_revision,
                    context.model_dump_json(),
                    plan.model_dump_json(),
                    s_inc,
                    f_inc,
                    outcome,
                    now,
                    s_inc,
                    f_inc,
                ),
            )
            row = cur.execute(
                "SELECT * FROM knowledge WHERE fingerprint = ? AND action_key = ?",
                (fingerprint, action_key),
            ).fetchone()
        return self._row_to_knowledge(row)

    def _row_to_knowledge(self, r: sqlite3.Row) -> dict[str, Any]:
        s = int(r["successes"])
        f = int(r["failures"])
        return {
            "fingerprint": r["fingerprint"],
            "action_key": r["action_key"],
            "service": r["service"],
            "version": r["version"],
            "config_revision": r["config_revision"],
            "context": json.loads(r["context_json"]),
            "plan": json.loads(r["plan_json"]),
            "successes": s,
            "failures": f,
            "trust_score": compute_trust_score(s, f),
            "last_outcome": r["last_outcome"],
            "updated_at": r["updated_at"],
        }

    def list_knowledge(
        self,
        *,
        fingerprint: Optional[str] = None,
        service: Optional[str] = None,
    ) -> list[dict[str, Any]]:
        with self._lock:
            if fingerprint:
                rows = self._conn.execute(
                    "SELECT * FROM knowledge WHERE fingerprint = ? ORDER BY updated_at DESC",
                    (fingerprint,),
                ).fetchall()
            elif service:
                rows = self._conn.execute(
                    "SELECT * FROM knowledge WHERE service = ? ORDER BY updated_at DESC",
                    (service,),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT * FROM knowledge ORDER BY updated_at DESC"
                ).fetchall()
        return [self._row_to_knowledge(r) for r in rows]

    # ------------------------------------------------------------------
    # Benchmarks
    # ------------------------------------------------------------------

    def insert_benchmark(self, row: dict[str, Any]) -> None:
        with self.transaction() as cur:
            cur.execute(
                """
                INSERT INTO benchmarks(
                    timestamp, mode, scenario, cache_tier, llm_calls, tokens_used,
                    diagnosis_ms, recovery_ms, approval_wait_ms, attempts, verified,
                    unsafe_rejected, policy
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    row.get("timestamp") or utc_now_iso(),
                    row["mode"],
                    row["scenario"],
                    row["cache_tier"],
                    int(row["llm_calls"]),
                    int(row.get("tokens_used", 0)),
                    float(row["diagnosis_ms"]),
                    float(row["recovery_ms"]),
                    float(row.get("approval_wait_ms", 0.0)),
                    int(row["attempts"]),
                    1 if row["verified"] else 0,
                    int(row.get("unsafe_rejected", 0)),
                    row.get("policy", "mvp"),
                ),
            )

    def list_benchmarks(self, limit: int = 200) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM benchmarks ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
        return [
            {
                "id": int(r["id"]),
                "timestamp": r["timestamp"],
                "mode": r["mode"],
                "scenario": r["scenario"],
                "cache_tier": r["cache_tier"],
                "llm_calls": int(r["llm_calls"]),
                "tokens_used": int(r["tokens_used"]),
                "diagnosis_ms": float(r["diagnosis_ms"]),
                "recovery_ms": float(r["recovery_ms"]),
                "approval_wait_ms": float(r["approval_wait_ms"]),
                "attempts": int(r["attempts"]),
                "verified": bool(r["verified"]),
                "unsafe_rejected": int(r["unsafe_rejected"]),
                "policy": r["policy"],
            }
            for r in rows
        ]

    def summary_stats(self) -> dict[str, Any]:
        with self._lock:
            total = int(self._conn.execute("SELECT COUNT(*) FROM incidents").fetchone()[0])
            resolved = int(
                self._conn.execute(
                    "SELECT COUNT(*) FROM incidents WHERE state = 'RESOLVED'"
                ).fetchone()[0]
            )
            escalated = int(
                self._conn.execute(
                    "SELECT COUNT(*) FROM incidents WHERE state = 'ESCALATED'"
                ).fetchone()[0]
            )
            active = int(
                self._conn.execute(
                    "SELECT COUNT(*) FROM incidents WHERE state NOT IN ('RESOLVED', 'ESCALATED')"
                ).fetchone()[0]
            )
            attempt_rows = self._conn.execute(
                "SELECT status, started_at, ended_at FROM attempts WHERE status IN ('succeeded', 'failed')"
            ).fetchall()
        counters = self.get_counters()

        total_attempts = len(attempt_rows)
        succeeded_attempts = sum(1 for r in attempt_rows if r["status"] == "succeeded")
        verified_success_rate = (
            round(succeeded_attempts / float(total_attempts), 4)
            if total_attempts > 0
            else None
        )

        # Calculate MTTR on resolved incidents using first/last timestamps
        mttr_values: list[float] = []
        with self._lock:
            res_rows = self._conn.execute(
                "SELECT created_at, updated_at FROM incidents WHERE state = 'RESOLVED'"
            ).fetchall()
        from datetime import datetime

        for r in res_rows:
            try:
                t0 = datetime.fromisoformat(r["created_at"].replace("Z", "+00:00"))
                t1 = datetime.fromisoformat(r["updated_at"].replace("Z", "+00:00"))
                mttr_values.append(max(0.0, (t1 - t0).total_seconds() * 1000.0))
            except Exception:
                pass
        mttr_ms = round(sum(mttr_values) / len(mttr_values), 2) if mttr_values else None

        return {
            **counters,
            "incidents": total,
            "resolved": resolved,
            "escalated": escalated,
            "active_incidents": active,
            "mttr_ms": mttr_ms,
            "verified_success_rate": verified_success_rate,
        }
