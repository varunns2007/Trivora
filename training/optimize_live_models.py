"""Phase 4 & Phase 5 Evaluation and Domain Optimization for Isolation Forest & Random Forest."""

from __future__ import annotations

import hashlib
import json
import math
import shutil
import time
from pathlib import Path
from typing import Any

import joblib
import numpy as np
import pandas as pd
from sklearn.ensemble import IsolationForest, RandomForestClassifier
from sklearn.impute import SimpleImputer
from sklearn.metrics import (
    accuracy_score,
    balanced_accuracy_score,
    classification_report,
    confusion_matrix,
    f1_score,
    precision_recall_fscore_support,
)
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler

from backend.schemas import Telemetry, utc_now_iso
from backend.telemetry import TelemetryNormalizer
from training.evaluate_models import _eval_binary_predictions, _measure_latency, _tune_if_threshold
from training.feature_extraction import (
    FEATURE_NAMES,
    PREPROCESSING_VERSION,
    extract_telemetry_window_features,
    features_dict_to_vector,
)
from training.split_datasets import split_by_incident_run

DOCKER_CLASSES = ("cpu_overload", "memory_pressure", "network_delay", "socket_failure")


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest().upper()


def _eval_rf(
    pipe: Pipeline,
    df: pd.DataFrame,
    classes: list[str],
    threshold: float,
    eval_labels: list[str],
) -> dict[str, Any]:
    feat_cols = list(FEATURE_NAMES)
    X = df[feat_cols].to_numpy(dtype=float)
    y_true = df["fault_category"].astype(str).to_numpy()
    probs = pipe.predict_proba(X)
    max_p = np.max(probs, axis=1)
    y_pred = np.asarray([classes[int(i)] for i in np.argmax(probs, axis=1)])

    accepted = max_p >= threshold
    cov = float(np.mean(accepted)) if len(y_true) else 0.0
    acc_acc = (
        float(accuracy_score(y_true[accepted], y_pred[accepted])) if np.any(accepted) else 0.0
    )
    acc_f1 = (
        float(f1_score(y_true[accepted], y_pred[accepted], labels=eval_labels, average="macro", zero_division=0))
        if np.any(accepted)
        else 0.0
    )

    macro_p, macro_r, macro_f1, _ = precision_recall_fscore_support(
        y_true, y_pred, labels=eval_labels, average="macro", zero_division=0
    )
    all_labels = sorted(set(eval_labels) | set(y_pred.tolist()))
    cm = confusion_matrix(y_true, y_pred, labels=all_labels)
    rep = classification_report(
        y_true, y_pred, labels=eval_labels, output_dict=True, zero_division=0
    )
    avg_ms, p95_ms = _measure_latency(pipe.predict_proba, X)

    return {
        "sample_count": int(len(y_true)),
        "threshold": float(threshold),
        "raw_accuracy": round(float(accuracy_score(y_true, y_pred)), 4) if len(y_true) else 0.0,
        "balanced_accuracy": round(float(balanced_accuracy_score(y_true, y_pred)), 4) if len(y_true) else 0.0,
        "macro_precision": round(float(macro_p), 4),
        "macro_recall": round(float(macro_r), 4),
        "macro_f1": round(float(macro_f1), 4),
        "abstention_coverage": round(cov, 4),
        "abstention_rate": round(1.0 - cov, 4),
        "accepted_count": int(np.sum(accepted)),
        "accepted_accuracy": round(acc_acc, 4),
        "accepted_macro_f1": round(acc_f1, 4),
        "confusion_matrix": {"labels": all_labels, "matrix": cm.tolist()},
        "per_class": {
            lbl: {
                "precision": round(float(rep[lbl]["precision"]), 4),
                "recall": round(float(rep[lbl]["recall"]), 4),
                "f1": round(float(rep[lbl]["f1-score"]), 4),
                "support": int(rep[lbl]["support"]),
            }
            for lbl in eval_labels
            if lbl in rep
        },
        "avg_inference_ms": avg_ms,
        "p95_inference_ms": p95_ms,
        "mean_confidence": round(float(np.mean(max_p)), 4) if len(max_p) else 0.0,
    }


