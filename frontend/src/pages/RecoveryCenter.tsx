import React from "react";
import { CheckCircle2, ShieldAlert, Wrench, XCircle } from "lucide-react";
import type { Incident, IncidentDetailResponse } from "../types/api";
import { ApprovalCard } from "../components/ApprovalCard";
import { IncidentStateBadge, SourceBadge } from "../components/StatusBadge";

interface Props {
  incidents: Incident[];
  selectedDetail: IncidentDetailResponse | null;
  onSelectIncident: (id: string) => void;
  onRefresh: () => void;
}

export function RecoveryCenter({
  incidents,
  selectedDetail,
  onSelectIncident,
  onRefresh,
}: Props) {
  const awaitingApproval = incidents.filter((i) => i.state === "AWAITING_APPROVAL");
  const pendingAttempt =
    selectedDetail?.attempts.find((a) => a.approval === "pending") || null;

  return (
    <div className="space-y-6">
      {/* Pending Approvals Banner */}
      <div className="rounded-xl bg-[#0b1220] border border-slate-800 p-5 space-y-4">
        <div className="flex items-center justify-between">
          <h2 className="text-sm font-semibold text-slate-100 flex items-center gap-2">
            <ShieldAlert className="w-4 h-4 text-amber-400" />
            Pending Human Authorizations ({awaitingApproval.length})
          </h2>
        </div>

        {awaitingApproval.length === 0 ? (
          <div className="text-xs text-slate-500 bg-[#060b14] rounded-lg p-4 border border-slate-800">
            No pending approvals. High-risk operations (such as service rollbacks) appear here for explicit sign-off.
          </div>
        ) : (
          <div className="space-y-3">
            {awaitingApproval.map((inc) => (
              <div
                key={inc.id}
                className="flex flex-wrap items-center justify-between gap-2 bg-[#060b14] rounded-lg p-3 border border-amber-500/30"
              >
                <div className="text-xs">
                  <span className="font-semibold text-slate-100 capitalize">
                    {inc.root_service}
                  </span>{" "}
                  · <span className="font-mono text-amber-300">{inc.symptom}</span> ·{" "}
                  <span className="font-mono text-slate-400">{inc.id.slice(0, 8)}</span>
                </div>
                <button
                  type="button"
                  onClick={() => onSelectIncident(inc.id)}
                  className="text-xs px-3 py-1 rounded-md bg-amber-500/20 text-amber-200 border border-amber-500/40 hover:bg-amber-500/30"
                >
                  Inspect &amp; Decide
                </button>
              </div>
            ))}
          </div>
        )}

        {selectedDetail &&
          selectedDetail.incident.state === "AWAITING_APPROVAL" &&
          pendingAttempt && (
            <ApprovalCard
              incident={selectedDetail.incident}
              attempt={pendingAttempt}
              plan={selectedDetail.plan}
              onDecided={onRefresh}
            />
          )}
      </div>

      {/* Recovery Attempts & Independent Verification Details */}
      <div className="rounded-xl bg-[#0b1220] border border-slate-800 p-5 space-y-4">
        <div className="flex items-center justify-between">
          <h2 className="text-sm font-semibold text-slate-100 flex items-center gap-2">
            <Wrench className="w-4 h-4 text-cyan-400" />
            Recovery Execution &amp; Verification Attempts
          </h2>
          {selectedDetail && <IncidentStateBadge state={selectedDetail.incident.state} />}
        </div>

        {!selectedDetail?.attempts?.length ? (
          <div className="text-xs text-slate-500">
            No recovery attempts recorded for the selected incident yet.
          </div>
        ) : (
          <div className="space-y-4">
            {selectedDetail.attempts.map((att) => (
              <div
                key={att.id}
                className="rounded-xl bg-[#060b14] border border-slate-800 p-4 space-y-3"
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex items-center gap-2.5 text-xs">
                    <span className="px-2 py-0.5 rounded bg-slate-800 text-slate-200 font-mono">
                      Attempt #{att.attempt_number}
                    </span>
                    <span className="font-mono text-cyan-300 font-semibold">
                      {att.action.type}({att.action.service}
                      {att.action.target_version ? `, ${att.action.target_version}` : ""})
                    </span>
                    <SourceBadge source={att.source} />
                  </div>
                  <div className="flex items-center gap-2 text-xs">
                    <span className="text-slate-400">
                      Approval: <span className="font-mono text-slate-200">{att.approval}</span>
                    </span>
                    <span
                      className={`px-2 py-0.5 rounded font-mono text-[11px] ${
                        att.status === "succeeded"
                          ? "bg-emerald-500/15 text-emerald-300"
                          : att.status === "failed"
                          ? "bg-rose-500/15 text-rose-300"
                          : "bg-cyan-500/15 text-cyan-300"
                      }`}
                    >
                      {att.status}
                    </span>
                  </div>
                </div>

                {att.execution_detail && (
                  <div className="text-xs text-slate-300">
                    <span className="text-slate-500">Executor: </span>
                    {att.execution_detail}
                  </div>
                )}

                {att.verification && (
                  <div className="rounded-lg bg-[#0b1220] border border-slate-800 p-3 space-y-2">
                    <div className="flex items-center justify-between text-xs">
                      <span className="flex items-center gap-1.5 font-medium">
                        {att.verification.ok ? (
                          <CheckCircle2 className="w-4 h-4 text-emerald-400" />
                        ) : (
                          <XCircle className="w-4 h-4 text-rose-400" />
                        )}
                        Independent Verification: {att.verification.reason}
                      </span>
                      {att.verification.p95_ms !== undefined &&
                        att.verification.p95_ms !== null && (
                          <span className="font-mono text-cyan-300">
                            p95: {att.verification.p95_ms.toFixed(1)}ms
                          </span>
                        )}
                    </div>

                    {att.verification.samples && att.verification.samples.length > 0 && (
                      <div className="grid grid-cols-3 sm:grid-cols-6 gap-1.5 pt-1">
                        {att.verification.samples.map((s) => (
                          <div
                            key={s.probe}
                            className={`rounded px-2 py-1 text-[11px] font-mono border ${
                              s.ok
                                ? "bg-emerald-500/10 border-emerald-500/30 text-emerald-300"
                                : "bg-rose-500/10 border-rose-500/30 text-rose-300"
                            }`}
                          >
                            #{s.probe} {s.latency_ms.toFixed(0)}ms
                          </div>
                        ))}
                      </div>
                    )}
                  </div>
                )}
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}
