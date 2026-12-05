"""Official Adaption AI Labs SDK wrapper (`adaption` package)."""

from __future__ import annotations

import os
import time
import uuid
from pathlib import Path
from typing import Any, Optional

DOMAIN_OBJECTIVE = (
    "Adapt the supplied cloud infrastructure incident dataset for SentinelLoop, a memory-adaptive "
    "autonomous cloud operations platform. Preserve observed telemetry, provenance/source labels, "
    "service identities, original fault labels, and ground-truth root causes. Always keep verified_recovery=false. "
    "Provide concise, evidence-grounded diagnostic explanations for CPU overload, memory pressure, "
    "disk stress, network delay, packet loss, socket failure and ambiguous incidents. Include "
    "incompatible historical knowledge, insufficient evidence, unsuccessful recovery attempts and "
    "safety-sensitive recovery recommendations. Do not alter numerical measurements. Do not fabricate "
    "verified recovery outcomes or unrestricted reasoning traces. Clearly distinguish observed records, "
    "reviewed runbook examples and generated scenarios. Produce consistent machine-readable "
    "diagnostic knowledge suitable for Gemini contextual reasoning and SentinelLoop evaluation."
)


class AdaptionClientWrapper:
    """Thin authenticated wrapper around `adaption.Adaption` enforcing explicit approval & row caps."""

    def __init__(
        self,
        api_key: Optional[str] = None,
        enabled: Optional[bool] = None,
        max_rows: Optional[int] = None,
        sdk_client: Any = None,
    ) -> None:
        self.api_key = (
            api_key if api_key is not None else os.getenv("ADAPTION_API_KEY", "").strip()
        )
        env_enabled = os.getenv("ADAPTION_ENABLED", "false").strip().lower() == "true"
        self.enabled = enabled if enabled is not None else env_enabled
        self.max_rows = max_rows or int(os.getenv("ADAPTION_MAX_ROWS", "100"))
        self._sdk_client = sdk_client

    def is_configured(self) -> bool:
        return bool(self.enabled and (self.api_key or self._sdk_client is not None))

    def _client(self) -> Any:
        if self._sdk_client is not None:
            return self._sdk_client
        if not self.is_configured():
            raise RuntimeError(
                "Adaption integration disabled or ADAPTION_API_KEY missing "
                "(set ADAPTION_ENABLED=true and ADAPTION_API_KEY)"
            )
        from adaption import Adaption

        self._sdk_client = Adaption(api_key=self.api_key)
        return self._sdk_client

    def check_connection(self) -> dict[str, Any]:
        """Verify SDK authentication without launching paid jobs."""
        if not self.enabled:
            return {
                "connected": False,
                "enabled": False,
                "reason": "ADAPTION_ENABLED=false",
            }
        if not self.api_key and self._sdk_client is None:
            return {
                "connected": False,
                "enabled": True,
                "reason": "ADAPTION_API_KEY not configured",
            }
        try:
            client = self._client()
            resp = client.datasets.list(limit=1)
            count = len(getattr(resp, "data", []) or [])
            return {
                "connected": True,
                "enabled": True,
                "visible_datasets": count,
                "reason": "Authenticated with Adaption AI Labs API",
            }
        except Exception as exc:
            return {
                "connected": False,
                "enabled": True,
                "reason": f"Adaption connection failed: {exc}",
            }

    def upload_dataset(self, path: Path, name: Optional[str] = None) -> dict[str, Any]:
        client = self._client()
        upload = client.datasets.upload_file(path, name=name or path.stem)
        dataset_id = str(upload.dataset_id)

        # Wait briefly for row indexing
        row_count = None
        for _ in range(15):
            status = client.datasets.get_status(dataset_id)
            row_count = getattr(status, "row_count", None)
            if row_count is not None:
                break
            time.sleep(1.0)

        return {"dataset_id": dataset_id, "row_count": row_count}

    @staticmethod
    def _adapt_callable(client: Any) -> Any:
        """Prefer canonical `client.datasets.adapt`, falling back to legacy `run` mocks."""
        return getattr(client.datasets, "adapt", None) or client.datasets.run

    def _resolve_capped_rows(
        self,
        client: Any,
        dataset_id: str,
        max_rows: Optional[int],
    ) -> int:
        """Clamp requested max_rows to ADAPTION_MAX_ROWS and dataset row_count."""
        capped_rows = min(int(max_rows or self.max_rows), self.max_rows)
        try:
            status = client.datasets.get_status(dataset_id)
            row_count = getattr(status, "row_count", None)
            if isinstance(row_count, int) and row_count > 0:
                capped_rows = min(capped_rows, row_count)
        except Exception:
            pass
        return capped_rows

    def estimate_job(
        self,
        dataset_id: str,
        *,
        max_rows: Optional[int] = None,
        training_type: str = "instruction_dataset",
    ) -> dict[str, Any]:
        client = self._client()
        capped_rows = self._resolve_capped_rows(client, dataset_id, max_rows)
        adapt_fn = self._adapt_callable(client)
        est = adapt_fn(
            dataset_id,
            column_mapping={"prompt": "prompt", "completion": "completion", "context": ["context"]},
            recipe_specification={
                "recipes": {
                    "deduplication": True,
                    "prompt_rephrase": True,
                    "reasoning_traces": False,
                }
            },
            brand_controls={
                "length": "concise",
                "blueprint": DOMAIN_OBJECTIVE,
            },
            job_specification={"max_rows": capped_rows},
            training_type=training_type,  # type: ignore[arg-type]
            estimate=True,
        )
        return {
            "dataset_id": dataset_id,
            "max_rows": capped_rows,
            "estimated_minutes": getattr(est, "estimated_minutes", None),
            "estimated_credits": getattr(est, "estimated_credits_consumed", None),
            "multimodal_pricing_applied": getattr(est, "multimodal_pricing_applied", False),
            "credit_multiplier": getattr(est, "credit_multiplier", None),
            "estimate": getattr(est, "estimate", True),
            "run_id": getattr(est, "run_id", None),
            "status": "estimated",
        }

    def run_adaptation(
        self,
        dataset_id: str,
        *,
        approved: bool,
        max_rows: Optional[int] = None,
        training_type: str = "instruction_dataset",
        timeout_seconds: float = 900.0,
    ) -> dict[str, Any]:
        """Launch an Adaption Adaptive Data job ONLY when explicitly approved."""
        if not approved:
            raise PermissionError(
                "Explicit operator approval is required before launching a credit-consuming Adaption run"
            )
        client = self._client()
        capped_rows = self._resolve_capped_rows(client, dataset_id, max_rows)
        adapt_fn = self._adapt_callable(client)
        job = adapt_fn(
            dataset_id,
            column_mapping={"prompt": "prompt", "completion": "completion", "context": ["context"]},
            recipe_specification={
                "recipes": {
                    "deduplication": True,
                    "prompt_rephrase": True,
                    "reasoning_traces": False,
                }
            },
            brand_controls={
                "length": "concise",
                "blueprint": DOMAIN_OBJECTIVE,
            },
            job_specification={
                "max_rows": capped_rows,
                "idempotency_key": str(uuid.uuid4()),
            },
            training_type=training_type,  # type: ignore[arg-type]
            estimate=False,
        )
        client.datasets.wait_for_completion(dataset_id, timeout=timeout_seconds)
        ds = client.datasets.get(dataset_id)
        eval_res = None
        try:
            eval_res = client.datasets.get_evaluation(dataset_id)
        except Exception:
            pass
        return {
            "dataset_id": dataset_id,
            "job_id": getattr(job, "job_id", dataset_id),
            "estimated_credits": getattr(job, "estimated_credits_consumed", None),
            "credits_consumed": getattr(ds, "credits_consumed", None),
            "row_count": getattr(ds, "row_count", None),
            "evaluation_summary": getattr(ds, "evaluation_summary", None) or eval_res,
        }

    def download_dataset(
        self,
        dataset_id: str,
        out_path: Path,
        *,
        file_format: str = "jsonl",
    ) -> Path:
        client = self._client()
        resp = client.datasets.download(dataset_id, file_format=file_format)  # type: ignore[arg-type]
        out_path.parent.mkdir(parents=True, exist_ok=True)
        content = resp.read() if hasattr(resp, "read") else bytes(resp)
        out_path.write_bytes(content)
        return out_path