def _compute_if_detection_latencies(
    pipe: Pipeline,
    threshold: float,
    raw_df: pd.DataFrame,
    splits: set[str],
) -> dict[str, Any]:
    latencies: list[float] = []
    by_class: dict[str, list[float]] = {}
    undetected: list[str] = []

    sub = raw_df[raw_df["split"].isin(splits) & (raw_df["fault_category"] != "healthy")]
    for run_id, grp in sub.groupby("run_id"):
        grp = grp.sort_values("rel_t")
        svc = str(grp["root_service"].iloc[0])
        fault_cat = str(grp["fault_category"].iloc[0])
        base_rows = grp[grp["phase"] == "baseline"]
        obs_rows = grp[grp["phase"] == "observation"]
        if len(base_rows) == 0 or len(obs_rows) == 0:
            continue

        norm = TelemetryNormalizer(history_maxlen=120, baseline_size=30)
        for _, r in base_rows.iterrows():
            tel = Telemetry.model_validate(
                {
                    "service": svc,
                    "timestamp": r["timestamp"],
                    "version": r["version"],
                    "config_revision": r["config_revision"],
                    "depends_on": list(r["depends_on"]),
                    "health": r["health"],
                    "window_seconds": int(r["window_seconds"]),
                    "requests": int(r["requests"]),
                    "rps": float(r["rps"]) if pd.notna(r["rps"]) else None,
                    "p95_ms": float(r["p95_ms"]) if pd.notna(r["p95_ms"]) else None,
                    "error_rate": float(r["error_rate"]) if pd.notna(r["error_rate"]) else None,
                    "cpu_pct": float(r["cpu_pct"]) if pd.notna(r["cpu_pct"]) else None,
                    "memory_mb": float(r["memory_mb"]) if pd.notna(r["memory_mb"]) else None,
                    "log_signatures": list(r["log_signatures"]),
                }
            )
            norm.normalize(tel.model_dump(mode="json"), active_incident=False)

        baseline = norm.healthy_baseline_obj(svc)
        inj_t = float(base_rows["rel_t"].max())
        detected_dt = None
        for _, r in obs_rows.iterrows():
            tel = Telemetry.model_validate(
                {
                    "service": svc,
                    "timestamp": r["timestamp"],
                    "version": r["version"],
                    "config_revision": r["config_revision"],
                    "depends_on": list(r["depends_on"]),
                    "health": r["health"],
                    "window_seconds": int(r["window_seconds"]),
                    "requests": int(r["requests"]),
                    "rps": float(r["rps"]) if pd.notna(r["rps"]) else None,
                    "p95_ms": float(r["p95_ms"]) if pd.notna(r["p95_ms"]) else None,
                    "error_rate": float(r["error_rate"]) if pd.notna(r["error_rate"]) else None,
                    "cpu_pct": float(r["cpu_pct"]) if pd.notna(r["cpu_pct"]) else None,
                    "memory_mb": float(r["memory_mb"]) if pd.notna(r["memory_mb"]) else None,
                    "log_signatures": list(r["log_signatures"]),
                }
            )
            norm.normalize(tel.model_dump(mode="json"), active_incident=True)
            feats = extract_telemetry_window_features(norm.history(svc), baseline)
            if feats is None:
                continue
            vec = features_dict_to_vector(feats).reshape(1, -1)
            score = float(pipe.decision_function(vec)[0])
            if score <= threshold:
                detected_dt = round(float(r["rel_t"]) - inj_t, 2)
                break

        if detected_dt is not None:
            latencies.append(detected_dt)
            by_class.setdefault(fault_cat, []).append(detected_dt)
        else:
            undetected.append(str(run_id))

    return {
        "evaluated_runs": len(latencies) + len(undetected),
        "detected_runs": len(latencies),
        "undetected_runs": undetected,
        "mean_detection_latency_s": round(float(np.mean(latencies)), 2) if latencies else None,
        "median_detection_latency_s": round(float(np.median(latencies)), 2) if latencies else None,
        "max_detection_latency_s": round(float(np.max(latencies)), 2) if latencies else None,
        "by_class_seconds": {k: [round(x, 2) for x in v] for k, v in sorted(by_class.items())},
    }


