"""Telemetry normalization, rolling baselines, and traffic band classification (Developer 2)."""

from __future__ import annotations

import threading
from collections import deque
from statistics import median
from typing import Any, Optional

from backend.schemas import (
    ALLOWED_SERVICES,
    SCHEMA_VERSION,
    ServiceId,
    Telemetry,
    TrafficBand,
    utc_now_iso,
)

DEPENDENCY_URL_TOKENS = ("gateway", "orders", "inventory")


def normalize_depends_on(raw: Any) -> list[ServiceId]:
    """Normalize starter URL strings or service names into canonical ServiceId list."""
    if not raw:
        return []
    if isinstance(raw, str):
        items = [raw]
    elif isinstance(raw, (list, tuple, set)):
        items = list(raw)
    else:
        return []

    normalized: list[ServiceId] = []
    for item in items:
        s = str(item).strip().lower()
        for svc in DEPENDENCY_URL_TOKENS:
            if s == svc or f"//{svc}" in s or f"/{svc}" in s:
                if svc not in normalized:
                    normalized.append(svc)  # type: ignore[arg-type]
                break
    return normalized


class TelemetryNormalizer:
    """Normalizes raw infrastructure metrics into Contract A Telemetry objects."""

    def __init__(self, history_maxlen: int = 120, baseline_size: int = 30) -> None:
        self._lock = threading.Lock()
        self._history: dict[str, deque[Telemetry]] = {
            svc: deque(maxlen=history_maxlen) for svc in ALLOWED_SERVICES
        }
        self._latest: dict[str, Telemetry] = {}
        self._last_known_meta: dict[str, tuple[str, str, list[ServiceId]]] = {
            "gateway": ("v1", "demo-1", ["orders"]),
            "orders": ("v1", "demo-1", ["inventory"]),
            "inventory": ("v1", "demo-1", []),
        }
        self._baseline_size = baseline_size
        self._healthy_rps: dict[str, deque[float]] = {
            svc: deque(maxlen=baseline_size) for svc in ALLOWED_SERVICES
        }
        self._healthy_p95: dict[str, deque[float]] = {
            svc: deque(maxlen=baseline_size) for svc in ALLOWED_SERVICES
        }
        self._healthy_mem: dict[str, deque[float]] = {
            svc: deque(maxlen=baseline_size) for svc in ALLOWED_SERVICES
        }
        self._healthy_cpu: dict[str, deque[float]] = {
            svc: deque(maxlen=baseline_size) for svc in ALLOWED_SERVICES
        }

    def normalize(self, raw: dict[str, Any], active_incident: bool = False) -> Telemetry:
        """Convert raw service dict into validated Telemetry without fabricating unknowns."""
        svc = str(raw["service"]).strip().lower()
        if svc not in ALLOWED_SERVICES:
            raise ValueError(f"Unsupported service '{svc}'")

        health = str(raw.get("health", "unknown")).strip().lower()
        if health not in ("up", "down", "unknown"):
            health = "unknown"

        stale = bool(raw.get("stale_metadata", False))
        with self._lock:
            last_ver, last_cfg, last_deps = self._last_known_meta[svc]

        version = raw.get("version") or last_ver
        config_revision = raw.get("config_revision") or last_cfg
        depends_on = (
            normalize_depends_on(raw.get("depends_on"))
            if raw.get("depends_on") is not None
            else list(last_deps)
        )

        if health == "up" and not stale:
            with self._lock:
                self._last_known_meta[svc] = (str(version), str(config_revision), list(depends_on))

        requests = int(raw.get("requests") or 0)
        rps = raw.get("rps")
        p95_ms = raw.get("p95_ms")
        error_rate = raw.get("error_rate")
        cpu_pct = raw.get("cpu_pct")
        memory_mb = raw.get("memory_mb")

        # Master Spec Rule: no traffic => null latency/error rate
        recent_requests = int(raw.get("recent_requests") or 0)
        recent_p95_ms = raw.get("recent_p95_ms")
        recent_error_rate = raw.get("recent_error_rate")
        if requests == 0 or health == "down":
            p95_ms = None
            error_rate = None
        if recent_requests == 0 or health == "down":
            recent_p95_ms = None
            recent_error_rate = None

        sigs = sorted({str(s).strip() for s in (raw.get("log_signatures") or []) if str(s).strip()})
        recent_sigs = sorted({str(s).strip() for s in (raw.get("recent_log_signatures") or []) if str(s).strip()})
        consecutive_ok = int(raw.get("consecutive_ok") or 0)

        p95_val = float(p95_ms) if p95_ms is not None else None
        err_val = float(error_rate) if error_rate is not None else None
        rec_p95_val = float(recent_p95_ms) if recent_p95_ms is not None else None
        rec_err_val = float(recent_error_rate) if recent_error_rate is not None else None

        if health == "down":
            current_status = "down"
        elif recent_requests >= 3:
            if (rec_err_val or 0.0) > 0.10 or (rec_p95_val or 0.0) > 400.0:
                current_status = "degraded"
            else:
                current_status = "healthy"
        elif (err_val or 0.0) > 0.10 or (p95_val or 0.0) > 400.0:
            current_status = "degraded"
        else:
            current_status = "healthy"

        sample = Telemetry(
            schema_version=str(raw.get("schema_version") or SCHEMA_VERSION),
            timestamp=str(raw.get("timestamp") or utc_now_iso()),
            service=svc,  # type: ignore[arg-type]
            version=str(version),
            config_revision=str(config_revision),
            depends_on=depends_on,
            health=health,  # type: ignore[arg-type]
            window_seconds=int(raw.get("window_seconds") or 30),
            requests=requests,
            rps=float(rps) if rps is not None else None,
            p95_ms=p95_val,
            error_rate=err_val,
            cpu_pct=float(cpu_pct) if cpu_pct is not None else None,
            memory_mb=float(memory_mb) if memory_mb is not None else None,
            log_signatures=sigs,
            stale_metadata=stale,
            recent_window_seconds=int(raw.get("recent_window_seconds") or 6),
            recent_requests=recent_requests,
            recent_p95_ms=rec_p95_val,
            recent_error_rate=rec_err_val,
            recent_log_signatures=recent_sigs,
            consecutive_ok=consecutive_ok,
            current_health_status=current_status,  # type: ignore[arg-type]
        )

        with self._lock:
            self._latest[svc] = sample
            self._history[svc].append(sample)
            # Only update healthy baseline when service is up, low error, low latency,
            # and (once warmed up) free from sudden resource spikes/leaks.
            eval_err = rec_err_val if recent_requests >= 3 and rec_err_val is not None else err_val
            eval_p95 = rec_p95_val if recent_requests >= 3 and rec_p95_val is not None else p95_val
            if (
                not active_incident
                and sample.health == "up"
                and (eval_err is None or eval_err <= 0.05)
                and (eval_p95 is None or eval_p95 <= 350.0)
            ):
                if sample.rps is not None and sample.requests > 0:
                    self._healthy_rps[svc].append(sample.rps)
                if sample.p95_ms is not None:
                    p95_cur = self._healthy_p95[svc]
                    if len(p95_cur) < 10 or sample.p95_ms <= max(float(median(p95_cur)) * 3.0, 350.0):
                        p95_cur.append(sample.p95_ms)
                if sample.memory_mb is not None:
                    mem_cur = self._healthy_mem[svc]
                    if len(mem_cur) < 10 or sample.memory_mb <= max(float(median(mem_cur)) * 1.4, float(median(mem_cur)) + 15.0):
                        mem_cur.append(sample.memory_mb)
                if sample.cpu_pct is not None:
                    cpu_cur = self._healthy_cpu[svc]
                    if len(cpu_cur) < 10 or sample.cpu_pct <= max(float(median(cpu_cur)) * 2.5, float(median(cpu_cur)) + 10.0):
                        cpu_cur.append(sample.cpu_pct)

        return sample

    def latest_all(self) -> list[Telemetry]:
        with self._lock:
            return [self._latest[svc] for svc in ALLOWED_SERVICES if svc in self._latest]

    def history(self, service: str) -> list[Telemetry]:
        with self._lock:
            return list(self._history.get(service, ()))

    def baselines(self, service: str) -> dict[str, Optional[float]]:
        with self._lock:
            rps_vals = list(self._healthy_rps.get(service, ()))
            p95_vals = list(self._healthy_p95.get(service, ()))
            mem_vals = list(self._healthy_mem.get(service, ()))
            cpu_vals = list(self._healthy_cpu.get(service, ()))

        p95_med = float(median(p95_vals)) if p95_vals else None
        p95_mad = (
            float(median([abs(x - p95_med) for x in p95_vals]))
            if p95_vals and p95_med is not None
            else None
        )
        mem_med = float(median(mem_vals)) if mem_vals else None
        mem_mad = (
            float(median([abs(x - mem_med) for x in mem_vals]))
            if mem_vals and mem_med is not None
            else None
        )
        cpu_med = float(median(cpu_vals)) if cpu_vals else None
        cpu_mad = (
            float(median([abs(x - cpu_med) for x in cpu_vals]))
            if cpu_vals and cpu_med is not None
            else None
        )
        return {
            "rps_median": float(median(rps_vals)) if rps_vals else None,
            "p95_median": p95_med,
            "p95_mad": p95_mad,
            "memory_median": mem_med,
            "memory_mad": mem_mad,
            "cpu_median": cpu_med,
            "cpu_mad": cpu_mad,
            "p95_sample_count": float(len(p95_vals)),
        }

    def healthy_baseline_obj(self, service: str) -> Any:
        from training.feature_extraction import HealthyBaseline

        b = self.baselines(service)
        return HealthyBaseline(
            cpu_median=b.get("cpu_median"),
            cpu_mad=b.get("cpu_mad"),
            mem_median_mb=b.get("memory_median"),
            mem_mad_mb=b.get("memory_mad"),
            latency_median_ms=b.get("p95_median"),
            latency_mad_ms=b.get("p95_mad"),
            rps_median=b.get("rps_median"),
            sample_count=int(b.get("p95_sample_count") or 0),
        )

    def classify_traffic_band(self, sample: Telemetry) -> TrafficBand:
        if sample.rps is None or sample.health == "down":
            return "unknown"
        base = self.baselines(sample.service).get("rps_median")
        if base is None or base <= 0.0:
            if sample.requests == 0:
                return "low"
            return "normal"
        ratio = sample.rps / base
        if ratio < 0.5:
            return "low"
        if ratio > 1.8:
            return "high"
        return "normal"
