"""Hierarchical Operational Memory: L1 exact cache, L2 similarity, L3 persistence & negative memory (Developer 3)."""

from __future__ import annotations

import os
import threading
from typing import Any, Optional

from cachetools import TTLCache

from backend.db import OperationalDB
from backend.intelligence.specialists.similarity import SimilaritySpecialist
from backend.schemas import ActionType, Incident, Plan, PlanSource


class HierarchicalMemory:
    """Manages L1 TTLCache, L2 cosine similarity lookup, trust promotion, and negative memory."""

    def __init__(
        self,
        db: OperationalDB,
        similarity: Optional[SimilaritySpecialist] = None,
        l1_maxsize: Optional[int] = None,
        l1_ttl: Optional[int] = None,
        promotion_policy: Optional[str] = None,
    ) -> None:
        self.db = db
        self.similarity = similarity or SimilaritySpecialist(
            threshold=float(os.getenv("L2_SIMILARITY_THRESHOLD", "0.90"))
        )
        self.l1_maxsize = l1_maxsize or int(os.getenv("L1_MAXSIZE", "256"))
        self.l1_ttl = l1_ttl or int(os.getenv("L1_TTL_SECONDS", "900"))
        self.promotion_policy = (
            promotion_policy or os.getenv("PROMOTION_POLICY", "mvp")
        ).strip().lower()

        self._lock = threading.RLock()
        self.l1_cache: TTLCache[str, dict[str, Any]] = TTLCache(
            maxsize=self.l1_maxsize, ttl=self.l1_ttl
        )
        self._last_validation_log: list[dict[str, Any]] = []
        self.rebuild_l1_from_db()

    @staticmethod
    def action_key(plan: Plan) -> str:
        target = plan.action.target_version or ""
        return f"{plan.action.type.value}:{plan.action.service}:{target}"

    def is_eligible_for_l1(self, record: dict[str, Any]) -> bool:
        """Check whether an L3 knowledge entry qualifies for L1 caching under active policy."""
        successes = int(record.get("successes", 0))
        failures = int(record.get("failures", 0))
        trust = float(record.get("trust_score", 0.0))
        if record.get("last_outcome") == "failure":
            return False
        if failures > successes:
            return False
        if self.promotion_policy == "enhanced":
            return successes >= 3 and trust >= 0.80
        # Default MVP policy: 1 verified success qualifies eligible action
        return successes >= 1 and trust >= 0.50

    def rebuild_l1_from_db(self) -> int:
        """Reconstruct eligible L1 entries from L3 SQLite on controller startup."""
        with self._lock:
            self.l1_cache.clear()
            records = self.db.list_knowledge()
            count = 0
            # Keep highest-trust eligible entry per fingerprint
            best_by_fp: dict[str, dict[str, Any]] = {}
            for rec in records:
                if not self.is_eligible_for_l1(rec):
                    continue
                fp = rec["fingerprint"]
                prev = best_by_fp.get(fp)
                if prev is None or rec["trust_score"] > prev["trust_score"]:
                    best_by_fp[fp] = rec
            for fp, rec in best_by_fp.items():
                self.l1_cache[fp] = rec
                count += 1
            return count

    def validate_context(
        self, candidate: dict[str, Any], incident: Incident
    ) -> tuple[bool, str]:
        """Validate that historical knowledge matches current operational context & negative memory."""
        if candidate.get("service") != incident.root_service:
            return False, f"Service mismatch ({candidate.get('service')} != {incident.root_service})"
        if candidate.get("version") != incident.version:
            return False, f"Version mismatch ({candidate.get('version')} != {incident.version})"
        if candidate.get("config_revision") != incident.config_revision:
            return False, (
                f"Config revision mismatch ({candidate.get('config_revision')} != {incident.config_revision})"
            )

        cand_ctx = candidate.get("context") or {}
        if incident.context.traffic_band == "unknown":
            return False, "Unknown current traffic band blocks direct historical reuse"

        if cand_ctx.get("dependency_health") != incident.context.dependency_health:
            return False, (
                f"Dependency health changed ({cand_ctx.get('dependency_health')} != {incident.context.dependency_health})"
            )

        cand_sigs = set(cand_ctx.get("log_signatures") or [])
        curr_sigs = set(incident.context.log_signatures)
        if cand_sigs != curr_sigs:
            return False, f"Causal log signatures changed ({sorted(cand_sigs)} != {sorted(curr_sigs)})"

        if candidate.get("last_outcome") == "failure":
            return False, "Candidate suppressed by negative memory (recent failure)"

        if int(candidate.get("failures", 0)) > int(candidate.get("successes", 0)):
            return False, "Candidate failures exceed successes"

        plan = Plan.model_validate(candidate["plan"])
        if plan.action.type == ActionType.SCALE:
            return False, "Scale action disabled in P0"

        return True, "Context, version, dependencies, and reliability validated"

    def suppressed_actions(self, incident: Incident) -> set[str]:
        """Return action types previously failed in the equivalent context (fingerprint)."""
        records = self.db.list_knowledge(fingerprint=incident.fingerprint)
        suppressed: set[str] = set()
        for rec in records:
            if rec.get("last_outcome") == "failure" or int(rec.get("failures", 0)) > int(
                rec.get("successes", 0)
            ):
                action_type = str(rec["action_key"]).split(":", 1)[0]
                suppressed.add(action_type)
        return suppressed

    def lookup(self, incident: Incident) -> dict[str, Any]:
        """Contract C D3 lookup(incident): checks L1 exact cache then L2 similarity."""
        with self._lock:
            entry = self.l1_cache.get(incident.fingerprint)

        if entry is not None:
            ok, reason = self.validate_context(entry, incident)
            if ok:
                plan = Plan.model_validate(entry["plan"]).model_copy(
                    update={
                        "incident_id": incident.id,
                        "evidence_ids": [ev.id for ev in incident.evidence],
                        "source": PlanSource.L1,
                    }
                )
                self.db.increment_counter("l1_hits", 1)
                self.db.increment_counter("llm_calls_avoided", 1)
                self._record_validation_audit(incident.id, "l1", True, reason, entry)
                return {"tier": "l1", "plan": plan, "reason": reason, "entry": entry}

            # Context mismatch or negative memory -> invalidate L1 entry
            self.invalidate(incident.fingerprint, reason=reason, incident_id=incident.id)
            self.db.increment_counter("l1_misses", 1)
            self._record_validation_audit(incident.id, "l1", False, reason, entry)
        else:
            self.db.increment_counter("l1_misses", 1)

        # L2 similarity lookup against context-compatible L3 knowledge
        # Pre-filter compatible records BEFORE similarity ranking so incompatible
        # high-cosine entries cannot shadow valid L2 matches.
        all_records = [
            rec
            for rec in self.db.list_knowledge(service=incident.root_service)
            if rec.get("last_outcome") != "failure" and int(rec.get("successes", 0)) >= 1
        ]
        compatible_records: list[dict[str, Any]] = []
        rejected_records: list[tuple[dict[str, Any], str]] = []
        for rec in all_records:
            ok, val_reason = self.validate_context(rec, incident)
            if ok:
                compatible_records.append(rec)
            else:
                rejected_records.append((rec, val_reason))

        sim_res = self.similarity.analyze(incident, compatible_records)
        if sim_res.get("matched") and sim_res.get("candidate") is not None:
            cand = sim_res["candidate"]
            ok, reason = self.validate_context(cand, incident)
            if ok:
                plan = Plan.model_validate(cand["plan"]).model_copy(
                    update={
                        "incident_id": incident.id,
                        "evidence_ids": [ev.id for ev in incident.evidence],
                        "source": PlanSource.L2,
                    }
                )
                self.db.increment_counter("l2_hits", 1)
                self.db.increment_counter("llm_calls_avoided", 1)
                self._record_validation_audit(
                    incident.id, "l2", True, f"{sim_res['reason']}; {reason}", cand
                )
                return {
                    "tier": "l2",
                    "plan": plan,
                    "reason": f"{sim_res['reason']}; {reason}",
                    "similarity_score": sim_res.get("score"),
                    "entry": cand,
                }
            self._record_validation_audit(incident.id, "l2", False, reason, cand)
        elif rejected_records:
            # Preserve validation audit trail when an L3 candidate existed but was rejected
            best_rej = self.similarity.analyze(incident, [r for r, _ in rejected_records])
            cand_rej = best_rej.get("candidate")
            if cand_rej is not None:
                rej_reason = next(
                    (rr for rec, rr in rejected_records if rec is cand_rej),
                    "Context validation rejected candidate",
                )
                self._record_validation_audit(incident.id, "l2", False, rej_reason, cand_rej)
                sim_res = {**sim_res, "score": best_rej.get("score"), "reason": rej_reason}

        self.db.increment_counter("l2_misses", 1)
        return {
            "tier": "miss",
            "plan": None,
            "reason": sim_res.get("reason") or "No valid L1 or L2 historical match",
            "similarity_score": sim_res.get("score"),
        }

    def record_outcome(
        self,
        incident: Incident,
        plan: Plan,
        success: bool,
    ) -> dict[str, Any]:
        """Persist recovery outcome to L3, promote eligible L1 entry, or invalidate on failure."""
        key = self.action_key(plan)
        record = self.db.upsert_knowledge(
            fingerprint=incident.fingerprint,
            action_key=key,
            service=incident.root_service,
            version=incident.version,
            config_revision=incident.config_revision,
            context=incident.context,
            plan=plan,
            success=success,
        )

        if success:
            if self.is_eligible_for_l1(record):
                with self._lock:
                    self.l1_cache[incident.fingerprint] = record
                self.db.add_event(
                    incident.id,
                    "cache_promoted",
                    {
                        "fingerprint": incident.fingerprint,
                        "action_key": key,
                        "trust_score": record["trust_score"],
                        "policy": self.promotion_policy,
                    },
                )
        else:
            self.invalidate(
                incident.fingerprint,
                reason=f"Action {key} failed verification",
                incident_id=incident.id,
            )
            self.db.add_event(
                incident.id,
                "negative_memory_recorded",
                {
                    "fingerprint": incident.fingerprint,
                    "action_key": key,
                    "trust_score": record["trust_score"],
                    "failures": record["failures"],
                },
            )
        return record

    def invalidate(
        self,
        fingerprint: str,
        reason: str,
        incident_id: str = "system",
    ) -> bool:
        with self._lock:
            existed = fingerprint in self.l1_cache
            if existed:
                del self.l1_cache[fingerprint]
        if existed:
            self.db.add_event(
                incident_id,
                "cache_invalidated",
                {"fingerprint": fingerprint, "reason": reason},
            )
        return existed

    def _record_validation_audit(
        self,
        incident_id: str,
        tier: str,
        accepted: bool,
        reason: str,
        entry: dict[str, Any],
    ) -> None:
        item = {
            "incident_id": incident_id,
            "tier": tier,
            "accepted": accepted,
            "reason": reason,
            "fingerprint": entry.get("fingerprint"),
            "action_key": entry.get("action_key"),
            "trust_score": entry.get("trust_score"),
        }
        with self._lock:
            self._last_validation_log.insert(0, item)
            self._last_validation_log = self._last_validation_log[:50]

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            l1_entries = [
                {
                    "fingerprint": fp,
                    "action_key": rec.get("action_key"),
                    "service": rec.get("service"),
                    "version": rec.get("version"),
                    "trust_score": rec.get("trust_score"),
                    "successes": rec.get("successes"),
                    "failures": rec.get("failures"),
                    "updated_at": rec.get("updated_at"),
                }
                for fp, rec in self.l1_cache.items()
            ]
            validations = list(self._last_validation_log)
        l3_entries = self.db.list_knowledge()
        counters = self.db.get_counters()
        return {
            "policy": self.promotion_policy,
            "l1_maxsize": self.l1_maxsize,
            "l1_ttl_seconds": self.l1_ttl,
            "l2_threshold": self.similarity.threshold,
            "counters": counters,
            "l1_entries": l1_entries,
            "l3_entries": l3_entries,
            "recent_validations": validations,
        }
