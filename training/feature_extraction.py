"""Single shared numerical feature extraction for RCAEval training and SentinelLoop live inference.

Preserves identical 30-second window semantics, units, baseline normalization,
and explicit missing-value handling across offline training and runtime inference.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional, Sequence

import numpy as np

from backend.schemas import Telemetry

PREPROCESSING_VERSION = "2.0.0"
WINDOW_SECONDS = 30
MIN_WINDOW_SAMPLES = 3
MIN_BASELINE_SAMPLES = 5

FEATURE_NAMES: tuple[str, ...] = (
    "cpu_mean",
    "cpu_max",
    "cpu_std",
    "cpu_delta",
    "cpu_ratio",
    "cpu_zscore",
    "mem_mean_mb",
    "mem_max_mb",
    "mem_std_mb",
    "mem_slope_mb_per_s",
    "mem_ratio",
    "mem_zscore",
    "latency_mean_ms",
    "latency_max_ms",
    "latency_std_ms",
    "latency_delta_ms",
    "latency_ratio",
    "latency_zscore",
    "rps_mean",
    "rps_ratio",
    "rps_delta",
    "error_rate_mean",
    "has_error_rate",
    "cpu_to_mem_ratio",
    "lat_to_rps_ratio",
)

FEATURE_UNITS: dict[str, str] = {
    "cpu_mean": "percent",
    "cpu_max": "percent",
    "cpu_std": "percent",
    "cpu_delta": "percent",
    "cpu_ratio": "ratio",
    "cpu_zscore": "mad_units",
    "mem_mean_mb": "MB",
    "mem_max_mb": "MB",
    "mem_std_mb": "MB",
    "mem_slope_mb_per_s": "MB/s",
    "mem_ratio": "ratio",
    "mem_zscore": "mad_units",
    "latency_mean_ms": "ms",
    "latency_max_ms": "ms",
    "latency_std_ms": "ms",
    "latency_delta_ms": "ms",
    "latency_ratio": "ratio",
    "latency_zscore": "mad_units",
    "rps_mean": "req/s",
    "rps_ratio": "ratio",
    "rps_delta": "req/s",
    "error_rate_mean": "fraction_0_to_1",
    "has_error_rate": "indicator_0_or_1",
    "cpu_to_mem_ratio": "ratio",
    "lat_to_rps_ratio": "ratio",
}


@dataclass
class HealthyBaseline:
    cpu_median: Optional[float] = None
    cpu_mad: Optional[float] = None
    mem_median_mb: Optional[float] = None
    mem_mad_mb: Optional[float] = None
    latency_median_ms: Optional[float] = None
    latency_mad_ms: Optional[float] = None
    rps_median: Optional[float] = None
    sample_count: int = 0

    def is_ready(self) -> bool:
        return self.sample_count >= MIN_BASELINE_SAMPLES


def _median_and_mad(values: Sequence[float]) -> tuple[Optional[float], Optional[float]]:
    clean = [float(v) for v in values if v is not None and not math.isnan(float(v))]
    if not clean:
        return None, None
    arr = np.asarray(clean, dtype=float)
    med = float(np.median(arr))
    mad = float(np.median(np.abs(arr - med)))
    return med, mad


def compute_healthy_baseline(
    *,
    cpu_pct: Sequence[Optional[float]],
    memory_mb: Sequence[Optional[float]],
    latency_ms: Sequence[Optional[float]],
    rps: Sequence[Optional[float]],
) -> HealthyBaseline:
    """Compute robust median/MAD baseline strictly from pre-inference healthy samples."""
    cpu_med, cpu_mad = _median_and_mad([v for v in cpu_pct if v is not None])
    mem_med, mem_mad = _median_and_mad([v for v in memory_mb if v is not None])
    lat_med, lat_mad = _median_and_mad([v for v in latency_ms if v is not None])
    rps_med, _ = _median_and_mad([v for v in rps if v is not None])
    n = max(
        len([v for v in cpu_pct if v is not None]),
        len([v for v in latency_ms if v is not None]),
        len([v for v in memory_mb if v is not None]),
    )
    return HealthyBaseline(
        cpu_median=cpu_med,
        cpu_mad=cpu_mad,
        mem_median_mb=mem_med,
        mem_mad_mb=mem_mad,
        latency_median_ms=lat_med,
        latency_mad_ms=lat_mad,
        rps_median=rps_med,
        sample_count=n,
    )


def _series_stats(values: Sequence[Optional[float]], timestamps: Sequence[float]) -> tuple[float, float, float, float, float]:
    """Return (mean, max, std, delta, slope_per_s), using np.nan when absent."""
    pts = [
        (float(t), float(v))
        for t, v in zip(timestamps, values)
        if v is not None and not math.isnan(float(v))
    ]
    if not pts:
        return math.nan, math.nan, math.nan, math.nan, math.nan
    arr = np.asarray([p[1] for p in pts], dtype=float)
    mean_v = float(np.mean(arr))
    max_v = float(np.max(arr))
    std_v = float(np.std(arr))
    delta_v = float(arr[-1] - arr[0])
    dt = float(pts[-1][0] - pts[0][0])
    slope_v = float(delta_v / dt) if dt > 0 else 0.0
    return mean_v, max_v, std_v, delta_v, slope_v


def extract_window_features(
    *,
    timestamps: Sequence[float],
    cpu_pct: Sequence[Optional[float]],
    memory_mb: Sequence[Optional[float]],
    latency_ms: Sequence[Optional[float]],
    rps: Sequence[Optional[float]],
    error_rate: Sequence[Optional[float]],
    baseline: HealthyBaseline,
) -> dict[str, float]:
    """Extract canonical 25-feature dict from a 30-second window without fabricating unknowns."""
    cpu_mean, cpu_max, cpu_std, cpu_delta, _ = _series_stats(cpu_pct, timestamps)
    mem_mean, mem_max, mem_std, _, mem_slope = _series_stats(memory_mb, timestamps)
    lat_mean, lat_max, lat_std, lat_delta, _ = _series_stats(latency_ms, timestamps)
    rps_mean, _, _, rps_delta, _ = _series_stats(rps, timestamps)
    err_mean, _, _, _, _ = _series_stats(error_rate, timestamps)

    has_err = 0.0 if math.isnan(err_mean) else 1.0

    # Ratios and robust z-scores against pre-inference healthy baseline
    if not math.isnan(cpu_mean) and baseline.cpu_median is not None:
        cpu_ratio = float(min(100.0, cpu_mean / max(baseline.cpu_median, 0.25)))
        cpu_z = float((cpu_mean - baseline.cpu_median) / max(baseline.cpu_mad or 0.0, 0.25))
    else:
        cpu_ratio = math.nan
        cpu_z = math.nan

    if not math.isnan(mem_mean) and baseline.mem_median_mb is not None:
        mem_ratio = float(min(100.0, mem_mean / max(baseline.mem_median_mb, 1.0)))
        mem_z = float((mem_mean - baseline.mem_median_mb) / max(baseline.mem_mad_mb or 0.0, 0.5))
    else:
        mem_ratio = math.nan
        mem_z = math.nan

    if not math.isnan(lat_mean) and baseline.latency_median_ms is not None:
        lat_ratio = float(min(500.0, lat_mean / max(baseline.latency_median_ms, 1.0)))
        lat_z = float((lat_mean - baseline.latency_median_ms) / max(baseline.latency_mad_ms or 0.0, 1.0))
    else:
        lat_ratio = math.nan
        lat_z = math.nan

    if not math.isnan(rps_mean) and baseline.rps_median is not None:
        rps_ratio = float(min(50.0, rps_mean / max(baseline.rps_median, 0.1)))
    else:
        rps_ratio = math.nan

    cpu_to_mem = (
        float(cpu_ratio / max(mem_ratio, 0.1))
        if not math.isnan(cpu_ratio) and not math.isnan(mem_ratio)
        else math.nan
    )
    lat_to_rps = (
        float(lat_ratio / max(rps_ratio, 0.05))
        if not math.isnan(lat_ratio) and not math.isnan(rps_ratio)
        else math.nan
    )

    return {
        "cpu_mean": cpu_mean,
        "cpu_max": cpu_max,
        "cpu_std": cpu_std,
        "cpu_delta": cpu_delta,
        "cpu_ratio": cpu_ratio,
        "cpu_zscore": cpu_z,
        "mem_mean_mb": mem_mean,
        "mem_max_mb": mem_max,
        "mem_std_mb": mem_std,
        "mem_slope_mb_per_s": mem_slope,
        "mem_ratio": mem_ratio,
        "mem_zscore": mem_z,
        "latency_mean_ms": lat_mean,
        "latency_max_ms": lat_max,
        "latency_std_ms": lat_std,
        "latency_delta_ms": lat_delta,
        "latency_ratio": lat_ratio,
        "latency_zscore": lat_z,
        "rps_mean": rps_mean,
        "rps_ratio": rps_ratio,
        "rps_delta": rps_delta,
        "error_rate_mean": err_mean,
        "has_error_rate": has_err,
        "cpu_to_mem_ratio": cpu_to_mem,
        "lat_to_rps_ratio": lat_to_rps,
    }


def extract_telemetry_window_features(
    history: Sequence[Telemetry],
    baseline: HealthyBaseline,
    *,
    window_seconds: int = WINDOW_SECONDS,
) -> Optional[dict[str, float]]:
    """Extract canonical feature dict from live SentinelLoop Telemetry samples over last 30s."""
    from datetime import datetime

    if not history:
        return None

    parsed: list[tuple[float, Telemetry]] = []
    for sample in history:
        ts = datetime.fromisoformat(sample.timestamp.replace("Z", "+00:00")).timestamp()
        parsed.append((ts, sample))
    parsed.sort(key=lambda x: x[0])

    latest_ts = parsed[-1][0]
    window = [item for item in parsed if item[0] >= latest_ts - window_seconds]
    if len(window) < MIN_WINDOW_SAMPLES:
        return None

    return extract_window_features(
        timestamps=[t for t, _ in window],
        cpu_pct=[s.cpu_pct for _, s in window],
        memory_mb=[s.memory_mb for _, s in window],
        latency_ms=[s.p95_ms for _, s in window],
        rps=[s.rps for _, s in window],
        error_rate=[s.error_rate for _, s in window],
        baseline=baseline,
    )


def features_dict_to_vector(feat_dict: dict[str, float]) -> np.ndarray:
    """Order feature dictionary into exact canonical numpy vector matching FEATURE_NAMES."""
    return np.asarray([feat_dict.get(name, math.nan) for name in FEATURE_NAMES], dtype=float)


def build_feature_schema_payload() -> dict[str, Any]:
    """Generate schema metadata persisted to data/models/feature_schema.json."""
    return {
        "preprocessing_version": PREPROCESSING_VERSION,
        "window_seconds": WINDOW_SECONDS,
        "min_window_samples": MIN_WINDOW_SAMPLES,
        "min_baseline_samples": MIN_BASELINE_SAMPLES,
        "feature_count": len(FEATURE_NAMES),
        "feature_names": list(FEATURE_NAMES),
        "features": [
            {
                "index": idx,
                "name": name,
                "dtype": "float64",
                "unit": FEATURE_UNITS[name],
                "nullable": name != "has_error_rate",
            }
            for idx, name in enumerate(FEATURE_NAMES)
        ],
        "missing_value_strategy": (
            "Preserve missing measurements as NaN during extraction; apply SimpleImputer(strategy='median') "
            "fitted exclusively on the training partition inside the scikit-learn inference Pipeline, paired "
            "with explicit has_error_rate indicator."
        ),
        "source_metric_mappings": {
            "RE1-OB": {
                "cpu_pct": "<service>_cpu (%)",
                "memory_mb": "<service>_mem (bytes / 1024^2 -> MB)",
                "latency_ms": "<service>_latency or <service>_latency-90 (seconds * 1000 -> ms)",
                "rps": "<service>_load or <service>_workload",
                "error_rate": "<service>_error (when column exists, else NaN)",
            },
            "RE2-OB": {
                "cpu_pct": "<service>_cpu (%)",
                "memory_mb": "<service>_mem (bytes / 1024^2 -> MB)",
                "latency_ms": "<service>_latency-90 (seconds * 1000 -> ms)",
                "rps": "<service>_workload",
                "error_rate": "<service>_error (when column exists, else NaN)",
            },
            "SentinelLoop_Runtime": {
                "cpu_pct": "Telemetry.cpu_pct (%)",
                "memory_mb": "Telemetry.memory_mb (MB)",
                "latency_ms": "Telemetry.p95_ms (ms)",
                "rps": "Telemetry.rps (req/s)",
                "error_rate": "Telemetry.error_rate (0..1 or null)",
            },
        },
        "supported_inference_conditions": (
            "At least 3 telemetry samples within a 30-second window and >=5 prior healthy baseline samples "
            "(or fallback to pre-fitted training imputer when a metric is unavailable)."
        ),
    }


def write_feature_schema_and_report(
    schema_path: Path = Path("data/models/feature_schema.json"),
    report_path: Path = Path("reports/feature_mapping.md"),
) -> dict[str, Any]:
    payload = build_feature_schema_payload()
    schema_path.parent.mkdir(parents=True, exist_ok=True)
    schema_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    lines = [
        "# SentinelLoop Shared Feature Mapping & Schema",
        "",
        f"- **Preprocessing Version:** `{PREPROCESSING_VERSION}`",
        f"- **Rolling Window:** `{WINDOW_SECONDS}s` (min samples: `{MIN_WINDOW_SAMPLES}`)",
        f"- **Baseline Requirement:** `{MIN_BASELINE_SAMPLES}` pre-inference healthy samples",
        f"- **Total Features:** `{len(FEATURE_NAMES)}`",
        "",
        "| # | Feature | Unit | Source Mapping (RE1-OB / RE2-OB / Runtime) |",
        "|---|---|---|---|",
    ]
    for idx, name in enumerate(FEATURE_NAMES):
        unit = FEATURE_UNITS[name]
        if "cpu" in name:
            src = "`<svc>_cpu` / `Telemetry.cpu_pct`"
        elif "mem" in name:
            src = "`<svc>_mem / 1024^2` / `Telemetry.memory_mb`"
        elif "latency" in name or "lat_" in name:
            src = "`<svc>_latency* * 1000` / `Telemetry.p95_ms`"
        elif "rps" in name:
            src = "`<svc>_load` or `_workload` / `Telemetry.rps`"
        else:
            src = "`<svc>_error` (optional, NaN if absent) / `Telemetry.error_rate`"
        lines.append(f"| {idx} | `{name}` | `{unit}` | {src} |")

    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return payload
