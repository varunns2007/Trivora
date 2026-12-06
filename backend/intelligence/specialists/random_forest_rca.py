"""Model H — Random Forest Operational Failure Classifier (scikit-learn).

Classifies supported operational failure categories from shared 30-second
rolling-window features with calibrated abstention and evidence consistency checks.

Random Forest NEVER independently authorizes or executes recovery actions.
"""

from __future__ import annotations

import json
import math
import os
import pickle
from pathlib import Path
from typing import Any, Optional, Sequence

import joblib
import numpy as np
from sklearn.ensemble import RandomForestClassifier
from sklearn.pipeline import Pipeline

from backend.intelligence.interfaces import BaseSpecialist, ModelInstrumentation
from backend.schemas import Incident, Telemetry
from training.feature_extraction import (
    FEATURE_NAMES,
    HealthyBaseline,
    PREPROCESSING_VERSION,
    compute_healthy_baseline,
    extract_telemetry_window_features,
    features_dict_to_vector,
)

DEFAULT_RF_MODEL_PATH = os.getenv(
    "RANDOM_FOREST_MODEL_PATH", "./data/models/random_forest_rca.pkl"
)
DEFAULT_RF_META_PATH = os.getenv(
    "RANDOM_FOREST_META_PATH", "./data/models/random_forest_metadata.json"
)

# Reviewed runbook mapping from failure category to candidate recovery suggestion.
# Every suggestion still enters SafetyPolicy + EvidenceValidator + IndependentVerifier.
FAILURE_CATEGORY_RUNBOOK: dict[str, dict[str, Any]] = {
    "cpu_overload": {
        "action_type": "restart",
        "rationale": "CPU saturation detected; restart clears runaway worker threads",
    },
    "memory_pressure": {
        "action_type": "restart",
        "rationale": "Memory pressure detected; restart reclaims leaked heap/buffers",
    },
    "disk_stress": {
        "action_type": "restart",
        "rationale": "Disk I/O stress detected; restart resets blocked I/O descriptors",
    },
    "network_delay": {
        "action_type": "restart",
        "rationale": "Network latency degradation detected; restart refreshes connections",
    },
    "packet_loss": {
        "action_type": "restart",
        "rationale": "Packet loss degradation detected; restart resets socket pools",
    },
    "socket_failure": {
        "action_type": "restart",
        "rationale": "Socket exhaustion detected; restart clears stale file descriptors",
    },
}


