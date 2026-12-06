"""Standalone lightweight Cloud ML Inference Service for SentinelLoop.

Hosts strictly the two existing optimized scikit-learn models:
  1. Model B: Isolation Forest Multivariate Anomaly Detector (25 features)
  2. Model H: Random Forest Operational Failure Classifier (25 features + abstention)

Designed for constrained cloud runtimes (e.g. Render Free Plan: 512 MB RAM, 0.1 CPU, 1 worker).
Does NOT launch controller loops, SQLite writes, Docker actions, or Gemini calls.
"""

from __future__ import annotations

import hmac
import math
import os
import time
from contextlib import asynccontextmanager
from typing import Any, Optional

from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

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
from backend.schemas import Incident, Telemetry
from training.feature_extraction import (
    FEATURE_NAMES,
    HealthyBaseline,
    PREPROCESSING_VERSION,
    compute_healthy_baseline,
    extract_telemetry_window_features,
    features_dict_to_vector,
)


class BaselinePayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    cpu_median: Optional[float] = None
    cpu_mad: Optional[float] = None
    mem_median_mb: Optional[float] = None
    mem_mad_mb: Optional[float] = None
    latency_median_ms: Optional[float] = None
    latency_mad_ms: Optional[float] = None
    rps_median: Optional[float] = None
    sample_count: int = 0


class InferenceRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    features: Optional[dict[str, Optional[float]]] = None
    samples: Optional[list[Telemetry]] = None
    baseline: Optional[BaselinePayload] = None
    incident: Optional[Incident] = None
    force_classify: bool = False


class CloudMLState:
    def __init__(self) -> None:
        self.isolation_forest: Optional[IsolationForestSpecialist] = None
        self.random_forest: Optional[RandomForestRCASpecialist] = None
        self.loaded: bool = False

    def load_models(self) -> None:
        if self.loaded:
            return
        self.isolation_forest = IsolationForestSpecialist(
            model_path=DEFAULT_IF_MODEL_PATH,
            metadata_path=DEFAULT_IF_META_PATH,
        )
        self.random_forest = RandomForestRCASpecialist(
            model_path=DEFAULT_RF_MODEL_PATH,
            metadata_path=DEFAULT_RF_META_PATH,
        )
        self.loaded = True


_state = CloudMLState()


def get_cloud_state() -> CloudMLState:
    if not _state.loaded:
        _state.load_models()
    return _state


def _require_cloud_auth(
    authorization: Optional[str] = Header(default=None),
    x_cloud_token: Optional[str] = Header(default=None),
) -> None:
    expected = os.getenv("CLOUD_API_TOKEN", "").strip()
    if not expected:
        raise HTTPException(
            status_code=503,
            detail="CLOUD_API_TOKEN is not configured on the cloud inference service",
        )

    token = ""
    if authorization and authorization.lower().startswith("bearer "):
        token = authorization[7:].strip()
    elif x_cloud_token:
        token = x_cloud_token.strip()

    if not token or not hmac.compare_digest(token, expected):
        raise HTTPException(status_code=401, detail="Invalid or missing CLOUD_API_TOKEN")


def _extract_feature_dict(req: InferenceRequest) -> Optional[dict[str, float]]:
    if req.features is not None:
        cleaned: dict[str, float] = {}
        for name in FEATURE_NAMES:
            raw_val = req.features.get(name)
            cleaned[name] = math.nan if raw_val is None else float(raw_val)
        return cleaned

    if req.samples:
        base_obj: Optional[HealthyBaseline] = None
        if req.baseline is not None:
            base_obj = HealthyBaseline(
                cpu_median=req.baseline.cpu_median,
                cpu_mad=req.baseline.cpu_mad,
                mem_median_mb=req.baseline.mem_median_mb,
                mem_mad_mb=req.baseline.mem_mad_mb,
                latency_median_ms=req.baseline.latency_median_ms,
                latency_mad_ms=req.baseline.latency_mad_ms,
                rps_median=req.baseline.rps_median,
                sample_count=req.baseline.sample_count,
            )
        else:
            base_obj = compute_healthy_baseline(
                cpu_pct=[s.cpu_pct for s in req.samples],
                memory_mb=[s.memory_mb for s in req.samples],
                latency_ms=[s.p95_ms for s in req.samples],
                rps=[s.rps for s in req.samples],
            )
        return extract_telemetry_window_features(req.samples, base_obj)

    raise HTTPException(
        status_code=422,
        detail="Provide either 'features' (25-feature dict) or 'samples' (30s Telemetry window)",
    )


