"""Contract and fixture validation tests (Contracts A, B, and C)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from backend.schemas import (
    ALLOWED_STATE_TRANSITIONS,
    Incident,
    IncidentState,
    Plan,
    Telemetry,
)
from backend.telemetry import TelemetryNormalizer, normalize_depends_on

FIXTURES_DIR = Path(__file__).resolve().parents[2] / "contracts" / "fixtures"


def test_valid_telemetry_fixtures() -> None:
    data = json.loads((FIXTURES_DIR / "telemetry_valid.json").read_text(encoding="utf-8"))
    for name, payload in data.items():
        model = Telemetry.model_validate(payload)
        assert model.schema_version == "1.0", name


def test_invalid_telemetry_fixtures_rejected() -> None:
    data = json.loads((FIXTURES_DIR / "telemetry_invalid.json").read_text(encoding="utf-8"))
    for name, payload in data.items():
        with pytest.raises(ValidationError, match="."):
            Telemetry.model_validate(payload)


def test_valid_incident_and_plan_fixtures() -> None:
    inc = Incident.model_validate(
        json.loads((FIXTURES_DIR / "incident_valid.json").read_text(encoding="utf-8"))
    )
    plan = Plan.model_validate(
        json.loads((FIXTURES_DIR / "plan_valid.json").read_text(encoding="utf-8"))
    )
    assert inc.id == plan.incident_id
    assert plan.action.target_version == "v1"


def test_invalid_plan_fixtures_rejected() -> None:
    data = json.loads((FIXTURES_DIR / "plan_invalid.json").read_text(encoding="utf-8"))
    for name, payload in data.items():
        with pytest.raises(ValidationError, match="."):
            Plan.model_validate(payload)


def test_normalizer_nulls_unknown_metrics_when_no_traffic() -> None:
    normalizer = TelemetryNormalizer()
    sample = normalizer.normalize(
        {
            "service": "orders",
            "version": "v1",
            "depends_on": ["http://inventory:8000"],
            "health": "up",
            "requests": 0,
            "rps": 0.0,
            "p95_ms": 120.0,
            "error_rate": 0.25,
        }
    )
    assert sample.depends_on == ["inventory"]
    assert sample.p95_ms is None
    assert sample.error_rate is None
    assert normalize_depends_on("http://orders:8000/work") == ["orders"]


def test_state_machine_terminal_states_have_no_outgoing_transitions() -> None:
    assert ALLOWED_STATE_TRANSITIONS[IncidentState.RESOLVED] == frozenset()
    assert ALLOWED_STATE_TRANSITIONS[IncidentState.ESCALATED] == frozenset()
