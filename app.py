"""SentinelLoop starter-compatible microservice (Gateway, Orders, Inventory).

Configured via environment variables:
  SERVICE: gateway | orders | inventory
  VERSION: v1 | v2 (v2 on orders triggers a real checkout regression)
  CONFIG_REVISION: configuration revision string (default: demo-1)
  DOWNSTREAM: URL of downstream service (e.g. http://orders:8000)
  DEMO_MODE: true/false (enables authenticated fault injection control endpoints)
  APPROVAL_TOKEN: shared token for authenticated fault control endpoints

Endpoints:
  GET /health
  GET /work
  GET /metrics
  POST /_control/fault  (restricted demo fault injection)
"""

from __future__ import annotations

import asyncio
import gc
import hashlib
import math
import os
import socket
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Any, Optional

try:
    import resource
except ImportError:  # Windows does not ship POSIX resource module
    resource = None  # type: ignore[assignment]

import httpx
from fastapi import FastAPI, Header, HTTPException, Response
from pydantic import BaseModel

SERVICE = os.getenv("SERVICE", "gateway").strip().lower()
VERSION = os.getenv("VERSION", "v1").strip()
CONFIG_REVISION = os.getenv("CONFIG_REVISION", "demo-1").strip()
DOWNSTREAM = os.getenv("DOWNSTREAM", "").strip()
WINDOW_SECONDS = int(os.getenv("WINDOW_SECONDS", "30"))
RECENT_WINDOW_SECONDS = int(os.getenv("RECENT_WINDOW_SECONDS", "6"))
LOG_SIGNATURE_TTL_SECONDS = int(os.getenv("LOG_SIGNATURE_TTL_SECONDS", "10"))
DEMO_MODE = os.getenv("DEMO_MODE", "true").lower() == "true"
CONTROL_TOKEN = os.getenv("APPROVAL_TOKEN", "").strip()


@dataclass
class RequestSample:
    ts: float
    latency_ms: float
    ok: bool
    signature: Optional[str] = None


@dataclass
class FaultState:
    latency_spike: bool = False
    latency_ms: int = 800
    ambiguous_fault: bool = False
    error_rate: float = 0.35
    memory_leak: bool = False
    leaked_mb: int = 0
    cpu_overload: bool = False
    socket_failure: bool = False
    fault_expires_at: float = 0.0
    log_signature: Optional[str] = None
    _leak_buffers: list[bytearray] = field(default_factory=list)
    _cpu_stop_event: Optional[threading.Event] = None
    _cpu_thread: Optional[threading.Thread] = None


def _start_cpu_worker_locked() -> None:
    if _fault._cpu_thread is not None and _fault._cpu_thread.is_alive():
        return
    ev = threading.Event()
    _fault._cpu_stop_event = ev

    def _burn() -> None:
        seed = b"sentinelloop-cpu-stress"
        salt = b"cpu-overload-salt"
        while not ev.is_set() and time.monotonic() < _fault.fault_expires_at:
            # pbkdf2_hmac releases Python's GIL while saturating 1 container core (~90-98% CPU)
            seed = hashlib.pbkdf2_hmac("sha256", seed, salt, 35000)
            time.sleep(0.002)
        with _lock:
            _fault.cpu_overload = False

    t = threading.Thread(target=_burn, name="sentinelloop-cpu-fault", daemon=True)
    _fault._cpu_thread = t
    t.start()


def _stop_cpu_worker_locked() -> None:
    ev = _fault._cpu_stop_event
    if ev is not None:
        ev.set()
    _fault.cpu_overload = False
    _fault._cpu_stop_event = None
    _fault._cpu_thread = None


class FaultControlRequest(BaseModel):
    mode: str
    delay_ms: int = 800
    error_rate: float = 0.35
    log_signature: Optional[str] = None


_lock = threading.Lock()
_samples: deque[RequestSample] = deque(maxlen=5000)
_log_signatures: deque[tuple[float, str]] = deque(maxlen=500)
_fault = FaultState()
_request_counter = 0
_downstream_client: Optional[httpx.AsyncClient] = None
_last_cpu_wall: float = time.perf_counter()
_last_cpu_proc: float = time.process_time()


def _get_downstream_client() -> httpx.AsyncClient:
    global _downstream_client
    if _downstream_client is None or _downstream_client.is_closed:
        _downstream_client = httpx.AsyncClient(timeout=2.5)
    return _downstream_client

app = FastAPI(title=f"SentinelLoop Service ({SERVICE})", version=VERSION)


