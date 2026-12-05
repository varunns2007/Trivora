import React, { useState } from "react";
import { KeyRound, Settings, Shield } from "lucide-react";
import { api, getStoredToken, setStoredToken } from "../services/api";
import type { SettingsResponse } from "../types/api";

interface Props {
  settings: SettingsResponse | null;
  onRefresh: () => void;
}

export function SettingsPage({ settings, onRefresh }: Props) {
  const [token, setToken] = useState(getStoredToken());
  const [savedMsg, setSavedMsg] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);

  const saveToken = () => {
    setStoredToken(token);
    setSavedMsg("Operator token saved to browser session storage.");
    setErr(null);
  };

  const updatePolicy = async (promotion_policy: string) => {
    setErr(null);
    setSavedMsg(null);
    try {
      await api.updateSettings({ promotion_policy });
      setSavedMsg(`Promotion policy updated to '${promotion_policy}'.`);
      onRefresh();
    } catch (e) {
      setErr(e instanceof Error ? e.message : "Failed to update policy");
    }
  };

  const updateMode = async (benchmark_mode: string) => {
    setErr(null);
    setSavedMsg(null);
    try {
      await api.updateSettings({ benchmark_mode });
      setSavedMsg(`Controller intelligence mode set to '${benchmark_mode}'.`);
      onRefresh();
    } catch (e) {
      setErr(e instanceof Error ? e.message : "Failed to update mode");
    }
  };

  return (
    <div className="space-y-6 max-w-4xl">
      {/* Operator Auth Token */}
      <div className="rounded-xl bg-[#0b1220] border border-slate-800 p-5 space-y-3">
        <h2 className="text-sm font-semibold text-slate-100 flex items-center gap-2">
          <KeyRound className="w-4 h-4 text-amber-400" />
          Operator Authentication Token
        </h2>
        <p className="text-xs text-slate-400">
          Required for human approvals, controlled fault injection, benchmark runs, and policy updates.
          Stored in browser <code className="text-cyan-300">sessionStorage</code> only.
        </p>
        <div className="flex flex-col sm:flex-row gap-2">
          <input
            type="password"
            value={token}
            onChange={(e) => setToken(e.target.value)}
            placeholder="Enter APPROVAL_TOKEN..."
            className="flex-1 rounded-lg bg-[#060b14] border border-slate-700 px-3 py-2 text-xs text-slate-100 focus:outline-none focus:border-cyan-500"
          />
          <button
            type="button"
            onClick={saveToken}
            className="px-4 py-2 rounded-lg text-xs font-semibold bg-cyan-600 hover:bg-cyan-500 text-white"
          >
            Save Token
          </button>
        </div>
      </div>

      {/* Policy & Routing Mode */}
      <div className="rounded-xl bg-[#0b1220] border border-slate-800 p-5 space-y-4">
        <h2 className="text-sm font-semibold text-slate-100 flex items-center gap-2">
          <Settings className="w-4 h-4 text-cyan-400" />
          Memory &amp; Intelligence Policy
        </h2>

        <div className="grid grid-cols-1 sm:grid-cols-2 gap-4 text-xs">
          <div className="bg-[#060b14] rounded-lg p-4 border border-slate-800 space-y-2">
            <div className="font-semibold text-slate-200">L1 Cache Promotion Policy</div>
            <p className="text-slate-400">
              MVP requires 1 verified success; Enhanced requires ≥3 successes and Trust ≥ 0.80.
            </p>
            <div className="flex gap-2 pt-1">
              {["mvp", "enhanced"].map((p) => (
                <button
                  key={p}
                  type="button"
                  onClick={() => void updatePolicy(p)}
                  className={`px-3 py-1.5 rounded-md font-mono uppercase ${
                    settings?.promotion_policy === p
                      ? "bg-cyan-600 text-white"
                      : "bg-slate-800 text-slate-300 hover:bg-slate-700"
                  }`}
                >
                  {p}
                </button>
              ))}
            </div>
          </div>

          <div className="bg-[#060b14] rounded-lg p-4 border border-slate-800 space-y-2">
            <div className="font-semibold text-slate-200">Controller Operation Mode</div>
            <p className="text-slate-400">
              Switch between Memory-Adaptive routing and LLM-First baseline comparison.
            </p>
            <div className="flex gap-2 pt-1">
              {[
                { id: "memory_adaptive", label: "Memory-Adaptive" },
                { id: "llm_first", label: "LLM-First" },
              ].map((m) => (
                <button
                  key={m.id}
                  type="button"
                  onClick={() => void updateMode(m.id)}
                  className={`px-3 py-1.5 rounded-md font-medium ${
                    settings?.benchmark_mode === m.id
                      ? "bg-purple-600 text-white"
                      : "bg-slate-800 text-slate-300 hover:bg-slate-700"
                  }`}
                >
                  {m.label}
                </button>
              ))}
            </div>
          </div>
        </div>

        {savedMsg && (
          <div className="text-xs text-emerald-300 bg-emerald-500/10 border border-emerald-500/30 rounded-lg px-3 py-2">
            {savedMsg}
          </div>
        )}
        {err && (
          <div className="text-xs text-rose-300 bg-rose-500/10 border border-rose-500/30 rounded-lg px-3 py-2">
            {err}
          </div>
        )}
      </div>

      {/* System Runtime Configuration */}
      <div className="rounded-xl bg-[#0b1220] border border-slate-800 p-5 space-y-3">
        <h2 className="text-sm font-semibold text-slate-100 flex items-center gap-2">
          <Shield className="w-4 h-4 text-emerald-400" />
          Runtime Safety &amp; Provider Configuration
        </h2>
        <div className="grid grid-cols-2 sm:grid-cols-3 gap-2.5 text-xs">
          <ConfigItem label="Infra Mode" value={settings?.infra_mode || "—"} />
          <ConfigItem
            label="Gemini Status"
            value={
              !settings
                ? "Unknown (Controller offline)"
                : settings.gemini_configured
                ? `Available (${settings.gemini_model})`
                : settings.gemini_status === "daily_quota_exhausted"
                ? `Suspended (daily quota exhausted)`
                : settings.gemini_status === "rate_limited"
                ? `Rate limited (${settings.gemini_quota?.retry_after_seconds ?? "?"}s)`
                : "Unavailable (Fallback active)"
            }
          />
          <ConfigItem
            label="Adaption AI Flag"
            value={settings?.adaption_enabled ? "Enabled" : "Disabled (ADAPTION_ENABLED=false)"}
          />
          <ConfigItem
            label="L1 Max / TTL"
            value={`${settings?.l1_maxsize ?? 256} / ${settings?.l1_ttl_seconds ?? 900}s`}
          />
          <ConfigItem
            label="L2 Threshold"
            value={settings ? settings.l2_threshold.toFixed(2) : "0.90"}
          />
          <ConfigItem
            label="Cooldown / Approval TTL"
            value={`${settings?.cooldown_seconds ?? 30}s / ${settings?.approval_ttl_seconds ?? 120}s`}
          />
        </div>
      </div>
    </div>
  );
}

function ConfigItem({ label, value }: { label: string; value: string }) {
  return (
    <div className="bg-[#060b14] rounded-lg p-3 border border-slate-800">
      <div className="text-slate-500 text-[11px]">{label}</div>
      <div className="font-mono text-slate-200 mt-0.5 truncate">{value}</div>
    </div>
  );
}
