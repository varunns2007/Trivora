"""Continuous application load generator sending traffic through Gateway /work."""

from __future__ import annotations

import asyncio
import os
import threading
import time
from collections import deque
from dataclasses import dataclass
from typing import Optional

import httpx


@dataclass
class TrafficResult:
    timestamp: float
    ok: bool
    latency_ms: float
    status_code: int
    error: Optional[str] = None


class LoadGenerator:
    """Generates continuous requests against Gateway /work at a configurable RPS."""

    def __init__(
        self,
        gateway_url: Optional[str] = None,
        rps: float = 2.0,
        http_client: Optional[httpx.AsyncClient] = None,
    ) -> None:
        self.gateway_url = (gateway_url or os.getenv("GATEWAY_URL", "http://gateway:8000")).rstrip("/")
        self.rps = max(0.2, float(rps))
        self._http_client = http_client
        self._lock = threading.Lock()
        self._recent: deque[TrafficResult] = deque(maxlen=500)
        self._running = False
        self._task: Optional[asyncio.Task[None]] = None

    def start(self) -> None:
        if self._running:
            return
        self._running = True
        self._task = asyncio.create_task(self._loop(), name="sentinelloop-load-generator")

    async def stop(self) -> None:
        self._running = False
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None

    async def _loop(self) -> None:
        interval = 1.0 / self.rps
        own_client = self._http_client is None
        client = self._http_client or httpx.AsyncClient(timeout=3.0)
        try:
            while self._running:
                started = time.perf_counter()
                await self.send_once(client)
                elapsed = time.perf_counter() - started
                await asyncio.sleep(max(0.05, interval - elapsed))
        finally:
            if own_client:
                await client.aclose()

    async def send_once(self, client: Optional[httpx.AsyncClient] = None) -> TrafficResult:
        own_client = client is None and self._http_client is None
        active_client = client or self._http_client or httpx.AsyncClient(timeout=3.0)
        started = time.perf_counter()
        try:
            resp = await active_client.get(f"{self.gateway_url}/work")
            latency_ms = round((time.perf_counter() - started) * 1000.0, 2)
            ok = 200 <= resp.status_code < 300
            err = None if ok else f"http_{resp.status_code}"
            res = TrafficResult(
                timestamp=time.time(),
                ok=ok,
                latency_ms=latency_ms,
                status_code=resp.status_code,
                error=err,
            )
        except Exception as exc:
            latency_ms = round((time.perf_counter() - started) * 1000.0, 2)
            res = TrafficResult(
                timestamp=time.time(),
                ok=False,
                latency_ms=latency_ms,
                status_code=0,
                error=str(exc),
            )
        finally:
            if own_client:
                await active_client.aclose()

        with self._lock:
            self._recent.append(res)
        return res

    def recent_since(self, since_ts: float) -> list[TrafficResult]:
        with self._lock:
            return [r for r in self._recent if r.timestamp >= since_ts]
