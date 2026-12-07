import React from "react";
import {
  Activity,
  Cpu,
  Lock,
  LogOut,
  MessageSquare,
  Moon,
  Radio,
  Sliders,
  Sun,
} from "lucide-react";
import { apiRequest, setUnauthorizedHandler } from "./api";
import { ConfirmModal, ConfirmState } from "./components/ConfirmModal";
import { EsimTab } from "./tabs/EsimTab";
import { HardwareTab } from "./tabs/HardwareTab";
import { OverviewTab } from "./tabs/OverviewTab";
import { SimTab } from "./tabs/SimTab";
import { SmsTab } from "./tabs/SmsTab";
import { TelemetrySnapshot } from "./types";

type TabId = "overview" | "sim" | "esim" | "sms" | "hardware";
type Theme = "light" | "dark";

const TABS: Array<{ id: TabId; label: string; icon: React.ComponentType<{ className?: string }> }> = [
  { id: "overview", label: "监控总览", icon: Activity },
  { id: "sim", label: "SIM 与 5G", icon: Radio },
  { id: "esim", label: "eSIM 管理", icon: Cpu },
  { id: "sms", label: "短信与转发", icon: MessageSquare },
  { id: "hardware", label: "硬件与系统", icon: Sliders },
];

function getInitialTheme(): Theme {
  const saved = localStorage.getItem("rmx3370_theme");
  if (saved === "light" || saved === "dark") return saved;
  return window.matchMedia?.("(prefers-color-scheme: dark)").matches ? "dark" : "light";
}

