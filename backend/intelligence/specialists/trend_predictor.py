"""Model C — Resource trend prediction specialist (Linear Regression)."""

from __future__ import annotations

from typing import Any, Optional

import numpy as np
from sklearn.linear_model import LinearRegression

from backend.intelligence.interfaces import BaseSpecialist, ModelInstrumentation
from backend.schemas import Telemetry


class ResourceTrendPredictor(BaseSpecialist):
    """Fits linear regression over recent memory/latency samples to warn of exhaustion."""

    def __init__(self, memory_threshold_mb: float = 250.0, min_points: int = 8) -> None:
        self.memory_threshold_mb = memory_threshold_mb
        self.min_points = min_points
        self.info = ModelInstrumentation(
            model_id="linear_trend_predictor",
            display_name="Model C: Resource Trend Predictor",
            category="Gradual memory exhaustion & trend forecasting",
            kind="trained_ml",
            provider="scikit_learn",
            version="1.6.1",
            input_schema="list[Telemetry] time-series window",
            output_schema="dict[slope_mb_per_sample, estimated_steps_to_threshold, warning]",
            timeout_seconds=0.5,
            evidence_requirements=["memory_mb_series"],
            available=True,
            ready=True,
            readiness_detail="LinearRegression time-series estimator ready (advisory)",
        )

    def analyze(self, history: list[Telemetry]) -> dict[str, Any]:
        return self.timed_call(self._analyze_impl, history)

    def _analyze_impl(self, history: list[Telemetry]) -> dict[str, Any]:
        series = [s.memory_mb for s in history if s.memory_mb is not None]
        if len(series) < self.min_points:
            return {
                "ready": False,
                "warning": False,
                "slope_mb_per_sample": None,
                "estimated_seconds_to_threshold": None,
                "reason": f"Need at least {self.min_points} memory samples (have {len(series)})",
            }

        recent = series[-20:]
        x = np.arange(len(recent), dtype=float).reshape(-1, 1)
        y = np.asarray(recent, dtype=float)
        reg = LinearRegression().fit(x, y)
        slope = float(reg.coef_[0])
        current = float(recent[-1])

        est_seconds: Optional[float] = None
        warning = False
        if slope > 0.5:
            remaining = self.memory_threshold_mb - current
            if remaining <= 0:
                est_seconds = 0.0
                warning = True
            else:
                steps = remaining / slope
                est_seconds = round(steps * 2.0, 1)  # 2-second polling interval
                warning = est_seconds <= 180.0

        return {
            "ready": True,
            "warning": warning,
            "current_memory_mb": round(current, 2),
            "threshold_mb": self.memory_threshold_mb,
            "slope_mb_per_sample": round(slope, 3),
            "estimated_seconds_to_threshold": est_seconds,
            "reason": (
                f"Memory rising at +{slope:.2f} MB/sample; threshold {self.memory_threshold_mb} MB in ~{est_seconds}s"
                if warning
                else f"Memory trend stable (slope={slope:.2f} MB/sample)"
            ),
        }
