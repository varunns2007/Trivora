"""Controlled fault injection restricted to owned demo services."""

from __future__ import annotations

import asyncio
import os
from typing import Any, Callable, Awaitable, Optional

import httpx

from backend.schemas import ALLOWED_SERVICES, FaultInjectionRequest, FaultInjectionResponse
from infra.adapter import ALLOWED_IMAGE_TAGS, CONTAINER_NAME_MAP


class FaultInjector:
    """Executes authorized demo fault scenarios against owned services only."""

    def __init__(
        self,
        service_urls: Optional[dict[str, str]] = None,
        infra_mode: Optional[str] = None,
        local_fault_handler: Optional[
            Callable[[FaultInjectionRequest], Awaitable[FaultInjectionResponse]]
        ] = None,
    ) -> None:
        self.service_urls = service_urls or {
            "gateway": os.getenv("GATEWAY_URL", "http://gateway:8000").rstrip("/"),
            "orders": os.getenv("ORDERS_URL", "http://orders:8000").rstrip("/"),
            "inventory": os.getenv("INVENTORY_URL", "http://inventory:8000").rstrip("/"),
        }
        self.infra_mode = (infra_mode or os.getenv("INFRA_MODE", "docker")).strip().lower()
        self.control_token = os.getenv("APPROVAL_TOKEN", "").strip()
        self._local_fault_handler = local_fault_handler

    async def inject(self, req: FaultInjectionRequest) -> FaultInjectionResponse:
        if req.service not in ALLOWED_SERVICES:
            raise ValueError(f"Service '{req.service}' is not owned by demo infrastructure")

        if self._local_fault_handler is not None:
            return await self._local_fault_handler(req)

        if req.mode == "outage":
            if self.infra_mode == "docker":
                ok, detail = await asyncio.to_thread(self._docker_stop, req.service)
                return FaultInjectionResponse(ok=ok, service=req.service, mode=req.mode, detail=detail)
            return FaultInjectionResponse(
                ok=False,
                service=req.service,
                mode=req.mode,
                detail="Container stop outage requires INFRA_MODE=docker",
            )

        if req.mode == "bad_deploy_v2":
            if req.service != "orders":
                return FaultInjectionResponse(
                    ok=False,
                    service=req.service,
                    mode=req.mode,
                    detail="bad_deploy_v2 is defined only for orders",
                )
            if self.infra_mode == "docker":
                ok, detail = await asyncio.to_thread(self._docker_deploy_version, "orders", "v2")
                return FaultInjectionResponse(ok=ok, service=req.service, mode=req.mode, detail=detail)
            return FaultInjectionResponse(
                ok=False,
                service=req.service,
                mode=req.mode,
                detail="Image deployment requires INFRA_MODE=docker",
            )

        if req.mode == "clear" and req.service == "orders" and self.infra_mode == "docker":
            # Ensure orders is running and on v1 before clearing in-memory flags
            await asyncio.to_thread(self._docker_ensure_v1, "orders")

        if req.mode == "clear" and self.infra_mode == "docker":
            await asyncio.to_thread(self._docker_ensure_running, req.service)

        # Transient fault flags via service /_control/fault
        url = f"{self.service_urls[req.service]}/_control/fault"
        headers = {"x-control-token": self.control_token} if self.control_token else {}
        payload: dict[str, Any] = {
            "mode": req.mode,
            "delay_ms": req.delay_ms or 800,
            "error_rate": req.error_rate if req.error_rate is not None else 0.35,
            "log_signature": req.log_signature,
        }
        async with httpx.AsyncClient(timeout=3.0) as client:
            resp = await client.post(url, json=payload, headers=headers)
        if resp.status_code == 200:
            return FaultInjectionResponse(
                ok=True,
                service=req.service,
                mode=req.mode,
                detail=f"Applied {req.mode} on {req.service}",
            )
        return FaultInjectionResponse(
            ok=False,
            service=req.service,
            mode=req.mode,
            detail=f"Control endpoint returned {resp.status_code}: {resp.text}",
        )

    def _docker_stop(self, service: str) -> tuple[bool, str]:
        try:
            import docker

            client = docker.from_env()
            container = client.containers.get(CONTAINER_NAME_MAP[service])
            container.stop(timeout=5)
            return True, f"Stopped container {CONTAINER_NAME_MAP[service]}"
        except Exception as exc:
            return False, f"Failed to stop {service}: {exc}"

    def _docker_ensure_running(self, service: str) -> None:
        try:
            import docker

            client = docker.from_env()
            container = client.containers.get(CONTAINER_NAME_MAP[service])
            container.reload()
            if container.status != "running":
                container.start()
        except Exception:
            pass

    def _docker_ensure_v1(self, service: str) -> None:
        try:
            import docker

            client = docker.from_env()
            container = client.containers.get(CONTAINER_NAME_MAP[service])
            env = container.attrs.get("Config", {}).get("Env") or []
            if "VERSION=v2" in env:
                self._docker_deploy_version(service, "v1")
        except Exception:
            pass

    def _docker_deploy_version(self, service: str, version: str) -> tuple[bool, str]:
        try:
            import docker

            client = docker.from_env()
            container_name = CONTAINER_NAME_MAP[service]
            target_image = ALLOWED_IMAGE_TAGS[service][version]
            client.images.get(target_image)
            container = client.containers.get(container_name)
            attrs = container.attrs
            cfg = attrs.get("Config", {})
            host_cfg = attrs.get("HostConfig", {})
            net_settings = attrs.get("NetworkSettings", {}).get("Networks", {})
            new_env = [e for e in (cfg.get("Env") or []) if not e.startswith("VERSION=")]
            new_env.append(f"VERSION={version}")
            primary_net = next(iter(net_settings.keys()), None)
            container.stop(timeout=5)
            container.remove()
            client.containers.run(
                image=target_image,
                name=container_name,
                detach=True,
                environment=new_env,
                labels=dict(cfg.get("Labels") or {}),
                ports=None,
                network=primary_net,
            )
            return True, f"Deployed {target_image} for {service}"
        except Exception as exc:
            return False, f"Deploy {service}:{version} failed: {exc}"
