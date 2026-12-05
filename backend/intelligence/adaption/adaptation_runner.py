"""Orchestrates Adaption Adaptive Data upload, credit estimation, approved runs, and validation."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Optional

from backend.intelligence.adaption.client import AdaptionClientWrapper
from backend.intelligence.adaption.dataset_builder import build_adaption_datasets
from backend.intelligence.adaption.knowledge_store import AdaptionKnowledgeStore
from backend.intelligence.adaption.knowledge_validator import KnowledgeValidator
from backend.schemas import utc_now_iso


class AdaptationRunner:
    """Coordinates explicit-approval Adaption runs and imports validated outputs."""

    def __init__(
        self,
        client: Optional[AdaptionClientWrapper] = None,
        store: Optional[AdaptionKnowledgeStore] = None,
        adaption_dir: Path = Path("datasets/adaption"),
        reports_dir: Path = Path("reports"),
    ) -> None:
        self.client = client or AdaptionClientWrapper()
        self.store = store or AdaptionKnowledgeStore()
        self.adaption_dir = adaption_dir
        self.reports_dir = reports_dir

    def prepare_datasets(self, max_rows: int = 100) -> dict[str, Any]:
        prov = build_adaption_datasets(out_dir=self.adaption_dir, max_observed_rows=max_rows)
        self.store.reload()
        return prov

    def execute_adaptation(
        self,
        *,
        approved: bool,
        max_rows: Optional[int] = None,
    ) -> dict[str, Any]:
        if not approved:
            raise PermissionError("Explicit operator approval required to launch Adaption job")
        conn = self.client.check_connection()
        if not conn.get("connected"):
            raise RuntimeError(conn.get("reason") or "Adaption provider unavailable")

        ir_csv = self.adaption_dir / "incident_reasoning.csv"
        if not ir_csv.exists():
            self.prepare_datasets(max_rows=max_rows or self.client.max_rows)

        up = self.client.upload_dataset(ir_csv, name="sentinelloop-incident-reasoning")
        dataset_id = up["dataset_id"]
        run_res = self.client.run_adaptation(
            dataset_id, approved=True, max_rows=max_rows or self.client.max_rows
        )

        dl_path = self.adaption_dir / "adapted_knowledge.jsonl"
        self.client.download_dataset(dataset_id, dl_path, file_format="jsonl")

        raw = [
            json.loads(line)
            for line in dl_path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        approved_rows, _, val_summary = KnowledgeValidator.validate_jsonl(
            raw, report_path=self.reports_dir / "adaption_evaluation.json"
        )
        # Keep only validated records in adapted_knowledge.jsonl
        dl_path.write_text(
            "\n".join(json.dumps(r) for r in approved_rows) + ("\n" if approved_rows else ""),
            encoding="utf-8",
        )

        meta = {
            "completed_at": utc_now_iso(),
            "dataset_id": dataset_id,
            "job_id": run_res.get("job_id"),
            "submitted_records": up.get("row_count"),
            "adapted_records": len(raw),
            "approved_records": val_summary["approved_count"],
            "rejected_records": val_summary["rejected_count"],
            "credits_consumed": run_res.get("credits_consumed") or run_res.get("estimated_credits"),
            "evaluation_summary": str(run_res.get("evaluation_summary") or ""),
        }
        (self.adaption_dir / "adaption_run_metadata.json").write_text(
            json.dumps(meta, indent=2), encoding="utf-8"
        )
        self.store.reload()
        return meta
