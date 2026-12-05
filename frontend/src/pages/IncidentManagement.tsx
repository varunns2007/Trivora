import React from "react";
import type { Incident, IncidentDetailResponse } from "../types/api";
import { IncidentStateBadge, SourceBadge } from "../components/StatusBadge";

interface Props {
  incidents: Incident[];
  selectedId: string | null;
  detail: IncidentDetailResponse | null;
  onSelect: (id: string) => void;
}

export function IncidentManagement({ incidents, selectedId, detail, onSelect }: Props) {
  return (
    <div className="grid grid-cols-1 lg:grid-cols-3 gap-5">
      {/* Incident List */}
      <div className="rounded-xl bg-[#0b1220] border border-slate-800 p-4 space-y-3">
        <h2 className="text-sm font-semibold text-slate-100">
          Incidents ({incidents.length})
        </h2>
        {incidents.length === 0 ? (
          <div className="text-xs text-slate-500 py-8 text-center">
            No incidents detected yet.
          </div>
        ) : (
          <div className="space-y-2 max-h-[640px] overflow-y-auto pr-1">
            {incidents.map((inc) => {
              const active = inc.id === selectedId;
              return (
                <button
                  key={inc.id}
                  type="button"
                  onClick={() => onSelect(inc.id)}
                  className={`w-full text-left p-3 rounded-lg border transition-colors ${
                    active
                      ? "bg-cyan-950/25 border-cyan-500/50"
                      : "bg-[#060b14] border-slate-800 hover:border-slate-700"
                  }`}
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-xs font-semibold capitalize text-slate-100">
                      {inc.root_service} · {inc.symptom}
                    </span>
                    <IncidentStateBadge state={inc.state} />
                  </div>
                  <div className="mt-1.5 flex items-center justify-between text-[11px] text-slate-400 font-mono">
                    <span>{inc.id.slice(0, 8)}</span>
                    <span>{inc.created_at}</span>
                  </div>
                </button>
              );
            })}
          </div>
        )}
      </div>

      {/* Incident Detail */}
      <div className="lg:col-span-2 rounded-xl bg-[#0b1220] border border-slate-800 p-5 space-y-5">
        {!detail ? (
          <div className="text-xs text-slate-500 py-16 text-center">
            Select an incident to inspect root cause analysis, evidence, and timeline.
          </div>
        ) : (
          <>
            <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-800 pb-4">
              <div>
                <div className="text-xs font-mono text-slate-400">
                  Incident {detail.incident.id}
                </div>
                <h2 className="text-base font-semibold text-slate-100 mt-0.5 capitalize">
                  {detail.incident.root_service} — {detail.incident.symptom}
                </h2>
              </div>
              <IncidentStateBadge state={detail.incident.state} />
            </div>

            <div className="grid grid-cols-2 sm:grid-cols-4 gap-3 text-xs">
              <MetaBox label="Root Service" value={detail.incident.root_service} />
              <MetaBox
                label="Affected Services"
                value={detail.incident.affected_services.join(" → ")}
              />
              <MetaBox
                label="Version / Rev"
                value={`${detail.incident.version} / ${detail.incident.config_revision}`}
              />
              <MetaBox
                label="Traffic Band"
                value={detail.incident.context.traffic_band}
              />
            </div>

            <div className="text-xs bg-[#060b14] rounded-lg p-3 border border-slate-800">
              <div className="text-slate-500 mb-1">Normalized SHA-256 Fingerprint</div>
              <div className="font-mono text-cyan-300 break-all">
                {detail.incident.fingerprint}
              </div>
            </div>

            {/* Observed Evidence */}
            <div className="space-y-2">
              <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-400">
                Observed Evidence
              </h3>
              <div className="space-y-1.5">
                {detail.incident.evidence.map((ev) => (
                  <div
                    key={ev.id}
                    className="flex items-start gap-2.5 text-xs bg-[#060b14] rounded-lg p-2.5 border border-slate-800"
                  >
                    <span className="px-1.5 py-0.5 rounded bg-slate-800 text-cyan-300 font-mono">
                      {ev.id}
                    </span>
                    <span className="px-1.5 py-0.5 rounded bg-slate-900 text-slate-400 uppercase text-[10px]">
                      {ev.kind}
                    </span>
                    <span className="text-slate-200">{ev.detail}</span>
                  </div>
                ))}
              </div>
            </div>

            {/* Plan & Intelligence Routing */}
            {detail.plan && (
              <div className="rounded-lg bg-[#060b14] border border-slate-800 p-4 space-y-2.5">
                <div className="flex items-center justify-between">
                  <span className="text-xs font-semibold text-slate-200">
                    Diagnosis &amp; Proposed Plan
                  </span>
                  <SourceBadge source={detail.plan.source} />
                </div>
                <p className="text-xs text-slate-300">{detail.plan.root_cause}</p>
                <div className="text-xs font-mono text-cyan-300">
                  Action: {detail.plan.action.type}({detail.plan.action.service}
                  {detail.plan.action.target_version
                    ? `, target=${detail.plan.action.target_version}`
                    : ""}
                  )
                </div>
                {detail.routing && (
                  <div className="text-[11px] text-slate-400 border-t border-slate-800 pt-2">
                    Model: <span className="text-purple-300">{detail.routing.selected_model}</span> ·{" "}
                    Inference: {detail.routing.inference_duration_ms.toFixed(1)} ms · LLM avoided:{" "}
                    {detail.routing.llm_call_avoided ? "Yes" : "No"} ·{" "}
                    {detail.routing.reason}
                  </div>
                )}
              </div>
            )}

            {/* Timeline */}
            <div className="space-y-2">
              <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-400">
                Chronological Event Timeline
              </h3>
              <div className="space-y-1.5 max-h-60 overflow-y-auto pr-1">
                {detail.timeline.map((ev) => (
                  <div
                    key={ev.seq}
                    className="flex items-start justify-between gap-2 text-xs bg-[#060b14] rounded-lg px-3 py-2 border border-slate-800"
                  >
                    <div className="min-w-0">
                      <span className="font-mono text-cyan-300 mr-2">{ev.type}</span>
                      <span className="text-slate-300 break-words">
                        {JSON.stringify(ev.detail)}
                      </span>
                    </div>
                    <span className="font-mono text-[11px] text-slate-500 shrink-0">
                      {ev.timestamp.slice(11, 19)}Z
                    </span>
                  </div>
                ))}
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
    <div className="bg-[#060b14] rounded-lg p-2.5 border border-slate-800">
      <div className="text-slate-500 text-[11px]">{label}</div>
      <div className="font-semibold text-slate-100 mt-0.5 truncate">{value}</div>
    </div>
  );
}
