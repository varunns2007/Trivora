"""Model D — Dependency-aware root cause engine using NetworkX."""

from __future__ import annotations

from typing import Any

import networkx as nx

from backend.intelligence.interfaces import BaseSpecialist, ModelInstrumentation
from backend.schemas import ServiceId, Telemetry


class DependencyGraphRCA(BaseSpecialist):
    """Traverses Gateway -> Orders -> Inventory to isolate root cause from cascading symptoms."""

    def __init__(self) -> None:
        self.info = ModelInstrumentation(
            model_id="dependency_graph_rca",
            display_name="Model D: Dependency-Aware RCA Engine",
            category="Cascading microservice failure correlation",
            kind="deterministic",
            provider="networkx",
            version="3.4.2",
            input_schema="Telemetry map + failing services",
            output_schema="dict[root_service, affected_services, chain]",
            timeout_seconds=0.5,
            evidence_requirements=["depends_on", "anomalous_services"],
            available=True,
            ready=True,
            readiness_detail="NetworkX directed dependency graph traversal ready",
        )

    def analyze(
        self,
        latest_by_service: dict[str, Telemetry],
        anomalous_services: dict[str, dict[str, Any]],
    ) -> dict[str, Any]:
        return self.timed_call(self._analyze_impl, latest_by_service, anomalous_services)

    def _analyze_impl(
        self,
        latest_by_service: dict[str, Telemetry],
        anomalous_services: dict[str, dict[str, Any]],
    ) -> dict[str, Any]:
        graph = nx.DiGraph()
        for svc, sample in latest_by_service.items():
            graph.add_node(svc)
            for dep in sample.depends_on:
                graph.add_edge(svc, dep)

        if not anomalous_services:
            return {"root_service": None, "affected_services": [], "reason": "No anomalies"}

        failing = set(anomalous_services.keys())

        # Prefer the deepest downstream failing service that has evidence of direct failure
        # If multiple services fail and u -> v where v is failing, u's failure may be cascading from v.
        candidates: list[str] = []
        for svc in failing:
            downstream_failing = [
                desc for desc in nx.descendants(graph, svc) if desc in failing
            ]
            if not downstream_failing:
                candidates.append(svc)

        if not candidates:
            candidates = list(failing)

        # Tie-breaker priority: down service > orders v2 checkout error > deepest topological order
        def _priority(svc: str) -> tuple[int, int, int]:
            sample = latest_by_service.get(svc)
            is_down = 1 if (sample and sample.health == "down") else 0
            is_checkout_v2 = (
                1
                if (sample and sample.version == "v2" and "checkout_handler_error" in sample.log_signatures)
                else 0
            )
            depth = len(nx.ancestors(graph, svc)) if svc in graph else 0
            return (is_down, is_checkout_v2, depth)

        root_service = max(candidates, key=_priority)

        # Affected services = root_service + all upstream ancestors that are anomalous (or depend on root)
        affected: list[ServiceId] = []
        if root_service in graph:
            ancestors = nx.ancestors(graph, root_service)
            for svc in ("gateway", "orders", "inventory"):
                if svc == root_service or (svc in ancestors and (svc in failing or latest_by_service.get(root_service, None) and latest_by_service[root_service].health == "down")):
                    affected.append(svc)  # type: ignore[arg-type]
        if root_service not in affected:
            affected.append(root_service)  # type: ignore[arg-type]

        return {
            "root_service": root_service,
            "affected_services": affected,
            "reason": (
                f"Dependency traversal isolated {root_service} as downstream root cause; "
                f"affected path={affected}"
            ),
        }