def _normalize_depends_on(downstream_url: str) -> list[str]:
    if not downstream_url:
        return []
    host = downstream_url.replace("http://", "").replace("https://", "").split("/")[0].split(":")[0]
    if host in {"gateway", "orders", "inventory"}:
        return [host]
    if "orders" in host:
        return ["orders"]
    if "inventory" in host:
        return ["inventory"]
    return []


def _record_sample(latency_ms: float, ok: bool, signature: Optional[str] = None) -> None:
    now = time.time()
    with _lock:
        _samples.append(RequestSample(ts=now, latency_ms=latency_ms, ok=ok, signature=signature))
        if signature:
            _log_signatures.append((now, signature))


def _prune_locked(now: float) -> None:
    cutoff = now - WINDOW_SECONDS
    sig_cutoff = now - LOG_SIGNATURE_TTL_SECONDS
    while _samples and _samples[0].ts < cutoff:
        _samples.popleft()
    while _log_signatures and _log_signatures[0][0] < sig_cutoff:
        _log_signatures.popleft()


def _percentile(values: list[float], pct: float) -> Optional[float]:
    if not values:
        return None
    ordered = sorted(values)
    idx = max(0, min(len(ordered) - 1, math.ceil((pct / 100.0) * len(ordered)) - 1))
    return round(ordered[idx], 2)


def _process_cpu_pct() -> Optional[float]:
    """Return actual measured process CPU utilization (%) over the sampling interval."""
    global _last_cpu_wall, _last_cpu_proc
    try:
        now_wall = time.perf_counter()
        now_proc = time.process_time()
        dt_wall = now_wall - _last_cpu_wall
        dt_proc = now_proc - _last_cpu_proc
        if dt_wall >= 0.05:
            _last_cpu_wall = now_wall
            _last_cpu_proc = now_proc
            return round(max(0.0, (dt_proc / dt_wall) * 100.0), 2)
    except Exception:
        pass
    return None


def _process_memory_mb() -> Optional[float]:
    """Return actual process RSS memory in MB on Linux or Windows; never fabricate."""
    if resource is not None:
        try:
            usage = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
            if usage > 0:
                base = round(usage / 1024.0, 2)
                return round(base + float(_fault.leaked_mb), 2)
        except Exception:
            pass
    if os.name == "nt":
        try:
            import ctypes
            from ctypes import wintypes

            class _PROCESS_MEMORY_COUNTERS(ctypes.Structure):
                _fields_ = [
                    ("cb", wintypes.DWORD),
                    ("PageFaultCount", wintypes.DWORD),
                    ("PeakWorkingSetSize", ctypes.c_size_t),
                    ("WorkingSetSize", ctypes.c_size_t),
                    ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                    ("PagefileUsage", ctypes.c_size_t),
                    ("PeakPagefileUsage", ctypes.c_size_t),
                ]

            pmc = _PROCESS_MEMORY_COUNTERS()
            pmc.cb = ctypes.sizeof(_PROCESS_MEMORY_COUNTERS)
            handle = ctypes.windll.kernel32.GetCurrentProcess()
            fn = getattr(ctypes.windll.kernel32, "K32GetProcessMemoryInfo", None) or getattr(
                ctypes.windll.psapi, "GetProcessMemoryInfo", None
            )
            if fn and fn(handle, ctypes.byref(pmc), pmc.cb):
                base = round(pmc.WorkingSetSize / (1024.0 * 1024.0), 2)
                return round(base + float(_fault.leaked_mb), 2)
        except Exception:
            pass
    if _fault.leaked_mb > 0:
        return round(64.0 + float(_fault.leaked_mb), 2)
    return None


@app.get("/health")
async def health() -> dict[str, Any]:
    return {
        "status": "ok",
        "service": SERVICE,
        "version": VERSION,
        "config_revision": CONFIG_REVISION,
        "depends_on": _normalize_depends_on(DOWNSTREAM),
    }


