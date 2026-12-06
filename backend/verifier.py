"""Independent post-action recovery verification engine (Developer 3).

Never relies on stale pre-action 30-second metrics or AI predictions.
"""

from __future__ import annotations

import asyncio
import inspect
import math
import os
import time
from typing import Any, Literal, Optional

from backend.schemas import (
    ALLOWED_SERVICES,
    ActionSpec,
    ActionType,
    Incident,
    PlanSource,
)
from infra.adapter import InfraAdapter

VerificationProfile = Literal["fast", "standard", "protected"]

_PROFILE_DEFAULTS: dict[str, dict[str, float]] = {
    # Fast profile: readiness-driven startup + 6 fresh /work probes over ~4.5-5.0s
    "fast": {
        "grace_seconds": 8.0,
        "collect_window_seconds": 5.1,
        "min_samples": 6,
        "timeout_seconds": 18.0,
        "poll_sleep": 0.08,
    },
    # Standard profile: unfamiliar/noisy/extended incidents
    "standard": {
        "grace_seconds": 10.0,
        "collect_window_seconds": 8.0,
        "min_samples": 6,
        "timeout_seconds": 25.0,
        "poll_sleep": 0.15,
    },
    # Protected profile: high-risk rollbacks / version changes / extended confidence
    "protected": {
        "grace_seconds": 12.0,
        "collect_window_seconds": 10.0,
        "min_samples": 6,
        "timeout_seconds": 30.0,
        "poll_sleep": 0.20,
    },
}


def _p95(values: list[float]) -> Optional[float]:
    if not values:
        return None
    ordered = sorted(values)
    idx = max(0, min(len(ordered) - 1, math.ceil(0.95 * len(ordered)) - 1))
    return round(ordered[idx], 2)


