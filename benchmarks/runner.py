"""Controlled benchmark runner comparing LLM-first vs Memory-Adaptive SentinelLoop.

Measures detection, diagnosis, recovery, LLM calls, tokens, attempts, and verification
under identical detector, policy, and verifier conditions using separate SQLite databases.
"""

from __future__ import annotations

import asyncio
import csv
import tempfile
import time
from pathlib import Path
from typing import Any, Optional

from backend.db import OperationalDB
from backend.detector import IncidentDetector
from backend.executor import RecoveryExecutor
from backend.intelligence.providers.gemini import GeminiProvider
from backend.intelligence.registry import ModelRegistry
from backend.memory import HierarchicalMemory
from backend.policy import SafetyPolicy
from backend.router import ModelRouter
from backend.schemas import IncidentState, Telemetry, utc_now_iso
from backend.telemetry import TelemetryNormalizer
from backend.verifier import IndependentVerifier
from backend.workflow import RecoveryWorkflow
from infra.adapter import InfraAdapter


# Transparent pricing assumptions (Gemini 2.5 Flash public reference tier)
GEMINI_INPUT_USD_PER_1M = 0.15
GEMINI_OUTPUT_USD_PER_1M = 0.60


class _ControlledSimEnv:
    """Deterministic in-memory target environment for repeatable benchmark trials."""

    def __init__(self) -> None:
        self.fault_mode: str = "healthy"
        self.version_orders: str = "v1"
        self.inventory_up: bool = True

    async def collect(self, service: str) -> dict[str, Any]:
        ts = utc_now_iso()
        if service == "inventory":
            if not self.inventory_up:
                return {
                    "service": "inventory",
                    "version": "v1",
                    "config_revision": "demo-1",
                    "depends_on": [],
                    "health": "down",
                    "requests": 0,
                    "rps": None,
                    "p95_ms": None,
                    "error_rate": None,
                    "log_signatures": ["health_probe_failed"],
                    "timestamp": ts,
                    "stale_metadata": True,
                }
            return {
                "service": "inventory",
                "version": "v1",
                "config_revision": "demo-1",
                "depends_on": [],
                "health": "up",
                "requests": 60,
                "rps": 2.0,
                "p95_ms": 22.0,
                "error_rate": 0.0,
                "log_signatures": [],
                "timestamp": ts,
            }

        if service == "orders":
            if not self.inventory_up:
                return {
                    "service": "orders",
                    "version": self.version_orders,
                    "config_revision": "demo-1",
                    "depends_on": ["inventory"],
                    "health": "up",
                    "requests": 60,
                    "rps": 2.0,
                    "p95_ms": 210.0,
                    "error_rate": 0.90,
                    "log_signatures": ["downstream_inventory_unreachable"],
                    "timestamp": ts,
                }
            if self.fault_mode == "ambiguous":
                return {
                    "service": "orders",
                    "version": self.version_orders,
                    "config_revision": "demo-1",
                    "depends_on": ["inventory"],
                    "health": "up",
                    "requests": 60,
                    "rps": 2.0,
                    "p95_ms": 480.0,
                    "error_rate": 0.35,
                    "log_signatures": ["worker_pool_exhausted"],
                    "timestamp": ts,
                }
            if self.fault_mode == "changed_context":
                return {
                    "service": "orders",
                    "version": self.version_orders,
                    "config_revision": "demo-2",
                    "depends_on": ["inventory"],
                    "health": "up",
                    "requests": 60,
                    "rps": 2.0,
                    "p95_ms": 490.0,
                    "error_rate": 0.35,
                    "log_signatures": ["connection_pool_reset"],
                    "timestamp": ts,
                }
            if self.version_orders == "v2":
                return {
                    "service": "orders",
                    "version": "v2",
                    "config_revision": "demo-1",
                    "depends_on": ["inventory"],
                    "health": "up",
                    "requests": 60,
                    "rps": 2.0,
                    "p95_ms": 180.0,
                    "error_rate": 0.35,
                    "log_signatures": ["checkout_handler_error"],
                    "timestamp": ts,
                }
            return {
                "service": "orders",
                "version": "v1",
                "config_revision": "demo-1",
                "depends_on": ["inventory"],
                "health": "up",
                "requests": 60,
                "rps": 2.0,
                "p95_ms": 35.0,
                "error_rate": 0.0,
                "log_signatures": [],
                "timestamp": ts,
            }

        # gateway
        err = 0.0
        p95 = 48.0
        sigs: list[str] = []
        if not self.inventory_up or self.fault_mode in {"ambiguous", "changed_context"} or self.version_orders == "v2":
            err = 0.35
            p95 = 240.0
            sigs = ["downstream_orders_5xx"]
        return {
            "service": "gateway",
            "version": "v1",
            "config_revision": "demo-1",
            "depends_on": ["orders"],
            "health": "up",
            "requests": 60,
            "rps": 2.0,
            "p95_ms": p95,
            "error_rate": err,
            "log_signatures": sigs,
            "timestamp": ts,
        }

    async def execute(self, action: dict[str, Any]) -> dict[str, Any]:
        svc = action.get("service")
        typ = action.get("type")
        if typ == "restart":
            if svc == "inventory":
                self.inventory_up = True
            if self.fault_mode in {"ambiguous", "changed_context"}:
                self.fault_mode = "healthy"
            return {"ok": True, "detail": f"Restarted {svc}"}
        if typ == "rollback" and svc == "orders":
            self.version_orders = str(action.get("target_version") or "v1")
            return {"ok": True, "detail": f"Rolled back orders to {self.version_orders}"}
        return {"ok": False, "detail": "Unsupported action"}

    async def probe_work(self) -> tuple[bool, float, Optional[str]]:
        if not self.inventory_up:
            return False, 150.0, "inventory_down"
        if self.version_orders == "v2":
            return False, 45.0, "checkout_handler_error"
        if self.fault_mode in {"ambiguous", "changed_context"}:
            return False, 520.0, "service_error"
        return True, 32.0, None


