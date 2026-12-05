"""Controlled, reproducible Docker telemetry collection pipeline (Phase 3).

Collects genuine 2-second container telemetry (CPU, memory, latency, RPS, error rate)
from live SentinelLoop containers (gateway, orders, inventory) across independent
healthy and bounded failure runs without touching /data/sentinel.db.
"""

from __future__ import annotations

import asyncio
import json
import os
import time
from pathlib import Path
from typing import Any

import httpx
import pandas as pd

from backend.schemas import FaultInjectionRequest, utc_now_iso
from backend.telemetry import TelemetryNormalizer
from infra.adapter import InfraAdapter
from infra.fault_injector import FaultInjector
from training.feature_extraction import FEATURE_NAMES, MIN_WINDOW_SAMPLES, extract_telemetry_window_features

POLL_INTERVAL_SECONDS = 2.0
BASELINE_DURATION_SECONDS = 12.0
FAULT_OBSERVATION_SECONDS = 48.0
HEALTHY_OBSERVATION_SECONDS = 48.0
WINDOW_STRIDE_SECONDS = 7.0

# Bounded, reproducible scenario matrix (alternating services across runs)
RUN_PLAN: list[dict[str, Any]] = [
    # 4 independent healthy runs (split train/val/test across services)
    {"run_idx": 1, "split": "train", "service": "orders", "fault_category": "healthy", "mode": "healthy"},
    {"run_idx": 2, "split": "train", "service": "inventory", "fault_category": "healthy", "mode": "healthy"},
    {"run_idx": 3, "split": "val", "service": "orders", "fault_category": "healthy", "mode": "healthy"},
    {"run_idx": 4, "split": "test", "service": "inventory", "fault_category": "healthy", "mode": "healthy"},
    # 4 independent cpu_overload runs
    {"run_idx": 1, "split": "train", "service": "orders", "fault_category": "cpu_overload", "mode": "cpu_overload"},
    {"run_idx": 2, "split": "train", "service": "inventory", "fault_category": "cpu_overload", "mode": "cpu_overload"},
    {"run_idx": 3, "split": "val", "service": "orders", "fault_category": "cpu_overload", "mode": "cpu_overload"},
    {"run_idx": 4, "split": "test", "service": "inventory", "fault_category": "cpu_overload", "mode": "cpu_overload"},
    # 4 independent memory_pressure runs
    {"run_idx": 1, "split": "train", "service": "orders", "fault_category": "memory_pressure", "mode": "memory_leak"},
    {"run_idx": 2, "split": "train", "service": "inventory", "fault_category": "memory_pressure", "mode": "memory_leak"},
    {"run_idx": 3, "split": "val", "service": "orders", "fault_category": "memory_pressure", "mode": "memory_leak"},
    {"run_idx": 4, "split": "test", "service": "inventory", "fault_category": "memory_pressure", "mode": "memory_leak"},
    # 4 independent network_delay runs (varied realistic delays)
    {"run_idx": 1, "split": "train", "service": "orders", "fault_category": "network_delay", "mode": "latency_spike", "delay_ms": 650},
    {"run_idx": 2, "split": "train", "service": "inventory", "fault_category": "network_delay", "mode": "latency_spike", "delay_ms": 950},
    {"run_idx": 3, "split": "val", "service": "orders", "fault_category": "network_delay", "mode": "latency_spike", "delay_ms": 1100},
    {"run_idx": 4, "split": "test", "service": "inventory", "fault_category": "network_delay", "mode": "latency_spike", "delay_ms": 750},
    # 4 independent socket_failure runs (varied TCP failure rates)
    {"run_idx": 1, "split": "train", "service": "orders", "fault_category": "socket_failure", "mode": "socket_failure", "error_rate": 0.40},
    {"run_idx": 2, "split": "train", "service": "inventory", "fault_category": "socket_failure", "mode": "socket_failure", "error_rate": 0.55},
    {"run_idx": 3, "split": "val", "service": "orders", "fault_category": "socket_failure", "mode": "socket_failure", "error_rate": 0.45},
    {"run_idx": 4, "split": "test", "service": "inventory", "fault_category": "socket_failure", "mode": "socket_failure", "error_rate": 0.50},
]


