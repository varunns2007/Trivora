"""Training, hyperparameter tuning, and held-out evaluation for Isolation Forest and Random Forest."""

from __future__ import annotations

import hashlib
import json
import math
import time
from pathlib import Path
from typing import Any, Callable, Optional

import joblib
import numpy as np
import pandas as pd
import sklearn
from sklearn.ensemble import IsolationForest, RandomForestClassifier
from sklearn.impute import SimpleImputer
from sklearn.metrics import (
    accuracy_score,
    average_precision_score,
    balanced_accuracy_score,
    classification_report,
    confusion_matrix,
    f1_score,
    precision_recall_fscore_support,
    precision_score,
    recall_score,
    roc_auc_score,
)
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler

from backend.schemas import utc_now_iso
from training.feature_extraction import FEATURE_NAMES, PREPROCESSING_VERSION
from training.split_datasets import DatasetSplits


def _measure_latency(fn: Callable[[np.ndarray], Any], X: np.ndarray, max_samples: int = 200) -> tuple[float, float]:
    n = min(len(X), max_samples)
    times_ms: list[float] = []
    for i in range(n):
        row = X[i : i + 1]
        t0 = time.perf_counter()
        fn(row)
        times_ms.append((time.perf_counter() - t0) * 1000.0)
    if not times_ms:
        return 0.0, 0.0
    return round(float(np.mean(times_ms)), 4), round(float(np.percentile(times_ms, 95)), 4)


def _eval_binary_predictions(y_true: np.ndarray, scores: np.ndarray, threshold: float) -> dict[str, Any]:
    # decision_function: lower/more negative => more anomalous; anomalous if score <= threshold
    y_pred = (scores <= threshold).astype(int)
    cm = confusion_matrix(y_true, y_pred, labels=[0, 1])
    tn, fp, fn, tp = (int(cm[0, 0]), int(cm[0, 1]), int(cm[1, 0]), int(cm[1, 1]))
    fpr = fp / float(fp + tn) if (fp + tn) > 0 else 0.0
    fnr = fn / float(fn + tp) if (fn + tp) > 0 else 0.0
    return {
        "precision": round(float(precision_score(y_true, y_pred, zero_division=0)), 4),
        "recall": round(float(recall_score(y_true, y_pred, zero_division=0)), 4),
        "f1": round(float(f1_score(y_true, y_pred, zero_division=0)), 4),
        "fpr": round(float(fpr), 4),
        "fnr": round(float(fnr), 4),
        "roc_auc": round(float(roc_auc_score(y_true, -scores)), 4),
        "pr_auc": round(float(average_precision_score(y_true, -scores)), 4),
        "confusion_matrix": {"tn": tn, "fp": fp, "fn": fn, "tp": tp},
    }


def _tune_if_threshold(y_val: np.ndarray, val_scores: np.ndarray) -> tuple[float, dict[str, Any]]:
    # Scan quantile thresholds over validation scores
    candidates = np.unique(np.quantile(val_scores, np.linspace(0.05, 0.95, 91)))
    best_thresh = 0.0
    best_metrics = _eval_binary_predictions(y_val, val_scores, 0.0)
    best_key = (-1.0, -1.0)

    for th in candidates:
        m = _eval_binary_predictions(y_val, val_scores, float(th))
        # Prefer thresholds keeping FPR <= 0.05 while maximizing F1
        within_fpr_budget = 1.0 if m["fpr"] <= 0.05 else 0.0
        key = (within_fpr_budget, m["f1"] - max(0.0, m["fpr"] - 0.05))
        if key > best_key:
            best_key = key
            best_thresh = float(th)
            best_metrics = m

    return round(best_thresh, 6), best_metrics