class _BenchmarkAdapter(InfraAdapter):
    def __init__(self, sim: _ControlledSimEnv) -> None:
        super().__init__(infra_mode="http", local_executor=sim.execute)
        self.sim = sim

    async def collect(self, service: str) -> dict[str, Any]:
        return await self.sim.collect(service)

    async def probe_work(self, path: str = "/work") -> tuple[bool, float, Optional[str]]:
        return await self.sim.probe_work()


async def run_controlled_benchmark(
    *,
    repetitions: int = 3,
    output_csv: Optional[str] = None,
    gemini_transport: Any = None,
    live_gemini: bool = False,
) -> dict[str, Any]:
    """Run controlled Benchmark B comparison between llm_first and memory_adaptive modes.

    Clearly distinguishes simulated external Gemini latency from live API calls.
    """
    scenarios = [
        ("T03_unfamiliar_cold", "ambiguous"),
        ("T04_repeat_known_warm", "ambiguous"),
        ("T02_outage_cold", "outage"),
        ("T04_repeat_known_warm_2", "ambiguous"),
        ("T07_changed_context", "changed_context"),
    ]

    is_simulated = (not live_gemini) and (gemini_transport is None)
    if gemini_transport is None and not live_gemini:
        # Simulated bounded-latency Gemini JSON responder representing an external ~180ms API call
        # clearly tagged as simulated so it is never conflated with production Gemini API latency.
        import json

        async def _bench_gemini(prompt: str, timeout: float) -> tuple[str, int]:
            await asyncio.sleep(0.18)
            ctx_marker = '"root_service":"'
            svc = "orders"
            if ctx_marker in prompt:
                svc = prompt.split(ctx_marker, 1)[1].split('"', 1)[0]
            payload = {
                "root_cause": f"Transient failure in {svc}",
                "evidence_ids": ["e1"],
                "action": {"type": "restart", "service": svc, "target_version": None},
                "fallback": None,
            }
            return json.dumps(payload), 420

        gemini_transport = _bench_gemini

    rows: list[dict[str, Any]] = []
    trial_num = 0

    for mode in ("llm_first", "memory_adaptive"):
        for rep in range(repetitions):
            with tempfile.TemporaryDirectory() as tmpdir:
                db = OperationalDB(db_path=str(Path(tmpdir) / f"{mode}_{rep}.db"))
                sim = _ControlledSimEnv()
                adapter = _BenchmarkAdapter(sim)
                normalizer = TelemetryNormalizer()
                detector = IncidentDetector(normalizer=normalizer)
                registry = ModelRegistry()
                gemini = GeminiProvider(transport=gemini_transport) if not live_gemini else GeminiProvider()
                router = ModelRouter(registry=registry, gemini=gemini)
                memory = HierarchicalMemory(db=db)
                policy = SafetyPolicy(cooldown_seconds=0.0)
                executor = RecoveryExecutor(adapter=adapter, policy=policy)
                verifier = IndependentVerifier(
                    adapter=adapter,
                    grace_seconds=0.01,
                    collect_window_seconds=0.02,
                    min_samples=6,
                    timeout_seconds=5.0,
                )
                workflow = RecoveryWorkflow(
                    db=db,
                    memory=memory,
                    router=router,
                    policy=policy,
                    executor=executor,
                    verifier=verifier,
                    benchmark_mode=mode,
                )

                # Seed 5 healthy baseline samples
                for _ in range(5):
                    for svc in ("gateway", "orders", "inventory"):
                        normalizer.normalize(await adapter.collect(svc), active_incident=False)

                for scenario_name, fault_kind in scenarios:
                    trial_num += 1
                    sim.fault_mode = "healthy"
                    sim.version_orders = "v1"
                    sim.inventory_up = True
                    detector.statistical.reset_streaks()

                    if fault_kind == "outage":
                        sim.inventory_up = False
                    else:
                        sim.fault_mode = fault_kind

                    # Collect 2 rounds to trigger outage/error detection cleanly
                    incident = None
                    for _ in range(3):
                        batch: list[Telemetry] = []
                        for svc in ("gateway", "orders", "inventory"):
                            batch.append(
                                normalizer.normalize(
                                    await adapter.collect(svc),
                                    active_incident=False,
                                )
                            )
                        incident = detector.detect(batch, active_root_services=set())
                        if incident is not None:
                            break

                    if incident is None:
                        continue

                    llm_before = db.get_counters().get("llm_calls", 0)
                    t_start = time.perf_counter()
                    final_state = await workflow.run(incident)
                    total_ms = round((time.perf_counter() - t_start) * 1000.0, 2)

                    _, routing = db.get_incident_plan_and_routing(incident.id)
                    attempts = db.list_attempts(incident.id)
                    llm_after = db.get_counters().get("llm_calls", 0)

                    diag_ms = routing.inference_duration_ms if routing else 0.0
                    cache_tier = (routing.memory_tier or routing.source_enum.value) if routing else "none"
                    if routing and routing.source_enum.value in {"l1", "l2"}:
                        cache_tier = routing.source_enum.value

                    rows.append(
                        {
                            "trial": trial_num,
                            "mode": mode,
                            "fault": scenario_name,
                            "cache_tier": cache_tier,
                            "llm_calls": llm_after - llm_before,
                            "tokens_used": routing.tokens_used if routing else 0,
                            "diagnosis_ms": diag_ms,
                            "recovery_ms": total_ms,
                            "approval_wait_ms": 0.0,
                            "attempts": len(attempts),
                            "verified": final_state == IncidentState.RESOLVED,
                            "unsafe_rejected": 0,
                            "policy": memory.promotion_policy,
                        }
                    )
                db.close()

    if output_csv:
        csv_path = Path(output_csv)
        csv_path.parent.mkdir(parents=True, exist_ok=True)
        fieldnames = [
            "trial",
            "mode",
            "fault",
            "cache_tier",
            "llm_calls",
            "diagnosis_ms",
            "recovery_ms",
            "attempts",
            "verified",
            "unsafe_rejected",
        ]
        with csv_path.open("w", newline="", encoding="utf-8") as fh:
            writer = csv.DictWriter(fh, fieldnames=fieldnames)
            writer.writeheader()
            for r in rows:
                writer.writerow({k: r[k] for k in fieldnames})

    summary = summarize_benchmarks(rows)
    summary["benchmark_type"] = (
        "live_gemini_memory_benchmark" if live_gemini else "simulated_gemini_memory_benchmark"
    )
    summary["simulated_gemini"] = is_simulated
    return {"rows": rows, "summary": summary}


