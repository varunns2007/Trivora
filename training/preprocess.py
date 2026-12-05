"""Time-series preprocessing for RE1-OB and RE2-OB datasets (Phase 2/3).

Produces:
  datasets/processed/healthy_telemetry.parquet
  datasets/processed/labeled_failures.parquet
  datasets/processed/evaluation_telemetry.parquet
"""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any, Callable, Optional

import numpy as np
import pandas as pd

from training.feature_extraction import (
    FEATURE_NAMES,
    HealthyBaseline,
    WINDOW_SECONDS,
    compute_healthy_baseline,
    extract_window_features,
    write_feature_schema_and_report,
)
from training.inspect_datasets import inspect_extracted_dataset

STARTUP_EXCLUDE_SEC = 60.0
TRANSITION_EXCLUDE_HALF_SEC = 15.0
FAULT_WINDOW_HORIZON_SEC = 495.0  # 16 non-overlapping 30s windows (+15s .. +495s)


def _pick_col(df: pd.DataFrame, candidates: list[str]) -> Optional[str]:
    for c in candidates:
        if c in df.columns:
            return c
    return None


def _extract_service_series(df: pd.DataFrame, service: str) -> dict[str, list[Optional[float]]]:
    cpu_col = _pick_col(df, [f"{service}_cpu"])
    mem_col = _pick_col(df, [f"{service}_mem"])
    lat_col = _pick_col(df, [f"{service}_latency-90", f"{service}_latency", f"{service}_latency-50"])
    rps_col = _pick_col(df, [f"{service}_workload", f"{service}_load"])
    err_col = _pick_col(df, [f"{service}_error"])

    n = len(df)

    def _to_list(col: Optional[str], scale: float = 1.0) -> list[Optional[float]]:
        if col is None:
            return [None] * n
        vals = pd.to_numeric(df[col], errors="coerce").to_numpy(dtype=float) * scale
        return [None if math.isnan(v) else float(v) for v in vals]

    return {
        "cpu_pct": _to_list(cpu_col, 1.0),
        "memory_mb": _to_list(mem_col, 1.0 / (1024.0 * 1024.0)),
        "latency_ms": _to_list(lat_col, 1000.0),
        "rps": _to_list(rps_col, 1.0),
        "error_rate": _to_list(err_col, 1.0),
    }


def _baseline_from_slice(series: dict[str, list[Optional[float]]], indices: list[int]) -> HealthyBaseline:
    return compute_healthy_baseline(
        cpu_pct=[series["cpu_pct"][i] for i in indices],
        memory_mb=[series["memory_mb"][i] for i in indices],
        latency_ms=[series["latency_ms"][i] for i in indices],
        rps=[series["rps"][i] for i in indices],
    )


