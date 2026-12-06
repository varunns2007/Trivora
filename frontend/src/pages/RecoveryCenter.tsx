import React, { useEffect, useMemo, useState } from "react";
import { CheckCircle2, Clock, ShieldAlert, ShieldCheck, Wrench, XCircle } from "lucide-react";
import { Bar, BarChart, CartesianGrid, Cell, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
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
  const [nowMs, setNowMs] = useState(() => Date.now());
  const awaitingApproval = incidents.filter((i) => i.state === "AWAITING_APPROVAL");
  const pendingAttempt =
    selectedDetail?.attempts.find((a) => a.approval === "pending") || null;
  const lb = selectedDetail?.latency_breakdown;

  useEffect(() => {
    if (lb?.post_recovery_status !== "monitoring") return;
    const t = window.setInterval(() => setNowMs(Date.now()), 500);
    return () => window.clearInterval(t);
  }, [lb?.post_recovery_status]);

  const monitorEv = useMemo(
    () =>
      selectedDetail?.timeline.find((e) => e.type === "post_recovery_monitoring") || null,
    [selectedDetail]
  );

  const monitorCountdownS = useMemo(() => {
    if (!monitorEv) return null;
    const win = Number(monitorEv.detail?.window_seconds ?? 35);
    const startMs = Date.parse(monitorEv.timestamp);
    if (Number.isNaN(startMs)) return win;
    return Math.max(0, Math.round(win - (nowMs - startMs) / 1000));
  }, [monitorEv, nowMs]);

  const waterfallData = useMemo(() => {
    if (!lb) return [];
    const probeMs = Math.max(0, lb.verification_ms - lb.readiness_ms);
    return [
      { stage: "Detection", ms: lb.detection_ms, color: "#00D9FF" },
      { stage: "RCA / Route", ms: lb.rca_ms, color: "#A78BFA" },
      { stage: "SafetyPolicy", ms: lb.policy_ms, color: "#4285FF" },
      { stage: "Execution", ms: lb.execution_ms, color: "#FFB020" },
      { stage: "Readiness", ms: lb.readiness_ms, color: "#00D9FF" },
      { stage: "6-Probe Verify", ms: probeMs, color: "#00E59B" },
      { stage: "Persistence", ms: lb.persistence_ms, color: "#E879F9" },
    ];
  }, [lb]);

  const policyEv = selectedDetail?.timeline.find((e) => e.type === "policy_evaluated");

  return (
    <div className="space-y-5">
      {/* Pending Approvals Queue */}
      <div className="sl-card p-5 space-y-4">
        <div className="flex items-center justify-between">
          <h2 className="text-sm font-semibold text-[#F5F5F5] flex items-center gap-2">
            <ShieldAlert className="w-4 h-4 text-[#FFB020]" />
            Pending Human Authorizations ({awaitingApproval.length})
          </h2>
          <span className="text-[11px] font-mono text-[#858585]">
            Protected actions require explicit operator sign-off
          </span>
        </div>

        {awaitingApproval.length === 0 ? (
          <div className="text-xs font-mono text-[#858585] sl-surface-well p-4">
            No pending approvals. Rollbacks (Orders v2 → v1) pause here for operator authorization.
          </div>
        ) : (
          <div className="space-y-2.5">
            {awaitingApproval.map((inc) => (
              <div
                key={inc.id}
                className="flex flex-wrap items-center justify-between gap-2 sl-surface-well p-3 border-[#FFB020]/35"
              >
                <div className="text-xs">
                  <span className="font-semibold text-[#F5F5F5] capitalize">
                    {inc.root_service}
                  </span>{" "}
                  · <span className="font-mono text-[#FFB020]">{inc.symptom}</span> ·{" "}
                  <span className="font-mono text-[#858585]">#{inc.id.slice(0, 8)}</span>
                </div>
                <button
                  type="button"
                  onClick={() => onSelectIncident(inc.id)}
                  className="text-xs font-mono px-3 py-1 rounded bg-[#FFB020]/15 text-[#FFB020] border border-[#FFB020]/40 hover:bg-[#FFB020]/25"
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

      {/* Recovery Latency Waterfall & Verification Profile / Post-Recovery Status */}
      {selectedDetail && (
        <div className="grid grid-cols-1 lg:grid-cols-3 gap-4">
          <div className="lg:col-span-2 sl-card p-5 space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h3 className="text-sm font-semibold text-[#F5F5F5] flex items-center gap-2">
                <Clock className="w-4 h-4 text-[#00D9FF]" />
                Recovery Latency Waterfall (#{selectedDetail.incident.id.slice(0, 8)})
              </h3>
              {lb && (
                <span className="font-mono text-xs text-[#00E59B]">
                  End-to-End: {(lb.total_recovery_ms / 1000).toFixed(2)}s
                </span>
              )}
            </div>
            <div className="h-52">
              {waterfallData.length === 0 ? (
                <div className="h-full sl-surface-well flex items-center justify-center text-xs font-mono text-[#858585]">
                  No completed recovery waterfall recorded for this incident yet.
                </div>
              ) : (
                <ResponsiveContainer width="100%" height="100%">
                  <BarChart data={waterfallData}>
                    <CartesianGrid stroke="#161616" strokeDasharray="3 3" />
                    <XAxis dataKey="stage" stroke="#858585" fontSize={10} />
                    <YAxis stroke="#858585" fontSize={10} unit="ms" />
                    <Tooltip
                      contentStyle={{
                        backgroundColor: "#090909",
                        borderColor: "#262626",
                        fontSize: "11px",
                      }}
                    />
                    <Bar dataKey="ms" name="Stage Duration (ms)" radius={[4, 4, 0, 0]}>
                      {waterfallData.map((d, i) => (
                        <Cell key={i} fill={d.color} />
                      ))}
                    </Bar>
                  </BarChart>
                </ResponsiveContainer>
              )}
            </div>
          </div>

          <div className="sl-card p-5 space-y-3">
            <h3 className="text-sm font-semibold text-[#F5F5F5] flex items-center gap-2">
              <ShieldCheck className="w-4 h-4 text-[#00E59B]" />
              Policy &amp; Sustained Monitor
            </h3>
            <div className="space-y-2 text-xs">
              <div className="sl-surface-well p-3">
                <div className="text-[10px] font-mono text-[#858585] uppercase">SafetyPolicy</div>
                <div className="font-mono text-[#F5F5F5] mt-0.5">
                  {policyEv ? String(policyEv.detail?.reason || "Authorized") : "Pending"}
                </div>
              </div>
              <div className="sl-surface-well p-3">
                <div className="text-[10px] font-mono text-[#858585] uppercase">
                  Verification Profile
                </div>
                <div className="font-mono text-[#00D9FF] mt-0.5 uppercase">
                  {lb?.verification_profile || "standard"}{" "}
                  {lb?.extended_verification ? "(Auto-Extended)" : ""}
                </div>
              </div>
              <div className="sl-surface-well p-3">
                <div className="text-[10px] font-mono text-[#858585] uppercase">
                  Post-Recovery Status
                </div>
                <div
                  className={`font-mono font-semibold mt-0.5 ${
                    lb?.post_recovery_status === "relapsed"
                      ? "text-[#FF4057]"
                      : lb?.post_recovery_status === "sustained"
                      ? "text-[#00E59B]"
                      : "text-[#FFB020]"
                  }`}
                >
                  {lb?.post_recovery_status === "monitoring" && monitorCountdownS !== null
                    ? `Monitoring (${monitorCountdownS}s remaining)`
                    : (lb?.post_recovery_status || "Pending").toUpperCase()}
                </div>
              </div>
            </div>
          </div>
        </div>
      )}

      {/* Attempts & 6-Probe Verification Grid */}
      <div className="sl-card p-5 space-y-4">
        <div className="flex items-center justify-between">
          <h2 className="text-sm font-semibold text-[#F5F5F5] flex items-center gap-2">
            <Wrench className="w-4 h-4 text-[#00D9FF]" />
            Recovery Execution &amp; Verification Probes
          </h2>
          {selectedDetail && <IncidentStateBadge state={selectedDetail.incident.state} />}
        </div>

        {!selectedDetail?.attempts?.length ? (
          <div className="text-xs font-mono text-[#858585]">
            No recovery attempts recorded for the selected incident yet.
          </div>
        ) : (
          <div className="space-y-4">
            {selectedDetail.attempts.map((att) => (
              <div key={att.id} className="sl-surface-well p-4 space-y-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex items-center gap-2.5 text-xs">
                    <span className="px-2 py-0.5 rounded bg-[#101010] border border-[#202020] text-[#F5F5F5] font-mono">
                      Attempt #{att.attempt_number}
                    </span>
                    <span className="font-mono text-[#00D9FF] font-semibold">
                      {att.action.type}({att.action.service}
                      {att.action.target_version ? `, ${att.action.target_version}` : ""})
                    </span>
                    <SourceBadge source={att.source} />
                  </div>
                  <div className="flex items-center gap-2 text-xs font-mono">
                    <span className="text-[#858585]">
                      approval: <span className="text-[#F5F5F5]">{att.approval}</span>
                    </span>
                    <span
                      className={`px-2 py-0.5 rounded border text-[10px] ${
                        att.status === "succeeded"
                          ? "bg-[#00E59B]/10 text-[#00E59B] border-[#00E59B]/35"
                          : att.status === "failed"
                          ? "bg-[#FF4057]/12 text-[#FF4057] border-[#FF4057]/35"
                          : "bg-[#00D9FF]/12 text-[#00D9FF] border-[#00D9FF]/35"
                      }`}
                    >
                      {att.status.toUpperCase()}
                    </span>
                  </div>
                </div>

                {att.execution_detail && (
                  <div className="text-xs font-mono text-[#858585]">
                    Executor: <span className="text-[#F5F5F5]">{att.execution_detail}</span>
                  </div>
                )}

                {att.verification && (
                  <div className="rounded-lg bg-[#090909] border border-[#202020] p-3.5 space-y-2.5">
                    <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
                      <span className="flex items-center gap-1.5 font-medium text-[#F5F5F5]">
                        {att.verification.ok ? (
                          <CheckCircle2 className="w-4 h-4 text-[#00E59B]" />
                        ) : (
                          <XCircle className="w-4 h-4 text-[#FF4057]" />
                        )}
                        {att.verification.reason}
                      </span>
                      {att.verification.p95_ms !== undefined &&
                        att.verification.p95_ms !== null && (
                          <span className="font-mono text-[#00D9FF]">
                            p95={att.verification.p95_ms.toFixed(1)}ms
                          </span>
                        )}
                    </div>

                    {att.verification.samples && att.verification.samples.length > 0 && (
                      <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-6 gap-2 pt-1">
                        {att.verification.samples.map((s) => (
                          <div
                            key={s.probe}
                            className={`rounded-lg px-2.5 py-2 text-[11px] font-mono border ${
                              s.ok
                                ? "bg-[#00E59B]/10 border-[#00E59B]/30 text-[#00E59B]"
                                : "bg-[#FF4057]/12 border-[#FF4057]/35 text-[#FF4057]"
                            }`}
                          >
                            <div className="flex items-center justify-between">
                              <span>Probe #{s.probe}</span>
                              <span>{s.ok ? "OK" : "FAIL"}</span>
                            </div>
                            <div className="text-[#F5F5F5] mt-0.5">
                              {s.latency_ms.toFixed(1)}ms
                            </div>
                            {s.error && (
                              <div className="text-[9px] text-[#FF4057] truncate mt-0.5">
                                {s.error}
                              </div>
                            )}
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