def summarize_benchmarks(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Aggregate benchmark rows by mode without inventing missing data."""
    from statistics import median

    by_mode: dict[str, list[dict[str, Any]]] = {}
    for r in rows:
        by_mode.setdefault(r["mode"], []).append(r)

    summary: dict[str, Any] = {}
    for mode, items in by_mode.items():
        diag = [float(x["diagnosis_ms"]) for x in items]
        rec = [float(x["recovery_ms"]) for x in items]
        llm_calls = sum(int(x["llm_calls"]) for x in items)
        tokens = sum(int(x.get("tokens_used", 0)) for x in items)
        verified = sum(1 for x in items if x["verified"])
        l1_hits = sum(1 for x in items if x["cache_tier"] == "l1")
        l2_hits = sum(1 for x in items if x["cache_tier"] == "l2")
        est_cost = round((tokens / 1_000_000.0) * (GEMINI_INPUT_USD_PER_1M + GEMINI_OUTPUT_USD_PER_1M) * 0.5, 6)
        summary[mode] = {
            "sample_count": len(items),
            "llm_calls": llm_calls,
            "tokens_used": tokens,
            "estimated_cost_usd": est_cost,
            "median_diagnosis_ms": round(median(diag), 2) if diag else None,
            "diagnosis_range_ms": [round(min(diag), 2), round(max(diag), 2)] if diag else None,
            "median_recovery_ms": round(median(rec), 2) if rec else None,
            "recovery_range_ms": [round(min(rec), 2), round(max(rec), 2)] if rec else None,
            "success_rate": round(verified / float(len(items)), 4) if items else None,
            "cache_hit_rate": round((l1_hits + l2_hits) / float(len(items)), 4) if items else None,
        }

    return {
        "modes": summary,
        "pricing_assumptions": {
            "gemini_input_usd_per_1m_tokens": GEMINI_INPUT_USD_PER_1M,
            "gemini_output_usd_per_1m_tokens": GEMINI_OUTPUT_USD_PER_1M,
            "note": "Transparent reference calculation from measured token counts; 50/50 input/output split heuristic.",
        },
    }


if __name__ == "__main__":
    result = asyncio.run(
        run_controlled_benchmark(
            repetitions=3,
            output_csv="benchmarks/results/latest_benchmark.csv",
        )
    )
    print(result["summary"])
