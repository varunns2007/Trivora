"""Train Isolation Forest (anomaly detection) and Random Forest (root-cause classification)
from a user-provided CSV, JSON, or JSONL dataset with 1-second terminal progress updates.

Usage:
  python scripts/train_models.py --dataset path/to/dataset.csv
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
import threading
import time
from pathlib import Path
from typing import Any, Optional

import numpy as np
from sklearn.ensemble import IsolationForest, RandomForestClassifier
from sklearn.metrics import accuracy_score
from sklearn.model_selection import train_test_split

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.intelligence.specialists.isolation_forest import (
    DEFAULT_IF_MODEL_PATH,
    IsolationForestSpecialist,
)
from backend.intelligence.specialists.random_forest_rca import (
    DEFAULT_RF_MODEL_PATH,
    RandomForestRCASpecialist,
)


def _first(row: dict[str, Any], keys: tuple[str, ...], default: Any = None) -> Any:
    lower_map = {str(k).strip().lower(): v for k, v in row.items()}
    for k in keys:
        if k in lower_map and lower_map[k] not in ("", None, "null", "NaN", "nan"):
            return lower_map[k]
    return default


def _to_float(val: Any, default: float = 0.0) -> float:
    if val is None or val == "":
        return default
    try:
        return float(val)
    except (TypeError, ValueError):
        return default


def load_dataset(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        raise FileNotFoundError(f"Dataset file not found: {path}")

    suffix = path.suffix.lower()
    if suffix == ".csv":
        with path.open("r", encoding="utf-8-sig", newline="") as fh:
            return list(csv.DictReader(fh))
    if suffix == ".jsonl":
        rows: list[dict[str, Any]] = []
        with path.open("r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if line:
                    rows.append(json.loads(line))
        return rows
    if suffix == ".json":
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, list):
            return data
        if isinstance(data, dict) and isinstance(data.get("rows"), list):
            return data["rows"]
        raise ValueError("JSON dataset must be a list of objects or {'rows': [...]}")
    raise ValueError(f"Unsupported dataset format '{suffix}'. Use .csv, .json, or .jsonl")


def normalize_records(raw_rows: list[dict[str, Any]]) -> tuple[list[list[float]], list[dict[str, Any]]]:
    """Split raw dataset rows into healthy IsolationForest vectors and labeled RCA samples."""
    healthy_vectors: list[list[float]] = []
    labeled_rows: list[dict[str, Any]] = []

    for row in raw_rows:
        service = str(_first(row, ("service", "root_service", "target_service"), "orders")).strip().lower()
        if service not in {"gateway", "orders", "inventory"}:
            service = "orders"
        version = str(_first(row, ("version", "release", "app_version"), "v1")).strip()
        raw_health = str(_first(row, ("health", "status"), "up")).strip().lower()
        health = "down" if raw_health in {"down", "unhealthy", "failed", "0", "false"} else "up"

        rps = _to_float(_first(row, ("rps", "requests_per_sec", "request_rate"), 2.0), 2.0)
        p95_ms = _to_float(_first(row, ("p95_ms", "p95_latency_ms", "latency_ms", "response_time_ms"), 35.0), 35.0)
        error_rate = _to_float(_first(row, ("error_rate", "err_rate", "failure_rate"), 0.0), 0.0)
        if error_rate > 1.0:
            error_rate = min(1.0, error_rate / 100.0)
        cpu_pct = _to_float(_first(row, ("cpu_pct", "cpu", "cpu_percent"), 0.0), 0.0)
        memory_mb = _to_float(_first(row, ("memory_mb", "mem_mb", "memory"), 0.0), 0.0)
        dep_down = _to_float(_first(row, ("dep_down_count", "downstream_down"), 0.0), 0.0)

        label_raw = _first(row, ("root_cause", "cause", "label", "fault_type", "incident_type", "symptom"))
        is_healthy_raw = _first(row, ("is_healthy", "healthy"))
        is_anomaly_raw = _first(row, ("is_anomaly", "anomaly"))

        label_str = str(label_raw).strip() if label_raw is not None else ""
        is_healthy = False
        if is_healthy_raw is not None:
            is_healthy = str(is_healthy_raw).strip().lower() in {"1", "true", "yes", "healthy"}
        elif is_anomaly_raw is not None:
            is_healthy = str(is_anomaly_raw).strip().lower() in {"0", "false", "no"}
        elif label_str.lower() in {"healthy", "normal", "none", "ok", ""}:
            is_healthy = (health == "up" and error_rate <= 0.05 and p95_ms <= 350.0)

        if is_healthy:
            healthy_vectors.append([rps, p95_ms, error_rate, cpu_pct, memory_mb])

        if label_str and label_str.lower() not in {"healthy", "normal", "none", "ok"}:
            action_raw = str(_first(row, ("action", "recommended_action", "remediation"), "")).strip().lower()
            if action_raw not in {"restart", "rollback", "scale"}:
                action_raw = "rollback" if version != "v1" else "restart"
            target_ver = _first(row, ("target_version",), "v1" if action_raw == "rollback" else None)

            labeled_rows.append(
                {
                    "features": RandomForestRCASpecialist.extract_row_features(
                        {
                            "service": service,
                            "version": version,
                            "health": health,
                            "rps": rps,
                            "p95_ms": p95_ms,
                            "error_rate": error_rate,
                            "cpu_pct": cpu_pct,
                            "memory_mb": memory_mb,
                            "dep_down_count": dep_down,
                        }
                    ),
                    "label": label_str,
                    "service": service,
                    "action_type": action_raw,
                    "target_version": target_ver,
                }
            )

    return healthy_vectors, labeled_rows


def train_with_progress(
    dataset_path: Path,
    *,
    if_out: Path = Path(DEFAULT_IF_MODEL_PATH),
    rf_out: Path = Path(DEFAULT_RF_MODEL_PATH),
    if_trees: int = 100,
    rf_trees: int = 120,
    contamination: float = 0.05,
    tick_seconds: float = 1.0,
) -> dict[str, Any]:
    """Train IsolationForest & RandomForest with real per-second progress output."""
    status: dict[str, Any] = {
        "stage": "Loading dataset",
        "detail": str(dataset_path),
        "done": False,
        "error": None,
        "result": None,
    }
    lock = threading.Lock()
    started = time.monotonic()

    def _set_status(stage: str, detail: str) -> None:
        with lock:
            status["stage"] = stage
            status["detail"] = detail

    def _worker() -> None:
        try:
            raw_rows = load_dataset(dataset_path)
            _set_status("Preprocessing", f"Normalizing {len(raw_rows)} dataset rows")
            healthy_vectors, labeled_rows = normalize_records(raw_rows)

            if len(healthy_vectors) < 5 and len(labeled_rows) < 5:
                raise ValueError(
                    f"Dataset too small or missing recognized columns "
                    f"(healthy={len(healthy_vectors)}, labeled_incidents={len(labeled_rows)})"
                )

            summary: dict[str, Any] = {
                "total_rows": len(raw_rows),
                "healthy_rows": len(healthy_vectors),
                "labeled_incident_rows": len(labeled_rows),
            }

            # 1. Train Isolation Forest incrementally (warm_start) on healthy samples
            if len(healthy_vectors) >= 5:
                arr = np.asarray(healthy_vectors, dtype=float)
                means = arr.mean(axis=0)
                stds = np.where(arr.std(axis=0) > 1e-6, arr.std(axis=0), 1.0)
                scaled = (arr - means) / stds

                if_clf = IsolationForest(
                    n_estimators=10,
                    warm_start=True,
                    contamination=contamination,
                    random_state=42,
                )
                step = max(10, if_trees // 5)
                for n_est in range(step, if_trees + 1, step):
                    if_clf.set_params(n_estimators=n_est)
                    if_clf.fit(scaled)
                    _set_status(
                        "Training Isolation Forest",
                        f"trees={n_est}/{if_trees} | healthy_samples={len(healthy_vectors)}",
                    )
                if if_clf.n_estimators != if_trees:
                    if_clf.set_params(n_estimators=if_trees)
                    if_clf.fit(scaled)

                if_out.parent.mkdir(parents=True, exist_ok=True)
                import pickle

                with if_out.open("wb") as fh:
                    pickle.dump(
                        {
                            "model": if_clf,
                            "means": means,
                            "stds": stds,
                            "training_samples": len(healthy_vectors),
                        },
                        fh,
                    )
                summary["isolation_forest"] = {
                    "saved_to": str(if_out),
                    "trees": if_trees,
                    "training_samples": len(healthy_vectors),
                }

            # 2. Train Random Forest Root-Cause Classifier incrementally with holdout validation
            if len(labeled_rows) >= 5:
                X = np.asarray([r["features"] for r in labeled_rows], dtype=float)
                y = [r["label"] for r in labeled_rows]

                label_action_map: dict[str, dict[str, Any]] = {}
                for r in labeled_rows:
                    label_action_map.setdefault(
                        r["label"],
                        {
                            "service": r["service"],
                            "action_type": r["action_type"],
                            "target_version": r["target_version"],
                        },
                    )

                unique_classes = set(y)
                can_stratify = len(unique_classes) > 1 and all(y.count(c) >= 2 for c in unique_classes)
                if len(labeled_rows) >= 10:
                    X_train, X_val, y_train, y_val = train_test_split(
                        X,
                        y,
                        test_size=0.2,
                        random_state=42,
                        stratify=y if can_stratify else None,
                    )
                else:
                    X_train, X_val, y_train, y_val = X, X, y, y

                rf_clf = RandomForestClassifier(
                    n_estimators=10,
                    warm_start=True,
                    random_state=42,
                )
                step = max(10, rf_trees // 6)
                last_val_acc: Optional[float] = None
                for n_est in range(step, rf_trees + 1, step):
                    rf_clf.set_params(n_estimators=n_est)
                    rf_clf.fit(X_train, y_train)
                    preds = rf_clf.predict(X_val)
                    last_val_acc = round(float(accuracy_score(y_val, preds)), 4)
                    _set_status(
                        "Training Random Forest RCA",
                        f"trees={n_est}/{rf_trees} | val_acc={last_val_acc * 100:.1f}% | classes={len(unique_classes)}",
                    )

                if rf_clf.n_estimators != rf_trees:
                    rf_clf.set_params(n_estimators=rf_trees)
                    rf_clf.fit(X_train, y_train)
                    preds = rf_clf.predict(X_val)
                    last_val_acc = round(float(accuracy_score(y_val, preds)), 4)

                spec = RandomForestRCASpecialist(model_path=str(rf_out))
                spec.set_trained_artifact(
                    clf=rf_clf,
                    label_action_map=label_action_map,
                    training_samples=len(X_train),
                    validation_accuracy=last_val_acc,
                    validation_samples=len(X_val),
                )
                summary["random_forest_rca"] = {
                    "saved_to": str(rf_out),
                    "trees": rf_trees,
                    "training_samples": len(X_train),
                    "validation_samples": len(X_val),
                    "validation_accuracy": last_val_acc,
                    "classes": sorted(unique_classes),
                }

            with lock:
                status["result"] = summary
                status["stage"] = "Completed"
                status["detail"] = "Models saved and ready"
                status["done"] = True
        except Exception as exc:
            with lock:
                status["error"] = str(exc)
                status["done"] = True

    worker = threading.Thread(target=_worker, daemon=True)
    worker.start()

    # Emit terminal progress every second while training runs (and final line on finish)
    last_printed_sec = -1
    while True:
        elapsed = int(time.monotonic() - started)
        with lock:
            done = status["done"]
            stage = status["stage"]
            detail = status["detail"]
            err = status["error"]
            res = status["result"]

        if elapsed > last_printed_sec or done:
            last_printed_sec = elapsed
            print(f"[{elapsed:02d}s] {stage}: {detail}", flush=True)

        if done:
            if err:
                raise RuntimeError(f"Training failed: {err}")
            return res  # type: ignore[return-value]

        time.sleep(tick_seconds)


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Train SentinelLoop Isolation Forest + Random Forest RCA models with 1s terminal progress."
    )
    parser.add_argument("--dataset", required=True, help="Path to CSV, JSON, or JSONL dataset")
    parser.add_argument("--if-trees", type=int, default=100, help="Isolation Forest estimators")
    parser.add_argument("--rf-trees", type=int, default=120, help="Random Forest estimators")
    parser.add_argument("--contamination", type=float, default=0.05, help="Isolation Forest contamination")
    args = parser.parse_args()

    result = train_with_progress(
        Path(args.dataset),
        if_trees=args.if_trees,
        rf_trees=args.rf_trees,
        contamination=args.contamination,
    )
    print("\nTraining Summary:")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
