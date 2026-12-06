import React, { useMemo, useState } from "react";
import { Background, Controls, MarkerType, Position, ReactFlow, type Edge, type Node } from "@xyflow/react";
import { AlertTriangle, CheckCircle2, Clock, GitBranch, ShieldCheck } from "lucide-react";
import type { Incident, IncidentDetailResponse } from "../types/api";
import { IncidentStateBadge, SourceBadge } from "../components/StatusBadge";

interface Props {
  incidents: Incident[];
  selectedId: string | null;
  detail: IncidentDetailResponse | null;
  onSelect: (id: string) => void;
}

export function IncidentManagement({ incidents, selectedId, detail, onSelect }: Props) {
  const [filter, setFilter] = useState<"all" | "active" | "escalated" | "resolved">("all");

  const filteredIncidents = useMemo(() => {
    if (filter === "active") {
      return incidents.filter((i) => i.state !== "RESOLVED" && i.state !== "ESCALATED");
    }
    if (filter === "escalated") {
      return incidents.filter((i) => i.state === "ESCALATED" || i.state === "RECOVERY_FAILED");
    }
    if (filter === "resolved") {
      return incidents.filter((i) => i.state === "RESOLVED");
    }
    return incidents;
  }, [incidents, filter]);

  const { causalNodes, causalEdges } = useMemo(() => {
    if (!detail) return { causalNodes: [] as Node[], causalEdges: [] as Edge[] };
    const inc = detail.incident;
    const routing = detail.routing;
    const plan = detail.plan;
    const lastAttempt = detail.attempts[detail.attempts.length - 1];
    const policyEv = [...detail.timeline].reverse().find((e) => e.type === "policy_evaluated");
    const policyAllowed = policyEv ? Boolean(policyEv.detail?.allowed) : null;
    const lb = detail.latency_breakdown;
    const isRelapsed = lb?.post_recovery_status === "relapsed";

    const mkStyle = (border: string, bg = "#090909"): React.CSSProperties => ({
      background: bg,
      border: `1px solid ${border}`,
      borderRadius: 10,
      color: "#F5F5F5",
      fontSize: 11,
      padding: "10px 12px",
      width: 205,
    });

    const n: Node[] = [
      {
        id: "root",
        position: { x: 10, y: 80 },
        sourcePosition: Position.Right,
        targetPosition: Position.Left,
        style: mkStyle("#FF4057"),
        data: {
          label: (
            <div>
              <div className="text-[9px] font-mono text-[#FF4057] uppercase">Root Cause</div>
              <div className="font-semibold capitalize mt-0.5">{inc.root_service}</div>
              <div className="font-mono text-[10px] text-[#FFB020]">{inc.symptom}</div>
            </div>
          ),
        },
      },
      {
        id: "evidence",
        position: { x: 255, y: 10 },
        sourcePosition: Position.Right,
        targetPosition: Position.Left,
        style: mkStyle("#00D9FF"),
        data: {
          label: (
            <div>
              <div className="text-[9px] font-mono text-[#00D9FF] uppercase">
                Confirmed Evidence ({inc.evidence.length})
              </div>
              <div className="text-[10px] text-[#F5F5F5]/90 mt-0.5 line-clamp-2">
                {inc.evidence[0]?.detail || "Telemetry signal"}
              </div>
            </div>
          ),
        },
      },
      {
        id: "upstream",
        position: { x: 255, y: 155 },
        sourcePosition: Position.Right,
        targetPosition: Position.Left,
        style: mkStyle("#FFB020"),
        data: {
          label: (
            <div>
              <div className="text-[9px] font-mono text-[#FFB020] uppercase">Affected Path</div>
              <div className="font-mono text-[10px] text-[#F5F5F5] mt-0.5">
                {inc.affected_services.join(" → ")}
              </div>
            </div>
          ),
        },
      },
      {
        id: "intel",
        position: { x: 500, y: 10 },
        sourcePosition: Position.Right,
        targetPosition: Position.Left,
        style: mkStyle("#A78BFA"),
        data: {
          label: (
            <div>
              <div className="text-[9px] font-mono text-[#A78BFA] uppercase">
                Intelligence ({routing?.source_enum || "pending"})
              </div>
              <div className="font-mono text-[10px] text-[#F5F5F5] mt-0.5 truncate">
                {routing?.selected_model || "Pending"}
              </div>
            </div>
          ),
        },
      },
      {
        id: "policy",
        position: { x: 500, y: 155 },
        sourcePosition: Position.Right,
        targetPosition: Position.Left,
        style: mkStyle(policyAllowed === false ? "#FF4057" : "#4285FF"),
        data: {
          label: (
            <div>
              <div className="text-[9px] font-mono text-[#4285FF] uppercase">SafetyPolicy &amp; Action</div>
              <div className="font-mono text-[10px] text-[#F5F5F5] mt-0.5 truncate">
                {plan ? `${plan.action.type}(${plan.action.service})` : "Blocked / None"}
              </div>
            </div>
          ),
        },
      },
      {
        id: "outcome",
        position: { x: 745, y: 80 },
        sourcePosition: Position.Right,
        targetPosition: Position.Left,
        style: mkStyle(
          isRelapsed || inc.state === "ESCALATED"
            ? "#FF4057"
            : inc.state === "RESOLVED"
            ? "#00E59B"
            : "#00D9FF"
        ),
        data: {
          label: (
            <div>
              <div className="text-[9px] font-mono uppercase text-[#858585]">Verification Outcome</div>
              <div className="font-mono font-semibold mt-0.5">
                {isRelapsed ? "RELAPSED" : inc.state}
              </div>
              <div className="text-[10px] text-[#858585] truncate">
                {lastAttempt?.verification?.p95_ms !== undefined &&
                lastAttempt?.verification?.p95_ms !== null
                  ? `p95=${lastAttempt.verification.p95_ms.toFixed(1)}ms`
                  : lb
                  ? `${(lb.total_recovery_ms / 1000).toFixed(2)}s`
                  : "Pending"}
              </div>
            </div>
          ),
        },
      },
    ];

    const mkEdge = (s: string, t: string, color: string): Edge => ({
      id: `${s}-${t}`,
      source: s,
      target: t,
      markerEnd: { type: MarkerType.ArrowClosed, color, width: 12, height: 12 },
      style: { stroke: color, strokeWidth: 1.5 },
    });

    const e: Edge[] = [
      mkEdge("root", "evidence", "#00D9FF"),
      mkEdge("root", "upstream", "#FFB020"),
      mkEdge("evidence", "intel", "#A78BFA"),
      mkEdge("upstream", "policy", "#4285FF"),
      mkEdge("intel", "outcome", "#00E59B"),
      mkEdge("policy", "outcome", "#00E59B"),
    ];
    return { causalNodes: n, causalEdges: e };
  }, [detail]);

  return (
    <div className="grid grid-cols-1 lg:grid-cols-3 gap-5">
      {/* Left: Filterable Incident List */}
      <div className="sl-card p-4 space-y-3">
        <div className="flex items-center justify-between">
          <h2 className="text-sm font-semibold text-[#F5F5F5]">
            Incidents ({filteredIncidents.length})
          </h2>
        </div>
        <div className="flex flex-wrap gap-1 text-[10px] font-mono">
          {(["all", "active", "escalated", "resolved"] as const).map((f) => (
            <button
              key={f}
              type="button"
              onClick={() => setFilter(f)}
              className={`px-2 py-1 rounded border uppercase ${
                filter === f
                  ? "bg-[#00D9FF]/12 text-[#00D9FF] border-[#00D9FF]/40"
                  : "bg-[#050505] text-[#858585] border-[#202020] hover:text-[#F5F5F5]"
              }`}
            >
              {f}
            </button>
          ))}
        </div>

        {filteredIncidents.length === 0 ? (
          <div className="text-xs text-[#858585] py-8 text-center font-mono">
            No incidents match this filter.
          </div>
        ) : (
          <div className="space-y-2 max-h-[680px] overflow-y-auto pr-1">
            {filteredIncidents.map((inc) => {
              const active = inc.id === selectedId;
              return (
                <button
                  key={inc.id}
                  type="button"
                  onClick={() => onSelect(inc.id)}
                  className={`w-full text-left p-3 rounded-lg border transition-colors ${
                    active
                      ? "bg-[#101010] border-[#00D9FF]/50"
                      : "bg-[#050505] border-[#202020] hover:border-[#333333]"
                  }`}
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-xs font-semibold capitalize text-[#F5F5F5]">
                      {inc.root_service} · {inc.symptom}
                    </span>
                    <IncidentStateBadge state={inc.state} />
                  </div>
                  <div className="mt-1.5 flex items-center justify-between text-[10px] text-[#858585] font-mono">
                    <span>#{inc.id.slice(0, 8)}</span>
                    <span>{inc.created_at}</span>
                  </div>
                </button>
              );
            })}
          </div>
        )}
      </div>

      {/* Right: Causal Graph & Evidence & Chronological Timeline */}
      <div className="lg:col-span-2 sl-card p-5 space-y-5">
        {!detail ? (
          <div className="text-xs text-[#858585] py-16 text-center font-mono">
            Select an incident to inspect causal structure, evidence, and timeline.
          </div>
        ) : (
          <>
            <div className="flex flex-wrap items-center justify-between gap-3 border-b border-[#202020] pb-4">
              <div>
                <div className="text-[11px] font-mono text-[#858585]">
                  INCIDENT #{detail.incident.id}
                </div>
                <h2 className="text-base font-semibold text-[#F5F5F5] mt-0.5 capitalize">
                  {detail.incident.root_service} — {detail.incident.symptom}
                </h2>
              </div>
              <div className="flex items-center gap-2">
                {detail.latency_breakdown?.post_recovery_status === "relapsed" && (
                  <span className="px-2 py-0.5 rounded text-[11px] font-mono font-semibold bg-[#FF4057]/15 text-[#FF4057] border border-[#FF4057]/40">
                    RELAPSED
                  </span>
                )}
                <IncidentStateBadge state={detail.incident.state} />
              </div>
            </div>

            {/* Interactive Causal Structure Graph */}
            <div className="space-y-2">
              <div className="text-xs font-semibold text-[#F5F5F5] flex items-center gap-1.5">
                <GitBranch className="w-3.5 h-3.5 text-[#00D9FF]" />
                Causal Investigation Graph
              </div>
              <div className="h-[250px] rounded-xl bg-[#050505] border border-[#202020] overflow-hidden">
                <ReactFlow
                  nodes={causalNodes}
                  edges={causalEdges}
                  fitView
                  fitViewOptions={{ padding: 0.14 }}
                  nodesDraggable={false}
                  nodesConnectable={false}
                >
                  <Background color="#141414" gap={18} />
                  <Controls showInteractive={false} position="bottom-right" />
                </ReactFlow>
              </div>
            </div>

            <div className="grid grid-cols-2 sm:grid-cols-4 gap-2.5 text-xs">
              <MetaBox label="Root Service" value={detail.incident.root_service} />
              <MetaBox label="Affected Chain" value={detail.incident.affected_services.join(" → ")} />
              <MetaBox
                label="Version / Rev"
                value={`${detail.incident.version} / ${detail.incident.config_revision}`}
              />
              <MetaBox label="Traffic Band" value={detail.incident.context.traffic_band} />
            </div>

            <div className="text-xs sl-surface-well p-3">
              <div className="text-[#858585] text-[10px] uppercase mb-1">
                Normalized SHA-256 Fingerprint
              </div>
              <div className="font-mono text-[#00D9FF] break-all">
                {detail.incident.fingerprint}
              </div>
            </div>

            {/* Evidence vs Hypotheses Distinction */}
            <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
              <div className="sl-surface-well p-3.5 space-y-2">
                <div className="text-[11px] font-mono uppercase text-[#00E59B] flex items-center gap-1.5">
                  <CheckCircle2 className="w-3.5 h-3.5" />
                  Confirmed Evidence ({detail.incident.evidence.length})
                </div>
                <div className="space-y-1.5">
                  {detail.incident.evidence.map((ev) => (
                    <div key={ev.id} className="text-xs flex items-start gap-2">
                      <span className="px-1.5 py-0.5 rounded bg-[#101010] border border-[#202020] text-[#00D9FF] font-mono text-[10px]">
                        {ev.id}
                      </span>
                      <span className="text-[#F5F5F5]/90">{ev.detail}</span>
                    </div>
                  ))}
                </div>
              </div>

              <div className="sl-surface-well p-3.5 space-y-2">
                <div className="text-[11px] font-mono uppercase text-[#A78BFA] flex items-center gap-1.5">
                  <ShieldCheck className="w-3.5 h-3.5" />
                  Hypotheses &amp; Routing Assessment
                </div>
                {detail.plan ? (
                  <div className="space-y-1.5 text-xs">
                    <div className="flex items-center justify-between">
                      <SourceBadge source={detail.plan.source} />
                      <span className="font-mono text-[11px] text-[#00D9FF]">
                        {detail.routing?.inference_duration_ms.toFixed(1)} ms
                      </span>
                    </div>
                    <p className="text-[#F5F5F5]/90">{detail.plan.root_cause}</p>
                    {detail.routing && (
                      <p className="text-[11px] text-[#858585]">{detail.routing.reason}</p>
                    )}
                  </div>
                ) : (
                  <div className="text-xs text-[#FFB020] flex items-center gap-1.5">
                    <AlertTriangle className="w-3.5 h-3.5" />
                    No safe automated hypothesis accepted; escalated for operator review.
                  </div>
                )}
              </div>
            </div>

            {/* Chronological Investigation Timeline */}
            <div className="space-y-2">
              <h3 className="text-xs font-semibold uppercase tracking-wider text-[#858585] flex items-center gap-1.5">
                <Clock className="w-3.5 h-3.5 text-[#00D9FF]" />
                Chronological Investigation Timeline
              </h3>
              <div className="space-y-1.5 max-h-64 overflow-y-auto pr-1">
                {detail.timeline.map((ev, idx) => {
                  const prevTs = idx > 0 ? Date.parse(detail.timeline[idx - 1].timestamp) : null;
                  const curTs = Date.parse(ev.timestamp);
                  const deltaStr =
                    prevTs !== null && !Number.isNaN(curTs) && !Number.isNaN(prevTs)
                      ? `+${((curTs - prevTs) / 1000).toFixed(1)}s`
                      : "t=0";
                  return (
                    <div
                      key={ev.seq}
                      className="flex items-start justify-between gap-2 text-xs sl-surface-well px-3 py-2"
                    >
                      <div className="min-w-0">
                        <span className="font-mono text-[#00D9FF] mr-2">{ev.type}</span>
                        <span className="text-[#F5F5F5]/85 break-words font-mono text-[11px]">
                          {JSON.stringify(ev.detail)}
                        </span>
                      </div>
                      <div className="text-right shrink-0 font-mono text-[10px] text-[#858585]">
                        <div>{ev.timestamp.slice(11, 19)}Z</div>
                        <div className="text-[#00E59B]">{deltaStr}</div>
                      </div>
                    </div>
                  );
                })}
              </div>
            </div>
          </>
        )}
      </div>
    </div>
  );
}

function MetaBox({ label, value }: { label: string; value: string }) {
  return (
    <div className="sl-surface-well p-2.5">
      <div className="text-[#858585] text-[10px] uppercase">{label}</div>
      <div className="font-mono text-[#F5F5F5] mt-0.5 truncate">{value}</div>
    </div>
  );
}
