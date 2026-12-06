"""Model B — Isolation Forest multivariate anomaly detector (scikit-learn).

Supports both:
  1. Loading a validated 25-feature Pipeline trained on RCAEval RE1-OB & RE2-OB
     healthy windows (`data/models/isolation_forest.pkl` + metadata JSON).
  2. Online healthy-only fitting from live SentinelLoop samples when no pre-trained
     artifact is present.
"""

from __future__ import annotations

import json
import os
import pickle
import time
from pathlib import Path
from typing import Any, Optional, Sequence

import joblib
import numpy as np
from sklearn.ensemble import IsolationForest
from sklearn.impute import SimpleImputer
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler

from backend.intelligence.interfaces import BaseSpecialist, ModelInstrumentation
from backend.schemas import Telemetry
from training.feature_extraction import (
    FEATURE_NAMES,
    HealthyBaseline,
    PREPROCESSING_VERSION,
    compute_healthy_baseline,
    extract_telemetry_window_features,
    features_dict_to_vector,
)

DEFAULT_IF_MODEL_PATH = os.getenv(
    "ISOLATION_FOREST_MODEL_PATH", "./data/models/isolation_forest.pkl"
)
DEFAULT_IF_META_PATH = os.getenv(
    "ISOLATION_FOREST_META_PATH", "./data/models/isolation_forest_metadata.json"
)