def preprocess_all_runs(
    extracted_root: Path = Path("datasets/extracted"),
    processed_dir: Path = Path("datasets/processed"),
    progress_cb: Optional[Callable[[int, int, int], None]] = None,
) -> dict[str, Any]:
    """Process RE1-OB and RE2-OB extracted runs into healthy, labeled failure, and evaluation parquet files."""
    write_feature_schema_and_report()

    runs: list[dict[str, Any]] = []
    for ds_name in ("RE1-OB", "RE2-OB"):
        ds_dir = extracted_root / ds_name
        if ds_dir.exists():
            info = inspect_extracted_dataset(ds_name, ds_dir)
            runs.extend(info["runs"])

    if not runs:
        raise RuntimeError(f"No extracted RCAEval runs found under {extracted_root}")

    healthy_records: list[dict[str, Any]] = []
    failure_records: list[dict[str, Any]] = []
    total_runs = len(runs)

    for idx, run in enumerate(runs, start=1):
        df = pd.read_csv(run["metric_file"])
        if "time" not in df.columns or len(df) < 60:
            continue

        # Chronological sorting & exact timestamp duplicate removal
        df = df.sort_values("time").drop_duplicates(subset=["time"]).reset_index(drop=True)
        times = pd.to_numeric(df["time"], errors="coerce").to_numpy(dtype=float)
        t_start = float(times[0])
        t_end = float(times[-1])
        inj = float(run["inject_time"])

        root_svc = str(run["root_service"])
        series = _extract_service_series(df, root_svc)

        # Baseline reference segment: [t_start + 60s, midpoint before healthy windows]
        # Healthy windows start after baseline_end and end at inj - 15s (zero leakage!)
        healthy_start = t_start + STARTUP_EXCLUDE_SEC
        healthy_end = inj - TRANSITION_EXCLUDE_HALF_SEC
        if healthy_end - healthy_start < 120.0:
            continue

        baseline_end = healthy_start + min(300.0, (healthy_end - healthy_start) * 0.45)
        base_indices = [
            i for i, t in enumerate(times) if healthy_start <= t < baseline_end
        ]
        baseline = _baseline_from_slice(series, base_indices)
        if not baseline.is_ready():
            continue

        # 1. Extract independent 30-second healthy windows from [baseline_end, healthy_end)
        w_start = baseline_end
        while w_start + WINDOW_SECONDS <= healthy_end:
            w_end = w_start + WINDOW_SECONDS
            win_idx = [i for i, t in enumerate(times) if w_start <= t < w_end]
            if len(win_idx) >= 10:
                feats = extract_window_features(
                    timestamps=[times[i] for i in win_idx],
                    cpu_pct=[series["cpu_pct"][i] for i in win_idx],
                    memory_mb=[series["memory_mb"][i] for i in win_idx],
                    latency_ms=[series["latency_ms"][i] for i in win_idx],
                    rps=[series["rps"][i] for i in win_idx],
                    error_rate=[series["error_rate"][i] for i in win_idx],
                    baseline=baseline,
                )
                healthy_records.append(
                    {
                        "run_id": run["run_id"],
                        "dataset": run["dataset"],
                        "root_service": root_svc,
                        "fault_category": "healthy",
                        "is_anomaly": 0,
                        "window_start": float(w_start),
                        "window_end": float(w_end),
                        "inject_time": inj,
                        **feats,
                    }
                )
            w_start = w_end

        # 2. Extract independent 30-second fault windows from [inj + 15s, min(t_end, inj + 495s)]
        # Using full pre-fault healthy period [t_start + 60s, healthy_end) as pre-fault baseline
        pre_fault_indices = [
            i for i, t in enumerate(times) if healthy_start <= t < healthy_end
        ]
        fault_baseline = _baseline_from_slice(series, pre_fault_indices)
        f_start = inj + TRANSITION_EXCLUDE_HALF_SEC
        f_limit = min(t_end, inj + FAULT_WINDOW_HORIZON_SEC)
        while f_start + WINDOW_SECONDS <= f_limit:
            f_end = f_start + WINDOW_SECONDS
            win_idx = [i for i, t in enumerate(times) if f_start <= t < f_end]
            if len(win_idx) >= 10:
                feats = extract_window_features(
                    timestamps=[times[i] for i in win_idx],
                    cpu_pct=[series["cpu_pct"][i] for i in win_idx],
                    memory_mb=[series["memory_mb"][i] for i in win_idx],
                    latency_ms=[series["latency_ms"][i] for i in win_idx],
                    rps=[series["rps"][i] for i in win_idx],
                    error_rate=[series["error_rate"][i] for i in win_idx],
                    baseline=fault_baseline,
                )
                failure_records.append(
                    {
                        "run_id": run["run_id"],
                        "dataset": run["dataset"],
                        "root_service": root_svc,
                        "fault_category": run["fault_category"],
                        "is_anomaly": 1,
                        "window_start": float(f_start),
                        "window_end": float(f_end),
                        "inject_time": inj,
                        **feats,
                    }
                )
            f_start = f_end

        if progress_cb:
            progress_cb(idx, total_runs, len(healthy_records) + len(failure_records))

    healthy_df = pd.DataFrame(healthy_records)
    failures_df = pd.DataFrame(failure_records)
    eval_df = pd.concat([healthy_df, failures_df], ignore_index=True)

    processed_dir.mkdir(parents=True, exist_ok=True)
    healthy_df.to_parquet(processed_dir / "healthy_telemetry.parquet", index=False)
    failures_df.to_parquet(processed_dir / "labeled_failures.parquet", index=False)
    eval_df.to_parquet(processed_dir / "evaluation_telemetry.parquet", index=False)

    return {
        "runs_processed": total_runs,
        "healthy_windows": int(len(healthy_df)),
        "labeled_failure_windows": int(len(failures_df)),
        "total_windows": int(len(eval_df)),
        "fault_window_counts": failures_df["fault_category"].value_counts().to_dict(),
        "feature_count": len(FEATURE_NAMES),
    }


if __name__ == "__main__":
    summary = preprocess_all_runs()
    print(json.dumps(summary, indent=2))
