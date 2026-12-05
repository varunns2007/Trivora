"""Deterministic SHA-256 incident fingerprinting and L2 feature vector builder (Developer 2)."""

from __future__ import annotations

import hashlib
import json
from typing import Any, Optional

from backend.schemas import HealthState, Telemetry, TrafficBand


def compute_fingerprint(
    service: str,
    version: str,
    config_revision: str,
    symptom: str,
    log_signatures: list[str],
    dependency_health: dict[str, HealthState],
    traffic_band: TrafficBand,
) -> tuple[str, str]:
    """Build canonical sorted-key JSON and return (sha256_hex, canonical_json).

    Excludes timestamps and exact fluctuating metric values per Master Spec.
    """
    payload: dict[str, Any] = {
        "config_revision": str(config_revision),
        "dependency_health": {k: dependency_health[k] for k in sorted(dependency_health.keys())},
        "log_signatures": sorted({str(s) for s in log_signatures if str(s)}),
        "service": str(service),
        "symptom": str(symptom),
        "traffic_band": str(traffic_band),
        "version": str(version),
    }
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    return digest, canonical


def build_feature_vector(
    sample: Telemetry,
    baselines: dict[str, Optional[float]],
) -> tuple[list[Optional[float]], list[int]]:
    """Build normalized L2 vector [p95/baseline, error_rate, rps/baseline, cpu/100, memory/baseline].

    Ratios are clipped to [0.0, 5.0]. Missing values remain None with a matching 0 mask bit.
    """
    p95_base = baselines.get("p95_median") or 100.0
    rps_base = baselines.get("rps_median") or 2.0
    mem_base = baselines.get("memory_median") or 80.0

    def _clip_ratio(val: Optional[float], base: float) -> Optional[float]:
        if val is None or base <= 0:
            return None
        return round(min(5.0, max(0.0, float(val) / float(base))), 4)

    f_p95 = _clip_ratio(sample.p95_ms, p95_base)
    f_err = round(min(1.0, max(0.0, float(sample.error_rate))), 4) if sample.error_rate is not None else None
    f_rps = _clip_ratio(sample.rps, rps_base)
    f_cpu = round(min(5.0, max(0.0, float(sample.cpu_pct) / 100.0)), 4) if sample.cpu_pct is not None else None
    f_mem = _clip_ratio(sample.memory_mb, mem_base)

    vector = [f_p95, f_err, f_rps, f_cpu, f_mem]
    mask = [1 if v is not None else 0 for v in vector]
    return vector, mask