async def _drive_load(gateway_url: str, stop_event: asyncio.Event, rps: float = 2.0) -> None:
    interval = 1.0 / max(rps, 0.5)
    async with httpx.AsyncClient(timeout=3.0) as client:
        while not stop_event.is_set():
            t0 = time.monotonic()
            try:
                await client.get(f"{gateway_url.rstrip('/')}/work")
            except Exception:
                pass
            wait = max(0.05, interval - (time.monotonic() - t0))
            try:
                await asyncio.wait_for(stop_event.wait(), timeout=wait)
            except asyncio.TimeoutError:
                pass


async def _clear_all(injector: FaultInjector) -> None:
    for svc in ("gateway", "orders", "inventory"):
        await injector.inject(FaultInjectionRequest(service=svc, mode="clear"))


async def _wait_healthy(adapter: InfraAdapter, svc: str, timeout: float = 25.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        raw = await adapter.collect(svc)
        cpu = raw.get("cpu_pct") or 0.0
        err = raw.get("error_rate") or 0.0
        if raw.get("health") == "up" and cpu < 25.0 and err <= 0.05:
            return
        await asyncio.sleep(1.5)


async def collect_docker_dataset(
    out_dir: Path = Path("datasets/docker_live"),
    runs: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    out_dir.mkdir(parents=True, exist_ok=True)
    gateway_url = os.getenv("GATEWAY_URL", "http://gateway:8000")
    adapter = InfraAdapter(infra_mode="docker")
    injector = FaultInjector(infra_mode="docker")
    plan = runs or RUN_PLAN

    raw_samples: list[dict[str, Any]] = []
    window_rows: list[dict[str, Any]] = []

    stop_load = asyncio.Event()
    load_task = asyncio.create_task(_drive_load(gateway_url, stop_load, rps=2.0))

    try:
        for idx, spec in enumerate(plan, start=1):
            svc = spec["service"]
            fault_cat = spec["fault_category"]
            mode = spec["mode"]
            split = spec["split"]
            run_id = f"docker/{svc}_{fault_cat}/{spec['run_idx']}"
            is_fault = 0 if fault_cat == "healthy" else 1

            print(
                f"[{idx}/{len(plan)}] Starting run={run_id} split={split} mode={mode}",
                flush=True,
            )
            await _clear_all(injector)
            await _wait_healthy(adapter, svc)

            normalizer = TelemetryNormalizer(history_maxlen=120, baseline_size=30)
            run_start = time.monotonic()

            # 1. Pre-fault healthy baseline phase
            while time.monotonic() - run_start < BASELINE_DURATION_SECONDS:
                t_loop = time.monotonic()
                raw = await adapter.collect(svc)
                tel = normalizer.normalize(raw, active_incident=False)
                raw_samples.append(
                    {
                        "run_id": run_id,
                        "split": split,
                        "root_service": svc,
                        "fault_category": fault_cat,
                        "phase": "baseline",
                        "is_anomaly": 0,
                        "rel_t": round(t_loop - run_start, 2),
                        **tel.model_dump(mode="json"),
                    }
                )
                await asyncio.sleep(max(0.2, POLL_INTERVAL_SECONDS - (time.monotonic() - t_loop)))

            baseline = normalizer.healthy_baseline_obj(svc)

            # 2. Inject controlled fault (if not healthy run)
            inj_t = time.monotonic() - run_start
            if is_fault:
                req = FaultInjectionRequest(
                    service=svc,
                    mode=mode,
                    delay_ms=int(spec.get("delay_ms", 800)),
                    error_rate=float(spec.get("error_rate", 0.35)),
                )
                res = await injector.inject(req)
                if not res.ok:
                    raise RuntimeError(f"Fault injection failed for {run_id}: {res.detail}")

            obs_duration = FAULT_OBSERVATION_SECONDS if is_fault else HEALTHY_OBSERVATION_SECONDS
            obs_samples = []
            obs_start = time.monotonic()
            while time.monotonic() - obs_start < obs_duration:
                t_loop = time.monotonic()
                raw = await adapter.collect(svc)
                tel = normalizer.normalize(raw, active_incident=bool(is_fault))
                rel_obs = round(t_loop - obs_start, 2)
                obs_samples.append((rel_obs, tel))
                raw_samples.append(
                    {
                        "run_id": run_id,
                        "split": split,
                        "root_service": svc,
                        "fault_category": fault_cat,
                        "phase": "observation",
                        "is_anomaly": is_fault,
                        "rel_t": round(t_loop - run_start, 2),
                        **tel.model_dump(mode="json"),
                    }
                )
                print(
                    f"  {run_id} t=+{rel_obs:4.1f}s cpu={tel.cpu_pct} mem={tel.memory_mb} "
                    f"p95={tel.p95_ms} err={tel.error_rate} rps={tel.rps}",
                    flush=True,
                )
                await asyncio.sleep(max(0.2, POLL_INTERVAL_SECONDS - (time.monotonic() - t_loop)))

            await _clear_all(injector)

            # Extract consistent 30s rolling windows starting after initial settle
            settle = 4.0 if is_fault else 2.0
            first_fault_t = None
            w_end = settle + 30.0
            while w_end <= obs_duration + 0.5:
                w_start = w_end - 30.0
                win_tels = [t for rel, t in obs_samples if w_start <= rel <= w_end]
                if len(win_tels) >= MIN_WINDOW_SAMPLES:
                    feats = extract_telemetry_window_features(win_tels, baseline)
                    if feats is not None:
                        window_rows.append(
                            {
                                "run_id": run_id,
                                "split": split,
                                "dataset": "Docker-Live",
                                "root_service": svc,
                                "fault_category": fault_cat,
                                "is_anomaly": is_fault,
                                "window_start_s": round(w_start, 2),
                                "window_end_s": round(w_end, 2),
                                "inject_time_s": round(inj_t, 2),
                                "baseline_cpu_med": baseline.cpu_median,
                                "baseline_mem_med_mb": baseline.mem_median_mb,
                                "baseline_lat_med_ms": baseline.latency_median_ms,
                                "sample_count": len(win_tels),
                                **feats,
                            }
                        )
                        if is_fault and first_fault_t is None:
                            first_fault_t = round(w_end, 2)
                w_end += WINDOW_STRIDE_SECONDS

            await _wait_healthy(adapter, svc)
    finally:
        await _clear_all(injector)
        stop_load.set()
        await load_task

    raw_df = pd.DataFrame(raw_samples)
    win_df = pd.DataFrame(window_rows)
    raw_df.to_parquet(out_dir / "docker_raw_samples.parquet", index=False)
    win_df.to_parquet(out_dir / "docker_windows.parquet", index=False)

    summary = {
        "collected_at": utc_now_iso(),
        "poll_interval_seconds": POLL_INTERVAL_SECONDS,
        "baseline_duration_seconds": BASELINE_DURATION_SECONDS,
        "observation_duration_seconds": FAULT_OBSERVATION_SECONDS,
        "excluded_unmeasurable_classes": {
            "disk_stress": "Not included: standard Docker containers lack isolated blkio telemetry/Telemetry schema disk counters.",
            "packet_loss": "Not included: containers run without NET_ADMIN tc/netem and Telemetry schema lacks packet drop counters.",
        },
        "total_runs": len(plan),
        "total_raw_samples": int(len(raw_df)),
        "total_windows": int(len(win_df)),
        "windows_by_split": win_df["split"].value_counts().to_dict() if len(win_df) else {},
        "windows_by_class": win_df["fault_category"].value_counts().to_dict() if len(win_df) else {},
        "feature_names": list(FEATURE_NAMES),
    }
    (out_dir / "collection_summary.json").write_text(
        json.dumps(summary, indent=2), encoding="utf-8"
    )
    print("COLLECTION_COMPLETE:", json.dumps(summary, indent=2), flush=True)
    return summary


if __name__ == "__main__":
    asyncio.run(collect_docker_dataset())
