import React, { useEffect, useState } from "react";
import { KeyRound, Lock, Settings, Shield, Unlock } from "lucide-react";
import { api, getStoredToken, setStoredToken } from "../services/api";
import type { ModelsResponse, SettingsResponse } from "../types/api";
import {
  AdaptionLogo,
  DockerLogo,
  FastAPILogo,
  GeminiLogo,
  PythonLogo,
  ReactLogo,
  RenderLogo,
  ScikitLearnLogo,
  SqliteLogo,
} from "../components/BrandLogos";

interface Props {
  settings: SettingsResponse | null;
  models: ModelsResponse | null;
  onRefresh: () => void;
}

export function SettingsPage({ settings, models, onRefresh }: Props) {
  const [token, setToken] = useState(getStoredToken());
  const [authValid, setAuthValid] = useState<"checking" | "authorized" | "unauthorized">("checking");
  const [savedMsg, setSavedMsg] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    api
      .verifyAuth()
      .then(() => !cancelled && setAuthValid("authorized"))
      .catch(() => !cancelled && setAuthValid("unauthorized"));
    return () => {
      cancelled = true;
    };
  }, []);

  const saveToken = async () => {
    setErr(null);
    setSavedMsg(null);
    const clean = token.trim();
    if (!clean) {
      setStoredToken("");
      setAuthValid("unauthorized");
      setErr("Enter APPROVAL_TOKEN from your .env file before saving.");
      return;
    }
    setStoredToken(clean);
    try {
      await api.verifyAuth();
      setAuthValid("authorized");
      setSavedMsg("Operator token verified and saved in local browser storage.");
      onRefresh();
    } catch (e) {
      setStoredToken("");
      setAuthValid("unauthorized");
      setErr(
        e instanceof Error
          ? `Authorization failed (HTTP 403): ${e.message}`
          : "Invalid approval token"
      );
    }
  };

  const clearToken = () => {
    setStoredToken("");
    setToken("");
    setAuthValid("unauthorized");
    setSavedMsg("Operator token cleared.");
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
      setSavedMsg(`Controller routing mode set to '${benchmark_mode}'.`);
      onRefresh();
    } catch (e) {
      setErr(e instanceof Error ? e.message : "Failed to update mode");
    }
  };

  const integrations = [
    {
      name: "Docker Engine",
      role: "Isolated runtime & event stream",
      logo: <DockerLogo className="w-5 h-5" />,
      status: settings?.infra_mode === "docker" ? "Connected" : settings?.infra_mode || "HTTP Mode",
      ok: true,
    },
    {
      name: "Render Cloud ML",
      role: "Remote IF + RF inference endpoint",
      logo: <RenderLogo className="w-5 h-5" />,
      status: models?.cloud_ml?.connected ? "Connected" : "Local Fallback",
      ok: Boolean(models?.cloud_ml?.connected),
    },
    {
      name: "Google Gemini",
      role: settings?.gemini_model || "gemini-3.5-flash-lite",
      logo: <GeminiLogo className="w-5 h-5" />,
      status: settings?.gemini_configured ? "Available" : settings?.gemini_status || "Fallback",
      ok: Boolean(settings?.gemini_configured),
    },
    {
      name: "Adaption AI Labs",
      role: "57 curated diagnostic entries",
      logo: <AdaptionLogo className="w-5 h-5" />,
      status: models?.adaption?.connection?.connected ? "Authenticated" : "Local Pack Active",
      ok: true,
    },
    {
      name: "scikit-learn 1.6.1",
      role: "Isolation Forest & Random Forest",
      logo: <ScikitLearnLogo className="w-5 h-5" />,
      status: "Ready (0.85 thr)",
      ok: true,
    },
    {
      name: "Python + FastAPI",
      role: "Controller & Target Services",
      logo: (
        <span className="flex items-center gap-1">
          <PythonLogo className="w-4 h-4" />
          <FastAPILogo className="w-4 h-4" />
        </span>
      ),
      status: "Active",
      ok: true,
    },
    {
      name: "React + Tailwind",
      role: "Pure Black Enterprise Console",
      logo: <ReactLogo className="w-5 h-5" />,
      status: "Bundled Local",
      ok: true,
    },
    {
      name: "SQLite WAL",
      role: "L3 knowledge & event durability",
      logo: <SqliteLogo className="w-5 h-5" />,
      status: "WAL Enabled",
      ok: true,
    },
  ];

  return (
    <div className="space-y-5 max-w-5xl">
      {/* Integrations Grid */}
      <div className="sl-card p-5 space-y-3">
        <h2 className="text-sm font-semibold text-[#F5F5F5]">
          Technology Stack &amp; Integration Health
        </h2>
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3">
          {integrations.map((item) => (
            <div key={item.name} className="sl-surface-well p-3 space-y-2">
              <div className="flex items-center justify-between gap-2">
                <div className="flex items-center gap-2">
                  <div className="p-1.5 rounded bg-[#090909] border border-[#202020]">
                    {item.logo}
                  </div>
                  <span className="text-xs font-semibold text-[#F5F5F5]">{item.name}</span>
                </div>
              </div>
              <div className="text-[11px] text-[#858585] truncate">{item.role}</div>
              <div
                className={`text-[10px] font-mono ${
                  item.ok ? "text-[#00E59B]" : "text-[#FFB020]"
                }`}
              >
                ● {item.status}
              </div>
            </div>
          ))}
        </div>
      </div>

      {/* Operator Auth Token */}
      <div className="sl-card p-5 space-y-3">
        <div className="flex items-center justify-between gap-2">
          <h2 className="text-sm font-semibold text-[#F5F5F5] flex items-center gap-2">
            <KeyRound className="w-4 h-4 text-[#FFB020]" />
            Operator Authorization Controls
          </h2>
          <span
            className={`inline-flex items-center gap-1 text-[10px] font-mono px-2 py-0.5 rounded border ${
              authValid === "authorized"
                ? "bg-[#00E59B]/10 text-[#00E59B] border-[#00E59B]/35"
                : "bg-[#FFB020]/10 text-[#FFB020] border-[#FFB020]/35"
            }`}
          >
            {authValid === "authorized" ? (
              <>
                <Unlock className="w-3 h-3" /> AUTHORIZED
              </>
            ) : (
              <>
                <Lock className="w-3 h-3" /> UNAUTHORIZED
              </>
            )}
          </span>
        </div>
        <p className="text-xs text-[#858585]">
          Required for human approvals, controlled fault injection, benchmark execution, and policy changes. Stored locally in browser <code className="text-[#00D9FF]">localStorage</code> scoped per origin and verified against <code className="text-[#00D9FF]">/api/auth/verify</code>. Never logged or exposed.
        </p>
        <div className="flex flex-col sm:flex-row gap-2">
          <input
            type="password"
            value={token}
            onChange={(e) => setToken(e.target.value)}
            placeholder="Paste APPROVAL_TOKEN from .env..."
            className="flex-1 rounded-lg bg-[#050505] border border-[#262626] px-3 py-2 text-xs font-mono text-[#F5F5F5] focus:outline-none focus:border-[#00D9FF]"
          />
          <button
            type="button"
            onClick={() => void saveToken()}
            className="px-4 py-2 rounded-lg text-xs font-semibold bg-[#00D9FF] hover:bg-[#00D9FF]/90 text-black"
          >
            Save &amp; Verify
          </button>
          <button
            type="button"
            onClick={clearToken}
            className="px-3.5 py-2 rounded-lg text-xs font-semibold bg-[#FF4057]/12 hover:bg-[#FF4057]/20 border border-[#FF4057]/35 text-[#FF4057]"
          >
            Clear Token
          </button>
        </div>
      </div>

      {/* Policy & Routing Mode */}
      <div className="sl-card p-5 space-y-4">
        <h2 className="text-sm font-semibold text-[#F5F5F5] flex items-center gap-2">
          <Settings className="w-4 h-4 text-[#00D9FF]" />
          Memory &amp; Intelligence Routing Policy
        </h2>

        <div className="grid grid-cols-1 sm:grid-cols-2 gap-4 text-xs">
          <div className="sl-surface-well p-4 space-y-2">
            <div className="font-semibold text-[#F5F5F5]">L1 Cache Promotion Policy</div>
            <p className="text-[#858585]">
              MVP requires 1 verified success; Enhanced requires ≥3 successes and Trust ≥ 0.80.
            </p>
            <div className="flex gap-2 pt-1">
              {["mvp", "enhanced"].map((p) => (
                <button
                  key={p}
                  type="button"
                  onClick={() => void updatePolicy(p)}
                  className={`px-3 py-1.5 rounded-md font-mono uppercase border transition-colors ${
                    settings?.promotion_policy === p
                      ? "bg-[#00D9FF] text-black border-[#00D9FF] font-semibold"
                      : "bg-[#101010] text-[#858585] border-[#262626] hover:text-[#F5F5F5]"
                  }`}
                >
                  {p}
                </button>
              ))}
            </div>
          </div>

          <div className="sl-surface-well p-4 space-y-2">
            <div className="font-semibold text-[#F5F5F5]">Controller Operation Mode</div>
            <p className="text-[#858585]">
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
                  className={`px-3 py-1.5 rounded-md font-medium border transition-colors ${
                    settings?.benchmark_mode === m.id
                      ? "bg-[#A78BFA] text-black border-[#A78BFA] font-semibold"
                      : "bg-[#101010] text-[#858585] border-[#262626] hover:text-[#F5F5F5]"
                  }`}
                >
                  {m.label}
                </button>
              ))}
            </div>
          </div>
        </div>

        {savedMsg && (
          <div className="text-xs font-mono text-[#00E59B] bg-[#00E59B]/10 border border-[#00E59B]/35 rounded-lg px-3 py-2">
            {savedMsg}
          </div>
        )}
        {err && (
          <div className="text-xs font-mono text-[#FF4057] bg-[#FF4057]/10 border border-[#FF4057]/35 rounded-lg px-3 py-2">
            {err}
          </div>
        )}
      </div>

      {/* Verification Profiles & Safety Policy Summary */}
      <div className="sl-card p-5 space-y-3">
        <h2 className="text-sm font-semibold text-[#F5F5F5] flex items-center gap-2">
          <Shield className="w-4 h-4 text-[#00E59B]" />
          Adaptive Verification Profiles &amp; Safety Guardrails
        </h2>
        <div className="grid grid-cols-1 md:grid-cols-3 gap-3 text-xs">
          <div className="sl-surface-well p-3 space-y-1">
            <div className="font-mono font-semibold text-[#00E59B]">FAST PROFILE</div>
            <div className="text-[#858585]">
              Allowlisted v1 restarts with L1/L2 or deterministic evidence · 6 probes over ~5s + 35s monitoring.
            </div>
          </div>
          <div className="sl-surface-well p-3 space-y-1">
            <div className="font-mono font-semibold text-[#00D9FF]">STANDARD PROFILE</div>
            <div className="text-[#858585]">
              Unfamiliar faults (Gemini / Fallback) &amp; auto-extended borderline latency · 6+ probes over ~8s.
            </div>
          </div>
          <div className="sl-surface-well p-3 space-y-1">
            <div className="font-mono font-semibold text-[#FFB020]">PROTECTED PROFILE</div>
            <div className="text-[#858585]">
              Version rollbacks (`v2 → v1`) · Mandatory explicit human approval + 10s verification + version check.
            </div>
          </div>
        </div>
        <div className="grid grid-cols-2 sm:grid-cols-3 gap-2.5 text-xs pt-1">
          <ConfigItem label="Infra Mode" value={settings?.infra_mode || "—"} />
          <ConfigItem
            label="L1 Max / TTL"
            value={`${settings?.l1_maxsize ?? 256} / ${settings?.l1_ttl_seconds ?? 3600}s`}
          />
          <ConfigItem
            label="L2 Threshold"
            value={settings ? settings.l2_threshold.toFixed(2) : "0.90"}
          />
          <ConfigItem
            label="Cooldown / Approval TTL"
            value={`${settings?.cooldown_seconds ?? 30}s / ${settings?.approval_ttl_seconds ?? 120}s`}
          />
          <ConfigItem label="Max Attempts / Incident" value="2 (SafetyPolicy locked)" />
          <ConfigItem label="Adaption Flag" value={settings?.adaption_enabled ? "Enabled" : "Local Pack"} />
        </div>
      </div>
    </div>
  );
}

function ConfigItem({ label, value }: { label: string; value: string }) {
  return (
    <div className="sl-surface-well p-2.5">
      <div className="text-[#858585] text-[10px]">{label}</div>
      <div className="font-mono text-[#F5F5F5] mt-0.5 truncate">{value}</div>
    </div>
  );
}
