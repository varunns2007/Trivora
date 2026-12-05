import React, { useState } from "react";
import { BarChart3, Play } from "lucide-react";
import {
  Bar,
  BarChart,
  CartesianGrid,
  Legend,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { api } from "../services/api";
import type { BenchmarkResponse } from "../types/api";

interface Props {
  benchmarks: BenchmarkResponse | null;
  onRefresh: () => void;
}

export function PerformanceAnalytics({ benchmarks, onRefresh }: Props) {
  const [running, setRunning] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  const handleRun = async () => {
    setRunning(true);
    setErr(null);
    try {
      await api.runBenchmarks(2);
      onRefresh();
    } catch (e) {
      setErr(e instanceof Error ? e.message : "Benchmark run failed");
    } finally {
      setRunning(false);
    }
  };

  const modes = benchmarks?.summary?.modes;
  const benchA = benchmarks?.benchmark_a_ml;
  const benchC = benchmarks?.benchmark_c_adaption;
  const isSimulated = benchmarks?.summary?.simulated_gemini !== false;
  const chartData = modes
    ? Object.entries(modes).map(([modeName, m]) => ({
        mode: modeName === "llm_first" ? "LLM-First Baseline" : "Memory-Adaptive",
        median_diagnosis_ms: m.median_diagnosis_ms ?? 0,
        median_recovery_ms: m.median_recovery_ms ?? 0,
        llm_calls: m.llm_calls,
      }))
    : [];

  return (
    <div className="space-y-6">
      <div className="rounded-xl bg-[#0b1220] border border-slate-800 p-5 flex flex-wrap items-center justify-between gap-4">
        <div>
          <h2 className="text-sm font-semibold text-slate-100 flex items-center gap-2">
            <BarChart3 className="w-4 h-4 text-cyan-400" />
            Measured Benchmark Comparison (LLM-First vs Memory-Adaptive)
          </h2>
          <p className="text-xs text-slate-400 mt-0.5">
            All metrics reflect actual measured trials using identical detector, policy, and verifier rules.
          </p>
        </div>

        <button
          type="button"
          disabled={running}
          onClick={() => void handleRun()}
          className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-lg text-xs font-semibold bg-cyan-600 hover:bg-cyan-500 disabled:opacity-50 text-white transition-colors"
        >
          <Play className="w-3.5 h-3.5" />
          {running ? "Running Benchmark..." : "Run Controlled Benchmark"}
        </button>
      </div>

      {err && (
        <div className="rounded-lg bg-rose-500/10 border border-rose-500/30 text-rose-300 text-xs px-4 py-3">
          {err}
        </div>
      )}

      {/* Benchmark A: Numerical ML Model Evaluation (Held-out RCAEval) */}
      {benchA && (
        <div className="rounded-xl bg-[#0b1220] border border-slate-800 p-5 space-y-3">
          <div className="flex items-center justify-between">
            <h3 className="text-sm font-semibold text-slate-100">
              Benchmark A — Held-Out RCAEval ML Model Evaluation (RE1-OB + RE2-OB)
            </h3>
            <span className="text-[11px] font-mono text-emerald-300">
              Zero run leakage (70/15/15 split)
            </span>
          </div>
          <div className="grid grid-cols-1 md:grid-cols-2 gap-4 text-xs">
            {benchA.isolation_forest && (
              <div className="bg-[#060b14] rounded-lg p-4 border border-slate-800 space-y-2">
                <div className="font-semibold text-purple-300">Isolation Forest (Test Set)</div>
                <div className="grid grid-cols-3 gap-2">
                  <StatMini
                    label="F1-Score"
                    value={String((benchA.isolation_forest.test_metrics as Record<string, unknown>)?.f1 ?? "—")}
                  />
                  <StatMini
                    label="Recall"
                    value={String((benchA.isolation_forest.test_metrics as Record<string, unknown>)?.recall ?? "—")}
                  />
                  <StatMini
                    label="False Pos Rate"
                    value={String((benchA.isolation_forest.test_metrics as Record<string, unknown>)?.fpr ?? "—")}
                  />
                </div>
              </div>
            )}
            {benchA.random_forest_rca && (
              <div className="bg-[#060b14] rounded-lg p-4 border border-slate-800 space-y-2">
                <div className="font-semibold text-cyan-300">Random Forest (Test Set)</div>
                <div className="grid grid-cols-3 gap-2">
                  <StatMini
                    label="Macro F1"
                    value={String((benchA.random_forest_rca.test_metrics as Record<string, unknown>)?.macro_f1 ?? "—")}
                  />
                  <StatMini
                    label="Accepted Acc."
                    value={String((benchA.random_forest_rca.test_metrics as Record<string, unknown>)?.accepted_accuracy ?? "—")}
                  />
                  <StatMini
                    label="Coverage"
                    value={String((benchA.random_forest_rca.test_metrics as Record<string, unknown>)?.classification_coverage ?? "—")}
                  />
                </div>
              </div>
            )}
          </div>
        </div>
      )}

      {/* Benchmark C: Adaption Knowledge Validation */}
      {benchC && Boolean(benchC.dataset_validation) && (
        <div className="rounded-xl bg-[#0b1220] border border-slate-800 p-5 space-y-2 text-xs">
          <h3 className="text-sm font-semibold text-slate-100">
            Benchmark C — Adaption Knowledge Validation Summary
          </h3>
          <div className="text-slate-300 font-mono">
            {JSON.stringify(benchC.dataset_validation)}
          </div>
        </div>
      )}

      {!benchmarks?.rows?.length ? (
        <div className="rounded-xl bg-[#0b1220] border border-slate-800 p-12 text-center space-y-2">
          <div className="text-sm font-medium text-slate-200">
            No Benchmark Results Recorded Yet
          </div>
          <p className="text-xs text-slate-400 max-w-md mx-auto">
            Click &ldquo;Run Controlled Benchmark&rdquo; (with your Operator Token configured in Settings) or run{" "}
            <code className="text-cyan-300">python -m benchmarks.runner</code> to record real comparative measurements.
          </p>
        </div>
      ) : (
        <>
          {modes && (
            <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
              {Object.entries(modes).map(([name, m]) => (
                <div
                  key={name}
                  className="rounded-xl bg-[#0b1220] border border-slate-800 p-5 space-y-3"
                >
                  <div className="flex items-center justify-between">
                    <h3 className="text-sm font-semibold text-slate-100">
                      {name === "llm_first" ? "Original LLM-First Baseline" : "Memory-Adaptive SentinelLoop"}
                    </h3>
                    <span className="text-xs font-mono text-slate-400">
                      n={m.sample_count} trials
                    </span>
                  </div>
                  <div className="grid grid-cols-3 gap-2 text-xs">
                    <StatMini label="LLM Calls" value={String(m.llm_calls)} />
                    <StatMini
                      label="Med. Diagnosis"
                      value={m.median_diagnosis_ms !== null ? `${m.median_diagnosis_ms}ms` : "—"}
                    />
                    <StatMini
                      label="Med. Recovery"
                      value={m.median_recovery_ms !== null ? `${m.median_recovery_ms}ms` : "—"}
                    />
                    <StatMini
                      label="Success Rate"
                      value={m.success_rate !== null ? `${(m.success_rate * 100).toFixed(0)}%` : "—"}
                    />
                    <StatMini
                      label="Cache Hit Rate"
                      value={m.cache_hit_rate !== null ? `${(m.cache_hit_rate * 100).toFixed(0)}%` : "—"}
                    />
                    <StatMini
                      label="Est. AI Cost"
                      value={`$${m.estimated_cost_usd.toFixed(5)}`}
                    />
                  </div>
                </div>
              ))}
            </div>
          )}

          {/* Recharts Visualization */}
          <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
            <div className="rounded-xl bg-[#0b1220] border border-slate-800 p-5">
              <h3 className="text-xs font-semibold text-slate-300 mb-4">
                Median Diagnosis &amp; Recovery Duration (ms)
              </h3>
              <div className="h-64">
                <ResponsiveContainer width="100%" height="100%">
                  <BarChart data={chartData}>
                    <CartesianGrid strokeDasharray="3 3" stroke="#1e293b" />
                    <XAxis dataKey="mode" stroke="#94a3b8" fontSize={11} />
                    <YAxis stroke="#94a3b8" fontSize={11} />
                    <Tooltip
                      contentStyle={{
                        backgroundColor: "#060b14",
                        borderColor: "#334155",
                        fontSize: "12px",
                      }}
                    />
                    <Legend wrapperStyle={{ fontSize: "11px" }} />
                    <Bar dataKey="median_diagnosis_ms" name="Diagnosis (ms)" fill="#06b6d4" radius={[4, 4, 0, 0]} />
                    <Bar dataKey="median_recovery_ms" name="Recovery (ms)" fill="#14b8a6" radius={[4, 4, 0, 0]} />
                  </BarChart>
                </ResponsiveContainer>
              </div>
            </div>

            <div className="rounded-xl bg-[#0b1220] border border-slate-800 p-5">
              <h3 className="text-xs font-semibold text-slate-300 mb-4">
                Total LLM API Calls Across Benchmark Suite
              </h3>
              <div className="h-64">
                <ResponsiveContainer width="100%" height="100%">
                  <BarChart data={chartData}>
                    <CartesianGrid strokeDasharray="3 3" stroke="#1e293b" />
                    <XAxis dataKey="mode" stroke="#94a3b8" fontSize={11} />
                    <YAxis stroke="#94a3b8" fontSize={11} />
                    <Tooltip
                      contentStyle={{
                        backgroundColor: "#060b14",
                        borderColor: "#334155",
                        fontSize: "12px",
                      }}
                    />
                    <Bar dataKey="llm_calls" name="LLM Calls" fill="#a855f7" radius={[4, 4, 0, 0]} />
                  </BarChart>
                </ResponsiveContainer>
              </div>
            </div>
          </div>

          {benchmarks.summary?.pricing_assumptions && (
            <div className="text-[11px] text-slate-500 bg-[#0b1220] rounded-lg px-4 py-2.5 border border-slate-800">
              Mode: {isSimulated ? "Controlled Simulation Benchmark (simulated Gemini latency)" : "Live Gemini API Benchmark"} ·{" "}
              Pricing assumption: {String(benchmarks.summary.pricing_assumptions.note || "")} (Input $
              {String(benchmarks.summary.pricing_assumptions.gemini_input_usd_per_1m_tokens)}/1M, Output $
              {String(benchmarks.summary.pricing_assumptions.gemini_output_usd_per_1m_tokens)}/1M)
            </div>
          )}
        </>
      )}
    </div>
  );
}

function StatMini({ label, value }: { label: string; value: string }) {
  return (
    <div className="bg-[#060b14] rounded-lg p-2.5 border border-slate-800">
      <div className="text-slate-500 text-[10px]">{label}</div>
      <div className="font-mono font-semibold text-slate-100 mt-0.5">{value}</div>
    </div>
  );
}
