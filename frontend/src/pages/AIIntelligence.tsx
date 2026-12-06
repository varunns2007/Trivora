import React, { useState } from "react";
import { Brain, Cloud, Cpu, Database, Play, RefreshCw, ShieldCheck, Sparkles, UploadCloud } from "lucide-react";
import { api } from "../services/api";
import type { IncidentDetailResponse, ModelInfo, ModelsResponse } from "../types/api";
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
  const allModels = models?.models || [];

  const isoModel = allModels.find((m) => m.model_id === "isolation_forest");
  const rfModel = allModels.find((m) => m.model_id === "random_forest_rca");
  const geminiModel = allModels.find((m) => m.model_id === "gemini_flash");
  const deterministicModels = allModels.filter(
    (m) => m.kind === "deterministic" || m.kind === "similarity"
  );
  const adaption = models?.adaption;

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

  return (
    <div className="space-y-6">
      {/* Header Banner */}
      <div className="rounded-xl bg-[#0b1220] border border-slate-800 p-5 flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="text-sm font-semibold text-slate-100 flex items-center gap-2">
            <Brain className="w-4 h-4 text-purple-400" />
            SentinelLoop Intelligence Architecture (2 Trained ML Models + Gemini + Deterministic Rules)
          </h2>
          <p className="text-xs text-slate-400 mt-0.5">
            Trained ML detects anomalies (Isolation Forest) and classifies failures (Random Forest); Gemini handles complex/ambiguous cases using Adaption-prepared advisory knowledge.
          </p>
        </div>
        {activeModelId && (
          <div className="text-xs px-3 py-1.5 rounded-lg bg-purple-500/15 border border-purple-500/30 text-purple-200">
            Active Incident Model: <span className="font-mono font-semibold">{activeModelId}</span>
          </div>
        )}
      </div>

      {/* Section 1: Cloud ML Inference Service (Render Free Tier + Local Fallback) */}
      {(() => {
        const cloud = models?.cloud_ml;
        const cConnected = Boolean(cloud?.connected);
        const cConfigured = Boolean(cloud?.configured);
        const cStatus = cloud?.status || "local_only";
        const cBadge = cConnected
          ? "bg-emerald-500/15 text-emerald-300 border-emerald-500/30"
          : cConfigured
          ? "bg-amber-500/15 text-amber-300 border-amber-500/30"
          : "bg-slate-800 text-slate-300 border-slate-700";
        const cLabel = cConnected
          ? "Cloud Connected"
          : cConfigured
          ? "Fallback Active"
          : cStatus === "missing_token"
          ? "Token Missing (Local Only)"
          : "Local Only";

        return (
          <div className="rounded-xl bg-[#0b1220] border border-slate-800 p-5 space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                <Cloud className="w-4 h-4 text-cyan-400" />
                <div>
                  <span className="text-[10px] uppercase tracking-wider px-2 py-0.5 rounded bg-cyan-500/15 text-cyan-300 border border-cyan-500/30">
                    Cloud ML Inference (Render)
                  </span>
                  <h3 className="text-sm font-semibold text-slate-100 mt-1">
                    Remote Isolation Forest + Random Forest RCA (with Local Fallback)
                  </h3>
                </div>
              </div>
              <span className={`text-xs font-medium px-2.5 py-1 rounded-md border ${cBadge}`}>
                {cLabel}
              </span>
            </div>
            <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-6 gap-2 text-xs">
              <MiniStat label="Connectivity" value={cConnected ? "Connected" : "Offline / Local"} />
              <MiniStat label="Inference Source" value={cloud?.inference_source || "local_only"} />
              <MiniStat label="Cloud Requests" value={String(cloud?.request_count ?? 0)} />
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
              <MiniStat label="Endpoint" value={cloud?.endpoint ? cloud.endpoint.replace(/^https?:\/\//, "") : "Unconfigured"} />
            </div>
            {cloud?.last_error && (
              <div className="rounded-lg bg-amber-500/10 border border-amber-500/30 px-3 py-2 text-xs text-amber-200 font-mono break-words">
                Last Cloud Notice: {cloud.last_error}
              </div>
            )}
          </div>
        );
      })()}

      {/* Section 2: Exactly Two Trained ML Models */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
        {isoModel && (
          <IsolationForestCard model={isoModel} selected={activeModelId === isoModel.model_id} />
        )}
        {rfModel && (
          <RandomForestCard model={rfModel} selected={activeModelId === rfModel.model_id} />
        )}
      </div>

      {/* Section 2: External Generative AI Reasoning Provider (Gemini) */}
      {geminiModel && (() => {
        const quota = models?.gemini_quota || (geminiModel.metadata?.quota as Record<string, unknown> | undefined);
        const qStatus = String(quota?.status || (geminiModel.available ? "available" : "unconfigured"));
        const blockedUntil = quota?.blocked_until ? String(quota.blocked_until) : null;
        const quotaScope = quota?.quota_scope ? String(quota.quota_scope) : null;
        const skippedCalls = Number(quota?.blocked_calls_skipped ?? 0);
        const consecutive429 = Number(quota?.consecutive_429s ?? 0);
        const badgeStyle =
          qStatus === "available" && geminiModel.available
            ? "bg-emerald-500/15 text-emerald-300 border-emerald-500/30"
            : qStatus === "rate_limited"
            ? "bg-amber-500/15 text-amber-300 border-amber-500/30"
            : "bg-rose-500/15 text-rose-300 border-rose-500/30";

        return (
          <div
            className={`rounded-xl bg-[#0b1220] border p-5 space-y-3 ${
              activeModelId === geminiModel.model_id
                ? "border-purple-500/60"
                : qStatus !== "available"
                ? "border-amber-500/40"
                : "border-slate-800"
            }`}
          >
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div>
                <span className="text-[10px] uppercase tracking-wider px-2 py-0.5 rounded bg-amber-500/15 text-amber-300 border border-amber-500/30">
                  External Reasoning Provider
                </span>
                <h3 className="text-sm font-semibold text-slate-100 mt-1.5">
                  {geminiModel.display_name} ({geminiModel.version})
                </h3>
              </div>
              <span className={`text-xs font-medium px-2.5 py-1 rounded-md border ${badgeStyle}`}>
                {geminiModel.readiness_detail}
              </span>
            </div>
            <p className="text-xs text-slate-400">
              Invoked only when L1/L2 memory misses and Random Forest abstains or encounters unsupported/conflicting symptoms (max 1 request per unresolved incident, guarded by persistent quota circuit breaker).
            </p>
            <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-6 gap-2 text-xs">
              <MiniStat label="Circuit Breaker" value={qStatus} />
              <MiniStat label="Invocations" value={String(geminiModel.invocation_count)} />
              <MiniStat label="Breaker Skips" value={String(skippedCalls)} />
              <MiniStat label="Quota Scope / 429s" value={`${quotaScope || "none"} (${consecutive429})`} />
              <MiniStat
                label="Avg Latency"
                value={geminiModel.avg_latency_ms !== null ? `${geminiModel.avg_latency_ms.toFixed(1)} ms` : "—"}
              />
              <MiniStat
                label="Blocked Until"
                value={blockedUntil ? blockedUntil.slice(0, 19) + "Z" : "Active"}
              />
            </div>
            {geminiModel.last_error && (
              <div className="rounded-lg bg-rose-500/10 border border-rose-500/30 px-3 py-2 text-xs text-rose-200 font-mono break-words">
                Last Quota / API Error: {geminiModel.last_error.slice(0, 320)}
              </div>
            )}
          </div>
        );
      })()}

      {/* Section 3: Adaption AI Labs Adaptive Data Panel */}
      <div className="rounded-xl bg-[#0b1220] border border-slate-800 p-5 space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <span className="text-[10px] uppercase tracking-wider px-2 py-0.5 rounded bg-teal-500/15 text-teal-300 border border-teal-500/30">
              Adaptive Knowledge &amp; Feedback Pipeline
            </span>
            <h3 className="text-sm font-semibold text-slate-100 mt-1.5 flex items-center gap-2">
              <Sparkles className="w-4 h-4 text-teal-400" />
              Adaption AI Labs Integration
            </h3>
          </div>
          <span
            className={`text-xs font-medium px-2.5 py-1 rounded-md border ${
              adaption?.connection?.connected
                ? "bg-emerald-500/15 text-emerald-300 border-emerald-500/30"
                : "bg-slate-800 text-slate-300 border-slate-700"
            }`}
          >
            {adaption?.connection?.reason || "ADAPTION_ENABLED=false"}
          </span>
        </div>

        <div className="grid grid-cols-2 md:grid-cols-4 xl:grid-cols-6 gap-2.5 text-xs">
          <MiniStat label="Knowledge Origin" value={adaption?.store?.knowledge_origin || "none"} />
          <MiniStat
            label="Approved Entries"
            value={String(adaption?.store?.approved_entries ?? 0)}
          />
          <MiniStat
            label="Rejected Entries"
            value={String(adaption?.store?.rejected_entries ?? 0)}
          />
          <MiniStat
            label="Retrievals (Gemini)"
            value={String(adaption?.store?.retrieval_count ?? 0)}
          />
          <MiniStat
            label="Dataset ID"
            value={String(adaption?.store?.run_metadata?.dataset_id || "Local only")}
          />
          <MiniStat
            label="Credits Consumed"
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
            className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-medium bg-slate-900 hover:bg-slate-800 border border-slate-700 text-slate-200 disabled:opacity-50"
          >
            <Database className="w-3.5 h-3.5 text-cyan-400" />
            Prepare Training Datasets
          </button>
          <button
            type="button"
            disabled={busy}
            onClick={() => void runAction(() => api.getAdaptionStatus(), "Connection Check")}
            className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-medium bg-slate-900 hover:bg-slate-800 border border-slate-700 text-slate-200 disabled:opacity-50"
          >
            <RefreshCw className="w-3.5 h-3.5 text-teal-400" />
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
            className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-medium bg-teal-600/20 hover:bg-teal-600/30 border border-teal-500/40 text-teal-200 disabled:opacity-40"
          >
            <Play className="w-3.5 h-3.5" />
            Run Approved Adaptation
          </button>
          <button
            type="button"
            disabled={busy}
            onClick={() => void runAction(() => api.exportAdaptionFeedback(), "Export L3 Feedback")}
            className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-medium bg-slate-900 hover:bg-slate-800 border border-slate-700 text-slate-200 disabled:opacity-50"
          >
            <UploadCloud className="w-3.5 h-3.5 text-purple-400" />
            Export L3 Feedback
          </button>
        </div>

        {actionMsg && (
          <div className="text-xs text-emerald-300 bg-emerald-500/10 border border-emerald-500/30 rounded-lg px-3 py-2 break-all">
            {actionMsg}
          </div>
        )}
        {actionErr && (
          <div className="text-xs text-rose-300 bg-rose-500/10 border border-rose-500/30 rounded-lg px-3 py-2">
            {actionErr}
          </div>
        )}
      </div>

      {/* Section 4: Deterministic Algorithms (Separated from Trained ML) */}
      <div className="rounded-xl bg-[#0b1220] border border-slate-800 p-5 space-y-3">
        <h3 className="text-sm font-semibold text-slate-100 flex items-center gap-2">
          <ShieldCheck className="w-4 h-4 text-cyan-400" />
          Deterministic Algorithms &amp; Similarity Retrieval
        </h3>
        <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-4 gap-3">
          {deterministicModels.map((m) => (
            <div
              key={m.model_id}
              className={`rounded-lg bg-[#060b14] border p-3.5 space-y-2 ${
                activeModelId === m.model_id ? "border-cyan-500/60" : "border-slate-800"
              }`}
            >
              <div className="text-xs font-semibold text-slate-100">{m.display_name}</div>
              <div className="text-[11px] text-slate-400">{m.category}</div>
              <div className="flex items-center justify-between text-[11px] font-mono text-slate-500 pt-1 border-t border-slate-800">
                <span>calls: {m.invocation_count}</span>
                <span>{m.avg_latency_ms !== null ? `${m.avg_latency_ms.toFixed(2)}ms` : "—"}</span>
              </div>
            </div>
          ))}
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

function IsolationForestCard({ model, selected }: { model: ModelInfo; selected: boolean }) {
  const meta = (model.metadata || {}) as Record<string, unknown>;
  const test = (meta.test_metrics || {}) as Record<string, unknown>;
  return (
    <div
      className={`rounded-xl bg-[#0b1220] border p-5 space-y-3 ${
        selected ? "border-purple-500/70" : "border-slate-800"
      }`}
    >
      <div className="flex items-start justify-between gap-2">
        <div>
          <span className="text-[10px] uppercase tracking-wider px-2 py-0.5 rounded bg-purple-500/15 text-purple-300 border border-purple-500/30">
            Trained ML Model 1
          </span>
          <h3 className="text-sm font-semibold text-slate-100 mt-1.5">{model.display_name}</h3>
          <p className="text-xs text-slate-400">{model.category}</p>
        </div>
        <span
          className={`text-xs px-2.5 py-1 rounded border ${
            model.ready
              ? "bg-emerald-500/15 text-emerald-300 border-emerald-500/30"
              : "bg-amber-500/15 text-amber-300 border-amber-500/30"
          }`}
        >
          {model.ready ? "Ready" : "Not Ready"}
        </span>
      </div>

      <div className="grid grid-cols-2 sm:grid-cols-3 gap-2 text-xs">
        <MiniStat label="Healthy Windows" value={String(meta.healthy_training_windows ?? meta.training_samples ?? "—")} />
        <MiniStat
          label="Test F1-Score"
          value={typeof test.f1 === "number" ? `${(test.f1 * 100).toFixed(2)}%` : "—"}
        />
        <MiniStat
          label="Test FPR"
          value={typeof test.fpr === "number" ? `${(test.fpr * 100).toFixed(2)}%` : "—"}
        />
        <MiniStat
          label="Current Score"
          value={meta.last_score !== undefined ? String(meta.last_score) : "—"}
        />
        <MiniStat
          label="Avg Inference"
          value={
            model.avg_latency_ms !== null
              ? `${model.avg_latency_ms.toFixed(2)} ms`
              : typeof test.avg_inference_ms === "number"
              ? `${test.avg_inference_ms.toFixed(2)} ms`
              : "—"
          }
        />
        <MiniStat
          label="Trained At"
          value={typeof meta.trained_at === "string" ? meta.trained_at.slice(0, 19) + "Z" : "—"}
        />
      </div>
      <div className="text-[11px] text-slate-400 font-mono">
        Datasets: {Array.isArray(meta.training_datasets) ? meta.training_datasets.join(", ") : "Online"} · scikit-learn {model.version}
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
  return (
    <div
      className={`rounded-xl bg-[#0b1220] border p-5 space-y-3 ${
        selected ? "border-purple-500/70" : "border-slate-800"
      }`}
    >
      <div className="flex items-start justify-between gap-2">
        <div>
          <span className="text-[10px] uppercase tracking-wider px-2 py-0.5 rounded bg-purple-500/15 text-purple-300 border border-purple-500/30">
            Trained ML Model 2
          </span>
          <h3 className="text-sm font-semibold text-slate-100 mt-1.5">{model.display_name}</h3>
          <p className="text-xs text-slate-400">{model.category}</p>
        </div>
        <span
          className={`text-xs px-2.5 py-1 rounded border ${
            model.ready
              ? "bg-emerald-500/15 text-emerald-300 border-emerald-500/30"
              : "bg-amber-500/15 text-amber-300 border-amber-500/30"
          }`}
        >
          {model.ready ? "Ready" : "Not Ready"}
        </span>
      </div>

      <div className="grid grid-cols-2 sm:grid-cols-3 gap-2 text-xs">
        <MiniStat
          label="Test Accuracy"
          value={typeof test.accuracy === "number" ? `${(test.accuracy * 100).toFixed(2)}%` : "—"}
        />
        <MiniStat
          label="Test Macro F1"
          value={typeof test.macro_f1 === "number" ? `${(test.macro_f1 * 100).toFixed(2)}%` : "—"}
        />
        <MiniStat
          label="Predicted / Score"
          value={
            meta.last_prediction
              ? `${String(meta.last_prediction)} (${String(meta.last_confidence ?? "—")})`
              : "—"
          }
        />
        <MiniStat
          label="Abstention Status"
          value={
            meta.last_abstained === undefined
              ? `Threshold ${String(meta.abstention_threshold ?? 0.85)}`
              : meta.last_abstained
              ? "Abstained"
              : "Accepted"
          }
        />
        <MiniStat
          label="Avg Inference"
          value={
            model.avg_latency_ms !== null
              ? `${model.avg_latency_ms.toFixed(2)} ms`
              : typeof test.avg_inference_ms === "number"
              ? `${test.avg_inference_ms.toFixed(2)} ms`
              : "—"
          }
        />
        <MiniStat
          label="Trained At"
          value={typeof meta.trained_at === "string" ? meta.trained_at.slice(0, 19) + "Z" : "—"}
        />
      </div>
      <div className="text-[11px] text-slate-400 font-mono truncate">
        Classes ({classes.length}): {classes.length ? classes.join(", ") : "None loaded"}
      </div>
    </div>
  );
}

function MiniStat({ label, value }: { label: string; value: string }) {
  return (
    <div className="bg-[#060b14] rounded-lg p-2.5 border border-slate-800">
      <div className="text-slate-500 text-[10px]">{label}</div>
      <div className="font-mono text-slate-200 mt-0.5 truncate">{value}</div>
    </div>
  );
}
