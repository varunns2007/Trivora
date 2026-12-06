"""Adaptive AI Model Router (Developer 2).

Intelligence allocation stages:
  Stage C — Memory-first (L1 exact cache -> L2 similarity + causal validation)
  Stage D — Fresh classification (Deterministic release/outage -> Random Forest RCA with abstention)
  Stage E — Complex investigation (Gemini Flash with Adaption advisory knowledge -> Deterministic fallback)
"""

from __future__ import annotations

import asyncio
import time
from typing import Any, Optional

from backend.ai import EvidenceValidator
from backend.intelligence.adaption.knowledge_store import AdaptionKnowledgeStore
from backend.intelligence.providers.adaption_interface import AdaptionProvider
from backend.intelligence.providers.fallback import DeterministicFallbackProvider
from backend.intelligence.providers.gemini import GeminiProvider
from backend.intelligence.providers.local import LocalSpecialistProvider
from backend.intelligence.registry import ModelRegistry
from backend.intelligence.specialists.dependency_graph import DependencyGraphRCA
from backend.intelligence.specialists.isolation_forest import IsolationForestSpecialist
from backend.intelligence.specialists.random_forest_rca import RandomForestRCASpecialist
from backend.intelligence.specialists.release_analyzer import ReleaseAnalyzerSpecialist
from backend.intelligence.specialists.similarity import SimilaritySpecialist
from backend.intelligence.specialists.statistical import StatisticalAnomalyDetector
from backend.schemas import (
    ActionSpec,
    ActionType,
    Incident,
    Plan,
    PlanSource,
    RoutingDecisionMetadata,
)


