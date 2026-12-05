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
    <div className="rounded-xl border border-amber-500/40 bg-amber-950/15 p-4 space-y-3">
      <div className="flex items-start justify-between gap-3">
        <div className="flex items-center gap-2 text-amber-300 font-semibold text-sm">
          <ShieldAlert className="w-4 h-4 shrink-0" />
          Human Authorization Required
        </div>
        <span className="text-[11px] font-mono text-amber-200/80">
          attempt: {attempt.id.slice(0, 8)}
        </span>
      </div>

      <div className="grid grid-cols-1 sm:grid-cols-3 gap-2 text-xs">
        <div className="bg-[#060b14] rounded-lg p-2.5 border border-slate-800">
          <div className="text-slate-500">Action</div>
          <div className="font-mono text-slate-100 mt-0.5 uppercase">
            {attempt.action.type}
          </div>
        </div>
        <div className="bg-[#060b14] rounded-lg p-2.5 border border-slate-800">
          <div className="text-slate-500">Target Service</div>
          <div className="font-mono text-slate-100 mt-0.5">{attempt.action.service}</div>
        </div>
        <div className="bg-[#060b14] rounded-lg p-2.5 border border-slate-800">
          <div className="text-slate-500">Target Version</div>
          <div className="font-mono text-cyan-300 mt-0.5">
            {attempt.action.target_version || "—"}
          </div>
        </div>
      </div>

      {plan?.root_cause && (
        <div className="text-xs text-slate-300 bg-[#060b14] rounded-lg p-2.5 border border-slate-800">
          <span className="text-slate-500">Diagnosis: </span>
          {plan.root_cause}
        </div>
      )}

      {attempt.approval_expires_at && (
        <div className="text-[11px] text-slate-400 flex items-center gap-1.5">
          <AlertTriangle className="w-3.5 h-3.5 text-amber-400" />
          Approval expires at <span className="font-mono">{attempt.approval_expires_at}</span>
        </div>
      )}

      {error && (
        <div className="text-xs text-rose-300 bg-rose-500/10 border border-rose-500/30 rounded-lg px-3 py-2">
          {error}
        </div>
      )}

      <div className="flex items-center gap-2.5 pt-1">
        <button
          type="button"
          disabled={submitting || decided}
          onClick={() => void handleDecision("approve")}
          className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-lg text-xs font-semibold bg-emerald-600 hover:bg-emerald-500 disabled:opacity-40 disabled:cursor-not-allowed text-white transition-colors"
        >
          <CheckCircle2 className="w-3.5 h-3.5" />
          Approve &amp; Execute
        </button>
        <button
          type="button"
          disabled={submitting || decided}
          onClick={() => void handleDecision("deny")}
          className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-lg text-xs font-semibold bg-rose-600/80 hover:bg-rose-500 disabled:opacity-40 disabled:cursor-not-allowed text-white transition-colors"
        >
          <XCircle className="w-3.5 h-3.5" />
          Deny &amp; Escalate
        </button>
      </div>
    </div>
  );
}
