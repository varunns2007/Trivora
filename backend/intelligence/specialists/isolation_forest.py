"""Model B — Isolation Forest multivariate resource anomaly detector (scikit-learn)."""

from __future__ import annotations

import os
import pickle
from pathlib import Path
from typing import Any, Optional

import numpy as np
from sklearn.ensemble import IsolationForest

from backend.intelligence.interfaces import BaseSpecialist, ModelInstrumentation
from backend.schemas import Telemetry

DEFAULT_IF_MODEL_PATH = os.getenv(
    "ISOLATION_FOREST_MODEL_PATH", "./data/models/isolation_forest.pkl"
)


class IsolationForestSpecialist(BaseSpecialist):
    """Trains strictly on healthy operational samples to flag multivariate anomalies."""

    def __init__(
        self,
        min_training_samples: int = 20,
        contamination: float = 0.05,
        model_path: Optional[str] = None,
    ) -> None:
        self.min_training_samples = min_training_samples
        self.contamination = contamination
        self.model_path = Path(model_path) if model_path else None

        self._healthy_rows: list[list[float]] = []
        self._model: Optional[IsolationForest] = None
        self._feature_means: Optional[np.ndarray] = None
        self._feature_stds: Optional[np.ndarray] = None

        self.info = ModelInstrumentation(
            model_id="isolation_forest",
            display_name="Model B: Isolation Forest Anomaly Detector",
            category="Multivariate resource & traffic anomaly detection",
            kind="trained_ml",
            provider="scikit_learn",
            version="1.6.1",
            input_schema="Telemetry multivariate vector [rps, p95_ms, error_rate, cpu_pct, memory_mb]",
            output_schema="dict[anomalous: bool, score: float, ready: bool]",
            timeout_seconds=1.0,
            evidence_requirements=["healthy_baseline_samples"],
            available=True,
            ready=False,
            readiness_detail=f"Collecting healthy samples (0/{min_training_samples})",
        )

        if self.model_path and self.model_path.exists():
            self._load_persisted()

    @staticmethod
    def _extract_vector(sample: Telemetry) -> Optional[list[float]]:
        if sample.health != "up" or sample.p95_ms is None or sample.error_rate is None:
            return None
        return [
            float(sample.rps or 0.0),
            float(sample.p95_ms),
            float(sample.error_rate),
            float(sample.cpu_pct) if sample.cpu_pct is not None else 0.0,
            float(sample.memory_mb) if sample.memory_mb is not None else 0.0,
        ]

    def observe_healthy(self, sample: Telemetry, active_incident: bool) -> bool:
        """Record a verified healthy sample and fit IsolationForest once enough samples exist."""
        if active_incident or sample.health != "up":
            return False
        if (sample.error_rate or 0.0) > 0.05 or (sample.p95_ms or 0.0) > 350.0:
            return False
        vec = self._extract_vector(sample)
        if vec is None:
            return False

        self._healthy_rows.append(vec)
        if len(self._healthy_rows) > 300:
            self._healthy_rows = self._healthy_rows[-300:]

        if len(self._healthy_rows) < self.min_training_samples:
            self.info.ready = False
            self.info.readiness_detail = (
                f"Collecting healthy samples ({len(self._healthy_rows)}/{self.min_training_samples})"
            )
            return False

        # Fit or periodically refit on healthy operational data only
        if self._model is None or len(self._healthy_rows) % 15 == 0:
            self.fit(self._healthy_rows)
        return True

    def fit(self, rows: list[list[float]]) -> None:
        arr = np.asarray(rows, dtype=float)
        means = arr.mean(axis=0)
        stds = np.where(arr.std(axis=0) > 1e-6, arr.std(axis=0), 1.0)
        scaled = (arr - means) / stds

        clf = IsolationForest(
            n_estimators=100,
            contamination=self.contamination,
            random_state=42,
        )
        clf.fit(scaled)
        self._model = clf
        self._feature_means = means
        self._feature_stds = stds
        self.info.ready = True
        self.info.readiness_detail = f"Trained on {len(rows)} healthy samples"
        self.info.metadata = {"training_samples": len(rows)}

        if self.model_path:
            self.model_path.parent.mkdir(parents=True, exist_ok=True)
            with self.model_path.open("wb") as fh:
                pickle.dump(
                    {
                        "model": clf,
                        "means": means,
                        "stds": stds,
                        "training_samples": len(rows),
                    },
                    fh,
                )

    def _load_persisted(self) -> None:
        try:
            assert self.model_path is not None
            with self.model_path.open("rb") as fh:
                blob = pickle.load(fh)
            self._model = blob["model"]
            self._feature_means = blob["means"]
            self._feature_stds = blob["stds"]
            count = int(blob.get("training_samples", 0))
            self.info.ready = True
            self.info.readiness_detail = f"Loaded persisted model ({count} healthy samples)"
            self.info.metadata = {"training_samples": count}
        except Exception:
            self._model = None
            self.info.ready = False

    def analyze(self, sample: Telemetry) -> dict[str, Any]:
        return self.timed_call(self._analyze_impl, sample)

    def _analyze_impl(self, sample: Telemetry) -> dict[str, Any]:
        if not self.info.ready or self._model is None or self._feature_means is None or self._feature_stds is None:
            return {
                "ready": False,
                "anomalous": False,
                "score": None,
                "reason": self.info.readiness_detail,
            }

        vec = self._extract_vector(sample)
        if vec is None:
            return {
                "ready": True,
                "anomalous": False,
                "score": None,
                "reason": "Missing telemetry features; deferring to statistical detector",
            }

        arr = np.asarray([vec], dtype=float)
        scaled = (arr - self._feature_means) / self._feature_stds
        pred = int(self._model.predict(scaled)[0])  # -1 anomaly, 1 normal
        score = float(self._model.decision_function(scaled)[0])
        anomalous = pred == -1
        return {
            "ready": True,
            "anomalous": anomalous,
            "score": round(score, 4),
            "reason": (
                f"IsolationForest flagged multivariate anomaly (score={score:.3f})"
                if anomalous
                else f"Within learned multivariate distribution (score={score:.3f})"
            ),
        }
