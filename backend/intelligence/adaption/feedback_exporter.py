"""Sanitized L3 operational feedback export for manual/scheduled Adaption dataset updates."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from backend.db import OperationalDB
from backend.schemas import IncidentState, utc_now_iso

SECRET_SCRUB_RE = re.compile(
    r"(AIza[0-9A-Za-z_\-]{10,}|pt_live_[0-9A-Za-z_\-]+|Bearer\s+\S+)",
    re.IGNORECASE,
)


def _scrub(text: str) -> str:
    return SECRET_SCRUB_RE.sub("[REDACTED]", text)


def export_sanitized_feedback(
    db: OperationalDB,
    out_dir: Path = Path("datasets/adaption/feedback_exports"),
) -> dict[str, Any]:
    """Export completed L3 incident + verification records without credentials or unsafe instructions."""
    incidents = db.list_incidents(limit=500)
    records: list[dict[str, Any]] = []

    for inc in incidents:
        if inc.state not in {IncidentState.RESOLVED, IncidentState.ESCALATED}:
            continue
        plan, routing = db.get_incident_plan_and_routing(inc.id)
        attempts = db.list_attempts(inc.id)

        sanitized_attempts = [
            {
                "attempt_number": a.attempt_number,
                "action": a.action.model_dump(mode="json"),
                "source": a.source.value,
                "status": a.status.value,
                "approval": a.approval.value,
                "verified_ok": bool(a.verification and a.verification.get("ok")),
            }
            for a in attempts
        ]
        records.append(
            {
                "record_origin": "l3_operational_feedback",
                "incident_id": inc.id,
                "root_service": inc.root_service,
                "affected_services": inc.affected_services,
                "symptom": inc.symptom,
                "version": inc.version,
                "config_revision": inc.config_revision,
                "evidence": [{"id": e.id, "kind": e.kind, "detail": _scrub(e.detail)} for e in inc.evidence],
                "selected_model": routing.selected_model if routing else None,
                "model_reason": _scrub(routing.reason) if routing else None,
                "proposed_plan": plan.model_dump(mode="json") if plan else None,
                "attempts": sanitized_attempts,
                "final_state": inc.state.value,
            }
        )

    out_dir.mkdir(parents=True, exist_ok=True)
    ts_tag = utc_now_iso().replace(":", "-")
    out_file = out_dir / f"feedback_batch_{ts_tag}.jsonl"
    out_file.write_text(
        "\n".join(json.dumps(r) for r in records) + ("\n" if records else ""),
        encoding="utf-8",
    )
    return {
        "exported_count": len(records),
        "export_path": str(out_file),
        "exported_at": utc_now_iso(),
    }
