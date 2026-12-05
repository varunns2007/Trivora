"""Restricted infrastructure adapter (Developer 1).

Only this module interacts with the Docker SDK or target service control endpoints.
Never exposes Docker socket access to the dashboard or LLM.
"""

from __future__ import annotations

import asyncio
import os
import threading
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Optional

import httpx

from backend.schemas import ALLOWED_SERVICES, ActionType, SCHEMA_VERSION, utc_now_iso

ALLOWED_IMAGE_TAGS: dict[str, dict[str, str]] = {
    "gateway": {"v1": "sentinelloop-gateway:v1"},
    "orders": {"v1": "sentinelloop-orders:v1", "v2": "sentinelloop-orders:v2"},
    "inventory": {"v1": "sentinelloop-inventory:v1"},
}

SERVICE_DEPENDENCY_DEFAULTS: dict[str, list[str]] = {
    "gateway": ["orders"],
    "orders": ["inventory"],
    "inventory": [],
}

CONTAINER_NAME_MAP: dict[str, str] = {
    "gateway": "sentinelloop-gateway",
    "orders": "sentinelloop-orders",
    "inventory": "sentinelloop-inventory",
}


def recreate_service_container(
    client: Any,
    service: str,
    target_image: str,
    target_version: str,
) -> Any:
    """Recreate an owned service container from target_image preserving network aliases, env, labels, and ports."""
    container_name = CONTAINER_NAME_MAP[service]
    client.images.get(target_image)
    container = client.containers.get(container_name)
    attrs = container.attrs
    host_cfg = attrs.get("HostConfig", {})
    cfg = attrs.get("Config", {})
    net_settings = attrs.get("NetworkSettings", {}).get("Networks", {})

    env_list = list(cfg.get("Env") or [])
    new_env = [e for e in env_list if not e.startswith("VERSION=")]
    new_env.append(f"VERSION={target_version}")
    labels = dict(cfg.get("Labels") or {})
    port_bindings = host_cfg.get("PortBindings") or {}

    ports_arg: dict[str, Any] = {}
    for container_port, bindings in port_bindings.items():
        if bindings:
            first = bindings[0]
            host_ip = first.get("HostIp") or "127.0.0.1"
            host_port = first.get("HostPort")
            ports_arg[container_port] = (host_ip, int(host_port))

    primary_net = next(iter(net_settings.keys()), None)
    existing_aliases = list((net_settings.get(primary_net, {}) or {}).get("Aliases") or []) if primary_net else []
    aliases = list(dict.fromkeys([service, *existing_aliases]))

    container.stop(timeout=5)
    container.remove()

    if primary_net and primary_net != "bridge":
        created = client.containers.create(
            image=target_image,
            name=container_name,
            detach=True,
            environment=new_env,
            labels=labels,
            ports=ports_arg or None,
        )
        # Disconnect default bridge and connect to Compose network with service DNS alias
        try:
            client.networks.get("bridge").disconnect(created)
        except Exception:
            pass
        client.networks.get(primary_net).connect(created, aliases=aliases)
        created.start()
        return created

    return client.containers.run(
        image=target_image,
        name=container_name,
        detach=True,
        environment=new_env,
        labels=labels,
        ports=ports_arg or None,
        network=primary_net,
    )


@dataclass
class _CachedServiceMeta:
    version: str = "v1"
    config_revision: str = "demo-1"
    depends_on: list[str] = field(default_factory=list)


