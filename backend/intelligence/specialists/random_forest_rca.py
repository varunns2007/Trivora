"""Random Forest Root-Cause Classifier specialist (scikit-learn)."""

from __future__ import annotations

import os
import pickle
from pathlib import Path
from typing import Any, Optional

import numpy as np
from sklearn.ensemble import RandomForestClassifier

from backend.intelligence.interfaces import BaseSpecialist, ModelInstrumentation
from backend.schemas import (
    ALLOWED_SERVICES,
    ActionSpec,
    ActionType,
    Incident,
    Plan,
    PlanSource,
    ServiceId,
    Telemetry,
)

DEFAULT_RF_MODEL_PATH = os.getenv("RANDOM_FOREST_MODEL_PATH", "./data/models/random_forest_rca.pkl")

SERVICE_INDEX: dict[str, float] = {"gateway": 0.0, "orders": 1.0, "inventory": 2.0}


class RandomForestRCASpecialist(BaseSpecialist):
    """Supervised Random Forest classifier mapping operational telemetry features to root cause & action."""

    FEATURE_NAMES: tuple[str, ...] = (
        "service_idx",
        "version_is_v2",
        "health_is_up",
        "rps",
        "p95_ms",
        "error_rate",
        "cpu_pct",
        "memory_mb",
        "dep_down_count",
    )

    def __init__(
        self,
        model_path: Optional[str] = DEFAULT_RF_MODEL_PATH,
        min_confidence: float = 0.65,
    ) -> None:
        self.model_path = Path(model_path) if model_path else None
        self.min_confidence = min_confidence
        self._model: Optional[RandomForestClassifier] = None
        self._label_action_map: dict[str, dict[str, Any]] = {}
        self._classes: list[str] = []

        self.info = ModelInstrumentation(
            model_id="random_forest_rca",
            display_name="Model H: Random Forest Root-Cause Classifier",
            category="Supervised root-cause classification & remediation mapping",
            kind="trained_ml",
            provider="scikit_learn",
            version="1.6.1",
            input_schema="Feature vector [service, version, health, rps, p95_ms, error_rate, cpu_pct, memory_mb, dep_down_count]",
            output_schema="dict[ready, root_cause, confidence, plan]",
            timeout_seconds=1.0,
            evidence_requirements=["trained_dataset_model"],
            available=True,
            ready=False,
            readiness_detail="Not trained yet (awaiting labeled dataset)",
        )

        if self.model_path and self.model_path.exists():
            self.load(self.model_path)

    @classmethod
    def extract_row_features(cls, row: dict[str, Any]) -> list[float]:
        svc = str(row.get("service", "orders")).strip().lower()
        ver = str(row.get("version", "v1")).strip().lower()
        health = str(row.get("health", "up")).strip().lower()
        dep_down = row.get("dep_down_count")
        if dep_down is None and isinstance(row.get("dependency_health"), dict):
            dep_down = sum(1 for v in row["dependency_health"].values() if v == "down")
        return [
            SERVICE_INDEX.get(svc, 1.0),
            1.0 if ver != "v1" else 0.0,
            1.0 if health == "up" else 0.0,
            float(row.get("rps") if row.get("rps") is not None else 0.0),
            float(row.get("p95_ms") if row.get("p95_ms") is not None else 0.0),
            float(row.get("error_rate") if row.get("error_rate") is not None else 0.0),
            float(row.get("cpu_pct") if row.get("cpu_pct") is not None else 0.0),
            float(row.get("memory_mb") if row.get("memory_mb") is not None else 0.0),
            float(dep_down if dep_down is not None else 0.0),
        ]

    @classmethod
    def extract_incident_features(
        cls, incident: Incident, root_telemetry: Optional[Telemetry] = None
    ) -> list[float]:
        dep_down = sum(1 for v in incident.context.dependency_health.values() if v == "down")
        extra_metrics = (incident.context.model_extra or {}).get("root_metrics") or {}
        row = {
            "service": incident.root_service,
            "version": incident.version,
            "health": (
                root_telemetry.health
                if root_telemetry
                else ("down" if incident.symptom == "service_down" else "up")
            ),
            "rps": root_telemetry.rps if root_telemetry else extra_metrics.get("rps", 2.0),
            "p95_ms": (
                root_telemetry.p95_ms
                if root_telemetry
                else extra_metrics.get(
                    "p95_ms", 500.0 if "latency" in incident.symptom else 100.0
                )
            ),
            "error_rate": (
                root_telemetry.error_rate
                if root_telemetry
                else extra_metrics.get(
                    "error_rate", 0.35 if "error" in incident.symptom else 0.0
                )
            ),
            "cpu_pct": root_telemetry.cpu_pct if root_telemetry else extra_metrics.get("cpu_pct", 0.0),
            "memory_mb": (
                root_telemetry.memory_mb if root_telemetry else extra_metrics.get("memory_mb", 0.0)
            ),
            "dep_down_count": dep_down,
        }
        return cls.extract_row_features(row)

    def fit_model(
        self,
        X: np.ndarray,
        y: list[str],
        *,
        label_action_map: dict[str, dict[str, Any]],
        n_estimators: int = 120,
        validation_accuracy: Optional[float] = None,
        validation_samples: int = 0,
    ) -> None:
        clf = RandomForestClassifier(
            n_estimators=n_estimators,
            random_state=42,
            class_weight="balanced",
        )
        clf.fit(X, y)
        self.set_trained_artifact(
            clf=clf,
            label_action_map=label_action_map,
            training_samples=int(X.shape[0]),
            validation_accuracy=validation_accuracy,
            validation_samples=validation_samples,
        )

    def set_trained_artifact(
        self,
        *,
        clf: RandomForestClassifier,
        label_action_map: dict[str, dict[str, Any]],
        training_samples: int,
        validation_accuracy: Optional[float] = None,
        validation_samples: int = 0,
    ) -> None:
        self._model = clf
        self._label_action_map = dict(label_action_map)
        self._classes = [str(c) for c in clf.classes_]
        self.info.ready = True
        acc_str = (
            f", val_acc={validation_accuracy * 100:.1f}% (n={validation_samples})"
            if validation_accuracy is not None
            else ""
        )
        self.info.readiness_detail = (
            f"Trained ({clf.n_estimators} trees, {training_samples} samples{acc_str})"
        )
        self.info.metadata = {
            "training_samples": training_samples,
            "validation_samples": validation_samples,
            "validation_accuracy": validation_accuracy,
            "n_estimators": int(clf.n_estimators),
            "classes": self._classes,
        }
        if self.model_path:
            self.save(self.model_path)

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("wb") as fh:
            pickle.dump(
                {
                    "model": self._model,
                    "label_action_map": self._label_action_map,
                    "metadata": self.info.metadata,
                },
                fh,
            )

    def load(self, path: Path) -> bool:
        try:
            with path.open("rb") as fh:
                blob = pickle.load(fh)
            clf: RandomForestClassifier = blob["model"]
            meta: dict[str, Any] = blob.get("metadata") or {}
            self._model = clf
            self._label_action_map = blob.get("label_action_map") or {}
            self._classes = [str(c) for c in clf.classes_]
            self.info.ready = True
            self.info.metadata = meta
            val_acc = meta.get("validation_accuracy")
            val_n = meta.get("validation_samples", 0)
            train_n = meta.get("training_samples", 0)
            acc_str = f", val_acc={val_acc * 100:.1f}% (n={val_n})" if val_acc is not None else ""
            self.info.readiness_detail = f"Loaded ({clf.n_estimators} trees, {train_n} samples{acc_str})"
            return True
        except Exception:
            self._model = None
            self.info.ready = False
            return False

    def analyze(
        self,
        incident: Incident,
        root_telemetry: Optional[Telemetry] = None,
    ) -> dict[str, Any]:
        return self.timed_call(self._analyze_impl, incident, root_telemetry)

    def _analyze_impl(
        self,
        incident: Incident,
        root_telemetry: Optional[Telemetry] = None,
    ) -> dict[str, Any]:
        if not self.info.ready or self._model is None:
            return {"ready": False, "matched": False, "plan": None, "reason": self.info.readiness_detail}

        vec = np.asarray([self.extract_incident_features(incident, root_telemetry)], dtype=float)
        probs = self._model.predict_proba(vec)[0]
        best_idx = int(np.argmax(probs))
        confidence = float(probs[best_idx])
        label = str(self._model.classes_[best_idx])

        if confidence < self.min_confidence:
            return {
                "ready": True,
                "matched": False,
                "root_cause": label,
                "confidence": round(confidence, 4),
                "plan": None,
                "reason": f"RandomForest confidence {confidence:.2f} below threshold {self.min_confidence:.2f}",
            }

        action_cfg = self._label_action_map.get(label, {})
        action_type_str = str(action_cfg.get("action_type", "restart")).lower()
        if action_type_str not in {a.value for a in ActionType}:
            action_type_str = "restart"
        target_svc = str(action_cfg.get("service") or incident.root_service).lower()
        if target_svc not in ALLOWED_SERVICES:
            target_svc = incident.root_service
        target_ver = action_cfg.get("target_version")
        if action_type_str == ActionType.ROLLBACK.value and not target_ver:
            target_ver = "v1"
        if action_type_str != ActionType.ROLLBACK.value:
            target_ver = None

        plan = Plan(
            incident_id=incident.id,
            root_cause=f"{label} (RandomForest confidence={confidence:.2f})",
            evidence_ids=[ev.id for ev in incident.evidence],
            source=PlanSource.SPECIALIST,
            action=ActionSpec(
                type=ActionType(action_type_str),
                service=target_svc,  # type: ignore[arg-type]
                target_version=target_ver,
            ),
            fallback=None,
        )
        return {
            "ready": True,
            "matched": True,
            "root_cause": label,
            "confidence": round(confidence, 4),
            "plan": plan,
            "reason": f"RandomForest classified root_cause='{label}' (confidence={confidence:.2f})",
        }
