"""Safe RCAEval archive extraction and dataset inspection (Phase 2).

Extracts RE1-OB.zip and RE2-OB.zip safely with Zip Slip path-traversal protection
and inspects actual runs, services, fault categories, columns, sampling intervals,
missing values, and duplicate runs.

Generates:
  reports/dataset_inspection.md
  reports/dataset_summary.json
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import zipfile
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

import pandas as pd

FAULT_CATEGORY_MAP: dict[str, str] = {
    "cpu": "cpu_overload",
    "mem": "memory_pressure",
    "disk": "disk_stress",
    "delay": "network_delay",
    "loss": "packet_loss",
    "socket": "socket_failure",
}

SKIP_LARGE_RAW_FILES: frozenset[str] = frozenset(
    {"traces.csv", "logs.csv", "multi-source-data.zip", ".DS_Store"}
)


def safe_extract_zip(
    zip_path: Path,
    dest_dir: Path,
    *,
    include_raw_logs_traces: bool = False,
) -> list[Path]:
    """Safely extract zip archive into dest_dir, blocking path traversal (Zip Slip)."""
    if not zip_path.exists():
        raise FileNotFoundError(f"Archive not found: {zip_path}")

    dest_root = dest_dir.resolve()
    dest_root.mkdir(parents=True, exist_ok=True)
    extracted: list[Path] = []

    with zipfile.ZipFile(zip_path, "r") as zf:
        for member in zf.infolist():
            if member.is_dir():
                continue
            # Reject absolute paths or parent traversal segments explicitly
            rel_posix = member.filename.replace("\\", "/")
            if rel_posix.startswith("/") or ".." in Path(rel_posix).parts:
                raise ValueError(f"Unsafe zip member path detected: {member.filename}")

            basename = Path(rel_posix).name
            if not include_raw_logs_traces and basename in SKIP_LARGE_RAW_FILES:
                continue

            # Strip top-level RE1-OB/ or RE2-OB/ prefix if dest_dir already ends with it
            parts = list(Path(rel_posix).parts)
            if parts and parts[0].upper() in {"RE1-OB", "RE2-OB"} and dest_root.name.upper() == parts[0].upper():
                parts = parts[1:]
            if not parts:
                continue

            target = (dest_root / Path(*parts)).resolve()
            if not target.is_relative_to(dest_root):
                raise ValueError(f"Path traversal blocked for zip entry: {member.filename}")

            if target.exists() and target.stat().st_size == member.file_size:
                extracted.append(target)
                continue

            target.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(member, "r") as src, target.open("wb") as dst:
                while True:
                    chunk = src.read(1024 * 1024)
                    if not chunk:
                        break
                    dst.write(chunk)
            extracted.append(target)

    return extracted


def _parse_run_folder(folder_name: str) -> tuple[str, str, str]:
    """Parse '<service>_<fault>' into (service, raw_fault, canonical_fault)."""
    if "_" not in folder_name:
        return folder_name, "unknown", "unknown"
    svc, raw_fault = folder_name.rsplit("_", 1)
    return svc, raw_fault, FAULT_CATEGORY_MAP.get(raw_fault, raw_fault)


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(1024 * 1024)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def inspect_extracted_dataset(dataset_name: str, root_dir: Path) -> dict[str, Any]:
    """Inspect all incident runs in an extracted RE1-OB or RE2-OB directory."""
    if not root_dir.exists():
        raise FileNotFoundError(f"Extracted dataset directory missing: {root_dir}")

    runs: list[dict[str, Any]] = []
    services: Counter[str] = Counter()
    faults: Counter[str] = Counter()
    available_files: Counter[str] = Counter()
    sampling_intervals: Counter[float] = Counter()
    column_union: set[str] = set()
    column_intersection: set[str] | None = None
    missing_counts: dict[str, int] = defaultdict(int)
    file_hashes: dict[str, list[str]] = defaultdict(list)

    for case_dir in sorted(p for p in root_dir.iterdir() if p.is_dir()):
        svc, raw_fault, canonical_fault = _parse_run_folder(case_dir.name)
        for run_dir in sorted(p for p in case_dir.iterdir() if p.is_dir()):
            inject_path = run_dir / "inject_time.txt"
            if not inject_path.exists():
                continue

            for f in run_dir.iterdir():
                if f.is_file():
                    available_files[f.name] += 1

            metric_file = run_dir / ("data.csv" if (run_dir / "data.csv").exists() else "simple_metrics.csv")
            if not metric_file.exists():
                continue

            inject_ts = float(inject_path.read_text(encoding="utf-8").strip())
            df = pd.read_csv(metric_file)
            cols = set(df.columns)
            column_union |= cols
            column_intersection = cols if column_intersection is None else (column_intersection & cols)

            for c in df.columns:
                na = int(df[c].isna().sum())
                if na > 0:
                    missing_counts[c] += na

            if "time" in df.columns and len(df) > 1:
                dt = df["time"].diff().dropna()
                if not dt.empty:
                    sampling_intervals[float(dt.mode().iloc[0])] += 1

            run_hash = _sha256_file(metric_file)
            run_id = f"{dataset_name}/{case_dir.name}/{run_dir.name}"
            file_hashes[run_hash].append(run_id)

            t_min = float(df["time"].min()) if "time" in df.columns else 0.0
            t_max = float(df["time"].max()) if "time" in df.columns else 0.0

            services[svc] += 1
            faults[canonical_fault] += 1
            runs.append(
                {
                    "run_id": run_id,
                    "dataset": dataset_name,
                    "root_service": svc,
                    "raw_fault": raw_fault,
                    "fault_category": canonical_fault,
                    "run_number": run_dir.name,
                    "metric_file": str(metric_file),
                    "has_detailed_metrics_csv": (run_dir / "metrics.csv").exists(),
                    "has_tracets_lat": (run_dir / "tracets_lat.csv").exists(),
                    "has_tracets_err": (run_dir / "tracets_err.csv").exists(),
                    "has_logts": (run_dir / "logts.csv").exists(),
                    "rows": int(len(df)),
                    "start_time": t_min,
                    "end_time": t_max,
                    "inject_time": inject_ts,
                    "pre_fault_seconds": round(inject_ts - t_min, 1),
                    "post_fault_seconds": round(t_max - inject_ts, 1),
                    "metric_sha256": run_hash,
                }
            )

    duplicates = [ids for ids in file_hashes.values() if len(ids) > 1]
    return {
        "dataset": dataset_name,
        "root_dir": str(root_dir),
        "run_count": len(runs),
        "services": dict(sorted(services.items())),
        "fault_categories": dict(sorted(faults.items())),
        "available_files": dict(sorted(available_files.items())),
        "sampling_interval_modes_sec": {str(k): v for k, v in sampling_intervals.items()},
        "common_columns_count": len(column_intersection or set()),
        "union_columns_count": len(column_union),
        "common_columns": sorted(column_intersection or set()),
        "columns_with_missing_values": dict(sorted(missing_counts.items())[:25]),
        "duplicate_run_groups": duplicates,
        "runs": runs,
    }


def inspect_all(
    re1_zip: Path,
    re2_zip: Path,
    extracted_root: Path = Path("datasets/extracted"),
    reports_dir: Path = Path("reports"),
) -> dict[str, Any]:
    """Safely extract both archives (if needed) and generate dataset inspection reports."""
    re1_dir = extracted_root / "RE1-OB"
    re2_dir = extracted_root / "RE2-OB"

    safe_extract_zip(re1_zip, re1_dir, include_raw_logs_traces=False)
    safe_extract_zip(re2_zip, re2_dir, include_raw_logs_traces=False)

    re1_summary = inspect_extracted_dataset("RE1-OB", re1_dir)
    re2_summary = inspect_extracted_dataset("RE2-OB", re2_dir)

    all_hashes: dict[str, list[str]] = defaultdict(list)
    for r in re1_summary["runs"] + re2_summary["runs"]:
        all_hashes[r["metric_sha256"]].append(r["run_id"])
    cross_duplicates = [ids for ids in all_hashes.values() if len(ids) > 1]

    summary = {
        "re1_ob": {k: v for k, v in re1_summary.items() if k != "runs"},
        "re2_ob": {k: v for k, v in re2_summary.items() if k != "runs"},
        "total_runs": re1_summary["run_count"] + re2_summary["run_count"],
        "cross_dataset_duplicate_groups": cross_duplicates,
        "runs": re1_summary["runs"] + re2_summary["runs"],
    }

    reports_dir.mkdir(parents=True, exist_ok=True)
    (reports_dir / "dataset_summary.json").write_text(
        json.dumps(summary, indent=2), encoding="utf-8"
    )

    md_lines = [
        "# RCAEval Dataset Inspection Report (RE1-OB & RE2-OB)",
        "",
        f"- **Total Independent Incident Runs:** {summary['total_runs']} "
        f"(RE1-OB: {re1_summary['run_count']}, RE2-OB: {re2_summary['run_count']})",
        f"- **Cross-Dataset Duplicate Run Groups:** {len(cross_duplicates)}",
        "",
        "## RE1-OB Summary",
        f"- **Services:** `{json.dumps(re1_summary['services'])}`",
        f"- **Fault Categories:** `{json.dumps(re1_summary['fault_categories'])}`",
        f"- **Sampling Interval (sec):** `{json.dumps(re1_summary['sampling_interval_modes_sec'])}`",
        f"- **Files per run:** `{json.dumps(re1_summary['available_files'])}`",
        f"- **Common columns across all runs:** {re1_summary['common_columns_count']}",
        "",
        "## RE2-OB Summary",
        f"- **Services:** `{json.dumps(re2_summary['services'])}`",
        f"- **Fault Categories:** `{json.dumps(re2_summary['fault_categories'])}`",
        f"- **Sampling Interval (sec):** `{json.dumps(re2_summary['sampling_interval_modes_sec'])}`",
        f"- **Files per run (raw multi-GB traces.csv/logs.csv skipped during extraction):** `{json.dumps(re2_summary['available_files'])}`",
        f"- **Common columns in `simple_metrics.csv`:** {re2_summary['common_columns_count']}",
        "",
        "## Schema & Units Observations",
        "- Both RE1-OB (`data.csv`) and RE2-OB (`simple_metrics.csv`) use **1-second Unix epoch timestamps** (`time`) and explicit `inject_time.txt` Unix timestamps.",
        "- CPU (`<service>_cpu`) is percentage utilization; Memory (`<service>_mem`) is in **bytes** (normalized to MB via `/ (1024^2)`).",
        "- Latency (`<service>_latency` in RE1-OB; `<service>_latency-90` / `<service>_latency-50` in RE2-OB) is in **seconds** (normalized to ms via `* 1000.0`).",
        "- Workload (`<service>_load` in RE1-OB; `<service>_workload` in RE2-OB) measures request load per interval.",
        "- RE2-OB additionally includes `<service>_diskio`, `<service>_socket`, detailed `metrics.csv` (cAdvisor/Prometheus container network, blkio, fs, and Istio metrics), `tracets_lat.csv`, `tracets_err.csv`, and `logts.csv`.",
        "- Missing-value check: RE1-OB runs have some missing/sparse service columns depending on fault or cluster state; RE2-OB `simple_metrics.csv` omits `<service>_diskio` for services without diskio series.",
    ]
    (reports_dir / "dataset_inspection.md").write_text("\n".join(md_lines) + "\n", encoding="utf-8")
    return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Safely extract and inspect RE1-OB & RE2-OB datasets.")
    parser.add_argument("--re1", default="datasets/raw/RE1-OB.zip")
    parser.add_argument("--re2", default="datasets/raw/RE2-OB.zip")
    args = parser.parse_args()
    res = inspect_all(Path(args.re1), Path(args.re2))
    print(json.dumps({k: v for k, v in res.items() if k != "runs"}, indent=2))