class InfraAdapter:
    """Collects live service telemetry and executes allowlisted, idempotent actions."""

    def __init__(
        self,
        service_urls: Optional[dict[str, str]] = None,
        infra_mode: Optional[str] = None,
        local_executor: Optional[Callable[[dict[str, Any]], Awaitable[dict[str, Any]]]] = None,
        http_client: Optional[httpx.AsyncClient] = None,
    ) -> None:
        self.service_urls: dict[str, str] = service_urls or {
            "gateway": os.getenv("GATEWAY_URL", "http://gateway:8000").rstrip("/"),
            "orders": os.getenv("ORDERS_URL", "http://orders:8000").rstrip("/"),
            "inventory": os.getenv("INVENTORY_URL", "http://inventory:8000").rstrip("/"),
        }
        self.infra_mode = (infra_mode or os.getenv("INFRA_MODE", "docker")).strip().lower()
        self.control_token = os.getenv("APPROVAL_TOKEN", "").strip()
        self._local_executor = local_executor
        self._http_client = http_client

        self._lock = threading.Lock()
        self._attempt_results: dict[str, dict[str, Any]] = {}
        self._last_meta: dict[str, _CachedServiceMeta] = {
            svc: _CachedServiceMeta(
                version="v1",
                config_revision="demo-1",
                depends_on=list(SERVICE_DEPENDENCY_DEFAULTS[svc]),
            )
            for svc in ALLOWED_SERVICES
        }
        self._docker_client: Any = None

    def _get_docker_client(self) -> Any:
        if self._docker_client is not None:
            return self._docker_client
        try:
            import docker

            self._docker_client = docker.from_env()
            return self._docker_client
        except Exception:
            return None

    def _read_docker_stats(self, service: str) -> tuple[Optional[float], Optional[float]]:
        if self.infra_mode != "docker":
            return None, None
        client = self._get_docker_client()
        if client is None:
            return None, None
        try:
            container = client.containers.get(CONTAINER_NAME_MAP[service])
            if container.status != "running":
                return None, None
            stats = container.stats(stream=False)
            cpu_stats = stats.get("cpu_stats", {})
            precpu_stats = stats.get("precpu_stats", {})
            cpu_delta = (
                cpu_stats.get("cpu_usage", {}).get("total_usage", 0)
                - precpu_stats.get("cpu_usage", {}).get("total_usage", 0)
            )
            system_delta = cpu_stats.get("system_cpu_usage", 0) - precpu_stats.get(
                "system_cpu_usage", 0
            )
            online_cpus = cpu_stats.get("online_cpus") or len(
                cpu_stats.get("cpu_usage", {}).get("percpu_usage") or [1]
            )
            cpu_pct: Optional[float] = None
            if system_delta > 0 and cpu_delta >= 0:
                cpu_pct = round((cpu_delta / system_delta) * online_cpus * 100.0, 2)

            mem_usage = stats.get("memory_stats", {}).get("usage")
            mem_mb: Optional[float] = None
            if isinstance(mem_usage, (int, float)) and mem_usage > 0:
                mem_mb = round(float(mem_usage) / (1024.0 * 1024.0), 2)
            return cpu_pct, mem_mb
        except Exception:
            return None, None

    async def collect(self, service: str) -> dict[str, Any]:
        """Collect raw telemetry dict from a single owned service."""
        if service not in ALLOWED_SERVICES:
            raise ValueError(f"Service '{service}' is not in allowlist {ALLOWED_SERVICES}")

        base_url = self.service_urls[service]
        now_iso = utc_now_iso()
        own_client = self._http_client is None
        client = self._http_client or httpx.AsyncClient(timeout=1.5)

        try:
            health_resp = await client.get(f"{base_url}/health")
            if health_resp.status_code != 200:
                raise httpx.HTTPError(f"Health HTTP {health_resp.status_code}")
            health_data = health_resp.json()

            metrics_resp = await client.get(f"{base_url}/metrics")
            if metrics_resp.status_code != 200:
                raise httpx.HTTPError(f"Metrics HTTP {metrics_resp.status_code}")
            metrics_data = metrics_resp.json()

            version = str(metrics_data.get("version") or health_data.get("version") or "v1")
            config_rev = str(
                metrics_data.get("config_revision")
                or health_data.get("config_revision")
                or "demo-1"
            )
            deps = metrics_data.get("depends_on") or health_data.get("depends_on")
            if deps is None:
                deps = list(SERVICE_DEPENDENCY_DEFAULTS[service])

            with self._lock:
                self._last_meta[service] = _CachedServiceMeta(
                    version=version,
                    config_revision=config_rev,
                    depends_on=list(deps),
                )

            cpu_pct, mem_mb = await asyncio.to_thread(self._read_docker_stats, service)
            if cpu_pct is None:
                cpu_pct = metrics_data.get("cpu_pct")
            if mem_mb is None:
                mem_mb = metrics_data.get("memory_mb")

            return {
                "schema_version": SCHEMA_VERSION,
                "timestamp": now_iso,
                "service": service,
                "version": version,
                "config_revision": config_rev,
                "depends_on": list(deps),
                "health": "up",
                "window_seconds": int(metrics_data.get("window_seconds", 30)),
                "requests": int(metrics_data.get("requests", 0)),
                "rps": metrics_data.get("rps"),
                "p95_ms": metrics_data.get("p95_ms"),
                "error_rate": metrics_data.get("error_rate"),
                "cpu_pct": cpu_pct,
                "memory_mb": mem_mb,
                "log_signatures": list(metrics_data.get("log_signatures") or []),
                "stale_metadata": False,
            }
        except Exception:
            with self._lock:
                meta = self._last_meta[service]
            return {
                "schema_version": SCHEMA_VERSION,
                "timestamp": now_iso,
                "service": service,
                "version": meta.version,
                "config_revision": meta.config_revision,
                "depends_on": list(meta.depends_on),
                "health": "down",
                "window_seconds": 30,
                "requests": 0,
                "rps": None,
                "p95_ms": None,
                "error_rate": None,
                "cpu_pct": None,
                "memory_mb": None,
                "log_signatures": ["health_probe_failed"],
                "stale_metadata": True,
            }
        finally:
            if own_client:
                await client.aclose()

    async def probe_work(self, path: str = "/work") -> tuple[bool, float, Optional[str]]:
        """Send a single live application probe to Gateway /work."""
        gateway_url = self.service_urls["gateway"]
        own_client = self._http_client is None
        client = self._http_client or httpx.AsyncClient(timeout=3.0)
        import time

        started = time.perf_counter()
        try:
            resp = await client.get(f"{gateway_url}{path}")
            elapsed_ms = round((time.perf_counter() - started) * 1000.0, 2)
            if 200 <= resp.status_code < 300:
                return True, elapsed_ms, None
            err = None
            try:
                err = resp.json().get("error")
            except Exception:
                err = f"http_{resp.status_code}"
            return False, elapsed_ms, err
        except Exception as exc:
            elapsed_ms = round((time.perf_counter() - started) * 1000.0, 2)
            return False, elapsed_ms, str(exc)
        finally:
            if own_client:
                await client.aclose()

    async def execute(self, action: dict[str, Any], attempt_id: str) -> dict[str, Any]:
        """Execute an allowlisted infrastructure action idempotently by attempt_id."""
        with self._lock:
            if attempt_id in self._attempt_results:
                return dict(self._attempt_results[attempt_id])

        service = action.get("service")
        action_type = action.get("type")
        target_version = action.get("target_version")

        if service not in ALLOWED_SERVICES:
            result = {"ok": False, "detail": f"Service '{service}' is not allowlisted"}
            with self._lock:
                self._attempt_results[attempt_id] = result
            return result

        if action_type not in {a.value for a in ActionType}:
            result = {"ok": False, "detail": f"Action '{action_type}' is not allowlisted"}
            with self._lock:
                self._attempt_results[attempt_id] = result
            return result

        if action_type == ActionType.SCALE.value:
            result = {"ok": False, "detail": "Scale action is disabled in P0"}
            with self._lock:
                self._attempt_results[attempt_id] = result
            return result

        if action_type == ActionType.ROLLBACK.value:
            allowed_tags = ALLOWED_IMAGE_TAGS.get(service, {})
            if target_version not in allowed_tags:
                result = {
                    "ok": False,
                    "detail": f"Target version '{target_version}' not in approved tags for {service}",
                }
                with self._lock:
                    self._attempt_results[attempt_id] = result
                return result

        if self._local_executor is not None:
            result = await self._local_executor(action)
        elif self.infra_mode == "docker":
            result = await asyncio.to_thread(self._execute_docker, service, action_type, target_version)
        else:
            result = await self._execute_http_control(service, action_type, target_version)

        with self._lock:
            self._attempt_results[attempt_id] = result
        return dict(result)

    def _execute_docker(
        self, service: str, action_type: str, target_version: Optional[str]
    ) -> dict[str, Any]:
        client = self._get_docker_client()
        if client is None:
            return {"ok": False, "detail": "Docker daemon unavailable from adapter"}

        container_name = CONTAINER_NAME_MAP[service]
        try:
            container = client.containers.get(container_name)
        except Exception as exc:
            return {"ok": False, "detail": f"Container {container_name} not found: {exc}"}

        try:
            if action_type == ActionType.RESTART.value:
                container.reload()
                if container.status != "running":
                    container.start()
                    return {"ok": True, "detail": f"Started stopped container {container_name}"}
                container.restart(timeout=10)
                return {"ok": True, "detail": f"Restarted container {container_name}"}

            if action_type == ActionType.ROLLBACK.value:
                assert target_version is not None
                target_image = ALLOWED_IMAGE_TAGS[service][target_version]
                created = recreate_service_container(
                    client, service, target_image, target_version
                )
                return {
                    "ok": True,
                    "detail": f"Rolled back {container_name} to {target_image} (id={created.short_id})",
                }

            return {"ok": False, "detail": f"Unsupported action {action_type}"}
        except Exception as exc:
            return {"ok": False, "detail": f"Docker execution failed: {exc}"}

    async def _execute_http_control(
        self, service: str, action_type: str, target_version: Optional[str]
    ) -> dict[str, Any]:
        """Fallback HTTP control adapter for local non-Docker service testing."""
        base_url = self.service_urls[service]
        headers = {"x-control-token": self.control_token} if self.control_token else {}
        own_client = self._http_client is None
        client = self._http_client or httpx.AsyncClient(timeout=3.0)
        try:
            if action_type == ActionType.RESTART.value:
                resp = await client.post(
                    f"{base_url}/_control/fault",
                    json={"mode": "clear"},
                    headers=headers,
                )
                if resp.status_code == 200:
                    return {"ok": True, "detail": f"Cleared transient state on {service} via HTTP control"}
                return {"ok": False, "detail": f"HTTP control returned {resp.status_code}"}
            return {
                "ok": False,
                "detail": f"Action {action_type} ({target_version}) requires Docker mode or local simulator handler",
            }
        except Exception as exc:
            return {"ok": False, "detail": f"HTTP control error: {exc}"}
        finally:
            if own_client:
                await client.aclose()
