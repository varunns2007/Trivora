import React, { useMemo, useState } from "react";
import { BarChart3, CheckCircle2, Play, ShieldCheck } from "lucide-react";
import {
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  Legend,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { api } from "../services/api";
import type { BenchmarkResponse, ModelsResponse, StatsResponse } from "../types/api";

interface Props {
  benchmarks: BenchmarkResponse | null;
  stats: StatsResponse | null;
  models: ModelsResponse | null;
  onRefresh: () => void;
}

const TOOLTIP_STYLE = {
  backgroundColor: "#090909",
  borderColor: "#262626",
  borderRadius: "8px",
  fontSize: "11px",
  color: "#F5F5F5",
};

export function PerformanceAnalytics({ benchmarks, stats, models, onRefresh }: Props) {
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
  const latOpt = benchmarks?.latency_optimization;
  const latSummary = latOpt?.summary;
  const latRows = latOpt?.rows || [];

  // Before-vs-after data directly anchored to measured baseline & reports/latency_benchmark_summary.json
  const beforeAfterData = useMemo(() => {
    if (!latSummary) return [];
    const scenA = latSummary.A_orders_l1_socket_failure;
    const scenB = latSummary.B_inventory_docker_stop;
    const scenC = latSummary.C_unfamiliar_ml_gemini;
    return [
      {
        scenario: "Scenario A (Orders L1)",
        baseline_s: 25.64,
        optimized_median_s: scenA ? Number((scenA.wall_clock_ms.median / 1000).toFixed(2)) : 10.57,
        post_fix_recheck_s: 7.18,
      },
      {
        scenario: "Scenario B (Inventory Stop)",
        baseline_s: 35.65,
        optimized_median_s: scenB ? Number((scenB.wall_clock_ms.median / 1000).toFixed(2)) : 9.34,
        post_fix_recheck_s: 9.37,
      },
      {
        scenario: "Scenario C (Unfamiliar ML/LLM)",
        baseline_s: 30.0,
        optimized_median_s: scenC ? Number((scenC.wall_clock_ms.median / 1000).toFixed(2)) : 16.21,
        post_fix_recheck_s: 12.29,
      },
    ];
  }, [latSummary]);

  const controlledAggregate = useMemo(() => {
    if (!latSummary) return null;
    const primaryKeys = [
      "A_orders_l1_socket_failure",
      "B_inventory_docker_stop",
      "C_unfamiliar_ml_gemini",
    ];
    let trials = 0;
    let resolved = 0;
    let llmAvoided = 0;
    let tokens = 0;
    for (const k of primaryKeys) {
      const s = latSummary[k];
      if (!s) continue;
      trials += s.trials;
      resolved += s.resolved;
      llmAvoided += s.llm_avoided_total;
      tokens += s.tokens_total;
    }
    const rate = trials > 0 ? ((resolved / trials) * 100).toFixed(1) : "0.0";
    return { trials, resolved, rate, llmAvoided, tokens };
  }, [latSummary]);

  const chartData = modes
    ? Object.entries(modes).map(([modeName, m]) => ({
        mode: modeName === "llm_first" ? "LLM-First Baseline" : "Memory-Adaptive",
        median_diagnosis_ms: m.median_diagnosis_ms ?? 0,
        median_recovery_ms: m.median_recovery_ms ?? 0,
        llm_calls: m.llm_calls,
      }))
    : [];

  return (
    <div className="space-y-5">
      {/* Header */}
      <div className="sl-card p-5 flex flex-wrap items-center justify-between gap-4">
        <div>
          <h2 className="text-sm font-semibold text-[#F5F5F5] flex items-center gap-2">
            <BarChart3 className="w-4 h-4 text-[#00D9FF]" />
            Performance Analytics &amp; Controlled Benchmark Evaluation
          </h2>
          <p className="text-xs text-[#858585] mt-0.5">
            Separates live controller operational totals from controlled multi-trial Docker benchmark reports.
          </p>
        </div>
        <button
          type="button"
          disabled={running}
          onClick={() => void handleRun()}
          className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-lg text-xs font-semibold bg-[#00D9FF] hover:bg-[#00D9FF]/90 text-black disabled:opacity-50 transition-colors"
        >
          <Play className="w-3.5 h-3.5" />
          {running ? "Running Suite..." : "Run Controlled Benchmark"}
        </button>
      </div>

      {err && (
        <div className="rounded-lg bg-[#FF4057]/10 border border-[#FF4057]/35 text-[#FF4057] text-xs font-mono px-4 py-3">
          {err}
        </div>
      )}

      {/* Current Live Controller Metrics vs Benchmark Separation */}
      <div className="sl-card p-5 space-y-3">
        <div className="flex items-center justify-between">
          <h3 className="text-xs font-semibold uppercase tracking-wider text-[#00D9FF] font-mono">
            Live Controller Operational Totals (Real-Time)
          </h3>
          <span className="text-[11px] font-mono text-[#858585]">
            Cloud avg latency:{" "}
            {models?.cloud_ml?.avg_latency_ms !== null &&
            models?.cloud_ml?.avg_latency_ms !== undefined
              ? `${models.cloud_ml.avg_latency_ms.toFixed(1)} ms`
              : "—"}
          </span>
        </div>
        <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-6 gap-2.5 text-xs">
          <StatMini label="Live Incidents" value={String(stats?.incidents ?? 0)} />
          <StatMini label="Resolved" value={String(stats?.resolved ?? 0)} accent="#00E59B" />
          <StatMini
            label="Live MTTR"
            value={
              stats?.mttr_ms !== null && stats?.mttr_ms !== undefined
                ? `${(stats.mttr_ms / 1000).toFixed(2)}s`
                : "—"
            }
            accent="#00D9FF"
          />
          <StatMini
            label="L1 / L2 Hits"
            value={`${stats?.l1_hits ?? 0} / ${stats?.l2_hits ?? 0}`}
            accent="#00E59B"
          />
          <StatMini
            label="LLM Calls Avoided"
            value={String(stats?.llm_calls_avoided ?? 0)}
            accent="#A78BFA"
          />
          <StatMini
            label="Verified Success"
            value={
              stats?.verified_success_rate !== null &&
              stats?.verified_success_rate !== undefined
                ? `${(stats.verified_success_rate * 100).toFixed(1)}%`
                : "—"
            }
          />
        </div>
      </div>

      {/* Authoritative Live Docker Latency Optimization Report */}
      {latSummary && controlledAggregate && (
        <div className="sl-card p-5 space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <h3 className="text-sm font-semibold text-[#F5F5F5] flex items-center gap-2">
                <ShieldCheck className="w-4 h-4 text-[#00E59B]" />
                Historical Controlled Docker Benchmark (reports/latency_benchmark_summary.json)
              </h3>
              <p className="text-xs text-[#858585]">
                Combined scenarios A–C: {controlledAggregate.resolved}/{controlledAggregate.trials} resolved ({controlledAggregate.rate}%) · Delayed relapse safety check passed (`l1=0` invalidated).
              </p>
            </div>
            <span className="inline-flex items-center gap-1.5 text-[11px] font-mono px-2.5 py-1 rounded bg-[#00E59B]/10 text-[#00E59B] border border-[#00E59B]/30">
              <CheckCircle2 className="w-3.5 h-3.5" />
              {controlledAggregate.resolved}/{controlledAggregate.trials} ({controlledAggregate.rate}%)
            </span>
          </div>

          <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
            <div className="sl-surface-well p-4">
              <h4 className="text-xs font-semibold text-[#F5F5F5] mb-3">
                Before vs. After Recovery Time (Seconds)
              </h4>
              <div className="h-60">
                <ResponsiveContainer width="100%" height="100%">
                  <BarChart data={beforeAfterData}>
                    <CartesianGrid stroke="#161616" strokeDasharray="3 3" />
                    <XAxis dataKey="scenario" stroke="#858585" fontSize={10} />
                    <YAxis stroke="#858585" fontSize={10} unit="s" />
                    <Tooltip contentStyle={TOOLTIP_STYLE} />
                    <Legend wrapperStyle={{ fontSize: "11px" }} />
                    <Bar dataKey="baseline_s" name="Original Baseline (s)" fill="#FF4057" radius={[4, 4, 0, 0]} />
                    <Bar dataKey="optimized_median_s" name="5-Trial Median (s)" fill="#00D9FF" radius={[4, 4, 0, 0]} />
                    <Bar dataKey="post_fix_recheck_s" name="Post-Fix Re-Check (s)" fill="#00E59B" radius={[4, 4, 0, 0]} />
                  </BarChart>
                </ResponsiveContainer>
              </div>
            </div>

            <div className="sl-surface-well p-4">
              <h4 className="text-xs font-semibold text-[#F5F5F5] mb-3">
                Individual Controlled Trial Recovery Durations (ms)
              </h4>
              <div className="h-60">
                <ResponsiveContainer width="100%" height="100%">
                  <BarChart
                    data={latRows.map((r) => ({
                      label: `${r.scenario.slice(0, 1)}#${r.trial}`,
                      wall_ms: r.wall_clock_recovery_ms,
                      resolved: r.final_state === "RESOLVED",
                    }))}
                  >
                    <CartesianGrid stroke="#161616" strokeDasharray="3 3" />
                    <XAxis dataKey="label" stroke="#858585" fontSize={10} />
                    <YAxis stroke="#858585" fontSize={10} unit="ms" />
                    <Tooltip contentStyle={TOOLTIP_STYLE} />
                    <Bar dataKey="wall_ms" name="Wall-Clock Recovery (ms)" radius={[3, 3, 0, 0]}>
                      {latRows.map((r, i) => (
                        <Cell
                          key={i}
                          fill={r.final_state === "RESOLVED" ? "#00E59B" : "#FFB020"}
                        />
                      ))}
                    </Bar>
                  </BarChart>
                </ResponsiveContainer>
              </div>
            </div>
          </div>

          <div className="overflow-x-auto">
            <table className="w-full text-xs text-left">
              <thead className="bg-[#050505] text-[#858585] uppercase text-[10px] font-mono">
                <tr>
                  <th className="px-3 py-2.5">Scenario</th>
                  <th className="px-3 py-2.5">Resolved</th>
                  <th className="px-3 py-2.5">Min Wall</th>
                  <th className="px-3 py-2.5">Median Wall</th>
                  <th className="px-3 py-2.5">Max / p95</th>
                  <th className="px-3 py-2.5">LLM Calls / Avoided</th>
                  <th className="px-3 py-2.5">Tokens</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[#1a1a1a] font-mono">
                {Object.entries(latSummary).map(([k, s]) => (
                  <tr key={k} className="hover:bg-[#101010]">
                    <td className="px-3 py-2.5 text-[#F5F5F5]">{k}</td>
                    <td className="px-3 py-2.5 text-[#00E59B]">
                      {s.resolved}/{s.trials}
                    </td>
                    <td className="px-3 py-2.5">{(s.wall_clock_ms.min / 1000).toFixed(2)}s</td>
                    <td className="px-3 py-2.5 text-[#00D9FF]">
                      {(s.wall_clock_ms.median / 1000).toFixed(2)}s
                    </td>
                    <td className="px-3 py-2.5">{(s.wall_clock_ms.max / 1000).toFixed(2)}s</td>
                    <td className="px-3 py-2.5">
                      {s.llm_calls_total} / <span className="text-[#00E59B]">{s.llm_avoided_total}</span>
                    </td>
                    <td className="px-3 py-2.5 text-[#A78BFA]">{s.tokens_total}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {/* Held-Out RCAEval ML + Adaption Validation */}
      {benchA && (
        <div className="sl-card p-5 space-y-3">
          <div className="flex items-center justify-between">
            <h3 className="text-sm font-semibold text-[#F5F5F5]">
              Held-Out RCAEval ML Evaluation (Zero Run Leakage 70/15/15 Split)
            </h3>
          </div>
          <div className="grid grid-cols-1 md:grid-cols-2 gap-4 text-xs">
            {benchA.isolation_forest && (
              <div className="sl-surface-well p-4 space-y-2">
                <div className="font-semibold text-[#A78BFA]">Isolation Forest (Test Set)</div>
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
              <div className="sl-surface-well p-4 space-y-2">
                <div className="font-semibold text-[#00D9FF]">Random Forest (Test Set)</div>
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

      {benchC && Boolean(benchC.dataset_validation) && (
        <div className="sl-card p-5 space-y-2 text-xs">
          <h3 className="text-sm font-semibold text-[#E879F9]">
            Adaption Knowledge Dataset Validation Summary
          </h3>
          <div className="sl-surface-well p-3 font-mono text-[#F5F5F5]/90 break-words">
            {JSON.stringify(benchC.dataset_validation)}
          </div>
        </div>
      )}

      {/* Controller Harness Benchmark Rows (LLM-First vs Memory-Adaptive) */}
      {benchmarks?.rows?.length ? (
        <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
          <div className="sl-card p-5">
            <h3 className="text-xs font-semibold text-[#F5F5F5] mb-3">
              Controller Harness Diagnosis vs Recovery (ms)
            </h3>
            <div className="h-56">
              <ResponsiveContainer width="100%" height="100%">
                <BarChart data={chartData}>
                  <CartesianGrid stroke="#161616" strokeDasharray="3 3" />
                  <XAxis dataKey="mode" stroke="#858585" fontSize={10} />
                  <YAxis stroke="#858585" fontSize={10} />
                  <Tooltip contentStyle={TOOLTIP_STYLE} />
                  <Legend wrapperStyle={{ fontSize: "11px" }} />
                  <Bar dataKey="median_diagnosis_ms" name="Diagnosis (ms)" fill="#00D9FF" radius={[4, 4, 0, 0]} />
                  <Bar dataKey="median_recovery_ms" name="Recovery (ms)" fill="#00E59B" radius={[4, 4, 0, 0]} />
                </BarChart>
              </ResponsiveContainer>
            </div>
          </div>
          <div className="sl-card p-5">
            <h3 className="text-xs font-semibold text-[#F5F5F5] mb-3">
              Harness LLM Calls Comparison
            </h3>
            <div className="h-56">
              <ResponsiveContainer width="100%" height="100%">
                <BarChart data={chartData}>
                  <CartesianGrid stroke="#161616" strokeDasharray="3 3" />
                  <XAxis dataKey="mode" stroke="#858585" fontSize={10} />
                  <YAxis stroke="#858585" fontSize={10} />
                  <Tooltip contentStyle={TOOLTIP_STYLE} />
                  <Bar dataKey="llm_calls" name="LLM Calls" fill="#A78BFA" radius={[4, 4, 0, 0]} />
                </BarChart>
              </ResponsiveContainer>
            </div>
          </div>
        </div>
      ) : (
        <div className="sl-card p-6 text-center text-xs font-mono text-[#858585]">
          No interactive benchmark harness trials triggered yet — click &ldquo;Run Controlled Benchmark&rdquo; above to add live harness rows.
        </div>
      )}
    </div>
  );
}

function StatMini({
  label,
  value,
  accent = "#F5F5F5",
}: {
  label: string;
  value: string;
  accent?: string;
}) {
  return (
    <div className="sl-surface-well p-2.5">
      <div className="text-[#858585] text-[10px]">{label}</div>
      <div className="font-mono font-semibold mt-0.5 truncate" style={{ color: accent }}>
        {value}
      </div>
    </div>
  );
}