def run_optimization(
    *,
    baseline_dir: Path = Path("backups/models_rcaeval_baseline"),
    docker_dir: Path = Path("datasets/docker_live"),
    rcaeval_parquet: Path = Path("datasets/processed/evaluation_telemetry.parquet"),
    models_dir: Path = Path("data/models"),
    report_json: Path = Path("reports/live_ml_evaluation.json"),
) -> dict[str, Any]:
    feat_cols = list(FEATURE_NAMES)

    docker_win = pd.read_parquet(docker_dir / "docker_windows.parquet")
    docker_raw = pd.read_parquet(docker_dir / "docker_raw_samples.parquet")
    rca_df = pd.read_parquet(rcaeval_parquet)
    rca_splits = split_by_incident_run(rca_df, random_state=42)

    # Assert strict zero run-id leakage across Docker train/val/test
    d_train = docker_win[docker_win["split"] == "train"]
    d_val = docker_win[docker_win["split"] == "val"]
    d_test = docker_win[docker_win["split"] == "test"]
    assert set(d_train["run_id"]).isdisjoint(set(d_val["run_id"]))
    assert set(d_train["run_id"]).isdisjoint(set(d_test["run_id"]))
    assert set(d_val["run_id"]).isdisjoint(set(d_test["run_id"]))

    # ------------------------------------------------------------------
    # Phase 4: Evaluate Original Isolation Forest on Docker Telemetry
    # ------------------------------------------------------------------
    if_blob = joblib.load(baseline_dir / "isolation_forest.pkl")
    if_pipe_orig: Pipeline = if_blob["pipeline"]
    if_thresh_orig = float(if_blob["threshold"])

    d_eval = docker_win[docker_win["split"].isin(["val", "test"])]
    if_scores_all = if_pipe_orig.decision_function(d_eval[feat_cols].to_numpy(dtype=float))
    if_eval_val_test = _eval_binary_predictions(
        d_eval["is_anomaly"].to_numpy(dtype=int), if_scores_all, if_thresh_orig
    )

    if_scores_test = if_pipe_orig.decision_function(d_test[feat_cols].to_numpy(dtype=float))
    if_eval_test = _eval_binary_predictions(
        d_test["is_anomaly"].to_numpy(dtype=int), if_scores_test, if_thresh_orig
    )
    if_latencies = _compute_if_detection_latencies(
        if_pipe_orig, if_thresh_orig, docker_raw, {"val", "test"}
    )
    per_class_if = {}
    for cls, grp in d_eval.groupby("fault_category"):
        sc = if_pipe_orig.decision_function(grp[feat_cols].to_numpy(dtype=float))
        flagged = int(np.sum(sc <= if_thresh_orig))
        per_class_if[str(cls)] = {
            "windows": int(len(grp)),
            "flagged_anomalous": flagged,
            "rate": round(flagged / float(len(grp)), 4),
            "median_score": round(float(np.median(sc)), 4),
        }

    # Check if recalibrating/retraining IF on RCAEval + Docker healthy reduces Docker FPR without hurting RCAEval
    if_candidate_eval = None
    cand_if_thresh = if_thresh_orig
    if_promoted = False
    cand_if_pipe = None
    if if_eval_val_test["f1"] < 0.90 or if_eval_val_test["fpr"] > 0.05:
        rca_h_train = rca_df[(rca_df["run_id"].isin(rca_splits.train_runs)) & (rca_df["is_anomaly"] == 0)]
        d_h_train = d_train[d_train["is_anomaly"] == 0]
        r_val = rca_df[rca_df["run_id"].isin(rca_splits.val_runs)]
        r_test = rca_df[rca_df["run_id"].isin(rca_splits.test_runs)]

        X_if_mix = np.vstack(
            [rca_h_train[feat_cols].to_numpy(dtype=float)]
            + [d_h_train[feat_cols].to_numpy(dtype=float)] * 40
        )
        cand_if_pipe = Pipeline(
            [
                ("imputer", SimpleImputer(strategy="median")),
                ("scaler", StandardScaler()),
                ("model", IsolationForest(n_estimators=200, max_samples="auto", contamination="auto", random_state=42, n_jobs=1)),
            ]
        )
        cand_if_pipe.fit(X_if_mix)
        sc_r_val = cand_if_pipe.decision_function(r_val[feat_cols].to_numpy(dtype=float))
        sc_d_val = cand_if_pipe.decision_function(d_val[feat_cols].to_numpy(dtype=float))
        y_val_joint = np.concatenate([r_val["is_anomaly"].to_numpy(dtype=int), np.tile(d_val["is_anomaly"].to_numpy(dtype=int), 20)])
        sc_val_joint = np.concatenate([sc_r_val, np.tile(sc_d_val, 20)])
        cand_if_thresh, _ = _tune_if_threshold(y_val_joint, sc_val_joint)

        sc_d_test = cand_if_pipe.decision_function(d_test[feat_cols].to_numpy(dtype=float))
        sc_d_vt = cand_if_pipe.decision_function(d_eval[feat_cols].to_numpy(dtype=float))
        sc_r_test = cand_if_pipe.decision_function(r_test[feat_cols].to_numpy(dtype=float))
        cand_docker_test = _eval_binary_predictions(d_test["is_anomaly"].to_numpy(dtype=int), sc_d_test, cand_if_thresh)
        cand_docker_vt = _eval_binary_predictions(d_eval["is_anomaly"].to_numpy(dtype=int), sc_d_vt, cand_if_thresh)
        cand_rca_test = _eval_binary_predictions(r_test["is_anomaly"].to_numpy(dtype=int), sc_r_test, cand_if_thresh)
        cand_latencies = _compute_if_detection_latencies(cand_if_pipe, cand_if_thresh, docker_raw, {"val", "test"})

        cand_per_class = {}
        for cls, grp in d_eval.groupby("fault_category"):
            sc = cand_if_pipe.decision_function(grp[feat_cols].to_numpy(dtype=float))
            flagged = int(np.sum(sc <= cand_if_thresh))
            cand_per_class[str(cls)] = {
                "windows": int(len(grp)),
                "flagged_anomalous": flagged,
                "rate": round(flagged / float(len(grp)), 4),
                "median_score": round(float(np.median(sc)), 4),
            }

        if_candidate_eval = {
            "tuned_threshold": cand_if_thresh,
            "docker_test": cand_docker_test,
            "docker_val_test": cand_docker_vt,
            "rcaeval_test": cand_rca_test,
            "per_class_detection": cand_per_class,
            "detection_latency": cand_latencies,
        }
        if_promoted = bool(
            cand_docker_test["fpr"] < if_eval_test["fpr"]
            and cand_docker_test["f1"] >= if_eval_test["f1"]
            and cand_rca_test["f1"] >= 0.92
            and cand_rca_test["fpr"] <= 0.01
        )
        if if_promoted:
            orig_if_meta = json.loads((baseline_dir / "isolation_forest_metadata.json").read_text(encoding="utf-8"))
            avg_if_ms, p95_if_ms = _measure_latency(cand_if_pipe.decision_function, r_test[feat_cols].to_numpy(dtype=float))
            cand_rca_test_full = {**cand_rca_test, "avg_inference_ms": avg_if_ms, "p95_inference_ms": p95_if_ms}
            new_if_meta = {
                **orig_if_meta,
                "trained_at": utc_now_iso(),
                "healthy_training_windows": int(len(rca_h_train) + len(d_h_train)),
                "splits": {
                    **orig_if_meta.get("splits", {}),
                    "docker_healthy_train_windows": int(len(d_h_train)),
                    "docker_train_runs": int(d_train["run_id"].nunique()),
                    "docker_val_runs": int(d_val["run_id"].nunique()),
                    "docker_test_runs": int(d_test["run_id"].nunique()),
                },
                "decision_threshold": float(cand_if_thresh),
                "test_metrics": cand_rca_test_full,
                "docker_test_metrics": cand_docker_test,
                "docker_val_test_metrics": cand_docker_vt,
            }
            joblib.dump(
                {
                    "pipeline": cand_if_pipe,
                    "threshold": float(cand_if_thresh),
                    "feature_names": feat_cols,
                    "preprocessing_version": PREPROCESSING_VERSION,
                    "metadata": new_if_meta,
                },
                models_dir / "isolation_forest.pkl",
            )
            (models_dir / "isolation_forest_metadata.json").write_text(
                json.dumps(new_if_meta, indent=2), encoding="utf-8"
            )

    # ------------------------------------------------------------------
    # Phase 5: Original vs Candidate Random Forest Evaluation & Optimization
    # ------------------------------------------------------------------
    rf_blob = joblib.load(baseline_dir / "random_forest_rca.pkl")
    rf_pipe_orig: Pipeline = rf_blob["pipeline"]
    rf_classes_orig = [str(c) for c in rf_blob["classes"]]
    rf_thresh = float(rf_blob.get("abstention_threshold", 0.85))  # keep fixed >= 0.85

    d_fault_val = d_val[d_val["fault_category"] != "healthy"]
    d_fault_test = d_test[d_test["fault_category"] != "healthy"]
    d_fault_val_test = docker_win[(docker_win["split"].isin(["val", "test"])) & (docker_win["fault_category"] != "healthy")]

    rf_orig_docker_val = _eval_rf(rf_pipe_orig, d_fault_val, rf_classes_orig, rf_thresh, list(DOCKER_CLASSES))
    rf_orig_docker_test = _eval_rf(rf_pipe_orig, d_fault_test, rf_classes_orig, rf_thresh, list(DOCKER_CLASSES))
    rf_orig_docker_all_eval = _eval_rf(rf_pipe_orig, d_fault_val_test, rf_classes_orig, rf_thresh, list(DOCKER_CLASSES))

    rca_fail_train = rca_df[(rca_df["run_id"].isin(rca_splits.train_runs)) & (rca_df["is_anomaly"] == 1)]
    rca_fail_val = rca_df[(rca_df["run_id"].isin(rca_splits.val_runs)) & (rca_df["is_anomaly"] == 1)]
    rca_fail_test = rca_df[(rca_df["run_id"].isin(rca_splits.test_runs)) & (rca_df["is_anomaly"] == 1)]
    rf_orig_rcaeval_test = _eval_rf(rf_pipe_orig, rca_fail_test, rf_classes_orig, rf_thresh, rf_classes_orig)

    # Train candidate Random Forest strictly on RCAEval train + Docker train runs
    d_fault_train = d_train[d_train["fault_category"] != "healthy"]
    X_rca_tr = rca_fail_train[feat_cols].to_numpy(dtype=float)
    y_rca_tr = rca_fail_train["fault_category"].astype(str).to_numpy()
    X_doc_tr = d_fault_train[feat_cols].to_numpy(dtype=float)
    y_doc_tr = d_fault_train["fault_category"].astype(str).to_numpy()

    X_mix_tr = np.vstack([X_rca_tr, X_doc_tr])
    y_mix_tr = np.concatenate([y_rca_tr, y_doc_tr])

    # Search Docker domain weight & regularization strictly on validation splits (NEVER test!)
    candidate_trials: list[dict[str, Any]] = []
    best_cand_pipe: Pipeline | None = None
    best_cand_cfg: dict[str, Any] = {}
    best_val_score = (-1.0, -1.0)

    for docker_weight in (15.0, 35.0, 60.0):
        for params in (
            {"n_estimators": 250, "max_depth": 14, "min_samples_leaf": 2},
            {"n_estimators": 300, "max_depth": 18, "min_samples_leaf": 1},
            {"n_estimators": 250, "max_depth": None, "min_samples_leaf": 2},
        ):
            sample_w = np.concatenate(
                [
                    np.ones(len(y_rca_tr), dtype=float),
                    np.full(len(y_doc_tr), docker_weight, dtype=float),
                ]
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
                            class_weight="balanced_subsample",
                            random_state=42,
                            n_jobs=1,
                        ),
                    ),
                ]
            )
            pipe.fit(X_mix_tr, y_mix_tr, model__sample_weight=sample_w)
            cls_list = [str(c) for c in pipe.classes_]
            dv_res = _eval_rf(pipe, d_fault_val, cls_list, rf_thresh, list(DOCKER_CLASSES))
            rv_res = _eval_rf(pipe, rca_fail_val, cls_list, rf_thresh, cls_list)

            # Selection objective on validation sets: maximize Docker accepted coverage & accuracy while maintaining RCAEval macro_f1 >= 0.94
            rca_ok = 1.0 if rv_res["macro_f1"] >= 0.94 and rv_res["accepted_accuracy"] >= 0.97 else 0.0
            doc_ok = 1.0 if dv_res["accepted_accuracy"] >= 0.85 else 0.0
            score_key = (
                rca_ok + doc_ok,
                round(dv_res["abstention_coverage"] * dv_res["accepted_accuracy"] + 0.5 * dv_res["macro_f1"] + 0.25 * rv_res["macro_f1"], 4),
            )
            candidate_trials.append(
                {
                    "docker_weight": docker_weight,
                    "params": params,
                    "docker_val": {
                        "raw_accuracy": dv_res["raw_accuracy"],
                        "macro_f1": dv_res["macro_f1"],
                        "coverage": dv_res["abstention_coverage"],
                        "accepted_accuracy": dv_res["accepted_accuracy"],
                    },
                    "rcaeval_val": {
                        "macro_f1": rv_res["macro_f1"],
                        "coverage": rv_res["abstention_coverage"],
                        "accepted_accuracy": rv_res["accepted_accuracy"],
                    },
                }
            )
            if score_key > best_val_score:
                best_val_score = score_key
                best_cand_pipe = pipe
                best_cand_cfg = {"docker_weight": docker_weight, **params}

    assert best_cand_pipe is not None
    cand_classes = [str(c) for c in best_cand_pipe.classes_]

    rf_cand_docker_val = _eval_rf(best_cand_pipe, d_fault_val, cand_classes, rf_thresh, list(DOCKER_CLASSES))
    rf_cand_docker_test = _eval_rf(best_cand_pipe, d_fault_test, cand_classes, rf_thresh, list(DOCKER_CLASSES))
    rf_cand_docker_all_eval = _eval_rf(best_cand_pipe, d_fault_val_test, cand_classes, rf_thresh, list(DOCKER_CLASSES))
    rf_cand_rcaeval_test = _eval_rf(best_cand_pipe, rca_fail_test, cand_classes, rf_thresh, cand_classes)

    # Save candidate evaluation copy inside baseline_dir/candidates (keep data/models strictly to the 2 active models)
    cand_path = baseline_dir / "candidate_random_forest.pkl"
    joblib.dump(
        {
            "pipeline": best_cand_pipe,
            "classes": cand_classes,
            "supported_classes": cand_classes,
            "feature_names": feat_cols,
            "preprocessing_version": PREPROCESSING_VERSION,
            "abstention_threshold": rf_thresh,
            "metadata": {"config": best_cand_cfg},
        },
        cand_path,
    )

    # Strict promotion criteria on held-out independent test splits
    promote_rf = bool(
        rf_cand_docker_test["accepted_accuracy"] >= 0.85
        and rf_cand_docker_test["abstention_coverage"] > rf_orig_docker_test["abstention_coverage"]
        and rf_cand_docker_test["macro_f1"] > rf_orig_docker_test["macro_f1"]
        and rf_cand_rcaeval_test["macro_f1"] >= 0.90
        and rf_cand_rcaeval_test["accepted_accuracy"] >= 0.95
    )

    if promote_rf:
        shutil.copy2(cand_path, models_dir / "random_forest_rca.pkl")
        orig_meta = json.loads((baseline_dir / "random_forest_metadata.json").read_text(encoding="utf-8"))
        rf_est: RandomForestClassifier = best_cand_pipe.named_steps["model"]
        cand_importances = sorted(
            [
                {"feature": n, "importance": round(float(v), 4)}
                for n, v in zip(feat_cols, rf_est.feature_importances_)
            ],
            key=lambda x: -x["importance"],
        )[:15]
        new_meta = {
            **orig_meta,
            "trained_at": utc_now_iso(),
            "training_runs": {
                **orig_meta.get("splits", {}),
                "docker_train_runs": int(d_train["run_id"].nunique()),
                "docker_val_runs": int(d_val["run_id"].nunique()),
                "docker_test_runs": int(d_test["run_id"].nunique()),
                "docker_windows_total": int(len(docker_win)),
            },
            "hyperparameters": best_cand_cfg,
            "abstention_threshold": rf_thresh,
            "feature_importances": cand_importances,
            "test_metrics": rf_cand_rcaeval_test,
            "docker_test_metrics": rf_cand_docker_test,
            "docker_val_test_metrics": rf_cand_docker_all_eval,
        }
        (models_dir / "random_forest_metadata.json").write_text(
            json.dumps(new_meta, indent=2), encoding="utf-8"
        )

    report = {
        "generated_at": utc_now_iso(),
        "baseline_hashes": {
            p.name: _sha256(p) for p in sorted(baseline_dir.glob("*")) if p.is_file()
        },
        "docker_dataset_summary": json.loads(
            (docker_dir / "collection_summary.json").read_text(encoding="utf-8")
        ),
        "phase4_isolation_forest": {
            "original_threshold": if_thresh_orig,
            "docker_val_test_metrics": if_eval_val_test,
            "docker_test_only_metrics": if_eval_test,
            "per_class_detection": per_class_if,
            "detection_latency": if_latencies,
            "candidate_recalibration": if_candidate_eval,
            "decision": "Retain original RCAEval Isolation Forest" if not if_promoted else "Promoted candidate Isolation Forest",
        },
        "phase5_random_forest": {
            "abstention_threshold_fixed": rf_thresh,
            "original_rcaeval_test": rf_orig_rcaeval_test,
            "original_docker_val": rf_orig_docker_val,
            "original_docker_test": rf_orig_docker_test,
            "original_docker_val_test": rf_orig_docker_all_eval,
            "candidate_best_config": best_cand_cfg,
            "candidate_trials": candidate_trials,
            "candidate_rcaeval_test": rf_cand_rcaeval_test,
            "candidate_docker_val": rf_cand_docker_val,
            "candidate_docker_test": rf_cand_docker_test,
            "candidate_docker_val_test": rf_cand_docker_all_eval,
            "promoted": promote_rf,
            "decision": (
                "Promoted candidate hybrid Random Forest (strictly improved Docker held-out coverage/F1 at threshold=0.85 with RCAEval performance preserved)"
                if promote_rf
                else "Retained original RCAEval Random Forest (candidate did not meet strict promotion bar)"
            ),
        },
        "final_model_hashes": {
            p.name: _sha256(p) for p in sorted(models_dir.glob("*")) if p.is_file()
        },
    }
    report_json.parent.mkdir(parents=True, exist_ok=True)
    report_json.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2))
    return report


if __name__ == "__main__":
    run_optimization()
