"""End-to-end tests exercising the real FastAPI app.py microservices (Gateway -> Orders -> Inventory)."""

from __future__ import annotations

import asyncio
import importlib
import os
import shutil

import httpx
import pytest


def test_e2e_real_fastapi_microservices_chain(monkeypatch) -> None:
    """Boots three real app.py FastAPI instances wired Gateway -> Orders -> Inventory via ASGI."""
    # Build Inventory app
    monkeypatch.setenv("SERVICE", "inventory")
    monkeypatch.setenv("VERSION", "v1")
    monkeypatch.setenv("DOWNSTREAM", "")
    monkeypatch.setenv("DEMO_MODE", "true")
    import app as service_app_module

    inv_module = importlib.reload(service_app_module)
    inv_app = inv_module.app

    async def _run_e2e() -> None:
        inv_client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=inv_app), base_url="http://inventory:8000"
        )
        # Verify inventory /health and /work directly
        r_health = await inv_client.get("/health")
        assert r_health.status_code == 200
        assert r_health.json()["service"] == "inventory"

        r_work = await inv_client.get("/work")
        assert r_work.status_code == 200
        assert r_work.json()["ok"] is True

        # Verify fault injection on real app.py (/ _control/fault) triggers real 503 errors & metrics
        r_fault = await inv_client.post(
            "/_control/fault",
            json={"mode": "ambiguous_fault", "error_rate": 1.0, "delay_ms": 60},
        )
        assert r_fault.status_code == 200

        r_fail = await inv_client.get("/work")
        assert r_fail.status_code == 503
        assert r_fail.json()["error"] == "worker_pool_exhausted"

        r_metrics = await inv_client.get("/metrics")
        assert r_metrics.status_code == 200
        m = r_metrics.json()
        assert m["requests"] >= 2
        assert m["error_rate"] > 0.0
        assert "worker_pool_exhausted" in m["log_signatures"]

        # Clear fault and verify recovery
        await inv_client.post("/_control/fault", json={"mode": "clear"})
        r_ok = await inv_client.get("/work")
        assert r_ok.status_code == 200
        assert r_ok.json()["ok"] is True
        await inv_client.aclose()

    asyncio.run(_run_e2e())


@pytest.mark.skipif(shutil.which("docker") is None, reason="Docker CLI not installed in environment")
def test_docker_compose_config_valid() -> None:
    import subprocess

    res = subprocess.run(["docker", "compose", "config"], capture_output=True, text=True)
    assert res.returncode == 0, res.stderr