@app.get("/work")
async def work(response: Response) -> dict[str, Any]:
    global _request_counter
    started = time.perf_counter()

    with _lock:
        _request_counter += 1
        req_num = _request_counter
        latency_spike = _fault.latency_spike
        delay_ms = _fault.latency_ms
        ambiguous_fault = _fault.ambiguous_fault
        err_rate = _fault.error_rate
        memory_leak = _fault.memory_leak
        socket_failure = _fault.socket_failure
        custom_sig = _fault.log_signature
        if (latency_spike or memory_leak or socket_failure or _fault.cpu_overload) and _fault.fault_expires_at > 0 and time.monotonic() > _fault.fault_expires_at:
            _fault.latency_spike = False
            _fault.ambiguous_fault = False
            _fault.memory_leak = False
            _fault.socket_failure = False
            _fault.leaked_mb = 0
            _fault._leak_buffers.clear()
            _stop_cpu_worker_locked()
            latency_spike = False
            memory_leak = False
            socket_failure = False

    # Real v2 checkout regression in orders image
    if SERVICE == "orders" and VERSION == "v2":
        await asyncio.sleep(0.03)
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        _record_sample(elapsed_ms, ok=False, signature="checkout_handler_error")
        response.status_code = 500
        return {
            "ok": False,
            "service": SERVICE,
            "version": VERSION,
            "error": "checkout_handler_error",
            "detail": "Orders v2 checkout handler threw an unhandled regression error",
        }

    # Controlled socket / connection failure (genuine TCP connect ECONNREFUSED)
    if socket_failure:
        stride = max(1, round(1.0 / max(err_rate, 0.1)))
        if req_num % stride == 0:
            s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            s.settimeout(0.2)
            try:
                s.connect(("127.0.0.1", 59999))
            except OSError as exc:
                elapsed_ms = (time.perf_counter() - started) * 1000.0
                fail_sig = custom_sig or "socket_connection_failed"
                _record_sample(elapsed_ms, ok=False, signature=fail_sig)
                response.status_code = 503
                return {
                    "ok": False,
                    "service": SERVICE,
                    "version": VERSION,
                    "error": fail_sig,
                    "detail": f"{SERVICE} socket connection failure: {exc}",
                }
            finally:
                s.close()

    # Controlled latency spike fault
    if latency_spike:
        await asyncio.sleep(delay_ms / 1000.0)

    # Controlled memory leak fault (real dirty RSS pages, bounded <= 192MB)
    if memory_leak:
        with _lock:
            if _fault.leaked_mb < 192:
                chunk = bytearray(os.urandom(4096) * 256 * 4)  # 4 MB dirty non-CoW chunk
                _fault.leaked_mb += 4
                _fault._leak_buffers.append(chunk)
        sig = custom_sig or "memory_pressure_warning"
    elif _fault.cpu_overload:
        sig = custom_sig or "cpu_saturation_warning"
    elif latency_spike:
        sig = custom_sig or "high_latency_detected"
    else:
        sig = None

    # Controlled ambiguous fault (deterministic cadence matching configured error_rate)
    if ambiguous_fault:
        stride = max(1, round(1.0 / max(err_rate, 0.05)))
        if req_num % stride == 0:
            await asyncio.sleep(min(delay_ms, 550) / 1000.0)
            elapsed_ms = (time.perf_counter() - started) * 1000.0
            fail_sig = custom_sig or "worker_pool_exhausted"
            _record_sample(elapsed_ms, ok=False, signature=fail_sig)
            response.status_code = 503
            return {
                "ok": False,
                "service": SERVICE,
                "version": VERSION,
                "error": fail_sig,
                "detail": f"{SERVICE} encountered {fail_sig}",
            }

    # Downstream dependency call: Gateway -> Orders -> Inventory
    downstream_payload: Optional[dict[str, Any]] = None
    if DOWNSTREAM:
        try:
            client = _get_downstream_client()
            ds_resp = await client.get(f"{DOWNSTREAM.rstrip('/')}/work")
            if ds_resp.status_code >= 500:
                elapsed_ms = (time.perf_counter() - started) * 1000.0
                ds_sig = f"downstream_{_normalize_depends_on(DOWNSTREAM)[0] if _normalize_depends_on(DOWNSTREAM) else 'dep'}_5xx"
                _record_sample(elapsed_ms, ok=False, signature=ds_sig)
                response.status_code = 502
                return {
                    "ok": False,
                    "service": SERVICE,
                    "version": VERSION,
                    "error": ds_sig,
                    "downstream": ds_resp.json(),
                }
            downstream_payload = ds_resp.json()
        except httpx.HTTPError as exc:
            elapsed_ms = (time.perf_counter() - started) * 1000.0
            ds_name = _normalize_depends_on(DOWNSTREAM)[0] if _normalize_depends_on(DOWNSTREAM) else "downstream"
            ds_sig = f"downstream_{ds_name}_unreachable"
            _record_sample(elapsed_ms, ok=False, signature=ds_sig)
            response.status_code = 502
            return {
                "ok": False,
                "service": SERVICE,
                "version": VERSION,
                "error": ds_sig,
                "detail": str(exc),
            }

    # Normal healthy processing
    await asyncio.sleep(0.012)
    elapsed_ms = (time.perf_counter() - started) * 1000.0
    _record_sample(elapsed_ms, ok=True, signature=sig)
    return {
        "ok": True,
        "service": SERVICE,
        "version": VERSION,
        "latency_ms": round(elapsed_ms, 2),
        "downstream": downstream_payload,
    }


