"""Anomaly detection and dependency-aware incident correlation (Developer 2)."""

from __future__ import annotations

import uuid
from typing import Callable, Optional

from backend.fingerprint import build_feature_vector, compute_fingerprint
from backend.intelligence.specialists.dependency_graph import DependencyGraphRCA
from backend.intelligence.specialists.isolation_forest import IsolationForestSpecialist
from backend.intelligence.specialists.statistical import StatisticalAnomalyDetector
from backend.intelligence.specialists.trend_predictor import ResourceTrendPredictor
from backend.schemas import (
    EvidenceItem,
    HealthState,
    Incident,
    IncidentContext,
    IncidentState,
    SCHEMA_VERSION,
    ServiceId,
    Telemetry,
    TrafficBand,
    utc_now_iso,
)
from backend.telemetry import TelemetryNormalizer


class IncidentDetector:
    """Runs statistical, ML, trend, and dependency RCA to emit correlated Incidents."""

    def __init__(
        self,
        normalizer: Optional[TelemetryNormalizer] = None,
        statistical: Optional[StatisticalAnomalyDetector] = None,
        isolation_forest: Optional[IsolationForestSpecialist] = None,
        trend_predictor: Optional[ResourceTrendPredictor] = None,
        dependency_rca: Optional[DependencyGraphRCA] = None,
        active_services_provider: Optional[Callable[[], set[str]]] = None,
    ) -> None:
        self.normalizer = normalizer or TelemetryNormalizer()
        self.statistical = statistical or StatisticalAnomalyDetector()
        self.isolation_forest = isolation_forest or IsolationForestSpecialist()
        self.trend_predictor = trend_predictor or ResourceTrendPredictor()
        self.dependency_rca = dependency_rca or DependencyGraphRCA()
        self._active_services_provider = active_services_provider

    def detect(
        self,
        samples: list[Telemetry],
        active_root_services: Optional[set[str]] = None,
    ) -> Optional[Incident]:
        """Analyze recent telemetry list and return a correlated Incident or None."""
        if not samples:
            return None

        active_roots = (
            active_root_services
            if active_root_services is not None
            else (self._active_services_provider() if self._active_services_provider else set())
        )
        has_active_incident = len(active_roots) > 0

        latest_by_service: dict[str, Telemetry] = {s.service: s for s in samples}
        baselines_by_service = {
            svc: self.normalizer.baselines(svc) for svc in latest_by_service
        }

        # Feed healthy samples to Model B (IsolationForest) only when no incident is active
        for sample in samples:
            self.isolation_forest.observe_healthy(sample, active_incident=has_active_incident)

        # Model A — Mandatory deterministic statistical anomaly detector
        stat_result = self.statistical.analyze(samples, baselines_by_service)
        anomalies: dict[str, dict] = dict(stat_result.get("anomalies") or {})

        # Corroborate single-probe downstream outage when an upstream dependent is already failing
        if anomalies:
            for svc, info in list(anomalies.items()):
                svc_sample = latest_by_service.get(svc)
                if not svc_sample:
                    continue
                for dep in svc_sample.depends_on:
                    dep_sample = latest_by_service.get(dep)
                    if dep_sample and dep_sample.health == "down" and dep not in anomalies:
                        anomalies[dep] = {
                            "service": dep,
                            "symptom": "service_down",
                            "reasons": [
                                f"{dep} health probe failed while upstream {svc} reports {info.get('symptom')}"
                            ],
                        }

        # Model B — Multivariate Isolation Forest supplement (never replaces hard outage rules)
        if not anomalies and self.isolation_forest.info.ready:
            for sample in samples:
                iso_res = self.isolation_forest.analyze(sample)
                if iso_res.get("anomalous") and (
                    (sample.error_rate or 0.0) > 0.05 or (sample.p95_ms or 0.0) > 300.0
                ):
                    anomalies[sample.service] = {
                        "service": sample.service,
                        "symptom": "multivariate_anomaly",
                        "reasons": [iso_res.get("reason", "Multivariate anomaly detected")],
                    }

        if not anomalies:
            return None

        # Model D — Dependency-aware RCA
        rca = self.dependency_rca.analyze(latest_by_service, anomalies)
        root_service = rca.get("root_service")
        if not root_service:
            return None

        # Deduplicate by root service while an incident is active
        if root_service in active_roots:
            return None

        root_sample = latest_by_service[root_service]
        affected: list[ServiceId] = list(rca.get("affected_services") or [root_service])
        symptom = str(anomalies[root_service]["symptom"])

        # Collect concrete observed evidence
        evidence: list[EvidenceItem] = []
        ev_idx = 1

        def _add_ev(kind: str, detail: str) -> None:
            nonlocal ev_idx
            evidence.append(EvidenceItem(id=f"e{ev_idx}", kind=kind, detail=detail))  # type: ignore[arg-type]
            ev_idx += 1

        for reason in anomalies[root_service].get("reasons", []):
            ev_kind = "health" if symptom == "service_down" else "metric"
            _add_ev(ev_kind, reason)

        if root_sample.log_signatures:
            _add_ev("log", f"{root_service} log_signatures={root_sample.log_signatures}")

        if root_sample.version != "v1":
            _add_ev("deployment", f"{root_service} running version={root_sample.version}")

        if root_sample.stale_metadata:
            _add_ev("deployment", f"{root_service} metadata stale while service unreachable")

        for svc in affected:
            if svc != root_service and svc in anomalies:
                _add_ev(
                    "dependency",
                    f"Upstream {svc} affected ({', '.join(anomalies[svc].get('reasons', []))})",
                )

        # Model C — Resource trend signal (advisory evidence when warning triggers)
        svc_history = self.normalizer.history(root_service)
        if svc_history:
            trend = self.trend_predictor.analyze(svc_history)
            if trend.get("warning"):
                _add_ev("trend", str(trend.get("reason")))

        dep_health: dict[str, HealthState] = {
            dep: (latest_by_service[dep].health if dep in latest_by_service else "unknown")
            for dep in root_sample.depends_on
        }
        traffic_band: TrafficBand = self.normalizer.classify_traffic_band(root_sample)
        vec, mask = build_feature_vector(root_sample, baselines_by_service.get(root_service, {}))

        fingerprint, _ = compute_fingerprint(
            service=root_service,
            version=root_sample.version,
            config_revision=root_sample.config_revision,
            symptom=symptom,
            log_signatures=root_sample.log_signatures,
            dependency_health=dep_health,
            traffic_band=traffic_band,
        )

        return Incident(
            id=str(uuid.uuid4()),
            schema_version=SCHEMA_VERSION,
            created_at=utc_now_iso(),
            state=IncidentState.DETECTED,
            root_service=root_service,  # type: ignore[arg-type]
            affected_services=affected,
            symptom=symptom,
            version=root_sample.version,
            config_revision=root_sample.config_revision,
            fingerprint=fingerprint,
            evidence=evidence,
            context=IncidentContext(
                dependency_health=dep_health,
                traffic_band=traffic_band,
                log_signatures=list(root_sample.log_signatures),
                feature_vector=vec,
                feature_mask=mask,
                root_metrics={
                    "rps": root_sample.rps,
                    "p95_ms": root_sample.p95_ms,
                    "error_rate": root_sample.error_rate,
                    "cpu_pct": root_sample.cpu_pct,
                    "memory_mb": root_sample.memory_mb,
                },
            ),
        )
