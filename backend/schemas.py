"""Frozen shared Pydantic contracts (Contracts A, B, and C) and additive API models.

Do not alter frozen field names or enum values without updating contracts/fixtures/
and all contract unit tests together.
"""

from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Any, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

SCHEMA_VERSION = "1.0"

ServiceId = Literal["gateway", "orders", "inventory"]
ALLOWED_SERVICES: tuple[ServiceId, ...] = ("gateway", "orders", "inventory")

HealthState = Literal["up", "down", "unknown"]
TrafficBand = Literal["low", "normal", "high", "unknown"]


def utc_now_iso() -> str:
    """Return an ISO-8601 UTC timestamp string ending in 'Z'."""
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


class IncidentState(str, Enum):
    DETECTED = "DETECTED"
    INVESTIGATING = "INVESTIGATING"
    AWAITING_APPROVAL = "AWAITING_APPROVAL"
    EXECUTING = "EXECUTING"
    VERIFYING = "VERIFYING"
    RECOVERY_FAILED = "RECOVERY_FAILED"
    RESOLVED = "RESOLVED"
    ESCALATED = "ESCALATED"


TERMINAL_STATES: frozenset[IncidentState] = frozenset(
    {IncidentState.RESOLVED, IncidentState.ESCALATED}
)

ALLOWED_STATE_TRANSITIONS: dict[IncidentState, frozenset[IncidentState]] = {
    IncidentState.DETECTED: frozenset({IncidentState.INVESTIGATING}),
    IncidentState.INVESTIGATING: frozenset(
        {
            IncidentState.AWAITING_APPROVAL,
            IncidentState.EXECUTING,
            IncidentState.ESCALATED,
        }
    ),
    IncidentState.AWAITING_APPROVAL: frozenset(
        {IncidentState.EXECUTING, IncidentState.ESCALATED}
    ),
    IncidentState.EXECUTING: frozenset(
        {IncidentState.VERIFYING, IncidentState.RECOVERY_FAILED}
    ),
    IncidentState.VERIFYING: frozenset(
        {IncidentState.RESOLVED, IncidentState.RECOVERY_FAILED}
    ),
    IncidentState.RECOVERY_FAILED: frozenset(
        {IncidentState.INVESTIGATING, IncidentState.ESCALATED}
    ),
    IncidentState.RESOLVED: frozenset(),
    IncidentState.ESCALATED: frozenset(),
}


class PlanSource(str, Enum):
    L1 = "l1"
    L2 = "l2"
    SPECIALIST = "specialist"
    GEMINI = "gemini"
    FALLBACK = "fallback"


class ActionType(str, Enum):
    RESTART = "restart"
    ROLLBACK = "rollback"
    SCALE = "scale"


# ---------------------------------------------------------------------------
# Contract A — Telemetry
# ---------------------------------------------------------------------------


