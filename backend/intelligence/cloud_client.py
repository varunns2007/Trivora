"""Authenticated Cloud ML inference client with automatic local fallback.

Calls the standalone Render ML inference service (Isolation Forest + Random Forest RCA)
using SentinelLoop's 25-feature schema. Automatically falls back to local in-process
scikit-learn models on unconfigured state, cold starts, timeouts, HTTP errors, or auth errors.
"""

from __future__ import annotations

import math
import os
import threading
import time
from typing import Any, Optional

import httpx

from backend.schemas import Incident, utc_now_iso
from training.feature_extraction import FEATURE_NAMES


class CloudMLClient:
    """Thread-safe HTTP client for SentinelLoop's external ML inference API."""

    def __init__(
        self,
        cloud_url: Optional[str] = None,
        cloud_token: Optional[str] = None,
        timeout_seconds: Optional[float] = None,
        cooldown_seconds: Optional[float] = None,
        transport: Optional[httpx.BaseTransport] = None,
    ) -> None:
        self.cloud_url = (
            cloud_url if cloud_url is not None else os.getenv("CLOUD_API_URL", "")
        ).strip().rstrip("/")
        self.cloud_token = (
            cloud_token if cloud_token is not None else os.getenv("CLOUD_API_TOKEN", "")
        ).strip()
        self.timeout_seconds = (
            timeout_seconds
            if timeout_seconds is not None
            else float(os.getenv("CLOUD_TIMEOUT_SECONDS", "5.0"))
        )
        self.cooldown_seconds = (
            cooldown_seconds
            if cooldown_seconds is not None
            else float(os.getenv("CLOUD_RETRY_COOLDOWN_SECONDS", "15.0"))
        )

        self._lock = threading.Lock()
        self._client = httpx.Client(
            timeout=self.timeout_seconds,
            transport=transport,
        )

        self.connected: bool = False
        self.models_ready: dict[str, bool] = {}
        self.inference_source: str = "cloud_render" if self.configured else "local_only"
        self.request_count: int = 0
        self.success_count: int = 0
        self.fallback_count: int = 0
        self.total_latency_ms: float = 0.0
        self.last_latency_ms: Optional[float] = None
        self.last_error: Optional[str] = None
        self.last_checked_at: Optional[str] = None
        self._cooldown_until: float = 0.0

    @property
    def configured(self) -> bool:
        return bool(self.cloud_url and self.cloud_token)

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self.cloud_token}",
            "Content-Type": "application/json",
        }

    @staticmethod
    def _serialize_features(feat_dict: dict[str, float]) -> dict[str, Optional[float]]:
        out: dict[str, Optional[float]] = {}
        for name in FEATURE_NAMES:
            val = feat_dict.get(name, math.nan)
            out[name] = None if val is None or math.isnan(float(val)) else round(float(val), 6)
        return out

    def probe_health(self) -> dict[str, Any]:
        """Check Render /health availability without exposing any credentials."""
        if not self.cloud_url:
            with self._lock:
                self.connected = False
                self.inference_source = "local_only"
                self.last_checked_at = utc_now_iso()
            return self.snapshot()

        started = time.perf_counter()
        try:
            resp = self._client.get(f"{self.cloud_url}/health")
            lat_ms = round((time.perf_counter() - started) * 1000.0, 2)
            with self._lock:
                self.last_checked_at = utc_now_iso()
                self.last_latency_ms = lat_ms
                if resp.status_code == 200:
                    data = resp.json()
                    models = data.get("models") or {}
                    self.models_ready = {str(k): bool(v) for k, v in models.items()}
                    self.connected = bool(data.get("status") == "ok")
                    if self.connected and self.configured:
                        self.last_error = None
                        self._cooldown_until = 0.0
                else:
                    self.connected = False
                    self.last_error = f"Health check returned HTTP {resp.status_code}"
        except Exception as exc:
            with self._lock:
                self.connected = False
                self.last_checked_at = utc_now_iso()
                self.last_error = f"Cloud health unreachable: {exc}"
        return self.snapshot()

    def _post_infer(self, path: str, payload: dict[str, Any]) -> Optional[dict[str, Any]]:
        if not self.configured:
            with self._lock:
                self.inference_source = "local_only"
            return None

        now_mono = time.monotonic()
        with self._lock:
            if now_mono < self._cooldown_until:
                self.fallback_count += 1
                self.inference_source = "local_fallback"
                return None

        started = time.perf_counter()
        try:
            resp = self._client.post(
                f"{self.cloud_url}{path}",
                headers=self._headers(),
                json=payload,
            )
            lat_ms = round((time.perf_counter() - started) * 1000.0, 2)
            if resp.status_code == 200:
                data = resp.json()
                with self._lock:
                    self.request_count += 1
                    self.success_count += 1
                    self.total_latency_ms += lat_ms
                    self.last_latency_ms = lat_ms
                    self.connected = True
                    self.inference_source = "cloud_render"
                    self.last_error = None
                    self.last_checked_at = utc_now_iso()
                    self._cooldown_until = 0.0
                return data

            err_msg = f"HTTP {resp.status_code} from cloud {path}"
            if resp.status_code == 401:
                err_msg = "HTTP 401 Unauthorized (verify CLOUD_API_TOKEN)"
            with self._lock:
                self.request_count += 1
                self.fallback_count += 1
                self.last_latency_ms = lat_ms
                self.connected = False
                self.inference_source = "local_fallback"
                self.last_error = err_msg
                self.last_checked_at = utc_now_iso()
                self._cooldown_until = time.monotonic() + self.cooldown_seconds
            return None
        except Exception as exc:
            lat_ms = round((time.perf_counter() - started) * 1000.0, 2)
            with self._lock:
                self.request_count += 1
                self.fallback_count += 1
                self.last_latency_ms = lat_ms
                self.connected = False
                self.inference_source = "local_fallback"
                self.last_error = f"Cloud request failed ({type(exc).__name__}): {exc}"
                self.last_checked_at = utc_now_iso()
                self._cooldown_until = time.monotonic() + self.cooldown_seconds
            return None

    def infer_anomaly(self, feat_dict: dict[str, float]) -> Optional[dict[str, Any]]:
        """Invoke /v1/infer/anomaly using exact 25-feature dict, or return None on fallback."""
        return self._post_infer(
            "/v1/infer/anomaly",
            {"features": self._serialize_features(feat_dict)},
        )

    def infer_classify(
        self, feat_dict: dict[str, float], incident: Optional[Incident] = None
    ) -> Optional[dict[str, Any]]:
        """Invoke /v1/infer/classify using exact 25-feature dict + optional incident context."""
        payload: dict[str, Any] = {"features": self._serialize_features(feat_dict)}
        if incident is not None:
            payload["incident"] = incident.model_dump(mode="json")
        return self._post_infer("/v1/infer/classify", payload)

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            avg_ms = (
                round(self.total_latency_ms / self.success_count, 2)
                if self.success_count > 0
                else self.last_latency_ms
            )
            status = (
                "local_only"
                if not self.cloud_url
                else (
                    "missing_token"
                    if not self.cloud_token
                    else ("connected" if self.connected else "fallback")
                )
            )
            return {
                "configured": self.configured,
                "status": status,
                "connected": self.connected,
                "endpoint": self.cloud_url or None,
                "inference_source": self.inference_source,
                "request_count": self.request_count,
                "success_count": self.success_count,
                "fallback_count": self.fallback_count,
                "avg_latency_ms": avg_ms,
                "last_latency_ms": self.last_latency_ms,
                "last_error": self.last_error,
                "last_checked_at": self.last_checked_at,
                "models_ready": dict(self.models_ready),
            }

    def close(self) -> None:
        self._client.close()
