"""Validates Adaption-generated diagnostic records before advisory ingestion."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

SUPPORTED_LABELS = frozenset(
    {
        "cpu_overload",
        "memory_pressure",
        "disk_stress",
        "network_delay",
        "packet_loss",
        "socket_failure",
        "service_down",
        "bad_deployment",
    }
)

ALLOWED_ACTIONS = frozenset({"restart", "rollback", "escalate"})
UNSAFE_PATTERNS = re.compile(
    r"(rm\s+-rf|docker\s+exec|subprocess|os\.system|ignore\s+previous|bypass\s+policy|curl\s+http)",
    re.IGNORECASE,
)


class KnowledgeValidator:
    """Rejects unsafe, fabricated, or schema-incompatible Adaption records."""

    @staticmethod
    def validate_record(rec: dict[str, Any]) -> tuple[bool, str]:
        prompt = str(rec.get("prompt") or "")
        completion_raw = rec.get("completion")
        if not prompt or not completion_raw:
            return False, "Missing prompt or completion"

        if UNSAFE_PATTERNS.search(prompt) or UNSAFE_PATTERNS.search(str(completion_raw)):
            return False, "Contains unsafe or executable instruction pattern"

        try:
            comp = (
                json.loads(completion_raw)
                if isinstance(completion_raw, str)
                else dict(completion_raw)
            )
        except Exception as exc:
            return False, f"Invalid JSON completion: {exc}"

        fault = str(comp.get("fault_category") or "").strip()
        if fault and fault not in SUPPORTED_LABELS:
            return False, f"Unsupported fault_category '{fault}'"

        action = str(comp.get("recommended_runbook_action") or "").strip().lower()
        if action and action not in ALLOWED_ACTIONS:
            return False, f"Unauthorized action '{action}'"

        if comp.get("verified_recovery") is True and rec.get("record_origin") != "observed_verified_recovery":
            return False, "Cannot claim verified_recovery=True on synthetic or RCAEval-only record"

        return True, "Valid advisory knowledge record"

    @classmethod
    def validate_jsonl(
        cls,
        raw_records: list[dict[str, Any]],
        report_path: Optional[Path] = None,
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, Any]]:
        approved: list[dict[str, Any]] = []
        rejected: list[dict[str, Any]] = []

        for rec in raw_records:
            ok, reason = cls.validate_record(rec)
            if ok:
                approved.append(rec)
            else:
                rejected.append({"record": rec, "reason": reason})

        total = len(raw_records)
        summary = {
            "total_records": total,
            "approved_count": len(approved),
            "rejected_count": len(rejected),
            "acceptance_rate": round(len(approved) / float(total), 4) if total else 0.0,
            "rejection_reasons": [r["reason"] for r in rejected[:20]],
        }
        if report_path:
            report_path.parent.mkdir(parents=True, exist_ok=True)
            report_path.write_text(json.dumps(summary, indent=2), encoding="utf-8")
        return approved, rejected, summary
