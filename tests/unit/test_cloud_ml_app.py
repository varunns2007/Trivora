"""Unit tests for the standalone lightweight Cloud ML inference service."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient

from backend.cloud_ml_app import app
from backend.schemas import Telemetry


def _make_telemetry_window(cpu_pct: float = 92.0, p95_ms: float = 25.0) -> list[dict]:
    now = datetime.now(timezone.utc)
    samples = []
    for i in range(6):
        ts = (now - timedelta(seconds=(5 - i) * 2)).replace(microsecond=0).isoformat().replace("+00:00", "Z")
        t = Telemetry(
            timestamp=ts,
            service="orders",
            version="v1",
            config_revision="demo-1",
            depends_on=["inventory"],
            health="up",
            window_seconds=30,
            requests=30,
            rps=1.0,
            p95_ms=p95_ms,
            error_rate=0.0,
            cpu_pct=cpu_pct,
            memory_mb=62.0,
            log_signatures=[],
        )
        samples.append(t.model_dump(mode="json"))
    return samples


def test_cloud_ml_health_and_auth_boundaries(monkeypatch) -> None:
    monkeypatch.delenv("CLOUD_API_TOKEN", raising=False)
    with TestClient(app) as client:
        health = client.get("/health")
        assert health.status_code == 200
        body = health.json()
        assert body["status"] == "ok"
        assert body["models"] == {"isolation_forest": True, "random_forest_rca": True}

        # Fail closed if CLOUD_API_TOKEN is missing on server
        r_unconfigured = client.get("/models")
        assert r_unconfigured.status_code == 503

        monkeypatch.setenv("CLOUD_API_TOKEN", "test-render-secret-token")
        assert client.get("/models").status_code == 401
        assert client.post("/v1/infer/anomaly", json={"samples": _make_telemetry_window()}).status_code == 401
        assert client.get("/models", headers={"x-cloud-token": "wrong"}).status_code == 401

        ok_models = client.get("/models", headers={"Authorization": "Bearer test-render-secret-token"})
        assert ok_models.status_code == 200
        ids = {m["model_id"] for m in ok_models.json()["models"]}
        assert ids == {"isolation_forest", "random_forest_rca"}


def test_cloud_ml_anomaly_classify_and_diagnose(monkeypatch) -> None:
    monkeypatch.setenv("CLOUD_API_TOKEN", "test-render-secret-token")
    headers = {"x-cloud-token": "test-render-secret-token"}

    features_cpu = {
        "cpu_mean": 94.0,
        "cpu_max": 98.0,
        "cpu_std": 2.5,
        "cpu_delta": 82.0,
        "cpu_ratio": 12.0,
        "cpu_zscore": 18.0,
        "mem_mean_mb": 64.0,
        "mem_max_mb": 65.0,
        "mem_std_mb": 0.4,
        "mem_slope_mb_per_s": 0.0,
        "mem_ratio": 1.0,
        "mem_zscore": 0.1,
        "latency_mean_ms": 30.0,
        "latency_max_ms": 42.0,
        "latency_std_ms": 4.0,
        "latency_delta_ms": 5.0,
        "latency_ratio": 1.1,
        "latency_zscore": 0.3,
        "rps_mean": 1.2,
        "rps_ratio": 1.0,
        "rps_delta": 0.0,
        "error_rate_mean": 0.0,
        "has_error_rate": 1.0,
        "cpu_to_mem_ratio": 12.0,
        "lat_to_rps_ratio": 1.1,
    }

    with TestClient(app) as client:
        anom = client.post(
            "/v1/infer/anomaly",
            headers=headers,
            json={"features": features_cpu},
        )
        assert anom.status_code == 200
        a_json = anom.json()
        assert a_json["ready"] is True
        assert isinstance(a_json["anomalous"], bool)
        assert a_json["score"] is not None

        clf = client.post(
            "/v1/infer/classify",
            headers=headers,
            json={"features": features_cpu},
        )
        assert clf.status_code == 200
        c_json = clf.json()
        assert c_json["ready"] is True
        assert c_json["predicted_class"] is not None

        diag = client.post(
            "/v1/infer/diagnose",
            headers=headers,
            json={
                "samples": _make_telemetry_window(cpu_pct=93.0),
                "baseline": {"cpu_median": 2.0, "cpu_mad": 0.5, "mem_median_mb": 60.0, "latency_median_ms": 20.0, "rps_median": 1.0, "sample_count": 10},
                "force_classify": True,
            },
        )
        assert diag.status_code == 200
        d_json = diag.json()
        assert "anomaly" in d_json and "classification" in d_json
        assert d_json["anomaly"]["score"] is not None
        assert d_json["classification"]["ready"] is True


def test_cloud_ml_client_remote_and_local_fallback(monkeypatch) -> None:
    import httpx
    from backend.intelligence.cloud_client import CloudMLClient
    from backend.intelligence.specialists.isolation_forest import (
        DEFAULT_IF_MODEL_PATH,
        IsolationForestSpecialist,
    )
    from backend.intelligence.specialists.random_forest_rca import (
        DEFAULT_RF_MODEL_PATH,
        RandomForestRCASpecialist,
    )

    monkeypatch.setenv("CLOUD_API_TOKEN", "test-render-secret-token")
    call_counter = {"n": 0, "fail": False}

    def _handler(request: httpx.Request) -> httpx.Response:
        call_counter["n"] += 1
        if call_counter["fail"]:
            return httpx.Response(503, json={"detail": "cold start"}, request=request)
        with TestClient(app) as tc:
            if request.url.path == "/health":
                r = tc.get("/health")
                return httpx.Response(r.status_code, json=r.json(), request=request)
            r = tc.post(
                request.url.path,
                content=request.content,
                headers={"Authorization": request.headers.get("Authorization", "")},
            )
            return httpx.Response(r.status_code, json=r.json(), request=request)

    client = CloudMLClient(
        cloud_url="https://mock-render.local",
        cloud_token="test-render-secret-token",
        cooldown_seconds=10.0,
        transport=httpx.MockTransport(_handler),
    )
    health = client.probe_health()
    assert health["connected"] is True

    iso = IsolationForestSpecialist(model_path=DEFAULT_IF_MODEL_PATH, cloud_client=client)
    rf = RandomForestRCASpecialist(model_path=DEFAULT_RF_MODEL_PATH, cloud_client=client)

    raw_samples = _make_telemetry_window(cpu_pct=94.0)
    from backend.schemas import Telemetry as TelModel
    telemetry_objs = [TelModel.model_validate(s) for s in raw_samples]

    res1 = iso.analyze(telemetry_objs[-1], history=telemetry_objs)
    assert res1["ready"] is True
    assert client.snapshot()["inference_source"] == "cloud_render"
    assert client.snapshot()["request_count"] == 1
    assert client.snapshot()["fallback_count"] == 0

    # Now simulate Render unavailability / cold start -> automatic local fallback
    call_counter["fail"] = True
    res2 = iso.analyze(telemetry_objs[-1], history=telemetry_objs)
    assert res2["ready"] is True
    assert res2["score"] is not None
    snap = client.snapshot()
    assert snap["inference_source"] == "local_fallback"
    assert snap["fallback_count"] >= 1

    rf_res = rf.analyze(None, history=telemetry_objs)  # type: ignore[arg-type]
    assert rf_res["ready"] is True
    assert client.snapshot()["fallback_count"] >= 2
    client.close()