class ModelRouter:
    """Routes incidents across hierarchical memory, two trained ML models, deterministic rules, and Gemini."""

    def __init__(
        self,
        registry: Optional[ModelRegistry] = None,
        gemini: Optional[GeminiProvider] = None,
        local_specialist: Optional[LocalSpecialistProvider] = None,
        fallback_provider: Optional[DeterministicFallbackProvider] = None,
        adaption_provider: Optional[AdaptionProvider] = None,
        adaption_store: Optional[AdaptionKnowledgeStore] = None,
        validator: Optional[EvidenceValidator] = None,
    ) -> None:
        self.registry = registry or ModelRegistry()
        self.release_analyzer = ReleaseAnalyzerSpecialist()
        self.gemini = gemini or GeminiProvider()
        self.local_specialist = local_specialist or LocalSpecialistProvider(self.release_analyzer)
        self.fallback_provider = fallback_provider or DeterministicFallbackProvider(self.release_analyzer)
        self.adaption_store = adaption_store or AdaptionKnowledgeStore()
        self.adaption_provider = adaption_provider or AdaptionProvider(store=self.adaption_store)
        self.validator = validator or EvidenceValidator()

        # Register strictly the two trained ML models + deterministic algorithms + external providers
        if self.registry.get_specialist("isolation_forest") is None:
            self.registry.register_specialist(IsolationForestSpecialist())
        if self.registry.get_specialist("random_forest_rca") is None:
            self.registry.register_specialist(RandomForestRCASpecialist())
        if self.registry.get_specialist("statistical_mad") is None:
            self.registry.register_specialist(StatisticalAnomalyDetector())
        if self.registry.get_specialist("dependency_graph_rca") is None:
            self.registry.register_specialist(DependencyGraphRCA())
        if self.registry.get_specialist("l2_cosine_similarity") is None:
            self.registry.register_specialist(SimilaritySpecialist())
        if self.registry.get_specialist("release_correlation") is None:
            self.registry.register_specialist(self.release_analyzer)

        self.random_forest = self.registry.get_specialist("random_forest_rca")

        if self.registry.get_provider("gemini_flash") is None:
            self.registry.register_provider("gemini_flash", self.gemini, self.gemini.info)
        if self.registry.get_provider("local_specialist") is None:
            self.registry.register_provider(
                "local_specialist", self.local_specialist, self.local_specialist.info
            )
        if self.registry.get_provider("deterministic_fallback") is None:
            self.registry.register_provider(
                "deterministic_fallback", self.fallback_provider, self.fallback_provider.info
            )
        if self.registry.get_provider("adaption_ai_labs") is None:
            self.registry.register_provider(
                "adaption_ai_labs", self.adaption_provider, self.adaption_provider.info
            )

    @staticmethod
    def _is_ambiguous_or_unfamiliar(incident: Incident) -> bool:
        sigs = set(incident.context.log_signatures)
        if incident.symptom in {"multivariate_anomaly"}:
            return True
        if incident.symptom == "error_spike" and "checkout_handler_error" not in sigs:
            return True
        if sigs - {"health_probe_failed", "high_latency_detected", "checkout_handler_error"}:
            return True
        return False

    async def route(
        self,
        incident: Incident,
        memory_lookup: dict[str, Any],
        history: list[dict[str, Any]],
        suppressed_actions: Optional[set[str]] = None,
        benchmark_mode: str = "memory_adaptive",
        allow_gemini: bool = True,
    ) -> tuple[Optional[Plan], RoutingDecisionMetadata]:
        """Select intelligence path and return (validated Plan or None, RoutingDecisionMetadata)."""
        started = time.perf_counter()
        suppressed = suppressed_actions or set()
        tier = memory_lookup.get("tier", "miss")
        candidate_plan: Optional[Plan] = memory_lookup.get("plan")
        lookup_reason = str(memory_lookup.get("reason") or "")
        sim_score = memory_lookup.get("similarity_score")

        # ------------------------------------------------------------------
        # Mode 1: Explicit LLM-first benchmark baseline (bypasses L1/L2 memory)
        # ------------------------------------------------------------------
        if benchmark_mode == "llm_first":
            return await self._invoke_gemini_or_fallback(
                incident,
                history,
                suppressed,
                started,
                reason="LLM-first baseline mode: fresh generative diagnosis requested",
                allow_gemini=allow_gemini,
            )

        # ------------------------------------------------------------------
        # Stage C1: L1 exact cache hit -> bypass L2, Random Forest, and Gemini
        # ------------------------------------------------------------------
        if tier == "l1" and candidate_plan is not None:
            l1_plan = candidate_plan.model_copy(
                update={
                    "incident_id": incident.id,
                    "evidence_ids": [ev.id for ev in incident.evidence],
                    "source": PlanSource.L1,
                }
            )
            valid, val_reason = self.validator.validate(l1_plan, incident)
            if valid and l1_plan.action.type.value not in suppressed:
                dur = round((time.perf_counter() - started) * 1000.0, 2)
                meta = RoutingDecisionMetadata(
                    selected_model="l1_exact_cache",
                    model_version="1.0.0",
                    reason=f"L1 exact fingerprint hit & context validated ({lookup_reason})",
                    inference_duration_ms=dur,
                    historical_memory_used=True,
                    llm_call_avoided=True,
                    llm_used=False,
                    memory_tier="l1",
                    context_validation_reason=val_reason,
                    source_enum=PlanSource.L1,
                )
                self.registry.record_decision(incident.id, meta)
                return l1_plan, meta

        # ------------------------------------------------------------------
        # Stage C2: L2 similarity memory (advisory; requires causal evidence)
        # ------------------------------------------------------------------
        if tier == "l2" and candidate_plan is not None:
            l2_plan = candidate_plan.model_copy(
                update={
                    "incident_id": incident.id,
                    "evidence_ids": [ev.id for ev in incident.evidence],
                    "source": PlanSource.L2,
                }
            )
            valid, val_reason = self.validator.validate(l2_plan, incident)
            if valid and l2_plan.action.type.value not in suppressed:
                dur = round((time.perf_counter() - started) * 1000.0, 2)
                meta = RoutingDecisionMetadata(
                    selected_model="l2_cosine_similarity",
                    model_version="2.2.2",
                    reason=f"L2 similarity match ({sim_score}) with matching causal evidence ({lookup_reason})",
                    inference_duration_ms=dur,
                    historical_memory_used=True,
                    llm_call_avoided=True,
                    llm_used=False,
                    memory_tier="l2",
                    similarity_score=sim_score,
                    context_validation_reason=val_reason,
                    source_enum=PlanSource.L2,
                )
                self.registry.record_decision(incident.id, meta)
                return l2_plan, meta

        # ------------------------------------------------------------------
        # Stage D1: Deterministic specialists (confirmed outage, release regression)
        # ------------------------------------------------------------------
        if incident.symptom == "service_down" or not self._is_ambiguous_or_unfamiliar(incident):
            spec_plan = await self.local_specialist.diagnose(
                incident,
                {"history": history, "suppressed_actions": suppressed},
            )
            spec_valid, val_reason = self.validator.validate(spec_plan, incident)
            if (
                spec_valid
                and spec_plan is not None
                and (
                    incident.symptom == "service_down"
                    or spec_plan.action.type.value not in suppressed
                )
            ):
                dur = round((time.perf_counter() - started) * 1000.0, 2)
                model_name = (
                    "release_correlation"
                    if spec_plan.action.type.value == "rollback"
                    else "local_specialist_provider"
                )
                meta = RoutingDecisionMetadata(
                    selected_model=model_name,
                    model_version="1.0.0",
                    reason=f"Deterministic specialist matched {incident.symptom} on {incident.root_service}",
                    inference_duration_ms=dur,
                    historical_memory_used=False,
                    llm_call_avoided=True,
                    llm_used=False,
                    memory_tier=tier,
                    context_validation_reason=val_reason,
                    source_enum=PlanSource.SPECIALIST,
                )
                self.registry.record_decision(incident.id, meta)
                return spec_plan, meta

        # ------------------------------------------------------------------
        # Stage D2: Random Forest failure classification + parallel Adaption prefetch
        # Abstains if features unavailable, score < threshold, or evidence conflicts
        # ------------------------------------------------------------------
        rf_res: Optional[dict[str, Any]] = None
        prefetched_advisory: Optional[list[dict[str, Any]]] = None
        rf_spec = self.registry.get_specialist("random_forest_rca")
        if isinstance(rf_spec, RandomForestRCASpecialist) and rf_spec.info.ready:
            rf_res, prefetched_advisory = await asyncio.gather(
                asyncio.to_thread(rf_spec.analyze, incident),
                asyncio.to_thread(self.adaption_store.retrieve, incident),
            )
            if rf_res.get("accepted") and rf_res.get("runbook"):
                rb = rf_res["runbook"]
                action_type = ActionType(rb["action_type"])
                rf_plan = Plan(
                    incident_id=incident.id,
                    root_cause=(
                        f"RandomForest classified {rf_res['predicted_class']} "
                        f"(score={rf_res['confidence']:.2f}): {rb['rationale']}"
                    ),
                    evidence_ids=[ev.id for ev in incident.evidence],
                    source=PlanSource.SPECIALIST,
                    action=ActionSpec(
                        type=action_type,
                        service=incident.root_service,
                        target_version=None,
                    ),
                    fallback=None,
                )
                rf_valid, val_reason = self.validator.validate(rf_plan, incident)
                if rf_valid and rf_plan.action.type.value not in suppressed:
                    dur = round((time.perf_counter() - started) * 1000.0, 2)
                    meta = RoutingDecisionMetadata(
                        selected_model="random_forest_rca",
                        model_version="1.6.1",
                        reason=str(rf_res.get("reason")),
                        inference_duration_ms=dur,
                        historical_memory_used=False,
                        llm_call_avoided=True,
                        llm_used=False,
                        memory_tier=tier,
                        context_validation_reason=val_reason,
                        source_enum=PlanSource.SPECIALIST,
                    )
                    self.registry.record_decision(incident.id, meta)
                    return rf_plan, meta

        # ------------------------------------------------------------------
        # Stage E: Complex investigation -> Gemini Flash + Adaption knowledge
        # ------------------------------------------------------------------
        extra_reason = (
            f"RandomForest abstained ({rf_res.get('reason')}); "
            if rf_res
            else ""
        )
        return await self._invoke_gemini_or_fallback(
            incident,
            history,
            suppressed,
            started,
            reason=f"{extra_reason}Unfamiliar or complex failure routed to Gemini Flash RCA",
            memory_tier=tier,
            random_forest_result=rf_res,
            allow_gemini=allow_gemini,
            prefetched_advisory=prefetched_advisory,
        )

    async def _invoke_gemini_or_fallback(
        self,
        incident: Incident,
        history: list[dict[str, Any]],
        suppressed: set[str],
        started: float,
        reason: str,
        memory_tier: str = "miss",
        random_forest_result: Optional[dict[str, Any]] = None,
        allow_gemini: bool = True,
        prefetched_advisory: Optional[list[dict[str, Any]]] = None,
    ) -> tuple[Optional[Plan], RoutingDecisionMetadata]:
        quota_snap = (
            self.gemini.refresh_status()
            if hasattr(self.gemini, "refresh_status")
            else {}
        )
        already_attempted = (
            hasattr(self.gemini, "has_attempted_incident")
            and self.gemini.has_attempted_incident(incident.id)
        )
        gemini_available = allow_gemini and (not already_attempted) and self.gemini.is_available()
        fallback_reason: Optional[str] = None
        val_reason = "No Gemini invocation"

        predicted_cls = (
            random_forest_result.get("predicted_class")
            if random_forest_result
            else None
        )
        advisory_knowledge = (
            prefetched_advisory
            if prefetched_advisory is not None and predicted_cls is None
            else await asyncio.to_thread(
                self.adaption_store.retrieve, incident, predicted_class=predicted_cls
            )
        )

        gemini_invoked = False
        if gemini_available:
            gemini_invoked = True
            gemini_plan = await self.gemini.diagnose(
                incident,
                {
                    "history": history,
                    "suppressed_actions": suppressed,
                    "random_forest": random_forest_result,
                    "adaption_knowledge": advisory_knowledge,
                },
            )
            valid, val_reason = self.validator.validate(gemini_plan, incident)
            if (
                valid
                and gemini_plan is not None
                and gemini_plan.action.type.value not in suppressed
            ):
                dur = round((time.perf_counter() - started) * 1000.0, 2)
                meta = RoutingDecisionMetadata(
                    selected_model="gemini_flash",
                    model_version=self.gemini.model_name,
                    reason=reason,
                    inference_duration_ms=dur,
                    historical_memory_used=False,
                    llm_call_avoided=False,
                    llm_used=True,
                    tokens_used=self.gemini.last_tokens_used,
                    memory_tier=memory_tier,
                    context_validation_reason=val_reason,
                    source_enum=PlanSource.GEMINI,
                )
                self.registry.record_decision(incident.id, meta)
                return gemini_plan, meta
            fallback_reason = self.gemini.last_error or f"Gemini plan rejected: {val_reason}"
        elif not allow_gemini or already_attempted:
            fallback_reason = (
                f"Gemini call suppressed: already attempted once for unresolved incident {incident.id}"
            )
        else:
            status = quota_snap.get("status")
            if status in {"daily_quota_exhausted", "rate_limited"}:
                if hasattr(self.gemini, "blocked_calls_skipped"):
                    self.gemini.blocked_calls_skipped += 1
                    if hasattr(self.gemini, "_persist_state"):
                        self.gemini._persist_state()
                fallback_reason = (
                    f"Gemini circuit breaker open ({status}): {self.gemini.info.readiness_detail}"
                )
            else:
                fallback_reason = "GEMINI_API_KEY not configured"

        fb_plan = await self.fallback_provider.diagnose(
            incident,
            {"history": history, "suppressed_actions": suppressed},
        )
        fb_valid, fb_val_reason = self.validator.validate(fb_plan, incident)
        dur = round((time.perf_counter() - started) * 1000.0, 2)

        if fb_valid and fb_plan is not None and fb_plan.action.type.value not in suppressed:
            meta = RoutingDecisionMetadata(
                selected_model="deterministic_fallback",
                model_version="1.0.0",
                reason=f"Deterministic fallback activated ({fallback_reason})",
                inference_duration_ms=dur,
                historical_memory_used=False,
                llm_call_avoided=not gemini_invoked,
                llm_used=gemini_invoked,
                tokens_used=self.gemini.last_tokens_used if gemini_invoked else 0,
                fallback_reason=fallback_reason,
                memory_tier=memory_tier,
                context_validation_reason=fb_val_reason,
                source_enum=PlanSource.FALLBACK,
            )
            self.registry.record_decision(incident.id, meta)
            return fb_plan, meta

        meta = RoutingDecisionMetadata(
            selected_model="escalation_required",
            model_version="1.0.0",
            reason=f"No safe automated plan available ({fallback_reason})",
            inference_duration_ms=dur,
            historical_memory_used=False,
            llm_call_avoided=not gemini_invoked,
            llm_used=gemini_invoked,
            tokens_used=self.gemini.last_tokens_used if gemini_invoked else 0,
            fallback_reason=fallback_reason,
            memory_tier=memory_tier,
            context_validation_reason=fb_val_reason,
            source_enum=PlanSource.FALLBACK,
        )
        self.registry.record_decision(incident.id, meta)
        return None, meta
