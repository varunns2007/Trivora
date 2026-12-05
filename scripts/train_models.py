"""SentinelLoop ML Training & Evaluation Pipeline (Isolation Forest + Random Forest).

Supports:
  1. RCAEval RE1-OB and RE2-OB archives / extracted folders:
       python scripts/train_models.py --re1 datasets/raw/RE1-OB.zip --re2 datasets/raw/RE2-OB.zip
  2. Custom CSV/JSON/JSONL telemetry datasets (legacy single-file mode):
       python scripts/train_models.py --dataset path/to/dataset.csv

Prints genuine 1-second progress updates in the terminal without fabricating ETAs.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import pickle
import sys
import threading
import time
from pathlib import Path
from typing import Any, Optional

import numpy as np
import pandas as pd
from sklearn.ensemble import IsolationForest, RandomForestClassifier
from sklearn.impute import SimpleImputer
from sklearn.metrics import accuracy_score
from sklearn.model_selection import train_test_split
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.intelligence.specialists.isolation_forest import (
    DEFAULT_IF_META_PATH,
    DEFAULT_IF_MODEL_PATH,
    IsolationForestSpecialist,
)
from backend.intelligence.specialists.random_forest_rca import (
    DEFAULT_RF_META_PATH,
    DEFAULT_RF_MODEL_PATH,
    RandomForestRCASpecialist,
)
from training.evaluate_models import (
    train_and_evaluate_isolation_forest,
    train_and_evaluate_random_forest,
)
from training.feature_extraction import (
    FEATURE_NAMES,
    HealthyBaseline,
    extract_window_features,
    features_dict_to_vector,
    write_feature_schema_and_report,
)
from training.inspect_datasets import inspect_all
from training.preprocess import preprocess_all_runs
from training.split_datasets import split_by_incident_run


def _file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(1024 * 1024)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def run_rcaeval_pipeline(
    *,
    re1_zip: Path,
    re2_zip: Path,
    extracted_root: Path = Path("datasets/extracted"),
    processed_dir: Path = Path("datasets/processed"),
    if_out: Path = Path(DEFAULT_IF_MODEL_PATH),
    if_meta_out: Path = Path(DEFAULT_IF_META_PATH),
    rf_out: Path = Path(DEFAULT_RF_MODEL_PATH),
    rf_meta_out: Path = Path(DEFAULT_RF_META_PATH),
    reports_dir: Path = Path("reports"),
    tick_seconds: float = 1.0,
) -> dict[str, Any]:
    """Execute the full 15-step RCAEval pipeline with real 1-second terminal progress."""
    state: dict[str, Any] = {
        "stage": "1. Discovering & validating archives",
        "detail": f"{re1_zip.name}, {re2_zip.name}",
        "done": False,
        "error": None,
        "result": None,
    }
    lock = threading.Lock()
    started = time.monotonic()

    def _set(stage: str, detail: str) -> None:
        with lock:
            state["stage"] = stage
            state["detail"] = detail

    def _worker() -> None:
        try:
            dataset_hashes = {}
            for name, p in (("RE1-OB.zip", re1_zip), ("RE2-OB.zip", re2_zip)):
                if p.exists():
                    _set("1. Hashing dataset archive", name)
                    dataset_hashes[name] = _file_sha256(p)

            _set("2-3. Extracting & inspecting datasets", "RE1-OB + RE2-OB")
            inspect_summary = inspect_all(
                re1_zip, re2_zip, extracted_root=extracted_root, reports_dir=reports_dir
            )

            _set("4. Writing shared feature schema", "data/models/feature_schema.json")
            write_feature_schema_and_report(
                schema_path=if_out.parent / "feature_schema.json",
                report_path=reports_dir / "feature_mapping.md",
            )

            _set("5. Preprocessing 30s windows", f"0/{inspect_summary['total_runs']} runs")

            def _prep_cb(done_runs: int, total_runs: int, win_count: int) -> None:
                _set(
                    "5. Preprocessing 30s windows",
                    f"runs={done_runs}/{total_runs} | extracted_windows={win_count}",
                )

            prep_summary = preprocess_all_runs(
                extracted_root=extracted_root,
                processed_dir=processed_dir,
                progress_cb=_prep_cb,
            )

            _set("6. Splitting by independent incident runs", "70% train / 15% val / 15% test")
            eval_df = pd.read_parquet(processed_dir / "evaluation_telemetry.parquet")
            splits = split_by_incident_run(eval_df, random_state=42)

            _set("7-10. Training & tuning Isolation Forest", "healthy training windows only")
            if_eval = train_and_evaluate_isolation_forest(
                eval_df,
                splits,
                model_out=if_out,
                meta_out=if_meta_out,
                report_out=reports_dir / "isolation_forest_evaluation.json",
                dataset_hashes=dataset_hashes,
                status_cb=lambda msg: _set("7-10. Training & evaluating Isolation Forest", msg),
            )

            _set("8-11. Training & tuning Random Forest", "labeled failure windows")
            rf_eval = train_and_evaluate_random_forest(
                eval_df,
                splits,
                model_out=rf_out,
                meta_out=rf_meta_out,
                report_out=reports_dir / "random_forest_evaluation.json",
                dataset_hashes=dataset_hashes,
                status_cb=lambda msg: _set("8-11. Training & evaluating Random Forest", msg),
            )

            _set("13-15. Validating saved artifacts & runtime compatibility", "loading pkl + sample inference")
            if_spec = IsolationForestSpecialist(model_path=str(if_out), metadata_path=str(if_meta_out))
            rf_spec = RandomForestRCASpecialist(model_path=str(rf_out), metadata_path=str(rf_meta_out))
            assert if_spec.info.ready and rf_spec.info.ready

            sample_row = eval_df[eval_df["is_anomaly"] == 1].iloc[0]
            sample_feat = {name: float(sample_row[name]) for name in FEATURE_NAMES}
            if_sample = if_spec.score_feature_vector(features_dict_to_vector(sample_feat))
            rf_sample = rf_spec.classify_window(sample_feat)

            final_res = {
                "dataset_hashes": dataset_hashes,
                "inspection": {
                    "total_runs": inspect_summary["total_runs"],
                    "re1_runs": inspect_summary["re1_ob"]["run_count"],
                    "re2_runs": inspect_summary["re2_ob"]["run_count"],
                },
                "preprocessing": prep_summary,
                "splits": splits.metadata,
                "isolation_forest": {
                    "artifact": str(if_out),
                    "hyperparameters": if_eval["hyperparameters"],
                    "threshold": if_eval["decision_threshold"],
                    "test_metrics": if_eval["test_metrics"],
                    "sample_inference": {"anomalous": if_sample[0], "score": if_sample[1]},
                },
                "random_forest_rca": {
                    "artifact": str(rf_out),
                    "hyperparameters": rf_eval["hyperparameters"],
                    "abstention_threshold": rf_eval["abstention_threshold"],
                    "supported_classes": rf_eval["supported_classes"],
                    "test_metrics": rf_eval["test_metrics"],
                    "sample_inference": {
                        "predicted_class": rf_sample.get("predicted_class"),
                        "confidence": rf_sample.get("confidence"),
                        "accepted": rf_sample.get("accepted"),
                    },
                },
            }
            with lock:
                state["result"] = final_res
                state["stage"] = "Completed"
                state["detail"] = "Both models trained, evaluated, and verified"
                state["done"] = True
        except Exception as exc:
            with lock:
                state["error"] = str(exc)
                state["done"] = True

    worker = threading.Thread(target=_worker, daemon=True)
    worker.start()

    last_sec = -1
    while True:
        elapsed = int(time.monotonic() - started)
        with lock:
            done = state["done"]
            stage = state["stage"]
            detail = state["detail"]
            err = state["error"]
            res = state["result"]

        if elapsed > last_sec or done:
            last_sec = elapsed
            print(f"[{elapsed:02d}s] {stage}: {detail}", flush=True)

        if done:
            if err:
                raise RuntimeError(f"Training pipeline failed: {err}")
            return res  # type: ignore[return-value]

        time.sleep(tick_seconds)


def _load_custom_rows(path: Path) -> list[dict[str, Any]]:
    suffix = path.suffix.lower()
    if suffix == ".csv":
        with path.open("r", encoding="utf-8-sig", newline="") as fh:
            return list(csv.DictReader(fh))
    if suffix == ".jsonl":
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    if suffix == ".json":
        obj = json.loads(path.read_text(encoding="utf-8"))
        return obj if isinstance(obj, list) else obj["rows"]
    raise ValueError(f"Unsupported format: {suffix}")


def train_custom_dataset(
    dataset_path: Path,
    *,
    if_out: Path = Path(DEFAULT_IF_MODEL_PATH),
    rf_out: Path = Path(DEFAULT_RF_MODEL_PATH),
    tick_seconds: float = 1.0,
) -> dict[str, Any]:
    """Legacy CSV/JSON/JSONL dataset trainer mapped onto the shared 25-feature schema."""
    rows = _load_custom_rows(dataset_path)
    df = pd.DataFrame(rows)
    if df.empty:
        raise ValueError("Custom dataset is empty")

    records: list[dict[str, Any]] = []
    # Group rows into healthy baseline & failure samples
    healthy_mask = df.get("root_cause", pd.Series(["healthy"] * len(df))).astype(str).str.lower().isin(
        {"healthy", "normal", "none", "ok", ""}
    )
    h_df = df[healthy_mask]
    base = HealthyBaseline(
        cpu_median=float(pd.to_numeric(h_df.get("cpu_pct"), errors="coerce").median()) if "cpu_pct" in h_df else None,
        cpu_mad=1.0,
        mem_median_mb=float(pd.to_numeric(h_df.get("memory_mb"), errors="coerce").median()) if "memory_mb" in h_df else None,
        mem_mad_mb=1.0,
        latency_median_ms=float(pd.to_numeric(h_df.get("p95_ms"), errors="coerce").median()) if "p95_ms" in h_df else None,
        latency_mad_ms=5.0,
        rps_median=float(pd.to_numeric(h_df.get("rps"), errors="coerce").median()) if "rps" in h_df else None,
        sample_count=len(h_df),
    )

    for idx, r in df.iterrows():
        label = str(r.get("root_cause") or r.get("label") or "healthy").strip()
        is_anom = 0 if label.lower() in {"healthy", "normal", "none", "ok", ""} else 1
        feats = extract_window_features(
            timestamps=[float(idx)],
            cpu_pct=[float(r["cpu_pct"])] if pd.notna(r.get("cpu_pct")) else [None],
            memory_mb=[float(r["memory_mb"])] if pd.notna(r.get("memory_mb")) else [None],
            latency_ms=[float(r["p95_ms"])] if pd.notna(r.get("p95_ms")) else [None],
            rps=[float(r["rps"])] if pd.notna(r.get("rps")) else [None],
            error_rate=[float(r["error_rate"])] if pd.notna(r.get("error_rate")) else [None],
            baseline=base,
        )
        records.append(
            {
                "run_id": f"custom_run_{idx // 5}",
                "dataset": "custom",
                "root_service": str(r.get("service") or "orders"),
                "fault_category": label if is_anom else "healthy",
                "is_anomaly": is_anom,
                **feats,
            }
        )

    eval_df = pd.DataFrame(records)
    splits = split_by_incident_run(eval_df, random_state=42)
    if_eval = train_and_evaluate_isolation_forest(eval_df, splits, model_out=if_out)
    rf_eval = train_and_evaluate_random_forest(eval_df, splits, model_out=rf_out)
    return {"isolation_forest": if_eval["test_metrics"], "random_forest_rca": rf_eval["test_metrics"]}


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Train SentinelLoop Isolation Forest and Random Forest models."
    )
    parser.add_argument("--re1", type=Path, default=None, help="Path to RE1-OB.zip")
    parser.add_argument("--re2", type=Path, default=None, help="Path to RE2-OB.zip")
    parser.add_argument("--dataset", type=Path, default=None, help="Custom CSV/JSON/JSONL dataset")
    args = parser.parse_args()

    if args.dataset is not None:
        res = train_custom_dataset(args.dataset)
        print(json.dumps(res, indent=2))
        return

    re1 = args.re1 or Path("datasets/raw/RE1-OB.zip")
    re2 = args.re2 or Path("datasets/raw/RE2-OB.zip")
    res = run_rcaeval_pipeline(re1_zip=re1, re2_zip=re2)
    print("\nFinal Training & Held-Out Evaluation Summary:")
    print(json.dumps(res, indent=2))


if __name__ == "__main__":
    main()
