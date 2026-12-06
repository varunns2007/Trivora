import React, { useMemo, useState } from "react";
import { Background, Controls, MarkerType, Position, ReactFlow, type Edge, type Node } from "@xyflow/react";
import { Brain, Cpu, Database, GitMerge, Play, RefreshCw, ShieldCheck, UploadCloud } from "lucide-react";
import { api } from "../services/api";
import type { IncidentDetailResponse, ModelInfo, ModelsResponse } from "../types/api";
import { AdaptionLogo, GeminiLogo, RenderLogo, ScikitLearnLogo } from "../components/BrandLogos";
import { SourceBadge } from "../components/StatusBadge";

interface Props {
  models: ModelsResponse | null;
  selectedDetail: IncidentDetailResponse | null;
  onRefresh?: () => void;
}

export function AIIntelligence({ models, selectedDetail, onRefresh }: Props) {
  const [busy, setBusy] = useState(false);
  const [actionMsg, setActionMsg] = useState<string | null>(null);
  const [actionErr, setActionErr] = useState<string | null>(null);

  const activeModelId = selectedDetail?.routing?.selected_model || null;
  const routingSource = selectedDetail?.routing?.source_enum || null;
  const allModels = models?.models || [];

  const isoModel = allModels.find((m) => m.model_id === "isolation_forest");
  const rfModel = allModels.find((m) => m.model_id === "random_forest_rca");
  const geminiModel = allModels.find((m) => m.model_id === "gemini_flash");
  const deterministicModels = allModels.filter(
    (m) => m.kind === "deterministic" || m.kind === "similarity"
  );
  const adaption = models?.adaption;
  const cloud = models?.cloud_ml;

  const { routeNodes, routeEdges } = useMemo(() => {
    const timelineTypes = new Set((selectedDetail?.timeline || []).map((e) => e.type));
    const memEv = selectedDetail?.timeline.find((e) => e.type === "memory_lookup");
    const tier = (memEv?.detail?.tier as string) || selectedDetail?.routing?.memory_tier || null;
    const hasIncident = Boolean(selectedDetail);

    const isL1Hit = routingSource === "l1" || tier === "l1";
    const isL2Hit = routingSource === "l2" || tier === "l2";
    const isSpec = routingSource === "specialist" && activeModelId !== "random_forest_rca";
    const isRF = activeModelId === "random_forest_rca";
    const isGemini = routingSource === "gemini" || activeModelId === "gemini_flash";
    const usedFallback = routingSource === "fallback";

    const nodeStyle = (active: boolean, color: string): React.CSSProperties => ({
      background: active ? "#101010" : "#070707",
      border: `1px solid ${active ? color : "#202020"}`,
      borderRadius: 10,
      color: active ? "#F5F5F5" : "#858585",
      fontSize: 10,
      padding: "8px 10px",
      width: 155,
      boxShadow: active ? `0 0 18px ${color}26` : "none",
    });

    const nodes: Node[] = [
      {
        id: "in",
        position: { x: 10, y: 110 },
        sourcePosition: Position.Right,
        targetPosition: Position.Left,
        style: nodeStyle(hasIncident, "#00D9FF"),
        data: { label: "Incident + Evidence" },
      },
      {
        id: "l1",
        position: { x: 205, y: 20 },
        sourcePosition: Position.Right,
        targetPosition: Position.Left,
        style: nodeStyle(isL1Hit, "#00E59B"),
        data: { label: "L1 Exact Cache" },
      },
      {
        id: "l2",
        position: { x: 205, y: 110 },
        sourcePosition: Position.Right,
        targetPosition: Position.Left,
        style: nodeStyle(isL2Hit, "#00E59B"),
        data: { label: "L2 Similarity + L3" },
      },
      {
        id: "spec",
        position: { x: 205, y: 200 },
        sourcePosition: Position.Right,
        targetPosition: Position.Left,
        style: nodeStyle(isSpec, "#4285FF"),
        data: { label: "Deterministic Specialist" },
      },
      {
        id: "rf",
        position: { x: 405, y: 110 },
        sourcePosition: Position.Right,
        targetPosition: Position.Left,
        style: nodeStyle(isRF || isGemini, "#A78BFA"),
        data: { label: "Random Forest RCA (0.85)" },
      },
      {
        id: "adapt",
        position: { x: 405, y: 200 },
        sourcePosition: Position.Right,
        targetPosition: Position.Left,
        style: nodeStyle(isGemini, "#E879F9"),
        data: { label: "Adaption Knowledge (57)" },
      },
      {
        id: "gemini",
        position: { x: 600, y: 150 },
        sourcePosition: Position.Right,
        targetPosition: Position.Left,
        style: nodeStyle(isGemini || usedFallback, "#A78BFA"),
        data: { label: usedFallback ? "Fallback Provider" : "Gemini Flash RCA" },
      },
      {
        id: "policy",
        position: { x: 790, y: 110 },
        sourcePosition: Position.Right,
        targetPosition: Position.Left,
        style: nodeStyle(timelineTypes.has("policy_evaluated"), "#00E59B"),
        data: { label: "EvidenceVal + SafetyPolicy" },
      },
    ];

    const mkEdge = (s: string, t: string, active: boolean, color: string): Edge => ({
      id: `${s}-${t}`,
      source: s,
      target: t,
      animated: active,
      markerEnd: { type: MarkerType.ArrowClosed, color: active ? color : "#262626", width: 11, height: 11 },
      style: { stroke: active ? color : "#222222", strokeWidth: active ? 2 : 1 },
    });

    const edges: Edge[] = [
      mkEdge("in", "l1", hasIncident && isL1Hit, "#00E59B"),
      mkEdge("in", "l2", hasIncident && !isL1Hit && isL2Hit, "#00E59B"),
      mkEdge("in", "spec", hasIncident && isSpec, "#4285FF"),
      mkEdge("l1", "policy", isL1Hit, "#00E59B"),
      mkEdge("l2", "policy", isL2Hit, "#00E59B"),
      mkEdge("spec", "policy", isSpec, "#4285FF"),
      mkEdge("l2", "rf", hasIncident && !isL1Hit && !isL2Hit && !isSpec, "#A78BFA"),
      mkEdge("rf", "policy", isRF, "#A78BFA"),
      mkEdge("rf", "gemini", isGemini || usedFallback, "#A78BFA"),
      mkEdge("adapt", "gemini", isGemini, "#E879F9"),
      mkEdge("gemini", "policy", isGemini || usedFallback, "#00E59B"),
    ];
    return { routeNodes: nodes, routeEdges: edges };
  }, [selectedDetail, routingSource, activeModelId]);

  const runAction = async (fn: () => Promise<Record<string, unknown>>, label: string) => {
    setBusy(true);
    setActionErr(null);
    setActionMsg(null);
    try {
      const res = await fn();
      setActionMsg(`${label}: ${JSON.stringify(res).slice(0, 180)}`);
      onRefresh?.();
    } catch (err) {
      setActionErr(err instanceof Error ? err.message : `${label} failed`);
    } finally {
      setBusy(false);
    }
  };

  const cloudSuccessRate =
    cloud && cloud.request_count > 0
      ? `${((cloud.success_count / cloud.request_count) * 100).toFixed(1)}%`
      : "—";

  return (
    <div className="space-y-5">
      {/* Header Banner */}
      <div className="sl-card p-5 flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="text-sm font-semibold text-[#F5F5F5] flex items-center gap-2">
            <Brain className="w-4 h-4 text-[#A78BFA]" />
            Adaptive Intelligence Allocation Architecture
          </h2>
          <p className="text-xs text-[#858585] mt-0.5">
            Memory-first allocation bypasses unnecessary inference; Random Forest classifies known resource patterns with 0.85 abstention; Gemini resolves unfamiliar incidents with Adaption advisory records.
          </p>
        </div>
        {activeModelId && (
          <div className="text-xs font-mono px-3 py-1.5 rounded-lg bg-[#A78BFA]/12 border border-[#A78BFA]/35 text-[#A78BFA]">
            Selected Route: <span className="font-semibold text-[#F5F5F5]">{activeModelId}</span>
          </div>
        )}
      </div>

      {/* Interactive Intelligence Routing Architecture */}
      <div className="sl-card p-5 space-y-2.5">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h3 className="text-xs font-semibold text-[#F5F5F5] flex items-center gap-1.5">
            <GitMerge className="w-4 h-4 text-[#00D9FF]" />
            Active Incident Routing Traversal
          </h3>
          <span className="text-[11px] font-mono text-[#858585]">
            {selectedDetail
              ? `Incident #${selectedDetail.incident.id.slice(0, 8)} · source=${selectedDetail.routing?.source_enum || "pending"}`
              : "No incident selected"}
          </span>
        </div>
        <div className="h-[265px] rounded-xl bg-[#050505] border border-[#202020] overflow-hidden">
          <ReactFlow
            nodes={routeNodes}
            edges={routeEdges}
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

      {/* Cloud ML Inference Service (Render) */}
      {(() => {
        const cConnected = Boolean(cloud?.connected);
        const cConfigured = Boolean(cloud?.configured);
        const cBadge = cConnected
          ? "bg-[#00E59B]/12 text-[#00E59B] border-[#00E59B]/35"
          : cConfigured
          ? "bg-[#FFB020]/12 text-[#FFB020] border-[#FFB020]/35"
          : "bg-[#101010] text-[#858585] border-[#202020]";

        return (
          <div className="sl-card p-5 space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-2.5">
                <div className="p-2 rounded-lg bg-[#101010] border border-[#202020]">
                  <RenderLogo className="w-5 h-5" />
                </div>
                <div>
                  <span className="text-[10px] font-mono uppercase tracking-wider text-[#4285FF]">
                    Cloud ML Inference (Render)
                  </span>
                  <h3 className="text-sm font-semibold text-[#F5F5F5]">
                    Remote Isolation Forest &amp; Random Forest Endpoint (with Local Fallback)
                  </h3>
                </div>
              </div>
              <span className={`text-xs font-mono px-2.5 py-1 rounded border ${cBadge}`}>
                {cConnected ? "Connected" : cConfigured ? "Local Fallback" : "Local Only"}
              </span>
            </div>

            <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-6 gap-2 text-xs">
              <MiniStat label="Connectivity" value={cConnected ? "Connected" : "Offline / Fallback"} />
              <MiniStat label="Inference Source" value={cloud?.inference_source || "local_only"} />
              <MiniStat label="Cloud Requests" value={String(cloud?.request_count ?? 0)} />
              <MiniStat label="Cloud Success Rate" value={cloudSuccessRate} />
              <MiniStat
                label="Cloud Latency"
                value={
                  cloud?.avg_latency_ms !== null && cloud?.avg_latency_ms !== undefined
                    ? `${cloud.avg_latency_ms.toFixed(1)} ms`
                    : cloud?.last_latency_ms !== null && cloud?.last_latency_ms !== undefined
                    ? `${cloud.last_latency_ms.toFixed(1)} ms`
                    : "—"
                }
              />
              <MiniStat label="Fallback Count" value={String(cloud?.fallback_count ?? 0)} />
            </div>
            {cloud?.last_checked_at && (
              <div className="text-[10px] font-mono text-[#858585]">
                Endpoint: {cloud.endpoint || "Unconfigured"} · Last checked: {cloud.last_checked_at}
              </div>
            )}
          </div>
        );
      })()}

      {/* Two Trained ML Models */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
        {isoModel && (
          <IsolationForestCard model={isoModel} selected={activeModelId === isoModel.model_id} />
        )}
        {rfModel && (
          <RandomForestCard model={rfModel} selected={activeModelId === rfModel.model_id} />
        )}
      </div>

      {/* Gemini Flash Provider */}
      {geminiModel && (() => {
        const quota = models?.gemini_quota || (geminiModel.metadata?.quota as Record<string, unknown> | undefined);
        const qStatus = String(quota?.status || (geminiModel.available ? "available" : "unconfigured"));
        const blockedUntil = quota?.blocked_until ? String(quota.blocked_until) : null;
        const quotaScope = quota?.quota_scope ? String(quota.quota_scope) : null;
        const skippedCalls = Number(quota?.blocked_calls_skipped ?? 0);
        const consecutive429 = Number(quota?.consecutive_429s ?? 0);
        const badgeStyle =
          qStatus === "available" && geminiModel.available
            ? "bg-[#00E59B]/12 text-[#00E59B] border-[#00E59B]/35"
            : qStatus === "rate_limited"
            ? "bg-[#FFB020]/12 text-[#FFB020] border-[#FFB020]/35"
            : "bg-[#FF4057]/12 text-[#FF4057] border-[#FF4057]/35";

        return (
          <div
            className={`sl-card p-5 space-y-3 ${
              activeModelId === geminiModel.model_id ? "border-[#A78BFA]/70" : ""
            }`}
          >
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-2.5">
                <div className="p-2 rounded-lg bg-[#101010] border border-[#202020]">
                  <GeminiLogo className="w-5 h-5" />
                </div>
                <div>
                  <span className="text-[10px] font-mono uppercase tracking-wider text-[#A78BFA]">
                    External Generative Reasoning
                  </span>
                  <h3 className="text-sm font-semibold text-[#F5F5F5]">
                    {geminiModel.display_name} ({geminiModel.version})
                  </h3>
                </div>
              </div>
              <span className={`text-xs font-mono px-2.5 py-1 rounded border ${badgeStyle}`}>
                {geminiModel.readiness_detail}
              </span>
            </div>

            <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-6 gap-2 text-xs">
              <MiniStat label="Circuit Breaker" value={qStatus} />
              <MiniStat label="Invocations" value={String(geminiModel.invocation_count)} />
              <MiniStat label="Breaker Skips" value={String(skippedCalls)} />
              <MiniStat label="Quota / 429s" value={`${quotaScope || "none"} (${consecutive429})`} />
              <MiniStat
                label="Avg Latency"
                value={geminiModel.avg_latency_ms !== null ? `${geminiModel.avg_latency_ms.toFixed(1)} ms` : "—"}
              />
              <MiniStat
                label="Blocked Until"
                value={blockedUntil ? blockedUntil.slice(0, 19) + "Z" : "None"}
              />
            </div>

            {geminiModel.last_error && (
              <div className="rounded-lg bg-[#FF4057]/10 border border-[#FF4057]/35 px-3 py-2 text-xs text-[#FF4057] font-mono break-words">
                Last Error: {geminiModel.last_error.slice(0, 320)}
              </div>
            )}
          </div>
        );
      })()}

      {/* Adaption AI Labs Advisory Knowledge Store */}
      <div className="sl-card p-5 space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-2.5">
            <div className="p-2 rounded-lg bg-[#101010] border border-[#202020]">
              <AdaptionLogo className="w-5 h-5" />
            </div>
            <div>
              <span className="text-[10px] font-mono uppercase tracking-wider text-[#E879F9]">
                Adapted Diagnostic Knowledge Pipeline
              </span>
              <h3 className="text-sm font-semibold text-[#F5F5F5]">
                Adaption AI Labs Integration (Advisory Context for Gemini Only)
              </h3>
            </div>
          </div>
          <span
            className={`text-xs font-mono px-2.5 py-1 rounded border ${
              adaption?.connection?.connected
                ? "bg-[#00E59B]/12 text-[#00E59B] border-[#00E59B]/35"
                : "bg-[#101010] text-[#858585] border-[#202020]"
            }`}
          >
            {adaption?.connection?.reason || "ADAPTION_ENABLED=false"}
          </span>
        </div>

        <p className="text-xs text-[#858585]">
          Supplies schema-validated advisory examples derived from diagnostic datasets to improve Gemini structured reasoning. Never retrains Isolation Forest or Random Forest during live operation.
        </p>

        <div className="grid grid-cols-2 md:grid-cols-3 xl:grid-cols-6 gap-2 text-xs">
          <MiniStat label="Knowledge Origin" value={adaption?.store?.knowledge_origin || "none"} />
          <MiniStat label="Approved Entries" value={String(adaption?.store?.approved_entries ?? 0)} />
          <MiniStat label="Rejected Entries" value={String(adaption?.store?.rejected_entries ?? 0)} />
          <MiniStat label="Gemini Retrievals" value={String(adaption?.store?.retrieval_count ?? 0)} />
          <MiniStat label="Dataset ID" value={String(adaption?.store?.run_metadata?.dataset_id || "Local pack")} />
          <MiniStat
            label="Credits Used"
            value={
              adaption?.store?.run_metadata?.credits_consumed !== undefined &&
              adaption?.store?.run_metadata?.credits_consumed !== null
                ? String(adaption.store.run_metadata.credits_consumed)
                : "—"
            }
          />
        </div>

        <div className="flex flex-wrap gap-2">
          <button
            type="button"
            disabled={busy}
            onClick={() => void runAction(() => api.prepareAdaptionDatasets(100), "Prepare Datasets")}
            className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-medium bg-[#101010] hover:bg-[#181818] border border-[#262626] text-[#F5F5F5] disabled:opacity-50"
          >
            <Database className="w-3.5 h-3.5 text-[#00D9FF]" />
            Prepare Training Datasets
          </button>
          <button
            type="button"
            disabled={busy}
            onClick={() => void runAction(() => api.getAdaptionStatus(), "Connection Check")}
            className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-medium bg-[#101010] hover:bg-[#181818] border border-[#262626] text-[#F5F5F5] disabled:opacity-50"
          >
            <RefreshCw className="w-3.5 h-3.5 text-[#00E59B]" />
            Check Connection
          </button>
          <button
            type="button"
            disabled={busy || !adaption?.connection?.connected}
            onClick={() => {
              if (window.confirm("Launch explicitly approved Adaption Adaptive Data job (capped at ADAPTION_MAX_ROWS)?")) {
                void runAction(() => api.runAdaptionJob(100), "Approved Adaptation Run");
              }
            }}
            className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-medium bg-[#E879F9]/15 hover:bg-[#E879F9]/25 border border-[#E879F9]/35 text-[#E879F9] disabled:opacity-40"
          >
            <Play className="w-3.5 h-3.5" />
            Run Approved Adaptation
          </button>
          <button
            type="button"
            disabled={busy}
            onClick={() => void runAction(() => api.exportAdaptionFeedback(), "Export L3 Feedback")}
            className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-medium bg-[#101010] hover:bg-[#181818] border border-[#262626] text-[#F5F5F5] disabled:opacity-50"
          >
            <UploadCloud className="w-3.5 h-3.5 text-[#A78BFA]" />
            Export L3 Feedback
          </button>
        </div>

        {actionMsg && (
          <div className="text-xs font-mono text-[#00E59B] bg-[#00E59B]/10 border border-[#00E59B]/30 rounded-lg px-3 py-2 break-all">
            {actionMsg}
          </div>
        )}
        {actionErr && (
          <div className="text-xs font-mono text-[#FF4057] bg-[#FF4057]/10 border border-[#FF4057]/30 rounded-lg px-3 py-2">
            {actionErr}
          </div>
        )}
      </div>

      {/* Deterministic Algorithms */}
      <div className="sl-card p-5 space-y-3">
        <h3 className="text-sm font-semibold text-[#F5F5F5] flex items-center gap-2">
          <ShieldCheck className="w-4 h-4 text-[#00D9FF]" />
          Deterministic Specialists &amp; Similarity Engine
        </h3>
        <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-4 gap-3">
          {deterministicModels.map((m) => (
            <div
              key={m.model_id}
              className={`sl-surface-well p-3.5 space-y-2 ${
                activeModelId === m.model_id ? "border-[#00D9FF]/60" : ""
              }`}
            >
              <div className="text-xs font-semibold text-[#F5F5F5]">{m.display_name}</div>
              <div className="text-[11px] text-[#858585]">{m.category}</div>
              <div className="flex items-center justify-between text-[10px] font-mono text-[#858585] pt-1.5 border-t border-[#1b1b1b]">
                <span>calls: {m.invocation_count}</span>
                <span className="text-[#00D9FF]">
                  {m.avg_latency_ms !== null ? `${m.avg_latency_ms.toFixed(2)}ms` : "—"}
                </span>
              </div>
            </div>
          ))}
        </div>
      </div>

      {/* Recent Decisions */}
      <div className="sl-card p-5">
        <h3 className="text-sm font-semibold text-[#F5F5F5] mb-3 flex items-center gap-2">
          <Cpu className="w-4 h-4 text-[#00D9FF]" />
          Recent Model Routing Decisions
        </h3>
        {!models?.recent_decisions?.length ? (
          <div className="text-xs text-[#858585] font-mono">No routing decisions recorded yet.</div>
        ) : (
          <div className="space-y-2">
            {models.recent_decisions.map((d, idx) => (
              <div
                key={`${d.incident_id}-${idx}`}
                className="flex flex-wrap items-center justify-between gap-3 text-xs sl-surface-well px-3.5 py-2.5"
              >
                <div className="flex items-center gap-2.5 min-w-0">
                  <SourceBadge source={d.source_enum} />
                  <span className="font-mono text-[#A78BFA]">{d.selected_model}</span>
                  <span className="text-[#F5F5F5]/85 truncate">{d.reason}</span>
                </div>
                <div className="font-mono text-[11px] text-[#858585] shrink-0">
                  {d.inference_duration_ms.toFixed(1)}ms ·{" "}
                  <span className={d.llm_call_avoided ? "text-[#00E59B]" : "text-[#A78BFA]"}>
                    {d.llm_call_avoided ? "LLM avoided" : "LLM invoked"}
                  </span>
                </div>
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}

function IsolationForestCard({ model, selected }: { model: ModelInfo; selected: boolean }) {
  const meta = (model.metadata || {}) as Record<string, unknown>;
  const test = (meta.test_metrics || {}) as Record<string, unknown>;
  const score = meta.last_score !== undefined ? Number(meta.last_score) : null;
  const threshold = meta.threshold !== undefined ? Number(meta.threshold) : null;

  return (
    <div className={`sl-card p-5 space-y-3 ${selected ? "border-[#A78BFA]/70" : ""}`}>
      <div className="flex items-start justify-between gap-2">
        <div className="flex items-center gap-2.5">
          <div className="p-2 rounded-lg bg-[#101010] border border-[#202020]">
            <ScikitLearnLogo className="w-5 h-5" />
          </div>
          <div>
            <span className="text-[10px] font-mono uppercase tracking-wider text-[#A78BFA]">
              Trained ML Model 1
            </span>
            <h3 className="text-sm font-semibold text-[#F5F5F5]">{model.display_name}</h3>
            <p className="text-xs text-[#858585]">{model.category}</p>
          </div>
        </div>
        <span
          className={`text-[11px] font-mono px-2.5 py-0.5 rounded border ${
            model.ready
              ? "bg-[#00E59B]/12 text-[#00E59B] border-[#00E59B]/35"
              : "bg-[#FFB020]/12 text-[#FFB020] border-[#FFB020]/35"
          }`}
        >
          {model.ready ? "Ready" : "Not Ready"}
        </span>
      </div>

      <div className="grid grid-cols-2 sm:grid-cols-3 gap-2 text-xs">
        <MiniStat
          label="Status"
          value={score !== null && threshold !== null ? (score <= threshold ? "Anomalous" : "Normal") : "Active"}
        />
        <MiniStat label="Anomaly Score" value={score !== null ? score.toFixed(4) : "—"} />
        <MiniStat
          label="Inference Source"
          value={String(meta.inference_source || "local")}
        />
        <MiniStat
          label="Test F1 / FPR"
          value={
            typeof test.f1 === "number"
              ? `${(test.f1 * 100).toFixed(1)}% / ${typeof test.fpr === "number" ? (test.fpr * 100).toFixed(2) : "—"}%`
              : "—"
          }
        />
        <MiniStat
          label="Latency"
          value={
            model.avg_latency_ms !== null
              ? `${model.avg_latency_ms.toFixed(1)} ms`
              : typeof test.avg_inference_ms === "number"
              ? `${test.avg_inference_ms.toFixed(1)} ms`
              : "—"
          }
        />
        <MiniStat
          label="Healthy Windows"
          value={String(meta.healthy_training_windows ?? meta.training_samples ?? "—")}
        />
      </div>
      <div className="text-[10px] font-mono text-[#858585]">
        Datasets: {Array.isArray(meta.training_datasets) ? meta.training_datasets.join(", ") : "RCAEval"} · scikit-learn {model.version}
      </div>
    </div>
  );
}

function RandomForestCard({ model, selected }: { model: ModelInfo; selected: boolean }) {
  const meta = (model.metadata || {}) as Record<string, unknown>;
  const test = (meta.test_metrics || {}) as Record<string, unknown>;
  const classes = Array.isArray(meta.supported_classes)
    ? (meta.supported_classes as string[])
    : Array.isArray(meta.classes)
    ? (meta.classes as string[])
    : [];
  const probs = (meta.class_probabilities || meta.probabilities) as Record<string, number> | undefined;

  return (
    <div className={`sl-card p-5 space-y-3 ${selected ? "border-[#A78BFA]/70" : ""}`}>
      <div className="flex items-start justify-between gap-2">
        <div className="flex items-center gap-2.5">
          <div className="p-2 rounded-lg bg-[#101010] border border-[#202020]">
            <ScikitLearnLogo className="w-5 h-5" />
          </div>
          <div>
            <span className="text-[10px] font-mono uppercase tracking-wider text-[#A78BFA]">
              Trained ML Model 2
            </span>
            <h3 className="text-sm font-semibold text-[#F5F5F5]">{model.display_name}</h3>
            <p className="text-xs text-[#858585]">{model.category}</p>
          </div>
        </div>
        <span
          className={`text-[11px] font-mono px-2.5 py-0.5 rounded border ${
            model.ready
              ? "bg-[#00E59B]/12 text-[#00E59B] border-[#00E59B]/35"
              : "bg-[#FFB020]/12 text-[#FFB020] border-[#FFB020]/35"
          }`}
        >
          {model.ready ? "Ready" : "Not Ready"}
        </span>
      </div>

      <div className="grid grid-cols-2 sm:grid-cols-3 gap-2 text-xs">
        <MiniStat
          label="Predicted Fault"
          value={meta.last_prediction ? String(meta.last_prediction) : "None yet"}
        />
        <MiniStat
          label="Confidence / Thr"
          value={`${meta.last_confidence !== undefined ? String(meta.last_confidence) : "—"} / ${String(
            meta.abstention_threshold ?? 0.85
          )}`}
        />
        <MiniStat
          label="Abstention"
          value={
            meta.last_abstained === undefined
              ? "Threshold 0.85"
              : meta.last_abstained
              ? "Abstained"
              : "Accepted"
          }
        />
        <MiniStat
          label="Test Macro F1"
          value={typeof test.macro_f1 === "number" ? `${(test.macro_f1 * 100).toFixed(2)}%` : "—"}
        />
        <MiniStat
          label="Inference Latency"
          value={
            model.avg_latency_ms !== null
              ? `${model.avg_latency_ms.toFixed(1)} ms`
              : typeof test.avg_inference_ms === "number"
              ? `${test.avg_inference_ms.toFixed(1)} ms`
              : "—"
          }
        />
        <MiniStat
          label="Trained At"
          value={typeof meta.trained_at === "string" ? meta.trained_at.slice(0, 19) + "Z" : "—"}
        />
      </div>

      {probs && Object.keys(probs).length > 0 && (
        <div className="space-y-1 pt-1">
          <div className="text-[10px] font-mono text-[#858585]">Class Probabilities</div>
          <div className="grid grid-cols-2 gap-1.5">
            {Object.entries(probs).map(([cls, p]) => (
              <div key={cls} className="text-[10px] font-mono flex items-center justify-between sl-surface-well px-2 py-1">
                <span className="truncate text-[#F5F5F5]">{cls}</span>
                <span className="text-[#00D9FF]">{(Number(p) * 100).toFixed(1)}%</span>
              </div>
            ))}
          </div>
        </div>
      )}

      <div className="text-[10px] font-mono text-[#858585] truncate">
        Classes ({classes.length}): {classes.length ? classes.join(", ") : "None"}
      </div>
    </div>
  );
}

function MiniStat({ label, value }: { label: string; value: string }) {
  return (
    <div className="sl-surface-well p-2.5">
      <div className="text-[#858585] text-[10px]">{label}</div>
      <div className="font-mono text-[#F5F5F5] mt-0.5 truncate">{value}</div>
    </div>
  );
}