def train_and_evaluate_isolation_forest(
    eval_df: pd.DataFrame,
    splits: DatasetSplits,
    *,
    model_out: Path = Path("data/models/isolation_forest.pkl"),
    meta_out: Path = Path("data/models/isolation_forest_metadata.json"),
    report_out: Path = Path("reports/isolation_forest_evaluation.json"),
    dataset_hashes: Optional[dict[str, str]] = None,
    status_cb: Optional[Callable[[str], None]] = None,
) -> dict[str, Any]:
    """Train IsolationForest exclusively on healthy train windows, tune on val, test on held-out test."""
    t_start = time.perf_counter()
    feat_cols = list(FEATURE_NAMES)

    train_healthy = eval_df[(eval_df["run_id"].isin(splits.train_runs)) & (eval_df["is_anomaly"] == 0)]
    val_df = eval_df[eval_df["run_id"].isin(splits.val_runs)]
    test_df = eval_df[eval_df["run_id"].isin(splits.test_runs)]

    X_train = train_healthy[feat_cols].to_numpy(dtype=float)
    X_val = val_df[feat_cols].to_numpy(dtype=float)
    y_val = val_df["is_anomaly"].to_numpy(dtype=int)
    X_test = test_df[feat_cols].to_numpy(dtype=float)
    y_test = test_df["is_anomaly"].to_numpy(dtype=int)

    # Compact hyperparameter grid (avoid exhaustive search)
    param_grid = [
        {"n_estimators": 100, "max_samples": "auto", "contamination": "auto"},
        {"n_estimators": 200, "max_samples": "auto", "contamination": "auto"},
        {"n_estimators": 300, "max_samples": "auto", "contamination": "auto"},
        {"n_estimators": 200, "max_samples": 0.5, "contamination": 0.01},
        {"n_estimators": 200, "max_samples": 0.8, "contamination": 0.02},
        {"n_estimators": 200, "max_samples": 0.8, "contamination": 0.05},
    ]

    best_pipe: Optional[Pipeline] = None
    best_params: dict[str, Any] = {}
    best_thresh = 0.0
    best_val_metrics: dict[str, Any] = {}
    best_score_tuple = (-1.0, -1.0)
    trials: list[dict[str, Any]] = []

    for idx, params in enumerate(param_grid, start=1):
        if status_cb:
            status_cb(
                f"Grid {idx}/{len(param_grid)} (n={params['n_estimators']}, max_samples={params['max_samples']})"
            )
        pipe = Pipeline(
            [
                ("imputer", SimpleImputer(strategy="median")),
                ("scaler", StandardScaler()),
                (
                    "model",
                    IsolationForest(
                        n_estimators=params["n_estimators"],
                        max_samples=params["max_samples"],
                        contamination=params["contamination"],
                        random_state=42,
                        n_jobs=-1,
                    ),
                ),
            ]
        )
        pipe.fit(X_train)
        val_scores = pipe.decision_function(X_val)
        thresh, val_m = _tune_if_threshold(y_val, val_scores)
        trials.append({"params": params, "threshold": thresh, "val_metrics": val_m})

        key = (1.0 if val_m["fpr"] <= 0.05 else 0.0, val_m["f1"])
        if key > best_score_tuple:
            best_score_tuple = key
            best_pipe = pipe
            best_params = params
            best_thresh = thresh
            best_val_metrics = val_m

    assert best_pipe is not None
    train_duration_sec = round(time.perf_counter() - t_start, 3)

    test_scores = best_pipe.decision_function(X_test)
    test_metrics = _eval_binary_predictions(y_test, test_scores, best_thresh)
    avg_ms, p95_ms = _measure_latency(best_pipe.decision_function, X_test)
    test_metrics["avg_inference_ms"] = avg_ms
    test_metrics["p95_inference_ms"] = p95_ms

    trained_at = utc_now_iso()
    metadata = {
        "model_id": "isolation_forest",
        "model_version": sklearn.__version__,
        "preprocessing_version": PREPROCESSING_VERSION,
        "trained_at": trained_at,
        "training_duration_sec": train_duration_sec,
        "training_datasets": ["RE1-OB", "RE2-OB"],
        "dataset_hashes": dataset_hashes or {},
        "healthy_training_windows": int(len(X_train)),
        "validation_windows": int(len(X_val)),
        "test_windows": int(len(X_test)),
        "splits": splits.metadata,
        "hyperparameters": best_params,
        "decision_threshold": best_thresh,
        "feature_names": feat_cols,
        "validation_metrics": best_val_metrics,
        "test_metrics": test_metrics,
    }

    # Safe atomic write: write to temp file, validate round-trip load & inference before replacing
    model_out.parent.mkdir(parents=True, exist_ok=True)
    tmp_model = model_out.with_suffix(".pkl.tmp")
    payload = {
        "pipeline": best_pipe,
        "threshold": best_thresh,
        "feature_names": feat_cols,
        "preprocessing_version": PREPROCESSING_VERSION,
        "metadata": metadata,
    }
    joblib.dump(payload, tmp_model)

    # Validate round-trip loading & sample inference
    loaded = joblib.load(tmp_model)
    _ = loaded["pipeline"].decision_function(X_test[:2])
    tmp_model.replace(model_out)

    meta_out.parent.mkdir(parents=True, exist_ok=True)
    meta_out.write_text(json.dumps(metadata, indent=2), encoding="utf-8")

    eval_report = {
        **metadata,
        "grid_trials": trials,
    }
    report_out.parent.mkdir(parents=True, exist_ok=True)
    report_out.write_text(json.dumps(eval_report, indent=2), encoding="utf-8")
    return eval_report


