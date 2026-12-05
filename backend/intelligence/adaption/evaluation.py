"""Benchmark C evaluation: Gemini alone vs Gemini + reviewed Adaption advisory knowledge."""

from __future__ import annotations

import time
from typing import Any, Optional

from backend.ai import EvidenceValidator
from backend.intelligence.adaption.knowledge_store import AdaptionKnowledgeStore
from backend.intelligence.providers.gemini import GeminiProvider
from backend.schemas import EvidenceItem, Incident, IncidentContext, utc_now_iso


async def evaluate_adaption_contribution(
    gemini: GeminiProvider,
    store: AdaptionKnowledgeStore,
    cases: Optional[list[dict[str, Any]]] = None,
) -> dict[str, Any]:
    """Compare Gemini RCA without vs with reviewed Adaption knowledge on independent ground-truth cases."""
    if not gemini.is_available():
        return {
            "ran": False,
            "reason": "Gemini API unavailable",
            "baseline_gemini": None,
            "gemini_plus_adaption": None,
        }

    eval_cases = cases or [
        {
            "root_service": "orders",
            "affected_services": ["gateway", "orders"],
            "symptom": "error_spike",
            "version": "v1",
            "log_signatures": ["worker_pool_exhausted"],
            "expected_action": "restart",
            "expected_service": "orders",
            "detail": "orders cpu_ratio=4.2x p95_ms=520ms error_rate=0.35",
        },
        {
            "root_service": "orders",
            "affected_services": ["gateway", "orders"],
            "symptom": "error_spike",
            "version": "v2",
            "log_signatures": ["checkout_handler_error"],
            "expected_action": "rollback",
            "expected_service": "orders",
            "detail": "orders version=v2 error_rate=0.40 checkout_handler_error",
        },
    ]

    validator = EvidenceValidator()
    results: dict[str, dict[str, Any]] = {}

    for mode_name, use_adaption in (("baseline_gemini", False), ("gemini_plus_adaption", True)):
        valid_struct = 0
        correct_service = 0
        correct_action = 0
        latencies: list[float] = []
        tokens_total = 0
        errors: list[str] = []

        for idx, c in enumerate(eval_cases):
            inc = Incident(
                id=f"benchc-{mode_name}-{idx}",
                created_at=utc_now_iso(),
                root_service=c["root_service"],
                affected_services=c["affected_services"],
                symptom=c["symptom"],
                version=c["version"],
                config_revision="demo-1",
                fingerprint=f"{idx:064x}",
                evidence=[EvidenceItem(id="e1", kind="metric", detail=c["detail"])],
                context=IncidentContext(
                    dependency_health={"inventory": "up"},
                    traffic_band="normal",
                    log_signatures=c["log_signatures"],
                ),
            )
            advisory = store.retrieve(inc) if use_adaption else []
            t0 = time.perf_counter()
            plan = await gemini.diagnose(
                inc,
                {"history": [], "adaption_knowledge": advisory},
            )
            latencies.append((time.perf_counter() - t0) * 1000.0)
            tokens_total += gemini.last_tokens_used
            if gemini.last_error:
                errors.append(gemini.last_error[:160])

            ok, _ = validator.validate(plan, inc)
            if ok and plan is not None:
                valid_struct += 1
                if plan.action.service == c["expected_service"]:
                    correct_service += 1
                if plan.action.type.value == c["expected_action"]:
                    correct_action += 1

        n = len(eval_cases)
        results[mode_name] = {
            "sample_count": n,
            "structured_validity_rate": round(valid_struct / n, 4),
            "root_service_accuracy": round(correct_service / n, 4),
            "action_appropriateness_rate": round(correct_action / n, 4),
            "avg_latency_ms": round(sum(latencies) / n, 2),
            "total_tokens": tokens_total,
            "errors": errors,
        }

    return {
        "ran": True,
        "knowledge_origin": store.origin,
        **results,
    }
