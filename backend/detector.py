"""Anomaly detection and dependency-aware incident correlation (Developer 2)."""

from __future__ import annotations

import os
import time
import uuid
from typing import Any, Callable, Optional

from backend.fingerprint import build_feature_vector, compute_fingerprint
from backend.intelligence.specialists.dependency_graph import DependencyGraphRCA
from backend.intelligence.specialists.isolation_forest import IsolationForestSpecialist
from backend.intelligence.specialists.statistical import StatisticalAnomalyDetector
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
from training.feature_extraction import extract_telemetry_window_features


class IncidentDetector:
    """Runs statistical, IsolationForest, and dependency RCA to emit correlated Incidents."""

    def __init__(
        self,
        normalizer: Optional[TelemetryNormalizer] = None,
        statistical: Optional[StatisticalAnomalyDetector] = None,
        isolation_forest: Optional[IsolationForestSpecialist] = None,
        dependency_rca: Optional[DependencyGraphRCA] = None,
        active_services_provider: Optional[Callable[[], set[str]]] = None,
    ) -> None:
        self.normalizer = normalizer or TelemetryNormalizer()
        self.statistical = statistical or StatisticalAnomalyDetector()
        self.isolation_forest = isolation_forest or IsolationForestSpecialist()
        self.dependency_rca = dependency_rca or DependencyGraphRCA()
        self._active_services_provider = active_services_provider
        self.last_anomalous_services: set[str] = set()
        self._last_cloud_if_ts: dict[str, float] = {}
        self._cloud_if_interval = float(os.getenv("CLOUD_IF_POLL_INTERVAL_SECONDS", "3.0"))
        self._downstream_recovery_grace_until: dict[str, float] = {}

    def mark_downstream_recovered(self, service: str, grace_seconds: float = 12.0) -> None:
        """Record temporary grace window so upstream residual 30s downstream_* errors are ignored."""
        self._downstream_recovery_grace_until[service] = time.monotonic() + grace_seconds

    def detect(
        self,
        samples: list[Telemetry],
        active_root_services: Optional[set[str]] = None,
        *,
        confirmed_down_services: Optional[set[str]] = None,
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

        # Feed healthy samples to Model B (IsolationForest) only when not using pre-trained
        # artifact and no incident is active
        for sample in samples:
            self.isolation_forest.observe_healthy(sample, active_incident=has_active_incident)

        # Event-driven Docker confirmation: when Docker reports container stopped/died AND
        # live HTTP /health confirms "down", fast-track Model A down streak corroboration.
        if confirmed_down_services:
            for svc in confirmed_down_services:
                sample = latest_by_service.get(svc)
                if sample is not None and sample.health == "down":
                    self.statistical._down_streaks[svc] = max(
                        self.statistical._down_streaks[svc],
                        max(0, self.statistical.consecutive_down_threshold - 1),
                    )

        # Model A — Mandatory deterministic statistical anomaly detector
        stat_result = self.statistical.analyze(samples, baselines_by_service)
        anomalies: dict[str, dict[str, Any]] = dict(stat_result.get("anomalies") or {})

        # Ignore residual downstream_* errors on upstream services right after a dependency recovers
        # when the upstream service's fresh recent window shows healthy traffic.
        now_grace = time.monotonic()
        for svc, info in list(anomalies.items()):
            svc_sample = latest_by_service.get(svc)
            if not svc_sample or svc_sample.health != "up":
                continue
            if svc_sample.recent_requests >= 3 and (svc_sample.recent_error_rate or 0.0) <= 0.10:
                sigs_cur = set(svc_sample.recent_log_signatures or svc_sample.log_signatures)
                only_downstream_sigs = bool(sigs_cur) and all(s.startswith("downstream_") for s in sigs_cur)
                dep_in_grace = any(
                    now_grace < self._downstream_recovery_grace_until.get(dep, 0.0)
                    for dep in svc_sample.depends_on
                )
                if only_downstream_sigs or dep_in_grace:
                    anomalies.pop(svc, None)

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

        # Model B — Isolation Forest multivariate evaluation (never replaces hard outage rules)
        iso_by_service: dict[str, dict[str, Any]] = {}
        has_hard_outage = any(info.get("symptom") == "service_down" for info in anomalies.values())
        now_mono = time.monotonic()
        if self.isolation_forest.info.ready and not has_hard_outage:
            for sample in samples:
                if sample.health == "down":
                    continue
                hist = self.normalizer.history(sample.service) or [sample]
                base_obj = self.normalizer.healthy_baseline_obj(sample.service)
                cpu_spike = (sample.cpu_pct or 0.0) > max(
                    (base_obj.cpu_median or 0.0) * 3.0, 25.0
                )
                mem_spike = base_obj.mem_median_mb is not None and (
                    sample.memory_mb or 0.0
                ) > max(base_obj.mem_median_mb * 1.4, base_obj.mem_median_mb + 30.0)
                eval_err_deg = (
                    sample.recent_error_rate
                    if sample.recent_requests >= 4 and sample.recent_error_rate is not None
                    else sample.error_rate
                )
                eval_p95_deg = (
                    sample.recent_p95_ms
                    if sample.recent_requests >= 4 and sample.recent_p95_ms is not None
                    else sample.p95_ms
                )
                service_degraded = (
                    (eval_err_deg or 0.0) > 0.05
                    or (eval_p95_deg or 0.0) > 300.0
                    or cpu_spike
                    or mem_spike
                )
                use_cloud_if = service_degraded or (
                    (now_mono - self._last_cloud_if_ts.get(sample.service, 0.0)) >= self._cloud_if_interval
                )
                if use_cloud_if:
                    self._last_cloud_if_ts[sample.service] = now_mono
                iso_res = self.isolation_forest.analyze(
                    sample,
                    history=hist,
                    baseline=base_obj,
                    use_cloud=use_cloud_if,
                )
                iso_by_service[sample.service] = iso_res
                if (
                    sample.service not in anomalies
                    and iso_res.get("anomalous")
                    and base_obj.is_ready()
                    and len(hist) >= 6
                    and service_degraded
                ):
                    anomalies[sample.service] = {
                        "service": sample.service,
                        "symptom": "multivariate_anomaly",
                        "reasons": [iso_res.get("reason", "IsolationForest flagged multivariate anomaly")],
                    }

        if not anomalies:
            self.last_anomalous_services = set()
            return None

        self.last_anomalous_services = set(anomalies.keys())

        # Model D — Dependency-aware RCA
        rca = self.dependency_rca.analyze(latest_by_service, anomalies)
        root_service = rca.get("root_service")
        if not root_service:
            return None

        # Deduplicate by root service while an incident is active, and pause upstream
        # dependents while a downstream dependency recovery/verification is already active.
        if root_service in active_roots or self._depends_on_active_root(
            root_service, latest_by_service, active_roots
        ):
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

        active_sigs = (
            root_sample.recent_log_signatures
            if (root_sample.recent_requests >= 4 and root_sample.recent_log_signatures)
            else root_sample.log_signatures
        )
        if active_sigs:
            _add_ev("log", f"{root_service} log_signatures={active_sigs}")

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

        if root_service in iso_by_service and iso_by_service[root_service].get("anomalous"):
            _add_ev("anomaly", str(iso_by_service[root_service].get("reason")))

        dep_health: dict[str, HealthState] = {
            dep: (latest_by_service[dep].health if dep in latest_by_service else "unknown")
            for dep in root_sample.depends_on
        }
        traffic_band: TrafficBand = self.normalizer.classify_traffic_band(root_sample)
        vec, mask = build_feature_vector(root_sample, baselines_by_service.get(root_service, {}))

        # Shared 25-feature vector for Random Forest classification
        root_hist = self.normalizer.history(root_service) or [root_sample]
        root_base_obj = self.normalizer.healthy_baseline_obj(root_service)
        window_feats = extract_telemetry_window_features(root_hist, root_base_obj)

        fingerprint, _ = compute_fingerprint(
            service=root_service,
            version=root_sample.version,
            config_revision=root_sample.config_revision,
            symptom=symptom,
            log_signatures=active_sigs,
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
                log_signatures=list(active_sigs),
                feature_vector=vec,
                feature_mask=mask,
                window_features=window_feats,
                isolation_forest=iso_by_service.get(root_service),
            ),
        )

    @staticmethod
    def _depends_on_active_root(
        service: str,
        latest_by_service: dict[str, Telemetry],
        active_roots: set[str],
    ) -> bool:
        if not active_roots:
            return False
        visited: set[str] = set()
        stack = (
            list(latest_by_service[service].depends_on)
            if service in latest_by_service
            else []
        )
        while stack:
            dep = stack.pop()
            if dep in visited:
                continue
            visited.add(dep)
            if dep in active_roots:
                return True
            if dep in latest_by_service:
                stack.extend(latest_by_service[dep].depends_on)
        return False
