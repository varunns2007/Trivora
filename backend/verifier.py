"""Independent post-action recovery verification engine (Developer 3).

Never relies on stale pre-action 30-second metrics or AI predictions.
"""

from __future__ import annotations

import asyncio
import math
import os
import time
from typing import Any, Optional

from backend.schemas import ActionSpec, ActionType, Incident
from infra.adapter import InfraAdapter


def _p95(values: list[float]) -> Optional[float]:
    if not values:
        return None
    ordered = sorted(values)
    idx = max(0, min(len(ordered) - 1, math.ceil(0.95 * len(ordered)) - 1))
    return round(ordered[idx], 2)


class IndependentVerifier:
    """Probes live application traffic and service health to independently verify recovery."""

    def __init__(
        self,
        adapter: InfraAdapter,
        *,
        grace_seconds: Optional[float] = None,
        collect_window_seconds: Optional[float] = None,
        min_samples: Optional[int] = None,
        p95_limit_ms: Optional[float] = None,
        timeout_seconds: Optional[float] = None,
    ) -> None:
        self.adapter = adapter
        self.grace_seconds = (
            grace_seconds
            if grace_seconds is not None
            else float(os.getenv("VERIFY_GRACE_SECONDS", "10.0"))
        )
        self.collect_window_seconds = (
            collect_window_seconds
            if collect_window_seconds is not None
            else float(os.getenv("VERIFY_WINDOW_SECONDS", "12.0"))
        )
        self.min_samples = (
            min_samples
            if min_samples is not None
            else int(os.getenv("VERIFY_MIN_SAMPLES", "6"))
        )
        self.p95_limit_ms = (
            p95_limit_ms
            if p95_limit_ms is not None
            else float(os.getenv("VERIFY_P95_LIMIT_MS", "400.0"))
        )
        self.timeout_seconds = (
            timeout_seconds
            if timeout_seconds is not None
            else float(os.getenv("VERIFY_TIMEOUT_SECONDS", "30.0"))
        )

    async def verify(self, incident: Incident, action: ActionSpec) -> dict[str, Any]:
        """Contract C D3 verify(incident, action) -> {ok, reason, samples}."""
        started = time.monotonic()
        deadline = started + self.timeout_seconds

        # 1. Startup grace period (up to 10s), polling target service health until up or grace ends
        if self.grace_seconds > 0:
            grace_end = min(deadline, started + self.grace_seconds)
            while time.monotonic() < grace_end:
                root_tel = await self.adapter.collect(incident.root_service)
                if root_tel.get("health") == "up":
                    break
                await asyncio.sleep(min(1.0, max(0.05, grace_end - time.monotonic())))

        # 2. Collect at least min_samples (6) fresh /work requests spaced over collect_window_seconds (12s)
        samples: list[dict[str, Any]] = []
        interval = (
            self.collect_window_seconds / float(self.min_samples)
            if self.min_samples > 0 and self.collect_window_seconds > 0
            else 0.0
        )

        for i in range(self.min_samples):
            if time.monotonic() >= deadline:
                return {
                    "ok": False,
                    "reason": f"Verification timed out at {self.timeout_seconds}s with {len(samples)}/{self.min_samples} samples",
                    "samples": samples,
                }
            ok, latency_ms, err = await self.adapter.probe_work("/work")
            samples.append(
                {
                    "probe": i + 1,
                    "ok": ok,
                    "latency_ms": latency_ms,
                    "error": err,
                }
            )
            if i < self.min_samples - 1 and interval > 0:
                remaining = deadline - time.monotonic()
                if remaining > 0:
                    await asyncio.sleep(min(interval, remaining))

        if len(samples) < self.min_samples:
            return {
                "ok": False,
                "reason": f"Insufficient verification samples ({len(samples)}/{self.min_samples})",
                "samples": samples,
            }

        # 3. Verify all 6 fresh requests succeeded and p95 <= 400 ms
        failures = [s for s in samples if not s["ok"]]
        latencies = [float(s["latency_ms"]) for s in samples]
        p95_val = _p95(latencies)

        if failures:
            return {
                "ok": False,
                "reason": f"{len(failures)}/{len(samples)} fresh /work probes failed (last_error={failures[-1].get('error')})",
                "samples": samples,
                "p95_ms": p95_val,
            }

        if p95_val is None or p95_val > self.p95_limit_ms:
            return {
                "ok": False,
                "reason": f"Post-action p95 latency {p95_val}ms exceeds {self.p95_limit_ms}ms limit",
                "samples": samples,
                "p95_ms": p95_val,
            }

        # 4. Verify root and affected service health & target version (for rollback)
        services_to_check = list(dict.fromkeys([incident.root_service, *incident.affected_services]))
        for svc in services_to_check:
            tel = await self.adapter.collect(svc)
            if tel.get("health") != "up":
                return {
                    "ok": False,
                    "reason": f"Affected service '{svc}' health is '{tel.get('health')}' after action",
                    "samples": samples,
                    "p95_ms": p95_val,
                }
            if (
                action.type == ActionType.ROLLBACK
                and svc == action.service
                and tel.get("version") != action.target_version
            ):
                return {
                    "ok": False,
                    "reason": (
                        f"Rollback target version mismatch: {svc} reports '{tel.get('version')}' "
                        f"instead of '{action.target_version}'"
                    ),
                    "samples": samples,
                    "p95_ms": p95_val,
                }

        return {
            "ok": True,
            "reason": f"Verified {len(samples)}/{self.min_samples} healthy /work probes (p95={p95_val}ms)",
            "samples": samples,
            "p95_ms": p95_val,
        }