export default function App() {
  const [theme, setTheme] = React.useState<Theme>(getInitialTheme);
  const [authChecked, setAuthChecked] = React.useState(false);
  const [authenticated, setAuthenticated] = React.useState(false);
  const [password, setPassword] = React.useState("");
  const [loginError, setLoginError] = React.useState("");
  const [loginBusy, setLoginBusy] = React.useState(false);

  const [tab, setTab] = React.useState<TabId>("overview");
  const [simNeedsRefresh, setSimNeedsRefresh] = React.useState(false);
  const [telemetry, setTelemetry] = React.useState<TelemetrySnapshot | null>(null);
  const [streamConnected, setStreamConnected] = React.useState(false);

  const [confirmState, setConfirmState] = React.useState<ConfirmState | null>(null);
  const [confirmBusy, setConfirmBusy] = React.useState(false);
  const [toast, setToast] = React.useState<{ msg: string; type: "ok" | "err" } | null>(null);

  React.useEffect(() => {
    const root = document.documentElement;
    if (theme === "dark") {
      root.classList.add("dark");
    } else {
      root.classList.remove("dark");
    }
    localStorage.setItem("rmx3370_theme", theme);
  }, [theme]);

  const toggleTheme = () => setTheme((prev) => (prev === "dark" ? "light" : "dark"));

  const showToast = React.useCallback((msg: string, type: "ok" | "err" = "ok") => {
    setToast({ msg, type });
  }, []);

  React.useEffect(() => {
    if (!toast) return;
    const t = setTimeout(() => setToast(null), 4000);
    return () => clearTimeout(t);
  }, [toast]);

  const clearSessionState = React.useCallback((errorMessage?: string) => {
    setAuthenticated(false);
    setStreamConnected(false);
    setTelemetry(null);
    setConfirmState(null);
    setConfirmBusy(false);
    if (errorMessage) {
      setLoginError(errorMessage);
    }
  }, []);

  React.useEffect(() => {
    setUnauthorizedHandler(() => {
      clearSessionState("登录会话已过期，请重新登录");
    });
    return () => setUnauthorizedHandler(null);
  }, [clearSessionState]);

  React.useEffect(() => {
    apiRequest<{ authenticated: boolean }>("/api/auth/me")
      .then((res) => setAuthenticated(res.authenticated))
      .catch(() => setAuthenticated(false))
      .finally(() => setAuthChecked(true));
  }, []);

  React.useEffect(() => {
    if (!authenticated) return;
    let lastAuthRecheck = 0;
    const es = new EventSource("/api/stream");
    es.onopen = () => setStreamConnected(true);
    es.onmessage = (ev) => {
      try {
        setTelemetry(JSON.parse(ev.data) as TelemetrySnapshot);
      } catch {
        // ignore malformed chunk
      }
    };
    es.onerror = () => {
      setStreamConnected(false);
      const now = Date.now();
      if (now - lastAuthRecheck > 5000) {
        lastAuthRecheck = now;
        apiRequest<{ authenticated: boolean }>("/api/auth/me")
          .then((res) => {
            if (!res.authenticated) {
              clearSessionState("登录会话已过期，请重新登录");
            }
          })
          .catch(() => {});
      }
    };
    return () => es.close();
  }, [authenticated, clearSessionState]);

  const handleLogin = async (e: React.FormEvent) => {
    e.preventDefault();
    setLoginBusy(true);
    setLoginError("");
    try {
      await apiRequest("/api/auth/login", {
        method: "POST",
        body: JSON.stringify({ password }),
      });
      setPassword("");
      setAuthenticated(true);
    } catch (err) {
      setLoginError((err as Error).message);
    } finally {
      setLoginBusy(false);
    }
  };

  const handleLogout = async () => {
    await apiRequest("/api/auth/logout", { method: "POST" }).catch(() => {});
    clearSessionState();
  };

  const openConfirm = React.useCallback((state: ConfirmState) => {
    setConfirmState({
      ...state,
      onConfirm: async () => {
        setConfirmBusy(true);
        try {
          await state.onConfirm();
          setConfirmState(null);
        } finally {
          setConfirmBusy(false);
        }
      },
    });
  }, []);

  if (!authChecked) {
    return (
      <div className="flex min-h-screen items-center justify-center text-sm text-slate-500 dark:text-slate-400">
        加载中...
      </div>
    );
  }

  if (!authenticated) {
    return (
      <div className="flex min-h-screen items-center justify-center p-4">
        <form
          onSubmit={handleLogin}
          className="dash-card w-full max-w-sm rounded-2xl p-6 shadow-xl space-y-4"
        >
          <div className="flex items-center justify-between gap-2">
            <div className="flex items-center gap-2.5">
              <div className="flex h-9 w-9 items-center justify-center rounded-xl bg-cyan-500/15 text-cyan-600 dark:text-cyan-400">
                <Lock className="h-4 w-4" />
              </div>
              <div>
                <h1 className="text-base font-semibold text-slate-900 dark:text-slate-100">
                  RMX3370 Dashboard
                </h1>
                <p className="text-xs text-slate-500 dark:text-slate-400">
                  Ubuntu 24.04 ARM64 控制台
                </p>
              </div>
            </div>
            <button
              type="button"
              onClick={toggleTheme}
              title={theme === "dark" ? "切换白天主题" : "切换夜间主题"}
              className="dash-btn-secondary p-2"
            >
              {theme === "dark" ? (
                <Sun className="h-4 w-4 text-amber-400" />
              ) : (
                <Moon className="h-4 w-4 text-slate-600" />
              )}
            </button>
          </div>

          <input
            type="password"
            autoFocus
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            placeholder="输入管理员密码"
            className="dash-input w-full px-3.5 py-2.5 text-sm"
          />

          {loginError && (
            <div className="rounded-lg border border-rose-300 bg-rose-50 px-3 py-2 text-xs text-rose-700 dark:border-rose-500/30 dark:bg-rose-950/30 dark:text-rose-300">
              {loginError}
            </div>
          )}

          <button
            type="submit"
            disabled={loginBusy || !password}
            className="w-full rounded-lg bg-cyan-600 py-2.5 text-sm font-medium text-white hover:bg-cyan-500 disabled:opacity-40"
          >
            {loginBusy ? "验证中..." : "登录"}
          </button>
        </form>
      </div>
    );
  }

  return (
    <div className="min-h-screen">
      {/* Header */}
      <header className="sticky top-0 z-30 border-b border-slate-200 bg-white/90 backdrop-blur dark:border-slate-800/80 dark:bg-[#0b0f17]/90">
        <div className="mx-auto flex max-w-7xl items-center justify-between gap-4 px-4 py-3">
          <div className="flex items-center gap-3">
            <span className="font-mono text-sm font-semibold tracking-tight text-slate-900 dark:text-slate-100">
              RMX3370
            </span>
            <span className="flex items-center gap-1.5 text-xs text-slate-500 dark:text-slate-400">
              <span
                className={`h-2 w-2 rounded-full ${
                  streamConnected ? "bg-emerald-500 dark:bg-emerald-400" : "bg-amber-400"
                }`}
              />
              {telemetry?.hostname || "connecting"}
            </span>
          </div>

          <nav className="hidden items-center gap-1 md:flex">
            {TABS.map(({ id, label, icon: Icon }) => (
              <button
                key={id}
                onClick={() => setTab(id)}
                className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-medium transition ${
                  tab === id
                    ? "bg-cyan-500/15 text-cyan-700 dark:text-cyan-300"
                    : "text-slate-600 hover:bg-slate-100 hover:text-slate-900 dark:text-slate-400 dark:hover:bg-slate-800/70 dark:hover:text-slate-200"
                }`}
              >
                <Icon className="h-3.5 w-3.5" />
                {label}
              </button>
            ))}
          </nav>

          <div className="flex items-center gap-2">
            <button
              onClick={toggleTheme}
              title={theme === "dark" ? "切换白天主题" : "切换夜间主题"}
              className="dash-btn-secondary inline-flex items-center gap-1.5 px-2.5 py-1.5 text-xs"
            >
              {theme === "dark" ? (
                <>
                  <Sun className="h-3.5 w-3.5 text-amber-400" />
                  <span className="hidden sm:inline">白天</span>
                </>
              ) : (
                <>
                  <Moon className="h-3.5 w-3.5 text-slate-600" />
                  <span className="hidden sm:inline">夜间</span>
                </>
              )}
            </button>
            <button
              onClick={() => void handleLogout()}
              className="dash-btn-secondary inline-flex items-center gap-1.5 px-2.5 py-1.5 text-xs"
            >
              <LogOut className="h-3.5 w-3.5" />
              退出
            </button>
          </div>
        </div>

        {/* Mobile Nav */}
        <div className="flex gap-1 overflow-x-auto border-t border-slate-200 px-3 py-2 dark:border-slate-800/70 md:hidden">
          {TABS.map(({ id, label, icon: Icon }) => (
            <button
              key={id}
              onClick={() => setTab(id)}
              className={`inline-flex shrink-0 items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-medium ${
                tab === id
                  ? "bg-cyan-500/15 text-cyan-700 dark:text-cyan-300"
                  : "text-slate-600 hover:bg-slate-100 dark:text-slate-400 dark:hover:bg-slate-800/70"
              }`}
            >
              <Icon className="h-3.5 w-3.5" />
              {label}
            </button>
          ))}
        </div>
      </header>

      {/* Main Content */}
      <main className="mx-auto max-w-7xl px-4 py-6">
        {tab === "overview" && (
          <OverviewTab telemetry={telemetry} onConfirm={openConfirm} onToast={showToast} />
        )}
        {tab === "sim" && (
          <SimTab
            onConfirm={openConfirm}
            onToast={showToast}
            forceRefreshOnMount={simNeedsRefresh}
            onRefreshed={() => setSimNeedsRefresh(false)}
          />
        )}
        {tab === "esim" && (
          <EsimTab
            onConfirm={openConfirm}
            onToast={showToast}
            onProfileChanged={() => setSimNeedsRefresh(true)}
          />
        )}
        {tab === "sms" && <SmsTab onConfirm={openConfirm} onToast={showToast} />}
        {tab === "hardware" && (
          <HardwareTab telemetry={telemetry} onConfirm={openConfirm} onToast={showToast} />
        )}
      </main>

      {/* Toast */}
      {toast && (
        <div
          className={`fixed bottom-5 right-5 z-50 rounded-xl border px-4 py-2.5 text-xs font-medium shadow-xl ${
            toast.type === "err"
              ? "border-rose-300 bg-rose-50 text-rose-800 dark:border-rose-500/40 dark:bg-rose-950/90 dark:text-rose-200"
              : "border-emerald-300 bg-emerald-50 text-emerald-800 dark:border-emerald-500/40 dark:bg-emerald-950/90 dark:text-emerald-200"
          }`}
        >
          {toast.msg}
        </div>
      )}

      {/* Double-Confirmation Modal */}
      <ConfirmModal
        state={confirmState}
        busy={confirmBusy}
        onClose={() => !confirmBusy && setConfirmState(null)}
      />
    </div>
  );
}
