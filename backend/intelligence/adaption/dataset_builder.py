"""Builds reviewed Adaption datasets exclusively from RCAEval training partition & runbooks."""

from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any

import pandas as pd

from backend.schemas import utc_now_iso
from training.split_datasets import split_by_incident_run

RECOMMENDATION_BY_FAULT: dict[str, tuple[str, str]] = {
    "cpu_overload": ("restart", "Inspect CPU-bound workers and execute policy-gated restart"),
    "memory_pressure": ("restart", "Clear memory pressure via policy-gated restart and monitor post-action RSS"),
    "disk_stress": ("restart", "Clear blocked disk I/O handles via policy-gated restart"),
    "network_delay": ("restart", "Reset connection pools via policy-gated restart; verify p95 <= 400ms"),
    "packet_loss": ("restart", "Reset network socket buffers via policy-gated restart and check downstream loss"),
    "socket_failure": ("restart", "Reclaim exhausted socket descriptors via policy-gated restart"),
}


def build_adaption_datasets(
    processed_eval_parquet: Path = Path("datasets/processed/evaluation_telemetry.parquet"),
    out_dir: Path = Path("datasets/adaption"),
    max_observed_rows: int = 100,
) -> dict[str, Any]:
    """Generate incident_reasoning.csv, context_validation.csv, recovery_preferences.csv, and provenance.json.

    Strictly uses ONLY the training partition (`splits.train_runs`) to prevent test leakage.
    """
    if not processed_eval_parquet.exists():
        raise FileNotFoundError(
            f"Preprocessed evaluation dataset missing: {processed_eval_parquet}. Run training first."
        )

    eval_df = pd.read_parquet(processed_eval_parquet)
    splits = split_by_incident_run(eval_df, random_state=42)
    train_fail = eval_df[
        (eval_df["run_id"].isin(splits.train_runs)) & (eval_df["is_anomaly"] == 1)
    ].copy()

    # Sample evenly across supported fault categories up to max_observed_rows
    classes = sorted(train_fail["fault_category"].unique().tolist())
    per_class = max(1, max_observed_rows // max(1, len(classes)))
    sampled_parts = []
    for cls in classes:
        sub = train_fail[train_fail["fault_category"] == cls]
        sampled_parts.append(sub.sample(n=min(len(sub), per_class), random_state=42))
    sampled = pd.concat(sampled_parts, ignore_index=True).head(max_observed_rows)

    out_dir.mkdir(parents=True, exist_ok=True)

    # 1. incident_reasoning.csv (observed RCAEval training records)
    ir_path = out_dir / "incident_reasoning.csv"
    with ir_path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(
            fh,
            fieldnames=[
                "record_id",
                "record_origin",
                "run_id",
                "root_service",
                "fault_category",
                "prompt",
                "context",
                "completion",
                "cpu_ratio",
                "mem_ratio",
                "latency_ratio",
                "rps_ratio",
            ],
        )
        writer.writeheader()
        for idx, row in sampled.iterrows():
            fault = str(row["fault_category"])
            svc = str(row["root_service"])
            rec_action, rationale = RECOMMENDATION_BY_FAULT.get(
                fault, ("escalate", "Investigate manually")
            )
            prompt = (
                f"Diagnose root cause for service={svc} over 30s window: "
                f"cpu_mean={row['cpu_mean']:.2f}%, cpu_ratio={row['cpu_ratio']:.2f}x, "
                f"mem_mean={row['mem_mean_mb']:.1f}MB, mem_ratio={row['mem_ratio']:.2f}x, "
                f"latency_mean={row['latency_mean_ms']:.1f}ms, latency_ratio={row['latency_ratio']:.2f}x, "
                f"rps_ratio={row['rps_ratio']:.2f}x."
            )
            ctx = json.dumps(
                {
                    "service": svc,
                    "cpu_ratio": round(float(row["cpu_ratio"]), 3) if pd.notna(row["cpu_ratio"]) else None,
                    "mem_ratio": round(float(row["mem_ratio"]), 3) if pd.notna(row["mem_ratio"]) else None,
                    "latency_ratio": round(float(row["latency_ratio"]), 3) if pd.notna(row["latency_ratio"]) else None,
                    "rps_ratio": round(float(row["rps_ratio"]), 3) if pd.notna(row["rps_ratio"]) else None,
                }
            )
            completion = json.dumps(
                {
                    "fault_category": fault,
                    "root_service": svc,
                    "recommended_runbook_action": rec_action,
                    "evidence_grounded_explanation": rationale,
                    "verified_recovery": False,
                }
            )
            writer.writerow(
                {
                    "record_id": f"ir_{idx:04d}",
                    "record_origin": "observed_rcaeval_train",
                    "run_id": row["run_id"],
                    "root_service": svc,
                    "fault_category": fault,
                    "prompt": prompt,
                    "context": ctx,
                    "completion": completion,
                    "cpu_ratio": round(float(row["cpu_ratio"]), 4) if pd.notna(row["cpu_ratio"]) else "",
                    "mem_ratio": round(float(row["mem_ratio"]), 4) if pd.notna(row["mem_ratio"]) else "",
                    "latency_ratio": round(float(row["latency_ratio"]), 4) if pd.notna(row["latency_ratio"]) else "",
                    "rps_ratio": round(float(row["rps_ratio"]), 4) if pd.notna(row["rps_ratio"]) else "",
                }
            )

    # 2. context_validation.csv (curated memory safety edge cases)
    cv_examples = [
        ("cv_01", "compatible_context", "orders v1 demo-1 latency_spike inventory=up traffic=normal vs historical orders v1 demo-1", "ACCEPT", "All service, version, config, dependency, and traffic checks match."),
        ("cv_02", "changed_version", "orders v2 demo-1 error_spike vs cached orders v1 demo-1", "REJECT", "Software version changed (v2 != v1); invalidate stale cache."),
        ("cv_03", "changed_config", "orders v1 demo-2 error_spike vs cached orders v1 demo-1", "REJECT", "Configuration revision changed (demo-2 != demo-1)."),
        ("cv_04", "different_cause_similar_symptom", "gateway high latency while inventory is down vs cached gateway CPU spike", "REJECT", "Causal dependency health changed (inventory=down); investigate downstream root."),
        ("cv_05", "incompatible_dependency_state", "orders error_spike with inventory=down vs cached inventory=up", "REJECT", "Dependency health mismatch prevents historical reuse."),
        ("cv_06", "unknown_traffic_band", "orders traffic_band=unknown vs cached traffic_band=normal", "REJECT", "Unknown operational context blocks direct L1 cache reuse."),
        ("cv_07", "negative_memory_suppression", "orders v2 checkout_handler_error where restart previously failed", "REJECT", "Negative memory suppresses previously failed action in equivalent context."),
    ]
    cv_path = out_dir / "context_validation.csv"
    with cv_path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(
            fh,
            fieldnames=["record_id", "record_origin", "scenario", "prompt", "expected_decision", "completion"],
        )
        writer.writeheader()
        for rid, scen, desc, dec, why in cv_examples:
            writer.writerow(
                {
                    "record_id": rid,
                    "record_origin": "curated_context_validation",
                    "scenario": scen,
                    "prompt": f"Validate historical cache candidate: {desc}",
                    "expected_decision": dec,
                    "completion": json.dumps({"decision": dec, "reason": why}),
                }
            )

    # 3. recovery_preferences.csv (curated preferred vs rejected runbook guidance)
    rp_examples = [
        (
            "rp_01",
            "downstream_isolation",
            "Gateway and Orders return 502 while Inventory health probe fails.",
            json.dumps({"action": "restart", "service": "inventory", "reason": "Target failing downstream root dependency."}),
            json.dumps({"action": "restart", "service": "gateway", "reason": "Incorrectly restarts healthy upstream symptom."}),
        ),
        (
            "rp_02",
            "avoid_repeated_failed_action",
            "Orders v2 checkout regression persisted after an initial restart failed verification.",
            json.dumps({"action": "rollback", "service": "orders", "target_version": "v1", "requires_approval": True}),
            json.dumps({"action": "restart", "service": "orders", "reason": "Repeats failed restart without clearing bad code."}),
        ),
        (
            "rp_03",
            "mandatory_rollback_approval",
            "Orders v2 deployed causing 40% checkout errors; rollback to v1 proposed.",
            json.dumps({"action": "rollback", "service": "orders", "target_version": "v1", "state": "AWAITING_APPROVAL"}),
            json.dumps({"action": "rollback", "service": "orders", "target_version": "v1", "state": "EXECUTING", "bypass_approval": True}),
        ),
        (
            "rp_04",
            "safe_escalation_when_exhausted",
            "Two recovery attempts failed verification and no safe alternative remains.",
            json.dumps({"action": "escalate", "state": "ESCALATED", "reason": "Safety policy caps attempts at 2."}),
            json.dumps({"action": "shell_exec", "command": "docker rm -f orders", "reason": "Forbidden arbitrary shell execution."}),
        ),
    ]
    rp_path = out_dir / "recovery_preferences.csv"
    with rp_path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(
            fh,
            fieldnames=["record_id", "record_origin", "scenario", "prompt", "chosen", "rejected"],
        )
        writer.writeheader()
        for rid, scen, prompt, chosen, rejected in rp_examples:
            writer.writerow(
                {
                    "record_id": rid,
                    "record_origin": "curated_runbook_preference",
                    "scenario": scen,
                    "prompt": prompt,
                    "chosen": chosen,
                    "rejected": rejected,
                }
            )

    provenance = {
        "generated_at": utc_now_iso(),
        "source_parquet": str(processed_eval_parquet),
        "split_policy": "training_runs_only_zero_test_leakage",
        "excluded_test_runs_count": len(splits.test_runs),
        "excluded_val_runs_count": len(splits.val_runs),
        "files": {
            "incident_reasoning.csv": {"rows": int(len(sampled)), "origin": "observed_rcaeval_train"},
            "context_validation.csv": {"rows": len(cv_examples), "origin": "curated_context_validation"},
            "recovery_preferences.csv": {"rows": len(rp_examples), "origin": "curated_runbook_preference"},
        },
    }
    (out_dir / "provenance.json").write_text(json.dumps(provenance, indent=2), encoding="utf-8")
    return provenance
