"""Model E — Historical incident cosine-similarity matcher (NumPy)."""

from __future__ import annotations

from typing import Any, Optional

import numpy as np

from backend.intelligence.interfaces import BaseSpecialist, ModelInstrumentation
from backend.schemas import Incident


class SimilaritySpecialist(BaseSpecialist):
    """Computes masked NumPy cosine similarity against compatible L3 historical records."""

    def __init__(self, threshold: float = 0.90) -> None:
        self.threshold = threshold
        self.info = ModelInstrumentation(
            model_id="l2_cosine_similarity",
            display_name="Model E: Historical Similarity Matcher",
            category="L2 contextual similarity retrieval",
            kind="similarity",
            provider="numpy",
            version="2.2.2",
            input_schema="Incident context feature_vector + mask vs L3 records",
            output_schema="dict[matched: bool, score: float, candidate: dict]",
            timeout_seconds=0.5,
            evidence_requirements=["service", "version", "config_revision", "feature_vector"],
            available=True,
            ready=True,
            readiness_detail=f"Masked NumPy cosine similarity active (threshold={threshold:.2f})",
        )

    @staticmethod
    def cosine_similarity_masked(
        vec_a: list[Optional[float]],
        mask_a: list[int],
        vec_b: list[Optional[float]],
        mask_b: list[int],
    ) -> Optional[float]:
        if len(vec_a) != len(vec_b) or mask_a != mask_b:
            return None
        active_indices = [i for i, m in enumerate(mask_a) if m == 1 and vec_a[i] is not None and vec_b[i] is not None]
        if not active_indices:
            return None
        a = np.asarray([vec_a[i] for i in active_indices], dtype=float)
        b = np.asarray([vec_b[i] for i in active_indices], dtype=float)
        norm_a = float(np.linalg.norm(a))
        norm_b = float(np.linalg.norm(b))
        if norm_a == 0.0 and norm_b == 0.0:
            return 1.0
        if norm_a == 0.0 or norm_b == 0.0:
            return 0.0
        return round(float(np.dot(a, b) / (norm_a * norm_b)), 4)

    def analyze(
        self,
        incident: Incident,
        historical_records: list[dict[str, Any]],
    ) -> dict[str, Any]:
        return self.timed_call(self._analyze_impl, incident, historical_records)

    def _analyze_impl(
        self,
        incident: Incident,
        historical_records: list[dict[str, Any]],
    ) -> dict[str, Any]:
        vec_a = incident.context.feature_vector
        mask_a = incident.context.feature_mask
        if not vec_a or not mask_a:
            return {"matched": False, "score": None, "candidate": None, "reason": "No feature vector on incident"}

        best_score = -1.0
        best_record: Optional[dict[str, Any]] = None

        for rec in historical_records:
            ctx = rec.get("context") or {}
            # Must compare only compatible service, version, and config_revision
            if (
                rec.get("service") != incident.root_service
                or rec.get("version") != incident.version
                or rec.get("config_revision") != incident.config_revision
            ):
                continue

            vec_b = ctx.get("feature_vector")
            mask_b = ctx.get("feature_mask")
            if not vec_b or not mask_b:
                continue

            score = self.cosine_similarity_masked(vec_a, mask_a, vec_b, mask_b)
            if score is None:
                continue
            if score > best_score:
                best_score = score
                best_record = rec

        if best_record is not None and best_score >= self.threshold:
            return {
                "matched": True,
                "score": best_score,
                "candidate": best_record,
                "reason": f"Matched compatible historical record with cosine similarity {best_score:.3f} >= {self.threshold:.2f}",
            }

        return {
            "matched": False,
            "score": round(best_score, 4) if best_score >= 0 else None,
            "candidate": None,
            "reason": "No compatible historical record met similarity threshold",
        }