def select_verification_profile(
    incident: Incident,
    action: ActionSpec,
    *,
    plan_source: Optional[PlanSource] = None,
    explicit_profile: Optional[str] = None,
) -> VerificationProfile:
    """Select risk-aware adaptive verification profile."""
    if explicit_profile in {"fast", "standard", "protected"}:
        return explicit_profile  # type: ignore[return-value]

    if action.type == ActionType.ROLLBACK or incident.version != "v1":
        return "protected"

    if (
        action.service in ALLOWED_SERVICES
        and action.type == ActionType.RESTART
        and plan_source in {PlanSource.L1, PlanSource.L2, PlanSource.SPECIALIST}
        and incident.symptom in {"service_down", "error_spike", "latency_spike"}
    ):
        return "fast"

    return "standard"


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
        self._explicit_grace = grace_seconds is not None
        self._explicit_window = collect_window_seconds is not None
        self._explicit_min_samples = min_samples is not None
        self._explicit_timeout = timeout_seconds is not None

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

    async def _collect_fast(self, service: str) -> dict[str, Any]:
        fn = self.adapter.collect
        try:
            sig = inspect.signature(fn)
            if "include_stats" in sig.parameters:
                return await fn(service, include_stats=False)
        except Exception:
            pass
        return await fn(service)

    async def _check_readiness(
        self, service: str, expected_version: Optional[str]
    ) -> dict[str, Any]:
        if hasattr(self.adapter, "check_readiness"):
            return await self.adapter.check_readiness(
                service, expected_version=expected_version
            )
        tel = await self._collect_fast(service)
        ok = tel.get("health") == "up" and (
            expected_version is None or tel.get("version") == expected_version
        )
        return {
            "ready": ok,
            "container_running": ok,
            "health": tel.get("health", "down"),
            "version": tel.get("version"),
            "reason": "Health ready" if ok else "Health down",
        }

    async def verify(
        self,
        incident: Incident,
        action: ActionSpec,
        *,
        plan_source: Optional[PlanSource] = None,
        profile: Optional[str] = None,
    ) -> dict[str, Any]:
        """Contract C D3 verify(incident, action) -> {ok, reason, samples, profile, readiness_ms}."""
        selected_profile = select_verification_profile(
            incident, action, plan_source=plan_source, explicit_profile=profile
        )
        p_cfg = _PROFILE_DEFAULTS[selected_profile]

        grace_s = self.grace_seconds if self._explicit_grace else float(p_cfg["grace_seconds"])
        window_s = (
            self.collect_window_seconds
            if self._explicit_window
            else float(p_cfg["collect_window_seconds"])
        )
        min_samples = (
            self.min_samples if self._explicit_min_samples else int(p_cfg["min_samples"])
        )
        timeout_s = (
            self.timeout_seconds if self._explicit_timeout else float(p_cfg["timeout_seconds"])
        )
        poll_sleep = float(p_cfg["poll_sleep"])
        if self._explicit_window and self._explicit_grace:
            # Explicit small timings in tests should poll proportionally fast
            poll_sleep = min(poll_sleep, max(0.01, window_s / 4.0))

        started = time.monotonic()
        deadline = started + timeout_s
        expected_version = (
            action.target_version
            if action.type == ActionType.ROLLBACK and action.target_version
            else None
        )

        # 1. Readiness-driven recovery: wait only until container + /health (+ version) are ready
        readiness_info: dict[str, Any] = {}
        if grace_s > 0:
            grace_end = min(deadline, started + grace_s)
            while time.monotonic() < grace_end:
                readiness_info = await self._check_readiness(
                    incident.root_service, expected_version
                )
                if readiness_info.get("ready"):
                    break
                remaining_grace = grace_end - time.monotonic()
                if remaining_grace <= 0:
                    break
                await asyncio.sleep(min(poll_sleep, remaining_grace))
        readiness_ms = round((time.monotonic() - started) * 1000.0, 2)

        # 2. Collect at least min_samples (6) fresh /work requests spaced over collect window
        probe_started = time.monotonic()
        samples: list[dict[str, Any]] = []
        interval = (
            window_s / float(min_samples)
            if min_samples > 0 and window_s > 0
            else 0.0
        )

        for i in range(min_samples):
            if time.monotonic() >= deadline:
                return {
                    "ok": False,
                    "reason": f"Verification timed out at {timeout_s}s with {len(samples)}/{min_samples} samples",
                    "samples": samples,
                    "profile": selected_profile,
                    "effective_profile": selected_profile,
                    "readiness_ms": readiness_ms,
                    "extended": False,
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
            if i < min_samples - 1 and interval > 0:
                remaining = deadline - time.monotonic()
                if remaining > 0:
                    await asyncio.sleep(min(interval, remaining))

        if len(samples) < min_samples:
            return {
                "ok": False,
                "reason": f"Insufficient verification samples ({len(samples)}/{min_samples})",
                "samples": samples,
                "profile": selected_profile,
                "effective_profile": selected_profile,
                "readiness_ms": readiness_ms,
                "extended": False,
            }

        # 3. Verify all fresh requests succeeded and check latency confidence
        failures = [s for s in samples if not s["ok"]]
        latencies = [float(s["latency_ms"]) for s in samples]
        p95_val = _p95(latencies)
        effective_profile = selected_profile
        extended = False

        if failures:
            return {
                "ok": False,
                "reason": f"{len(failures)}/{len(samples)} fresh /work probes failed (last_error={failures[-1].get('error')})",
                "samples": samples,
                "p95_ms": p95_val,
                "profile": selected_profile,
                "effective_profile": effective_profile,
                "readiness_ms": readiness_ms,
                "extended": extended,
            }

        # Adaptive safeguard: if fast profile shows borderline latency wobble (>60% limit),
        # automatically extend verification with 4 extra probes before declaring success.
        max_lat = max(latencies) if latencies else 0.0
        if (
            selected_profile == "fast"
            and not self._explicit_window
            and p95_val is not None
            and (p95_val > self.p95_limit_ms * 0.60 or max_lat > self.p95_limit_ms * 0.75)
        ):
            extended = True
            effective_profile = "standard"
            extra_probes = 4
            extra_interval = 0.6
            for j in range(extra_probes):
                if time.monotonic() >= deadline:
                    break
                if extra_interval > 0:
                    await asyncio.sleep(min(extra_interval, max(0.05, deadline - time.monotonic())))
                ok, latency_ms, err = await self.adapter.probe_work("/work")
                samples.append(
                    {
                        "probe": len(samples) + 1,
                        "ok": ok,
                        "latency_ms": latency_ms,
                        "error": err,
                    }
                )
            failures = [s for s in samples if not s["ok"]]
            latencies = [float(s["latency_ms"]) for s in samples]
            p95_val = _p95(latencies)
            if failures:
                return {
                    "ok": False,
                    "reason": (
                        f"Extended verification detected {len(failures)}/{len(samples)} failed /work probes "
                        f"(last_error={failures[-1].get('error')})"
                    ),
                    "samples": samples,
                    "p95_ms": p95_val,
                    "profile": selected_profile,
                    "effective_profile": effective_profile,
                    "readiness_ms": readiness_ms,
                    "extended": extended,
                }

        if p95_val is None or p95_val > self.p95_limit_ms:
            return {
                "ok": False,
                "reason": f"Post-action p95 latency {p95_val}ms exceeds {self.p95_limit_ms}ms limit",
                "samples": samples,
                "p95_ms": p95_val,
                "profile": selected_profile,
                "effective_profile": effective_profile,
                "readiness_ms": readiness_ms,
                "extended": extended,
            }

        # 4. Verify root and affected service health & target version (parallel non-blocking checks)
        services_to_check = list(dict.fromkeys([incident.root_service, *incident.affected_services]))
        tel_results = await asyncio.gather(*(self._collect_fast(svc) for svc in services_to_check))
        for svc, tel in zip(services_to_check, tel_results):
            if tel.get("health") != "up":
                return {
                    "ok": False,
                    "reason": f"Affected service '{svc}' health is '{tel.get('health')}' after action",
                    "samples": samples,
                    "p95_ms": p95_val,
                    "profile": selected_profile,
                    "effective_profile": effective_profile,
                    "readiness_ms": readiness_ms,
                    "extended": extended,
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
                    "profile": selected_profile,
                    "effective_profile": effective_profile,
                    "readiness_ms": readiness_ms,
                    "extended": extended,
                }

        probe_window_ms = round((time.monotonic() - probe_started) * 1000.0, 2)
        return {
            "ok": True,
            "reason": (
                f"Verified {len(samples)}/{min_samples} healthy /work probes "
                f"(p95={p95_val}ms, profile={effective_profile})"
            ),
            "samples": samples,
            "p95_ms": p95_val,
            "profile": selected_profile,
            "effective_profile": effective_profile,
            "readiness_ms": readiness_ms,
            "probe_window_ms": probe_window_ms,
            "extended": extended,
        }