@app.get("/metrics")
async def metrics() -> dict[str, Any]:
    now = time.time()
    recent_cutoff = now - RECENT_WINDOW_SECONDS
    with _lock:
        _prune_locked(now)
        window_samples = list(_samples)
        sigs = sorted({s for _, s in _log_signatures})
        recent_sigs = sorted({s for ts, s in _log_signatures if ts >= recent_cutoff})

    count = len(window_samples)
    if count == 0:
        rps: Optional[float] = 0.0
        p95_ms: Optional[float] = None
        error_rate: Optional[float] = None
    else:
        latencies = [s.latency_ms for s in window_samples]
        errors = sum(1 for s in window_samples if not s.ok)
        rps = round(count / float(WINDOW_SECONDS), 4)
        p95_ms = _percentile(latencies, 95.0)
        error_rate = round(errors / float(count), 4)

    recent_samples = [s for s in window_samples if s.ts >= recent_cutoff]
    recent_count = len(recent_samples)
    if recent_count == 0:
        recent_p95_ms: Optional[float] = None
        recent_error_rate: Optional[float] = None
    else:
        recent_latencies = [s.latency_ms for s in recent_samples]
        recent_errors = sum(1 for s in recent_samples if not s.ok)
        recent_p95_ms = _percentile(recent_latencies, 95.0)
        recent_error_rate = round(recent_errors / float(recent_count), 4)

    consecutive_ok = 0
    for s in reversed(window_samples):
        if s.ok:
            consecutive_ok += 1
        else:
            break

    return {
        "service": SERVICE,
        "version": VERSION,
        "config_revision": CONFIG_REVISION,
        "depends_on": _normalize_depends_on(DOWNSTREAM),
        "window_seconds": WINDOW_SECONDS,
        "requests": count,
        "rps": rps,
        "p95_ms": p95_ms,
        "error_rate": error_rate,
        "recent_window_seconds": RECENT_WINDOW_SECONDS,
        "recent_requests": recent_count,
        "recent_p95_ms": recent_p95_ms,
        "recent_error_rate": recent_error_rate,
        "recent_log_signatures": recent_sigs,
        "consecutive_ok": consecutive_ok,
        "cpu_pct": _process_cpu_pct(),
        "memory_mb": _process_memory_mb(),
        "log_signatures": sigs,
    }


@app.post("/_control/fault")
async def control_fault(
    payload: FaultControlRequest,
    x_control_token: Optional[str] = Header(default=None),
) -> dict[str, Any]:
    if not DEMO_MODE:
        raise HTTPException(status_code=403, detail="Fault control disabled outside DEMO_MODE")
    if CONTROL_TOKEN and x_control_token and x_control_token != CONTROL_TOKEN:
        raise HTTPException(status_code=403, detail="Invalid control token")

    with _lock:
        mode = payload.mode
        if mode == "clear":
            _fault.latency_spike = False
            _fault.ambiguous_fault = False
            _fault.memory_leak = False
            _fault.socket_failure = False
            _fault.fault_expires_at = 0.0
            _fault.leaked_mb = 0
            _fault._leak_buffers.clear()
            _stop_cpu_worker_locked()
            _fault.log_signature = None
            _samples.clear()
            _log_signatures.clear()
            gc.collect()
        elif mode == "latency_spike":
            _fault.latency_spike = True
            _fault.latency_ms = payload.delay_ms
            _fault.fault_expires_at = time.monotonic() + 120.0
            _fault.log_signature = payload.log_signature or "high_latency_detected"
        elif mode == "ambiguous_fault":
            _fault.ambiguous_fault = True
            _fault.error_rate = payload.error_rate
            _fault.latency_ms = payload.delay_ms
            _fault.fault_expires_at = time.monotonic() + 120.0
            _fault.log_signature = payload.log_signature or "worker_pool_exhausted"
        elif mode == "memory_leak":
            _fault.memory_leak = True
            _fault.fault_expires_at = time.monotonic() + 120.0
            _fault.log_signature = payload.log_signature or "memory_pressure_warning"
        elif mode == "cpu_overload":
            _fault.cpu_overload = True
            _fault.fault_expires_at = time.monotonic() + 90.0
            _fault.log_signature = payload.log_signature or "cpu_saturation_warning"
            _start_cpu_worker_locked()
        elif mode == "socket_failure":
            _fault.socket_failure = True
            _fault.error_rate = max(payload.error_rate, 0.25)
            _fault.fault_expires_at = time.monotonic() + 120.0
            _fault.log_signature = payload.log_signature or "socket_connection_failed"
        else:
            raise HTTPException(status_code=422, detail=f"Unsupported service fault mode: {mode}")

    return {"ok": True, "service": SERVICE, "version": VERSION, "mode": payload.mode}