def train_and_evaluate_random_forest(
    eval_df: pd.DataFrame,
    splits: DatasetSplits,
    *,
    model_out: Path = Path("data/models/random_forest_rca.pkl"),
    meta_out: Path = Path("data/models/random_forest_metadata.json"),
    report_out: Path = Path("reports/random_forest_evaluation.json"),
    dataset_hashes: Optional[dict[str, str]] = None,
    status_cb: Optional[Callable[[str], None]] = None,
) -> dict[str, Any]:
    """Train RandomForestClassifier on labeled failures, tune on val, evaluate on held-out test."""
    t_start = time.perf_counter()
    feat_cols = list(FEATURE_NAMES)

    fail_df = eval_df[eval_df["is_anomaly"] == 1]
    train_df = fail_df[fail_df["run_id"].isin(splits.train_runs)]
    val_df = fail_df[fail_df["run_id"].isin(splits.val_runs)]
    test_df = fail_df[fail_df["run_id"].isin(splits.test_runs)]

    X_train = train_df[feat_cols].to_numpy(dtype=float)
    y_train = train_df["fault_category"].to_numpy(dtype=str)
    X_val = val_df[feat_cols].to_numpy(dtype=float)
    y_val = val_df["fault_category"].to_numpy(dtype=str)
    X_test = test_df[feat_cols].to_numpy(dtype=float)
    y_test = test_df["fault_category"].to_numpy(dtype=str)

    param_grid = [
        {"n_estimators": 200, "max_depth": 12, "min_samples_leaf": 3},
        {"n_estimators": 300, "max_depth": 12, "min_samples_leaf": 3},
        {"n_estimators": 200, "max_depth": 16, "min_samples_leaf": 2},
        {"n_estimators": 300, "max_depth": None, "min_samples_leaf": 2},
        {"n_estimators": 200, "max_depth": 10, "min_samples_leaf": 5},
    ]

    best_pipe: Optional[Pipeline] = None
    best_params: dict[str, Any] = {}
    best_val_macro_f1 = -1.0
    trials: list[dict[str, Any]] = []

    for idx, params in enumerate(param_grid, start=1):
        if status_cb:
            status_cb(
                f"Grid {idx}/{len(param_grid)} (n={params['n_estimators']}, depth={params['max_depth']}, leaf={params['min_samples_leaf']})"
            )
        pipe = Pipeline(
            [
                ("imputer", SimpleImputer(strategy="median")),
                (
                    "model",
                    RandomForestClassifier(
                        n_estimators=params["n_estimators"],
                        max_depth=params["max_depth"],
                        min_samples_leaf=params["min_samples_leaf"],
                        class_weight="balanced",
                        random_state=42,
                        n_jobs=-1,
                    ),
                ),
            ]
        )
        pipe.fit(X_train, y_train)
        val_pred = pipe.predict(X_val)
        macro_f1 = float(f1_score(y_val, val_pred, average="macro", zero_division=0))
        val_acc = float(accuracy_score(y_val, val_pred))
        trials.append(
            {
                "params": params,
                "val_macro_f1": round(macro_f1, 4),
                "val_accuracy": round(val_acc, 4),
            }
        )
        if macro_f1 > best_val_macro_f1:
            best_val_macro_f1 = macro_f1
            best_pipe = pipe
            best_params = params

    assert best_pipe is not None
    train_duration_sec = round(time.perf_counter() - t_start, 3)

    # Check per-class validation support
    val_counts = pd.Series(y_val).value_counts().to_dict()
    classes = [str(c) for c in best_pipe.classes_]
    supported_classes = [c for c in classes if val_counts.get(c, 0) >= 10]

    # Tune abstention threshold starting from 0.85 on validation probabilities
    val_probs = best_pipe.predict_proba(X_val)
    val_max_prob = np.max(val_probs, axis=1)
    val_pred_cls = np.asarray([classes[int(i)] for i in np.argmax(val_probs, axis=1)])

    threshold_sweep: list[dict[str, Any]] = []
    chosen_threshold = 0.85
    for th in (0.85, 0.75, 0.65, 0.55):
        accepted = val_max_prob >= th
        cov = float(np.mean(accepted))
        acc_acc = float(accuracy_score(y_val[accepted], val_pred_cls[accepted])) if np.any(accepted) else 0.0
        threshold_sweep.append(
            {
                "threshold": th,
                "val_coverage": round(cov, 4),
                "val_accepted_accuracy": round(acc_acc, 4),
            }
        )

    # Keep 0.85 if coverage >= 0.45 and accepted accuracy >= 0.90; otherwise pick highest threshold with cov >= 0.60 and acc >= 0.85
    for item in threshold_sweep:
        if item["threshold"] == 0.85 and item["val_coverage"] >= 0.45 and item["val_accepted_accuracy"] >= 0.90:
            chosen_threshold = 0.85
            break
    else:
        for item in threshold_sweep:
            if item["val_coverage"] >= 0.60 and item["val_accepted_accuracy"] >= 0.85:
                chosen_threshold = float(item["threshold"])
                break

    # Evaluate on held-out test set
    test_probs = best_pipe.predict_proba(X_test)
    test_max_prob = np.max(test_probs, axis=1)
    test_pred = np.asarray([classes[int(i)] for i in np.argmax(test_probs, axis=1)])

    accepted_mask = test_max_prob >= chosen_threshold
    coverage = float(np.mean(accepted_mask))
    abstention_rate = 1.0 - coverage
    accepted_acc = (
        float(accuracy_score(y_test[accepted_mask], test_pred[accepted_mask]))
        if np.any(accepted_mask)
        else 0.0
    )

    macro_p, macro_r, macro_f1, _ = precision_recall_fscore_support(
        y_test, test_pred, average="macro", zero_division=0
    )
    weighted_f1 = float(f1_score(y_test, test_pred, average="weighted", zero_division=0))
    cm = confusion_matrix(y_test, test_pred, labels=classes)
    per_class = classification_report(y_test, test_pred, labels=classes, output_dict=True, zero_division=0)

    rf_estimator: RandomForestClassifier = best_pipe.named_steps["model"]
    importances = sorted(
        [
            {"feature": name, "importance": round(float(imp), 4)}
            for name, imp in zip(feat_cols, rf_estimator.feature_importances_)
        ],
        key=lambda x: -x["importance"],
    )

    avg_ms, p95_ms = _measure_latency(best_pipe.predict_proba, X_test)

    test_metrics = {
        "accuracy": round(float(accuracy_score(y_test, test_pred)), 4),
        "balanced_accuracy": round(float(balanced_accuracy_score(y_test, test_pred)), 4),
        "macro_precision": round(float(macro_p), 4),
        "macro_recall": round(float(macro_r), 4),
        "macro_f1": round(float(macro_f1), 4),
        "weighted_f1": round(weighted_f1, 4),
        "classification_coverage": round(coverage, 4),
        "accepted_accuracy": round(accepted_acc, 4),
        "abstention_rate": round(abstention_rate, 4),
        "confusion_matrix": {"labels": classes, "matrix": cm.tolist()},
        "per_class": {
            c: {
                "precision": round(float(per_class[c]["precision"]), 4),
                "recall": round(float(per_class[c]["recall"]), 4),
                "f1": round(float(per_class[c]["f1-score"]), 4),
                "support": int(per_class[c]["support"]),
            }
            for c in classes
            if c in per_class
        },
        "avg_inference_ms": avg_ms,
        "p95_inference_ms": p95_ms,
    }

    trained_at = utc_now_iso()
    metadata = {
        "model_id": "random_forest_rca",
        "model_version": sklearn.__version__,
        "preprocessing_version": PREPROCESSING_VERSION,
        "trained_at": trained_at,
        "training_duration_sec": train_duration_sec,
        "training_datasets": ["RE1-OB", "RE2-OB"],
        "dataset_hashes": dataset_hashes or {},
        "training_windows": int(len(X_train)),
        "validation_windows": int(len(X_val)),
        "test_windows": int(len(X_test)),
        "splits": splits.metadata,
        "classes": classes,
        "supported_classes": supported_classes,
        "hyperparameters": best_params,
        "abstention_threshold": chosen_threshold,
        "threshold_sweep": threshold_sweep,
        "feature_names": feat_cols,
        "feature_importances": importances[:15],
        "test_metrics": test_metrics,
    }

    # Atomic save + round-trip verification before overwriting final artifact
    model_out.parent.mkdir(parents=True, exist_ok=True)
    tmp_model = model_out.with_suffix(".pkl.tmp")
    payload = {
        "pipeline": best_pipe,
        "classes": classes,
        "supported_classes": supported_classes,
        "abstention_threshold": chosen_threshold,
        "feature_names": feat_cols,
        "preprocessing_version": PREPROCESSING_VERSION,
        "metadata": metadata,
    }
    joblib.dump(payload, tmp_model)
    loaded = joblib.load(tmp_model)
    _ = loaded["pipeline"].predict_proba(X_test[:2])
    tmp_model.replace(model_out)

    meta_out.parent.mkdir(parents=True, exist_ok=True)
    meta_out.write_text(json.dumps(metadata, indent=2), encoding="utf-8")

    eval_report = {
        **metadata,
        "grid_trials": trials,
    }
    report_out.parent.mkdir(parents=True, exist_ok=True)
    report_out.write_text(json.dumps(eval_report, indent=2), encoding="utf-8")
    return eval_report
