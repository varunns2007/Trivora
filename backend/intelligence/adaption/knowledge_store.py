"""Advisory knowledge repository retrieved for Gemini RCA (never enters L1 verified cache)."""

from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any, Optional

from backend.intelligence.adaption.knowledge_validator import KnowledgeValidator
from backend.schemas import Incident


class AdaptionKnowledgeStore:
    """Stores validated advisory diagnostic examples separate from L1/L2/L3 recovery memory."""

    def __init__(
        self,
        adapted_jsonl: Path = Path("datasets/adaption/adapted_knowledge.jsonl"),
        fallback_csv: Path = Path("datasets/adaption/incident_reasoning.csv"),
        metadata_json: Path = Path("datasets/adaption/adaption_run_metadata.json"),
        eval_report_json: Path = Path("reports/adaption_evaluation.json"),
    ) -> None:
        self.adapted_jsonl = adapted_jsonl
        self.fallback_csv = fallback_csv
        self.metadata_json = metadata_json
        self.eval_report_json = eval_report_json
        self.records: list[dict[str, Any]] = []
        self.rejected_count: int = 0
        self.retrieval_count: int = 0
        self.origin: str = "none"
        self.reload()

    def reload(self) -> int:
        raw: list[dict[str, Any]] = []
        if self.adapted_jsonl.exists():
            raw = [
                json.loads(line)
                for line in self.adapted_jsonl.read_text(encoding="utf-8").splitlines()
                if line.strip()
            ]
            self.origin = "adaption_cloud"
        elif self.fallback_csv.exists():
            with self.fallback_csv.open("r", encoding="utf-8", newline="") as fh:
                raw = list(csv.DictReader(fh))
            self.origin = "local_curated_training_split"
        else:
            self.origin = "none"

        write_report = (
            self.eval_report_json
            if (raw and not self.eval_report_json.exists())
            else None
        )
        approved, rejected, _ = KnowledgeValidator.validate_jsonl(
            raw,
            report_path=write_report,
            source_csv=self.fallback_csv if self.origin == "adaption_cloud" else None,
        )
        self.records = approved
        if rejected:
            self.rejected_count = len(rejected)
        elif self.metadata_json.exists():
            try:
                m = json.loads(self.metadata_json.read_text(encoding="utf-8"))
                self.rejected_count = int(m.get("rejected_records", 0) or 0)
            except Exception:
                self.rejected_count = 0
        else:
            self.rejected_count = 0
        return len(self.records)

    def retrieve(
        self,
        incident: Incident,
        *,
        predicted_class: Optional[str] = None,
        limit: int = 3,
    ) -> list[dict[str, Any]]:
        """Retrieve relevant reviewed diagnostic examples using symptom, fault-class, and signature scoring."""
        if not self.records:
            return []

        tokens = {
            incident.root_service.lower(),
            incident.symptom.lower(),
            *(s.lower() for s in incident.context.log_signatures),
        }
        symptom_hints: dict[str, tuple[str, ...]] = {
            "latency_spike": ("network_delay", "packet_loss", "cpu_overload", "latency"),
            "error_spike": ("socket_failure", "network_delay", "packet_loss", "error"),
            "multivariate_anomaly": ("cpu_overload", "memory_pressure", "network_delay", "disk_stress"),
            "service_down": ("socket_failure", "memory_pressure"),
        }
        tokens.update(symptom_hints.get(incident.symptom, ()))
        extra = incident.context.model_extra or {}
        wfeats = extra.get("window_features") if isinstance(extra.get("window_features"), dict) else {}
        if float(wfeats.get("cpu_ratio") or 1.0) >= 2.0:
            tokens.add("cpu_overload")
        if float(wfeats.get("mem_ratio") or 1.0) >= 1.5:
            tokens.add("memory_pressure")
        if float(wfeats.get("latency_ratio") or 1.0) >= 2.0:
            tokens.add("network_delay")
        if predicted_class:
            tokens.add(predicted_class.lower())

        scored: list[tuple[int, dict[str, Any]]] = []
        for rec in self.records:
            text = (
                f"{rec.get('prompt','')} {rec.get('enhanced_prompt','')} "
                f"{rec.get('enhanced_completion','')} {rec.get('fault_category','')} "
                f"{rec.get('root_service','')}"
            ).lower()
            score = sum(
                3 if tok == str(rec.get("fault_category", "")).lower() else 1
                for tok in tokens
                if tok in text
            )
            if score > 0:
                scored.append((score, rec))

        scored.sort(key=lambda x: -x[0])
        hits = [item[1] for item in scored[:limit]]
        if hits:
            self.retrieval_count += 1
        return hits

    def status_summary(self) -> dict[str, Any]:
        meta: dict[str, Any] = {}
        if self.metadata_json.exists():
            try:
                meta = json.loads(self.metadata_json.read_text(encoding="utf-8"))
            except Exception:
                pass
        eval_summary: dict[str, Any] = {}
        if self.eval_report_json.exists():
            try:
                eval_summary = json.loads(self.eval_report_json.read_text(encoding="utf-8"))
            except Exception:
                pass
        return {
            "knowledge_origin": self.origin,
            "approved_entries": len(self.records),
            "rejected_entries": self.rejected_count,
            "retrieval_count": self.retrieval_count,
            "run_metadata": meta,
            "evaluation_summary": eval_summary,
        }
