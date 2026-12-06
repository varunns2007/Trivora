"""Model A — Deterministic statistical anomaly detector (rolling median + MAD)."""

from __future__ import annotations

import os
from collections import defaultdict
from statistics import median
from typing import Any, Optional

from backend.intelligence.interfaces import BaseSpecialist, ModelInstrumentation
from backend.schemas import Telemetry


class StatisticalAnomalyDetector(BaseSpecialist):
    """Detects outages, error-rate spikes, and latency spikes using rolling median + MAD."""

    def __init__(
        self,
        consecutive_down_threshold: int = 2,
        error_rate_threshold: float = 0.10,
        min_requests: int = 10,
        latency_floor_ms: Optional[float] = None,
        mad_multiplier: float = 4.0,
        consecutive_latency_threshold: int = 3,
    ) -> None:
        self.consecutive_down_threshold = consecutive_down_threshold
        self.error_rate_threshold = error_rate_threshold
        self.min_requests = min_requests
        self.latency_floor_ms = latency_floor_ms or float(os.getenv("LATENCY_FLOOR_MS", "400.0"))
        self.mad_multiplier = mad_multiplier
        self.consecutive_latency_threshold = consecutive_latency_threshold

        self._down_streaks: dict[str, int] = defaultdict(int)
        self._latency_streaks: dict[str, int] = defaultdict(int)

        self.info = ModelInstrumentation(
            model_id="statistical_mad",
            display_name="Model A: Statistical Anomaly Detector",
            category="Outage, error spike & latency spike detection",
            kind="deterministic",
            provider="local_statistical",
            version="1.0.0",
            input_schema="list[Telemetry] + rolling baseline",
            output_schema="dict[service, anomaly_report]",
            timeout_seconds=0.5,
            evidence_requirements=["health_probe", "window_requests", "p95_ms", "error_rate"],
            available=True,
            ready=True,
            readiness_detail="Deterministic baseline rules active (30-sample rolling window)",
        )

    def reset_streaks(self, service: Optional[str] = None) -> None:
        if service:
            self._down_streaks[service] = 0
            self._latency_streaks[service] = 0
        else:
            self._down_streaks.clear()
            self._latency_streaks.clear()

    def analyze(
        self,
        samples: list[Telemetry],
        baselines_by_service: dict[str, dict[str, Optional[float]]],
    ) -> dict[str, Any]:
        return self.timed_call(self._analyze_impl, samples, baselines_by_service)

    def _analyze_impl(
        self,
        samples: list[Telemetry],
        baselines_by_service: dict[str, dict[str, Optional[float]]],
    ) -> dict[str, Any]:
        findings: dict[str, dict[str, Any]] = {}
        for sample in samples:
            svc = sample.service
            base = baselines_by_service.get(svc, {})
            reasons: list[str] = []
            symptom: Optional[str] = None

            # Rule 1: Two consecutive failed health probes
            if sample.health == "down":
                self._down_streaks[svc] += 1
                self._latency_streaks[svc] = 0
                if self._down_streaks[svc] >= self.consecutive_down_threshold:
                    symptom = "service_down"
                    reasons.append(
                        f"{svc} health probe failed {self._down_streaks[svc]} consecutive times"
                    )
            else:
                self._down_streaks[svc] = 0

            # Rule 2: Error rate > 0.10 (prefer fresh recent 6s window when traffic is flowing
            # so historical 30s rolling errors don't trigger false incidents after recovery)
            use_recent_err = sample.recent_requests >= 4 and sample.recent_error_rate is not None
            eval_err_rate = sample.recent_error_rate if use_recent_err else sample.error_rate
            eval_reqs = sample.recent_requests if use_recent_err else sample.requests
            if (
                sample.health == "up"
                and (use_recent_err or sample.requests >= self.min_requests)
                and eval_err_rate is not None
                and eval_err_rate > self.error_rate_threshold
            ):
                if symptom is None:
                    symptom = "error_spike"
                reasons.append(
                    f"{svc} error_rate={eval_err_rate:.2f} over {eval_reqs} requests (> {self.error_rate_threshold:.2f})"
                )

            # Rule 3: Latency > max(400ms, baseline median + 4 MAD) for 3 consecutive samples
            p95_med = base.get("p95_median")
            p95_mad = base.get("p95_mad") or 0.0
            threshold_ms = self.latency_floor_ms
            if p95_med is not None:
                threshold_ms = max(self.latency_floor_ms, p95_med + self.mad_multiplier * p95_mad)

            use_recent_p95 = sample.recent_requests >= 4 and sample.recent_p95_ms is not None
            eval_p95_ms = sample.recent_p95_ms if use_recent_p95 else sample.p95_ms
            if sample.health == "up" and eval_p95_ms is not None and eval_p95_ms > threshold_ms:
                self._latency_streaks[svc] += 1
                if self._latency_streaks[svc] >= self.consecutive_latency_threshold:
                    if symptom is None:
                        symptom = "latency_spike"
                    reasons.append(
                        f"{svc} p95_ms={eval_p95_ms:.1f}ms exceeded {threshold_ms:.1f}ms for {self._latency_streaks[svc]} samples"
                    )
            elif sample.health == "up":
                self._latency_streaks[svc] = 0

            if symptom is not None:
                findings[svc] = {
                    "service": svc,
                    "symptom": symptom,
                    "reasons": reasons,
                    "threshold_ms": round(threshold_ms, 2),
                }

        return {"anomalies": findings}
