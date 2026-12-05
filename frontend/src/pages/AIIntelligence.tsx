import React from "react";
import { Brain, Cpu } from "lucide-react";
import type { IncidentDetailResponse, ModelsResponse } from "../types/api";
import { SourceBadge } from "../components/StatusBadge";

interface Props {
  models: ModelsResponse | null;
  selectedDetail: IncidentDetailResponse | null;
}

const KIND_LABELS: Record<string, { label: string; badge: string }> = {
  trained_ml: {
    label: "Trained ML",
    badge: "bg-purple-500/15 text-purple-300 border-purple-500/30",
  },
  deterministic: {
    label: "Deterministic Algorithm",
    badge: "bg-cyan-500/15 text-cyan-300 border-cyan-500/30",
  },
  similarity: {
    label: "Vector Similarity",
    badge: "bg-teal-500/15 text-teal-300 border-teal-500/30",
  },
  llm: {
    label: "External LLM Provider",
    badge: "bg-amber-500/15 text-amber-300 border-amber-500/30",
  },
  future_adapter: {
    label: "Future Extension",
    badge: "bg-slate-700/30 text-slate-400 border-slate-600/40",
  },
};

export function AIIntelligence({ models, selectedDetail }: Props) {
  const activeModelId = selectedDetail?.routing?.selected_model || null;

  return (
    <div className="space-y-6">
      <div className="rounded-xl bg-[#0b1220] border border-slate-800 p-5">
        <div className="flex items-center justify-between mb-4">
          <div>
            <h2 className="text-sm font-semibold text-slate-100 flex items-center gap-2">
              <Brain className="w-4 h-4 text-purple-400" />
              Registered Intelligence Models &amp; Algorithms
            </h2>
            <p className="text-xs text-slate-400 mt-0.5">
              Each operational failure class routes to the least-expensive qualified specialist or provider.
            </p>
          </div>
          {activeModelId && (
            <div className="text-xs px-3 py-1.5 rounded-lg bg-purple-500/15 border border-purple-500/30 text-purple-200">
              Active Incident Model: <span className="font-mono font-semibold">{activeModelId}</span>
            </div>
          )}
        </div>

        <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-4">
          {(models?.models || []).map((m) => {
            const kindStyle = KIND_LABELS[m.kind] || KIND_LABELS.deterministic;
            const isSelected = activeModelId === m.model_id;
            return (
              <div
                key={m.model_id}
                className={`rounded-xl bg-[#060b14] border p-4 space-y-3 ${
                  isSelected
                    ? "border-purple-500/70 shadow-[0_0_20px_rgba(168,85,247,0.12)]"
                    : "border-slate-800"
                }`}
              >
                <div className="flex items-start justify-between gap-2">
                  <div>
                    <div className="text-sm font-semibold text-slate-100">{m.display_name}</div>
                    <div className="text-[11px] font-mono text-slate-500">{m.model_id}</div>
                  </div>
                  <span className={`px-2 py-0.5 rounded text-[10px] font-medium border ${kindStyle.badge}`}>
                    {kindStyle.label}
                  </span>
                </div>

                <div className="text-xs text-slate-400">{m.category}</div>

                <div className="grid grid-cols-2 gap-2 text-xs">
                  <div className="bg-[#0b1220] rounded-lg p-2 border border-slate-800/80">
                    <div className="text-slate-500 text-[10px]">Provider / Ver</div>
                    <div className="font-mono text-slate-200 truncate">
                      {m.provider} ({m.version})
                    </div>
                  </div>
                  <div className="bg-[#0b1220] rounded-lg p-2 border border-slate-800/80">
                    <div className="text-slate-500 text-[10px]">Invocations / Latency</div>
                    <div className="font-mono text-cyan-300">
                      {m.invocation_count} ·{" "}
                      {m.avg_latency_ms !== null ? `${m.avg_latency_ms.toFixed(1)}ms` : "—"}
                    </div>
                  </div>
                </div>

                <div className="flex items-center justify-between text-[11px] pt-1 border-t border-slate-800/70">
                  <span
                    className={
                      m.available && m.ready
                        ? "text-emerald-300"
                        : m.available
                        ? "text-amber-300"
                        : "text-slate-500"
                    }
                  >
                    {m.readiness_detail}
                  </span>
                  <span className="font-mono text-slate-500">
                    {m.last_executed_at ? m.last_executed_at.slice(11, 19) + "Z" : "Never"}
                  </span>
                </div>
              </div>
            );
          })}
        </div>
      </div>

      {/* Recent Routing Decisions */}
      <div className="rounded-xl bg-[#0b1220] border border-slate-800 p-5">
        <h3 className="text-sm font-semibold text-slate-100 mb-3 flex items-center gap-2">
          <Cpu className="w-4 h-4 text-cyan-400" />
          Recent Model Routing Decisions
        </h3>
        {!models?.recent_decisions?.length ? (
          <div className="text-xs text-slate-500">No routing decisions recorded yet.</div>
        ) : (
          <div className="space-y-2">
            {models.recent_decisions.map((d, idx) => (
              <div
                key={`${d.incident_id}-${idx}`}
                className="flex flex-wrap items-center justify-between gap-3 text-xs bg-[#060b14] rounded-lg px-3.5 py-2.5 border border-slate-800"
              >
                <div className="flex items-center gap-2.5 min-w-0">
                  <SourceBadge source={d.source_enum} />
                  <span className="font-mono text-purple-300">{d.selected_model}</span>
                  <span className="text-slate-300 truncate">{d.reason}</span>
                </div>
                <div className="font-mono text-[11px] text-slate-400 shrink-0">
                  {d.inference_duration_ms.toFixed(1)}ms ·{" "}
                  {d.llm_call_avoided ? "LLM avoided" : "LLM called"}
                </div>
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}
