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

        approved, rejected, _ = KnowledgeValidator.validate_jsonl(
            raw, report_path=self.eval_report_json if raw else None
        )
        self.records = approved
        self.rejected_count = len(rejected)
        return len(self.records)

    def retrieve(
        self,
        incident: Incident,
        *,
        predicted_class: Optional[str] = None,
        limit: int = 3,
    ) -> list[dict[str, Any]]:
        """Retrieve relevant reviewed diagnostic examples using deterministic keyword/label scoring."""
        if not self.records:
            return []

        tokens = {
            incident.root_service.lower(),
            incident.symptom.lower(),
            *(s.lower() for s in incident.context.log_signatures),
        }
        if predicted_class:
            tokens.add(predicted_class.lower())

        scored: list[tuple[int, dict[str, Any]]] = []
        for rec in self.records:
            text = f"{rec.get('prompt','')} {rec.get('fault_category','')} {rec.get('root_service','')}".lower()
            score = sum(2 if tok == str(rec.get("fault_category", "")).lower() else 1 for tok in tokens if tok in text)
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
