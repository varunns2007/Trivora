"""Validates Adaption-generated diagnostic records before advisory ingestion."""

from __future__ import annotations

import csv
import json
import re
from pathlib import Path
from typing import Any, Optional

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
_EXPLICIT_LABEL_RE = re.compile(
    r'(?:"fault_label"|"fault_category"|"classification"|\*\*Classification:\*\*|\*\*Fault Label:\*\*|\*\*Original Fault Label:\*\*)\s*[:\-]?\s*["`]?([A-Za-z0-9 _/\-]+)["`]?',
    re.IGNORECASE,
)
_VERIFIED_TRUE_RE = re.compile(r'verified_recovery["`\'\s:*=]+true\b', re.IGNORECASE)
_RULED_OUT_RE = re.compile(
    r'(?:"?(cpu_overload|memory_pressure|disk_stress|network_delay|packet_loss|socket_failure|cpu overload|memory pressure|disk stress|network delay|packet loss|socket failure)"?\s*[:\-]?\s*["\']?(?:ruled out|unlikely|not present|insufficient evidence))',
    re.IGNORECASE,
)
_LABEL_SYNONYMS: dict[str, tuple[str, ...]] = {
    "cpu_overload": ("cpu_overload", "cpu overload"),
    "memory_pressure": ("memory_pressure", "memory pressure"),
    "disk_stress": ("disk_stress", "disk stress"),
    "network_delay": ("network_delay", "network delay"),
    "packet_loss": ("packet_loss", "packet loss"),
    "socket_failure": ("socket_failure", "socket failure"),
}


def _norm_label(raw: str) -> str:
    return re.sub(r"[^a-z]+", "_", raw.strip().lower()).strip("_")


class KnowledgeValidator:
    """Rejects unsafe, fabricated, contradictory, or schema-incompatible Adaption records."""

    @staticmethod
    def validate_record(
        rec: dict[str, Any],
        *,
        source_by_id: Optional[dict[str, dict[str, Any]]] = None,
    ) -> tuple[bool, str]:
        prompt = str(rec.get("prompt") or "")
        completion_raw = rec.get("completion")
        enhanced_prompt = str(rec.get("enhanced_prompt") or "")
        enhanced_completion = str(rec.get("enhanced_completion") or "")
        if not prompt or not completion_raw:
            return False, "Missing prompt or completion"

        combined_text = f"{prompt}\n{completion_raw}\n{enhanced_prompt}\n{enhanced_completion}"
        if UNSAFE_PATTERNS.search(combined_text):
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

        if enhanced_completion and _VERIFIED_TRUE_RE.search(enhanced_completion):
            return False, "Enhanced completion claims verified_recovery=true"

        if source_by_id is not None:
            rid = str(rec.get("record_id") or "")
            src = source_by_id.get(rid)
            if src is None:
                return False, f"Unknown record_id '{rid}' missing from source dataset"

            for field in ("fault_category", "root_service", "run_id", "record_origin"):
                if str(rec.get(field) or "") != str(src.get(field) or ""):
                    return False, f"Source {field} mismatch ({rec.get(field)} != {src.get(field)})"

            for metric in ("cpu_ratio", "mem_ratio", "latency_ratio", "rps_ratio"):
                try:
                    if abs(float(rec[metric]) - float(src[metric])) > 1e-3:
                        return False, f"Telemetry {metric} altered from source"
                except Exception:
                    return False, f"Invalid or missing telemetry {metric}"

            gt_fault = str(src.get("fault_category") or "").strip()
            gt_service = str(src.get("root_service") or "").strip()

            if not enhanced_prompt.strip() or not enhanced_completion.strip():
                return False, "Missing adapted enhanced_prompt or enhanced_completion"

            if gt_service.lower() not in enhanced_prompt.lower():
                return False, f"Enhanced prompt omitted root_service '{gt_service}'"
            if gt_service.lower() not in enhanced_completion.lower():
                return False, f"Enhanced completion omitted root_service '{gt_service}'"

            for m_out in _RULED_OUT_RE.finditer(enhanced_completion):
                if _norm_label(m_out.group(1)) == gt_fault:
                    return False, f"Contradicted ground truth '{gt_fault}' as '{m_out.group(0)}'"

            m_lbl = _EXPLICIT_LABEL_RE.search(enhanced_completion)
            if m_lbl:
                norm_asserted = _norm_label(m_lbl.group(1))
                matched = next((cls for cls in _LABEL_SYNONYMS if cls in norm_asserted), None)
                if matched is not None and matched != gt_fault:
                    return False, f"Contradicted fault label ({matched} != {gt_fault})"
                if matched is None and any(w in norm_asserted for w in ("ambiguous", "insufficient", "unknown")):
                    return False, f"Unsupported downgrade from '{gt_fault}' to '{m_lbl.group(1).strip()}'"
            else:
                ec_low = enhanced_completion.lower()
                if not any(syn in ec_low for syn in _LABEL_SYNONYMS.get(gt_fault, (gt_fault,))):
                    return False, f"Enhanced completion omitted ground truth '{gt_fault}'"

        return True, "Valid advisory knowledge record"

    @classmethod
    def validate_jsonl(
        cls,
        raw_records: list[dict[str, Any]],
        report_path: Optional[Path] = None,
        source_csv: Optional[Path] = None,
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, Any]]:
        source_by_id: Optional[dict[str, dict[str, Any]]] = None
        if source_csv is not None and source_csv.exists():
            with source_csv.open("r", encoding="utf-8", newline="") as fh:
                source_by_id = {
                    str(row.get("record_id") or ""): row for row in csv.DictReader(fh)
                }

        approved: list[dict[str, Any]] = []
        rejected: list[dict[str, Any]] = []

        for rec in raw_records:
            ok, reason = cls.validate_record(rec, source_by_id=source_by_id)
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
            "rejection_reasons": [r["reason"] for r in rejected[:25]],
        }
        if report_path:
            report_path.parent.mkdir(parents=True, exist_ok=True)
            report_path.write_text(json.dumps(summary, indent=2), encoding="utf-8")
        return approved, rejected, summary