class IsolationForestSpecialist(BaseSpecialist):
    """Detects abnormal infrastructure/service windows using a healthy-trained Isolation Forest."""

    def __init__(
        self,
        min_training_samples: int = 20,
        contamination: float = 0.05,
        model_path: Optional[str] = None,
        metadata_path: Optional[str] = None,
        cloud_client: Optional[Any] = None,
    ) -> None:
        self.min_training_samples = min_training_samples
        self.contamination = contamination
        self.cloud_client = cloud_client
        self.model_path = Path(model_path) if model_path else None
        self.metadata_path = Path(metadata_path) if metadata_path else (
            self.model_path.with_name("isolation_forest_metadata.json")
            if self.model_path
            else None
        )

        self._healthy_rows: list[list[float]] = []
        self._pipeline: Optional[Pipeline] = None
        self._decision_threshold: float = 0.0
        self._feature_names: list[str] = list(FEATURE_NAMES)
        self._mode: str = "untrained"  # "rcaeval_25f" | "online_5f" | "untrained"

        # Legacy online 5-feature state (used only if fitted online via observe_healthy)
        self._online_model: Optional[IsolationForest] = None
        self._feature_means: Optional[np.ndarray] = None
        self._feature_stds: Optional[np.ndarray] = None

        self.info = ModelInstrumentation(
            model_id="isolation_forest",
            display_name="Model B: Isolation Forest Anomaly Detector",
            category="Multivariate resource & traffic anomaly detection",
            kind="trained_ml",
            provider="scikit_learn",
            version="1.6.1",
            input_schema="25-feature 30s rolling window vector (data/models/feature_schema.json)",
            output_schema="dict[ready, anomalous, score, threshold, reason]",
            timeout_seconds=1.0,
            evidence_requirements=["healthy_baseline_samples"],
            available=True,
            ready=False,
            readiness_detail=f"Collecting healthy samples (0/{min_training_samples})",
        )

        if self.model_path and self.model_path.exists():
            self.load_persisted(self.model_path)

    @staticmethod
    def _extract_online_vector(sample: Telemetry) -> Optional[list[float]]:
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
        """Record verified healthy samples for online fitting when no RCAEval artifact is loaded."""
        if self._mode == "rcaeval_25f" and self.info.ready:
            return False
        if active_incident or sample.health != "up":
            return False
        if (sample.error_rate or 0.0) > 0.05 or (sample.p95_ms or 0.0) > 350.0:
            return False
        vec = self._extract_online_vector(sample)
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

        if self._online_model is None or len(self._healthy_rows) % 15 == 0:
            self.fit(self._healthy_rows)
        return True

    def fit(self, rows: list[list[float]]) -> None:
        """Fit lightweight 5-feature online IsolationForest strictly on healthy samples."""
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
        self._online_model = clf
        self._feature_means = means
        self._feature_stds = stds
        self._mode = "online_5f"
        self.info.ready = True
        self.info.readiness_detail = f"Trained online on {len(rows)} healthy samples"
        self.info.metadata = {
            "mode": "online_5f",
            "training_samples": len(rows),
        }

    def load_persisted(self, path: Path) -> bool:
        """Load trusted local joblib/pickle IsolationForest artifact and metadata."""
        try:
            blob = joblib.load(path)
        except Exception:
            try:
                with path.open("rb") as fh:
                    blob = pickle.load(fh)
            except Exception:
                self.info.ready = False
                return False

        if isinstance(blob, dict) and "pipeline" in blob:
            self._pipeline = blob["pipeline"]
            self._decision_threshold = float(blob.get("threshold", 0.0))
            self._feature_names = list(blob.get("feature_names") or FEATURE_NAMES)
            self._mode = "rcaeval_25f"
            meta = dict(blob.get("metadata") or {})
            if self.metadata_path and self.metadata_path.exists():
                try:
                    meta = json.loads(self.metadata_path.read_text(encoding="utf-8"))
                except Exception:
                    pass
            self.info.ready = True
            self.info.metadata = meta
            test_f1 = meta.get("test_metrics", {}).get("f1")
            f1_txt = f", test_F1={test_f1:.3f}" if isinstance(test_f1, (int, float)) else ""
            train_n = meta.get("healthy_training_windows", 0)
            self.info.readiness_detail = (
                f"Trained on RCAEval ({train_n} healthy windows{f1_txt})"
            )
            return True

        if isinstance(blob, dict) and "model" in blob:
            self._online_model = blob["model"]
            self._feature_means = blob["means"]
            self._feature_stds = blob["stds"]
            self._mode = "online_5f"
            count = int(blob.get("training_samples", 0))
            self.info.ready = True
            self.info.readiness_detail = f"Loaded online model ({count} healthy samples)"
            self.info.metadata = {"mode": "online_5f", "training_samples": count}
            return True

        self.info.ready = False
        return False

    def score_feature_vector(self, vector: np.ndarray) -> tuple[bool, float]:
        """Score a 25-feature vector using the trained Pipeline and tuned threshold."""
        if self._pipeline is None:
            raise RuntimeError("25-feature IsolationForest pipeline is not loaded")
        arr = np.asarray(vector, dtype=float).reshape(1, -1)
        # decision_function > 0 is normal, <= threshold is anomalous
        score = float(self._pipeline.decision_function(arr)[0])
        anomalous = score <= self._decision_threshold
        return anomalous, round(score, 4)

    def analyze(
        self,
        sample: Telemetry,
        *,
        history: Optional[Sequence[Telemetry]] = None,
        baseline: Optional[HealthyBaseline] = None,
        use_cloud: bool = True,
    ) -> dict[str, Any]:
        return self.timed_call(
            self._analyze_impl,
            sample,
            history=history,
            baseline=baseline,
            use_cloud=use_cloud,
        )

    def _analyze_impl(
        self,
        sample: Telemetry,
        *,
        history: Optional[Sequence[Telemetry]] = None,
        baseline: Optional[HealthyBaseline] = None,
        use_cloud: bool = True,
    ) -> dict[str, Any]:
        if not self.info.ready:
            return {
                "ready": False,
                "anomalous": False,
                "score": None,
                "threshold": None,
                "reason": self.info.readiness_detail,
            }

        if self._mode == "rcaeval_25f" and self._pipeline is not None:
            hist = list(history) if history is not None else [sample]
            base = baseline or compute_healthy_baseline(
                cpu_pct=[s.cpu_pct for s in hist],
                memory_mb=[s.memory_mb for s in hist],
                latency_ms=[s.p95_ms for s in hist],
                rps=[s.rps for s in hist],
            )
            feat_dict = extract_telemetry_window_features(hist, base)
            if feat_dict is None:
                return {
                    "ready": True,
                    "anomalous": False,
                    "score": None,
                    "threshold": self._decision_threshold,
                    "reason": "Insufficient 30s window samples for IsolationForest",
                }
            vec = features_dict_to_vector(feat_dict)
            cloud_res = (
                self.cloud_client.infer_anomaly(feat_dict)
                if (use_cloud and self.cloud_client is not None)
                else None
            )
            if cloud_res is not None and cloud_res.get("score") is not None:
                anomalous = bool(cloud_res.get("anomalous"))
                score = float(cloud_res["score"])
                self.info.metadata["inference_source"] = "cloud_render"
            else:
                anomalous, score = self.score_feature_vector(vec)
                self.info.metadata["inference_source"] = (
                    "local_fallback"
                    if self.cloud_client is not None and getattr(self.cloud_client, "configured", False)
                    else "local"
                )
            self.info.metadata["last_score"] = score
            return {
                "ready": True,
                "anomalous": anomalous,
                "score": score,
                "threshold": round(self._decision_threshold, 4),
                "reason": (
                    f"IsolationForest flagged anomaly (score={score:.3f} <= {self._decision_threshold:.3f})"
                    if anomalous
                    else f"Within healthy distribution (score={score:.3f} > {self._decision_threshold:.3f})"
                ),
            }

        if self._online_model is not None and self._feature_means is not None and self._feature_stds is not None:
            vec = self._extract_online_vector(sample)
            if vec is None:
                return {
                    "ready": True,
                    "anomalous": False,
                    "score": None,
                    "threshold": 0.0,
                    "reason": "Missing telemetry features; deferring to statistical detector",
                }
            arr = np.asarray([vec], dtype=float)
            scaled = (arr - self._feature_means) / self._feature_stds
            pred = int(self._online_model.predict(scaled)[0])
            score = round(float(self._online_model.decision_function(scaled)[0]), 4)
            anomalous = pred == -1
            self.info.metadata["last_score"] = score
            return {
                "ready": True,
                "anomalous": anomalous,
                "score": score,
                "threshold": 0.0,
                "reason": (
                    f"IsolationForest flagged multivariate anomaly (score={score:.3f})"
                    if anomalous
                    else f"Within learned multivariate distribution (score={score:.3f})"
                ),
            }

        return {
            "ready": False,
            "anomalous": False,
            "score": None,
            "threshold": None,
            "reason": "Model not initialized",
        }