def _run_anomaly(state: CloudMLState, feat_dict: Optional[dict[str, float]]) -> dict[str, Any]:
    iso = state.isolation_forest
    if iso is None or not iso.info.ready:
        raise HTTPException(status_code=503, detail="Isolation Forest model is not ready")

    started = time.perf_counter()
    if feat_dict is None:
        return {
            "model_id": "isolation_forest",
            "version": iso.info.version,
            "ready": True,
            "anomalous": False,
            "score": None,
            "threshold": round(iso._decision_threshold, 4),
            "reason": "Insufficient 30s window samples for IsolationForest",
            "inference_ms": round((time.perf_counter() - started) * 1000.0, 2),
        }

    vec = features_dict_to_vector(feat_dict)
    anomalous, score = iso.score_feature_vector(vec)
    duration_ms = round((time.perf_counter() - started) * 1000.0, 2)
    iso.info.record_execution(duration_ms)
    return {
        "model_id": "isolation_forest",
        "version": iso.info.version,
        "ready": True,
        "anomalous": anomalous,
        "score": score,
        "threshold": round(iso._decision_threshold, 4),
        "reason": (
            f"IsolationForest flagged anomaly (score={score:.3f} <= {iso._decision_threshold:.3f})"
            if anomalous
            else f"Within healthy distribution (score={score:.3f} > {iso._decision_threshold:.3f})"
        ),
        "inference_ms": duration_ms,
    }


def _run_classify(
    state: CloudMLState,
    feat_dict: Optional[dict[str, float]],
    incident: Optional[Incident],
) -> dict[str, Any]:
    rf = state.random_forest
    if rf is None or not rf.info.ready:
        raise HTTPException(status_code=503, detail="Random Forest RCA model is not ready")

    started = time.perf_counter()
    if feat_dict is None:
        return {
            "model_id": "random_forest_rca",
            "version": rf.info.version,
            "ready": True,
            "accepted": False,
            "abstained": True,
            "predicted_class": None,
            "confidence": None,
            "runbook": None,
            "reason": "Abstained: insufficient 30s window samples for RandomForest classification",
            "inference_ms": round((time.perf_counter() - started) * 1000.0, 2),
        }

    out = rf.classify_window(feat_dict, incident=incident)
    duration_ms = round((time.perf_counter() - started) * 1000.0, 2)
    rf.info.record_execution(duration_ms)
    return {
        "model_id": "random_forest_rca",
        "version": rf.info.version,
        "ready": bool(out.get("ready")),
        "accepted": bool(out.get("accepted")),
        "abstained": bool(out.get("abstained", True)),
        "predicted_class": out.get("predicted_class"),
        "confidence": out.get("confidence"),
        "runbook": out.get("runbook"),
        "reason": out.get("reason"),
        "inference_ms": duration_ms,
    }


@asynccontextmanager
async def _lifespan(_: FastAPI):
    _state.load_models()
    yield


app = FastAPI(
    title="SentinelLoop Cloud ML Inference Service",
    version="1.0.0",
    description="Memory-efficient standalone inference API for SentinelLoop Isolation Forest & Random Forest RCA models.",
    lifespan=_lifespan,
)


@app.get("/health")
async def health() -> JSONResponse:
    state = get_cloud_state()
    if_ready = bool(state.isolation_forest and state.isolation_forest.info.ready)
    rf_ready = bool(state.random_forest and state.random_forest.info.ready)
    ok = if_ready and rf_ready
    return JSONResponse(
        status_code=200 if ok else 503,
        content={
            "status": "ok" if ok else "degraded",
            "service": "sentinelloop-cloud-ml",
            "preprocessing_version": PREPROCESSING_VERSION,
            "feature_count": len(FEATURE_NAMES),
            "models": {
                "isolation_forest": if_ready,
                "random_forest_rca": rf_ready,
            },
        },
    )


@app.get("/models", dependencies=[Depends(_require_cloud_auth)])
async def list_models() -> dict[str, Any]:
    state = get_cloud_state()
    assert state.isolation_forest is not None and state.random_forest is not None
    return {
        "service": "sentinelloop-cloud-ml",
        "feature_names": list(FEATURE_NAMES),
        "models": [
            state.isolation_forest.info.to_dict(),
            state.random_forest.info.to_dict(),
        ],
    }


@app.post("/v1/infer/anomaly", dependencies=[Depends(_require_cloud_auth)])
async def infer_anomaly(req: InferenceRequest) -> dict[str, Any]:
    state = get_cloud_state()
    feat_dict = _extract_feature_dict(req)
    return _run_anomaly(state, feat_dict)


@app.post("/v1/infer/classify", dependencies=[Depends(_require_cloud_auth)])
async def infer_classify(req: InferenceRequest) -> dict[str, Any]:
    state = get_cloud_state()
    feat_dict = _extract_feature_dict(req)
    return _run_classify(state, feat_dict, req.incident)


@app.post("/v1/infer/diagnose", dependencies=[Depends(_require_cloud_auth)])
async def infer_diagnose(req: InferenceRequest) -> dict[str, Any]:
    state = get_cloud_state()
    feat_dict = _extract_feature_dict(req)
    anomaly = _run_anomaly(state, feat_dict)
    classification = (
        _run_classify(state, feat_dict, req.incident)
        if anomaly["anomalous"] or req.force_classify
        else None
    )
    return {
        "anomaly": anomaly,
        "classification": classification,
    }


if __name__ == "__main__":
    import uvicorn

    port = int(os.getenv("PORT", "10000"))
    uvicorn.run(
        "backend.cloud_ml_app:app",
        host="0.0.0.0",
        port=port,
        workers=1,
        log_level=os.getenv("LOG_LEVEL", "info"),
    )
