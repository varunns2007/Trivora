"""Adaptive AI Model Router (Developer 2).

Selects between L1 exact memory, L2 similarity memory, specialist models (A-F),
Gemini Flash (Model G), and deterministic fallback without calling Gemini unnecessarily.
"""

from __future__ import annotations

import time
from typing import Any, Optional

from backend.ai import EvidenceValidator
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
from backend.intelligence.specialists.trend_predictor import ResourceTrendPredictor
from backend.schemas import Incident, Plan, PlanSource, RoutingDecisionMetadata


class ModelRouter:
    """Routes incidents to the optimal intelligence source and logs full routing metadata."""

    def __init__(
        self,
        registry: Optional[ModelRegistry] = None,
        gemini: Optional[GeminiProvider] = None,
        local_specialist: Optional[LocalSpecialistProvider] = None,
        fallback_provider: Optional[DeterministicFallbackProvider] = None,
        adaption_provider: Optional[AdaptionProvider] = None,
        validator: Optional[EvidenceValidator] = None,
    ) -> None:
        self.registry = registry or ModelRegistry()
        self.release_analyzer = ReleaseAnalyzerSpecialist()
        self.gemini = gemini or GeminiProvider()
        self.local_specialist = local_specialist or LocalSpecialistProvider(self.release_analyzer)
        self.fallback_provider = fallback_provider or DeterministicFallbackProvider(self.release_analyzer)
        self.adaption_provider = adaption_provider or AdaptionProvider()
        self.validator = validator or EvidenceValidator()

        # Ensure default registry entries exist
        if self.registry.get_specialist("statistical_mad") is None:
            self.registry.register_specialist(StatisticalAnomalyDetector())
        if self.registry.get_specialist("isolation_forest") is None:
            self.registry.register_specialist(IsolationForestSpecialist())
        if self.registry.get_specialist("linear_trend_predictor") is None:
            self.registry.register_specialist(ResourceTrendPredictor())
        if self.registry.get_specialist("dependency_graph_rca") is None:
            self.registry.register_specialist(DependencyGraphRCA())
        if self.registry.get_specialist("l2_cosine_similarity") is None:
            self.registry.register_specialist(SimilaritySpecialist())
        if self.registry.get_specialist("release_correlation") is None:
            self.registry.register_specialist(self.release_analyzer)
        self.random_forest = self.registry.get_specialist("random_forest_rca")
        if self.random_forest is None:
            self.random_forest = RandomForestRCASpecialist()
            self.registry.register_specialist(self.random_forest)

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
        if self.registry.get_provider("adaption_ai") is None:
            self.registry.register_provider(
                "adaption_ai", self.adaption_provider, self.adaption_provider.info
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
            )

        # ------------------------------------------------------------------
        # Mode 2: Memory-adaptive mode — Step A: L1 verified exact cache hit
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
        # Step B: L2 similarity memory (advisory candidate; requires causal match)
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
        # Step C: Deterministic specialists (Release analyzer, Outage, Latency)
        # Unless incident is unfamiliar/ambiguous where Gemini RCA adds value
        # ------------------------------------------------------------------
        if not self._is_ambiguous_or_unfamiliar(incident):
            spec_plan = await self.local_specialist.diagnose(
                incident,
                {"history": history, "suppressed_actions": suppressed},
            )
            spec_valid, val_reason = self.validator.validate(spec_plan, incident)
            if spec_valid and spec_plan is not None and spec_plan.action.type.value not in suppressed:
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
        # Step C2: Trained Random Forest RCA Classifier (if trained & ready)
        # ------------------------------------------------------------------
        if isinstance(self.random_forest, RandomForestRCASpecialist) and self.random_forest.info.ready:
            rf_res = self.random_forest.analyze(incident)
            rf_plan = rf_res.get("plan")
            if rf_res.get("matched") and rf_plan is not None:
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
        # Step D: Gemini Flash investigation (Model G) -> Deterministic fallback
        # ------------------------------------------------------------------
        return await self._invoke_gemini_or_fallback(
            incident,
            history,
            suppressed,
            started,
            reason="Unfamiliar or ambiguous operational failure routed to Gemini Flash RCA",
            memory_tier=tier,
        )

    async def _invoke_gemini_or_fallback(
        self,
        incident: Incident,
        history: list[dict[str, Any]],
        suppressed: set[str],
        started: float,
        reason: str,
        memory_tier: str = "miss",
    ) -> tuple[Optional[Plan], RoutingDecisionMetadata]:
        gemini_available = self.gemini.is_available()
        gemini_plan = None
        fallback_reason: Optional[str] = None

        if gemini_available:
            gemini_plan = await self.gemini.diagnose(
                incident,
                {"history": history, "suppressed_actions": suppressed},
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
        else:
            fallback_reason = "GEMINI_API_KEY not configured"

        # Deterministic Fallback when Gemini is unavailable, times out, or fails validation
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
                llm_call_avoided=not gemini_available,
                llm_used=gemini_available,
                tokens_used=self.gemini.last_tokens_used if gemini_available else 0,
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
            llm_call_avoided=not gemini_available,
            llm_used=gemini_available,
            tokens_used=self.gemini.last_tokens_used if gemini_available else 0,
            fallback_reason=fallback_reason,
            memory_tier=memory_tier,
            context_validation_reason=fb_val_reason,
            source_enum=PlanSource.FALLBACK,
        )
        self.registry.record_decision(incident.id, meta)
        return None, meta
