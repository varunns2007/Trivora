import React, { useState } from "react";
import { AlertTriangle, CheckCircle2, ShieldAlert, XCircle } from "lucide-react";
import { api } from "../services/api";
import type { AttemptRecord, Incident, Plan } from "../types/api";

interface Props {
  incident: Incident;
  attempt: AttemptRecord;
  plan: Plan | null;
  onDecided: () => void;
}

export function ApprovalCard({ incident, attempt, plan, onDecided }: Props) {
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [decided, setDecided] = useState(attempt.approval !== "pending");

  const handleDecision = async (decision: "approve" | "deny") => {
    setSubmitting(true);
    setError(null);
    try {
      await api.submitApproval(incident.id, attempt.id, decision);
      setDecided(true);
      onDecided();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Approval failed");
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="rounded-xl border border-[#FFB020]/40 bg-[#101010] p-4 space-y-3 shadow-[0_0_24px_rgba(255,176,32,0.06)]">
      <div className="flex items-start justify-between gap-3">
        <div className="flex items-center gap-2 text-[#FFB020] font-semibold text-sm">
          <ShieldAlert className="w-4 h-4 shrink-0" />
          Human Authorization Required (Protected Action)
        </div>
        <span className="text-[11px] font-mono text-[#FFB020]">
          attempt #{attempt.id.slice(0, 8)}
        </span>
      </div>

      <div className="grid grid-cols-1 sm:grid-cols-3 gap-2 text-xs">
        <div className="sl-surface-well p-2.5">
          <div className="text-[#858585] text-[10px] uppercase">Action</div>
          <div className="font-mono text-[#F5F5F5] mt-0.5 uppercase font-semibold">
            {attempt.action.type}
          </div>
        </div>
        <div className="sl-surface-well p-2.5">
          <div className="text-[#858585] text-[10px] uppercase">Target Service</div>
          <div className="font-mono text-[#F5F5F5] mt-0.5">{attempt.action.service}</div>
        </div>
        <div className="sl-surface-well p-2.5">
          <div className="text-[#858585] text-[10px] uppercase">Target Version</div>
          <div className="font-mono text-[#00D9FF] mt-0.5">
            {attempt.action.target_version || "—"}
          </div>
        </div>
      </div>

      {plan?.root_cause && (
        <div className="text-xs text-[#F5F5F5]/90 sl-surface-well p-2.5">
          <span className="text-[#858585]">Diagnosis: </span>
          {plan.root_cause}
        </div>
      )}

      {attempt.approval_expires_at && (
        <div className="text-[11px] text-[#858585] flex items-center gap-1.5">
          <AlertTriangle className="w-3.5 h-3.5 text-[#FFB020]" />
          Expires at <span className="font-mono text-[#F5F5F5]">{attempt.approval_expires_at}</span>
        </div>
      )}

      {error && (
        <div className="text-xs text-[#FF4057] bg-[#FF4057]/10 border border-[#FF4057]/35 rounded-lg px-3 py-2">
          {error}
        </div>
      )}

      <div className="flex items-center gap-2.5 pt-1">
        <button
          type="button"
          disabled={submitting || decided}
          onClick={() => void handleDecision("approve")}
          className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-lg text-xs font-semibold bg-[#00E59B] hover:bg-[#00E59B]/90 text-black disabled:opacity-40 disabled:cursor-not-allowed transition-colors"
        >
          <CheckCircle2 className="w-3.5 h-3.5" />
          Approve &amp; Execute
        </button>
        <button
          type="button"
          disabled={submitting || decided}
          onClick={() => void handleDecision("deny")}
          className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-lg text-xs font-semibold bg-[#FF4057]/15 hover:bg-[#FF4057]/25 border border-[#FF4057]/40 text-[#FF4057] disabled:opacity-40 disabled:cursor-not-allowed transition-colors"
        >
          <XCircle className="w-3.5 h-3.5" />
          Deny &amp; Escalate
        </button>
      </div>
    </div>
  );
}