class RandomForestRCASpecialist(BaseSpecialist):
    """Classifies supported operational failure categories with explicit abstention."""

    def __init__(
        self,
        model_path: Optional[str] = None,
        metadata_path: Optional[str] = None,
        abstention_threshold: float = 0.85,
        cloud_client: Optional[Any] = None,
    ) -> None:
        self.model_path = Path(model_path) if model_path else None
        self.cloud_client = cloud_client
        self.metadata_path = Path(metadata_path) if metadata_path else (
            self.model_path.with_name("random_forest_metadata.json")
            if self.model_path
            else None
        )
        self.abstention_threshold = abstention_threshold

        self._pipeline: Optional[Pipeline] = None
        self._classes: list[str] = []
        self._supported_classes: set[str] = set()
        self._feature_names: list[str] = list(FEATURE_NAMES)
        self._preprocessing_version: str = PREPROCESSING_VERSION

        self.info = ModelInstrumentation(
            model_id="random_forest_rca",
            display_name="Model H: Random Forest Failure Classifier",
            category="Operational failure category classification (with abstention)",
            kind="trained_ml",
            provider="scikit_learn",
            version="1.6.1",
            input_schema="25-feature 30s rolling window vector (data/models/feature_schema.json)",
            output_schema="dict[ready, accepted, abstained, predicted_class, confidence, reason]",
            timeout_seconds=1.0,
            evidence_requirements=["30s_telemetry_window", "healthy_baseline"],
            available=True,
            ready=False,
            readiness_detail="Not trained yet (awaiting RCAEval dataset training)",
        )

        if self.model_path and self.model_path.exists():
            self.load_persisted(self.model_path)

    def load_persisted(self, path: Path) -> bool:
        try:
            blob = joblib.load(path)
        except Exception:
            try:
                with path.open("rb") as fh:
                    blob = pickle.load(fh)
            except Exception:
                self.info.ready = False
                return False

        if not isinstance(blob, dict) or "pipeline" not in blob:
            self.info.ready = False
            return False

        self._pipeline = blob["pipeline"]
        self._classes = [str(c) for c in blob.get("classes", [])]
        self._supported_classes = set(blob.get("supported_classes") or self._classes)
        self._feature_names = list(blob.get("feature_names") or FEATURE_NAMES)
        self._preprocessing_version = str(blob.get("preprocessing_version") or PREPROCESSING_VERSION)
        if "abstention_threshold" in blob:
            self.abstention_threshold = float(blob["abstention_threshold"])

        meta: dict[str, Any] = dict(blob.get("metadata") or {})
        if self.metadata_path and self.metadata_path.exists():
            try:
                meta = json.loads(self.metadata_path.read_text(encoding="utf-8"))
            except Exception:
                pass

        self.info.ready = True
        self.info.metadata = meta
        macro_f1 = meta.get("test_metrics", {}).get("macro_f1")
        f1_str = f", test_macro_F1={macro_f1:.3f}" if isinstance(macro_f1, (int, float)) else ""
        self.info.readiness_detail = (
            f"Trained on RCAEval ({len(self._classes)} classes, threshold={self.abstention_threshold:.2f}{f1_str})"
        )
        return True

    def _evidence_contradicts(
        self, predicted_class: str, feat_dict: dict[str, float], incident: Incident
    ) -> Optional[str]:
        """Reject predictions when observed incident evidence contradicts the predicted failure."""
        if incident.version != "v1" and "checkout_handler_error" in incident.context.log_signatures:
            return "Release regression evidence (version != v1) contradicts resource failure class"
        if incident.symptom == "service_down":
            return "Service is down; health outage takes precedence over resource classification"

        cpu_ratio = feat_dict.get("cpu_ratio", math.nan)
        mem_ratio = feat_dict.get("mem_ratio", math.nan)
        mem_slope = feat_dict.get("mem_slope_mb_per_s", math.nan)
        lat_ratio = feat_dict.get("latency_ratio", math.nan)

        if predicted_class == "cpu_overload" and not math.isnan(cpu_ratio) and cpu_ratio < 1.25:
            return f"Predicted cpu_overload contradicted by cpu_ratio={cpu_ratio:.2f} (< 1.25)"
        if predicted_class == "memory_pressure" and not math.isnan(mem_ratio) and mem_ratio < 1.15 and (math.isnan(mem_slope) or mem_slope <= 0.0):
            return f"Predicted memory_pressure contradicted by mem_ratio={mem_ratio:.2f}"
        if predicted_class in {"network_delay", "packet_loss"} and not math.isnan(lat_ratio) and lat_ratio < 1.2:
            return f"Predicted {predicted_class} contradicted by normal latency_ratio={lat_ratio:.2f}"
        return None

    def classify_window(
        self,
        feat_dict: dict[str, float],
        *,
        incident: Optional[Incident] = None,
    ) -> dict[str, Any]:
        """Classify a 25-feature dict with abstention, support check, and evidence checks."""
        if not self.info.ready or self._pipeline is None:
            return {
                "ready": False,
                "accepted": False,
                "abstained": True,
                "predicted_class": None,
                "confidence": None,
                "reason": self.info.readiness_detail,
            }

        # Require core telemetry features to be non-missing
        core_keys = ("cpu_mean", "mem_mean_mb", "latency_mean_ms")
        missing_core = [k for k in core_keys if math.isnan(feat_dict.get(k, math.nan))]
        if len(missing_core) >= 2:
            return {
                "ready": True,
                "accepted": False,
                "abstained": True,
                "predicted_class": None,
                "confidence": None,
                "reason": f"Abstained: missing required telemetry features {missing_core}",
            }

        vec = features_dict_to_vector(feat_dict).reshape(1, -1)
        cloud_res = (
            self.cloud_client.infer_classify(feat_dict, incident=incident)
            if self.cloud_client is not None
            else None
        )
        if cloud_res is not None and cloud_res.get("ready"):
            self.info.metadata["last_prediction"] = cloud_res.get("predicted_class")
            self.info.metadata["last_confidence"] = cloud_res.get("confidence")
            self.info.metadata["last_abstained"] = bool(cloud_res.get("abstained", True))
            self.info.metadata["inference_source"] = "cloud_render"
            return {
                "ready": True,
                "accepted": bool(cloud_res.get("accepted")),
                "abstained": bool(cloud_res.get("abstained", True)),
                "predicted_class": cloud_res.get("predicted_class"),
                "confidence": cloud_res.get("confidence"),
                "runbook": cloud_res.get("runbook"),
                "reason": cloud_res.get("reason"),
            }

        self.info.metadata["inference_source"] = (
            "local_fallback"
            if self.cloud_client is not None and getattr(self.cloud_client, "configured", False)
            else "local"
        )
        probs = self._pipeline.predict_proba(vec)[0]
        classes = [str(c) for c in self._pipeline.classes_]
        best_idx = int(np.argmax(probs))
        confidence = round(float(probs[best_idx]), 4)
        predicted = classes[best_idx]

        self.info.metadata["last_prediction"] = predicted
        self.info.metadata["last_confidence"] = confidence

        if predicted not in self._supported_classes:
            self.info.metadata["last_abstained"] = True
            return {
                "ready": True,
                "accepted": False,
                "abstained": True,
                "predicted_class": predicted,
                "confidence": confidence,
                "reason": f"Abstained: class '{predicted}' has insufficient validation support",
            }

        if confidence < self.abstention_threshold:
            self.info.metadata["last_abstained"] = True
            return {
                "ready": True,
                "accepted": False,
                "abstained": True,
                "predicted_class": predicted,
                "confidence": confidence,
                "reason": (
                    f"Abstained: confidence {confidence:.2f} < threshold {self.abstention_threshold:.2f} "
                    f"(top candidate '{predicted}')"
                ),
            }

        if incident is not None:
            contradiction = self._evidence_contradicts(predicted, feat_dict, incident)
            if contradiction:
                self.info.metadata["last_abstained"] = True
                return {
                    "ready": True,
                    "accepted": False,
                    "abstained": True,
                    "predicted_class": predicted,
                    "confidence": confidence,
                    "reason": f"Abstained: {contradiction}",
                }

        self.info.metadata["last_abstained"] = False
        return {
            "ready": True,
            "accepted": True,
            "abstained": False,
            "predicted_class": predicted,
            "confidence": confidence,
            "runbook": FAILURE_CATEGORY_RUNBOOK.get(predicted),
            "reason": f"Classified failure category '{predicted}' (score={confidence:.2f} >= {self.abstention_threshold:.2f})",
        }

    def analyze(
        self,
        incident: Incident,
        *,
        history: Optional[Sequence[Telemetry]] = None,
        baseline: Optional[HealthyBaseline] = None,
    ) -> dict[str, Any]:
        return self.timed_call(self._analyze_impl, incident, history=history, baseline=baseline)

    def _analyze_impl(
        self,
        incident: Incident,
        *,
        history: Optional[Sequence[Telemetry]] = None,
        baseline: Optional[HealthyBaseline] = None,
    ) -> dict[str, Any]:
        if not self.info.ready or self._pipeline is None:
            return {
                "ready": False,
                "accepted": False,
                "abstained": True,
                "predicted_class": None,
                "confidence": None,
                "reason": self.info.readiness_detail,
            }

        if history:
            base = baseline or compute_healthy_baseline(
                cpu_pct=[s.cpu_pct for s in history],
                memory_mb=[s.memory_mb for s in history],
                latency_ms=[s.p95_ms for s in history],
                rps=[s.rps for s in history],
            )
            feat_dict = extract_telemetry_window_features(history, base)
            if feat_dict is None:
                return {
                    "ready": True,
                    "accepted": False,
                    "abstained": True,
                    "predicted_class": None,
                    "confidence": None,
                    "reason": "Abstained: insufficient 30s window samples for RandomForest classification",
                }
            return self.classify_window(feat_dict, incident=incident)

        # If caller supplied precomputed feature_dict in incident.context extra, use it;
        # otherwise abstain safely rather than fabricating features.
        extra_feats = (incident.context.model_extra or {}).get("window_features")
        if isinstance(extra_feats, dict):
            return self.classify_window(extra_feats, incident=incident)

        return {
            "ready": True,
            "accepted": False,
            "abstained": True,
            "predicted_class": None,
            "confidence": None,
            "reason": "Abstained: 30s window feature vector unavailable at inference time",
        }