class Telemetry(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: str = Field(default=SCHEMA_VERSION)
    timestamp: str
    service: ServiceId
    version: str
    config_revision: str = "demo-1"
    depends_on: list[ServiceId] = Field(default_factory=list)
    health: HealthState
    window_seconds: int = Field(default=30, ge=1)
    requests: int = Field(default=0, ge=0)
    rps: Optional[float] = Field(default=None, ge=0.0)
    p95_ms: Optional[float] = Field(default=None, ge=0.0)
    error_rate: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    cpu_pct: Optional[float] = Field(default=None, ge=0.0)
    memory_mb: Optional[float] = Field(default=None, ge=0.0)
    log_signatures: list[str] = Field(default_factory=list)
    stale_metadata: bool = Field(default=False, exclude=True)
    recent_window_seconds: int = Field(default=6, ge=1)
    recent_requests: int = Field(default=0, ge=0)
    recent_p95_ms: Optional[float] = Field(default=None, ge=0.0)
    recent_error_rate: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    recent_log_signatures: list[str] = Field(default_factory=list)
    consecutive_ok: int = Field(default=0, ge=0)
    current_health_status: Literal["healthy", "degraded", "down"] = "healthy"

    @field_validator("timestamp")
    @classmethod
    def _validate_iso_timestamp(cls, value: str) -> str:
        normalized = value.replace("Z", "+00:00")
        datetime.fromisoformat(normalized)
        return value


# ---------------------------------------------------------------------------
# Contract B — Incident and Plan
# ---------------------------------------------------------------------------


class EvidenceItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(min_length=1)
    kind: Literal[
        "metric",
        "health",
        "log",
        "deployment",
        "dependency",
        "history",
        "trend",
        "anomaly",
    ]
    detail: str = Field(min_length=1)


class IncidentContext(BaseModel):
    model_config = ConfigDict(extra="allow")

    dependency_health: dict[str, HealthState] = Field(default_factory=dict)
    traffic_band: TrafficBand = "unknown"
    log_signatures: list[str] = Field(default_factory=list)
    feature_vector: Optional[list[Optional[float]]] = None
    feature_mask: Optional[list[int]] = None


class Incident(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(min_length=1)
    schema_version: str = Field(default=SCHEMA_VERSION)
    created_at: str
    state: IncidentState = IncidentState.DETECTED
    root_service: ServiceId
    affected_services: list[ServiceId] = Field(min_length=1)
    symptom: str = Field(min_length=1)
    version: str = Field(min_length=1)
    config_revision: str = Field(min_length=1)
    fingerprint: str = Field(min_length=64, max_length=64)
    evidence: list[EvidenceItem] = Field(min_length=1)
    context: IncidentContext

    @field_validator("fingerprint")
    @classmethod
    def _validate_sha256_hex(cls, value: str) -> str:
        int(value, 16)
        return value.lower()


class ActionSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: ActionType
    service: ServiceId
    target_version: Optional[str] = None

    @model_validator(mode="after")
    def _validate_target_version(self) -> "ActionSpec":
        if self.type == ActionType.ROLLBACK:
            if not self.target_version:
                raise ValueError("target_version is required when action type is rollback")
        elif self.target_version is not None:
            raise ValueError("target_version is only valid for rollback actions")
        return self


class Plan(BaseModel):
    model_config = ConfigDict(extra="forbid")

    incident_id: str = Field(min_length=1)
    root_cause: str = Field(min_length=1)
    evidence_ids: list[str] = Field(min_length=1)
    source: PlanSource
    action: ActionSpec
    fallback: Optional[ActionSpec] = None


# ---------------------------------------------------------------------------
# Internal / Additive Intelligence & Operational Schemas
# ---------------------------------------------------------------------------


class RoutingDecisionMetadata(BaseModel):
    selected_model: str
    model_version: str
    reason: str
    inference_duration_ms: float
    historical_memory_used: bool
    llm_call_avoided: bool
    llm_used: bool = False
    tokens_used: int = 0
    fallback_reason: Optional[str] = None
    memory_tier: Optional[str] = None
    similarity_score: Optional[float] = None
    context_validation_reason: Optional[str] = None
    source_enum: PlanSource


class ApprovalStatus(str, Enum):
    NOT_REQUIRED = "not_required"
    PENDING = "pending"
    APPROVED = "approved"
    DENIED = "denied"
    EXPIRED = "expired"


class AttemptStatus(str, Enum):
    AWAITING_APPROVAL = "awaiting_approval"
    EXECUTING = "executing"
    VERIFYING = "verifying"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    DENIED = "denied"
    EXPIRED = "expired"
    INTERRUPTED = "interrupted"


class AttemptRecord(BaseModel):
    id: str
    incident_id: str
    attempt_number: int
    action: ActionSpec
    source: PlanSource
    status: AttemptStatus
    approval: ApprovalStatus
    approval_expires_at: Optional[str] = None
    started_at: str
    ended_at: Optional[str] = None
    execution_detail: Optional[str] = None
    verification: Optional[dict[str, Any]] = None
    routing_metadata: Optional[RoutingDecisionMetadata] = None


class EventRecord(BaseModel):
    seq: int
    timestamp: str
    incident_id: str
    type: str
    detail: Any


# ---------------------------------------------------------------------------
# Contract C — HTTP API Request / Response Schemas
# ---------------------------------------------------------------------------


class HealthResponse(BaseModel):
    status: Literal["ok"] = "ok"


class ServicesResponse(BaseModel):
    services: list[Telemetry]


class IncidentsResponse(BaseModel):
    incidents: list[Incident]


class IncidentDetailResponse(BaseModel):
    incident: Incident
    plan: Optional[Plan] = None
    attempts: list[AttemptRecord] = Field(default_factory=list)
    timeline: list[EventRecord] = Field(default_factory=list)
    routing: Optional[RoutingDecisionMetadata] = None
    latency_breakdown: Optional[dict[str, Any]] = None


class ApprovalRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    attempt_id: str = Field(min_length=1)
    decision: Literal["approve", "deny"]


class ApprovalResponse(BaseModel):
    incident_id: str
    attempt_id: str
    decision: Literal["approve", "deny"]
    state: IncidentState


class StatsResponse(BaseModel):
    l1_hits: int
    l2_hits: int
    llm_calls: int
    incidents: int
    resolved: int
    # Additive operational metrics
    l1_misses: int = 0
    l2_misses: int = 0
    llm_calls_avoided: int = 0
    active_incidents: int = 0
    escalated: int = 0
    mttr_ms: Optional[float] = None
    verified_success_rate: Optional[float] = None
    promotion_policy: str = "mvp"
    benchmark_mode: str = "memory_adaptive"
    healthy_services: int = 0
    unhealthy_services: int = 0


class EventsResponse(BaseModel):
    events: list[EventRecord]


class FaultInjectionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    service: ServiceId
    mode: Literal[
        "outage",
        "latency_spike",
        "bad_deploy_v2",
        "ambiguous_fault",
        "memory_leak",
        "cpu_overload",
        "socket_failure",
        "clear",
    ]
    delay_ms: Optional[int] = Field(default=800, ge=50, le=5000)
    error_rate: Optional[float] = Field(default=0.35, ge=0.0, le=1.0)
    log_signature: Optional[str] = None


class FaultInjectionResponse(BaseModel):
    ok: bool
    service: ServiceId
    mode: str
    detail: str
