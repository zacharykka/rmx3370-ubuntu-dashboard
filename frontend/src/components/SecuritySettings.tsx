import React from "react";
import {
  Check,
  Copy,
  Eye,
  EyeOff,
  KeyRound,
  RefreshCw,
  Terminal,
  Trash2,
} from "lucide-react";
import { apiRequest } from "../api";
import { ConfirmState } from "./ConfirmModal";

interface PasswordCardProps {
  onToast: (msg: string, type?: "ok" | "err") => void;
}

export const PasswordCard: React.FC<PasswordCardProps> = ({ onToast }) => {
  const [pwForm, setPwForm] = React.useState({ current: "", next: "", confirm: "" });

  const handleChangePassword = async (e: React.FormEvent) => {
    e.preventDefault();
    if (pwForm.next !== pwForm.confirm) {
      onToast("两次输入的新密码不一致", "err");
      return;
    }
    try {
      await apiRequest("/api/auth/password", {
        method: "POST",
        body: JSON.stringify({
          current_password: pwForm.current,
          new_password: pwForm.next,
        }),
      });
      onToast("管理员密码已修改");
      setPwForm({ current: "", next: "", confirm: "" });
    } catch (err) {
      onToast((err as Error).message, "err");
    }
  };

  return (
    <form onSubmit={handleChangePassword} className="dash-card p-5 space-y-3">
      <h3 className="flex items-center gap-2 text-sm font-semibold text-slate-800 dark:text-slate-200">
        <KeyRound className="h-4 w-4 text-cyan-600 dark:text-cyan-400" /> 修改面板登录密码
      </h3>
      <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-3">
        <input
          type="password"
          value={pwForm.current}
          onChange={(e) => setPwForm({ ...pwForm, current: e.target.value })}
          placeholder="当前密码"
          className="dash-input px-3 py-2 text-xs"
        />
        <input
          type="password"
          value={pwForm.next}
          onChange={(e) => setPwForm({ ...pwForm, next: e.target.value })}
          placeholder="新密码 (至少 6 位)"
          className="dash-input px-3 py-2 text-xs"
        />
        <input
          type="password"
          value={pwForm.confirm}
          onChange={(e) => setPwForm({ ...pwForm, confirm: e.target.value })}
          placeholder="确认新密码"
          className="dash-input px-3 py-2 text-xs"
        />
      </div>
      <div className="flex justify-end">
        <button
          type="submit"
          disabled={!pwForm.current || pwForm.next.length < 6}
          className="dash-btn-subtle px-4 py-1.5 text-xs font-medium disabled:opacity-40"
        >
          更新密码
        </button>
      </div>
    </form>
  );
};

interface ApiKeyCardProps {
  onConfirm: (state: ConfirmState) => void;
  onToast: (msg: string, type?: "ok" | "err") => void;
}

export const ApiKeyCard: React.FC<ApiKeyCardProps> = ({ onConfirm, onToast }) => {
  const [apiKey, setApiKey] = React.useState("");
  const [apiKeyEnabled, setApiKeyEnabled] = React.useState(false);
  const [apiKeyInput, setApiKeyInput] = React.useState("");
  const [showApiKey, setShowApiKey] = React.useState(false);
  const [apiKeyBusy, setApiKeyBusy] = React.useState(false);
  const [copiedKey, setCopiedKey] = React.useState(false);

  React.useEffect(() => {
    apiRequest<{ enabled: boolean; api_key: string }>("/api/auth/api-key")
      .then((res) => {
        setApiKeyEnabled(res.enabled);
        setApiKey(res.api_key || "");
      })
      .catch(() => {});
  }, []);

  const handleGenerateApiKey = () => {
    const run = async () => {
      setApiKeyBusy(true);
      try {
        const res = await apiRequest<{ api_key: string; enabled: boolean }>(
          "/api/auth/api-key/generate",
          { method: "POST" }
        );
        setApiKey(res.api_key);
        setApiKeyEnabled(res.enabled);
        setShowApiKey(true);
        onToast("已生成新的固定 API Key");
      } catch (err) {
        onToast((err as Error).message, "err");
      } finally {
        setApiKeyBusy(false);
      }
    };
    if (apiKeyEnabled) {
      onConfirm({
        title: "重新生成固定 API Key",
        message: "生成新 Key 后，旧 API Key 将立即失效，正在使用旧 Key 的脚本需要同步更新。",
        confirmLabel: "确认重新生成",
        onConfirm: run,
      });
    } else {
      void run();
    }
  };

  const handleSaveCustomApiKey = async (e: React.FormEvent) => {
    e.preventDefault();
    if (apiKeyInput.trim().length < 16) {
      onToast("自定义 API Key 至少需要 16 位", "err");
      return;
    }
    setApiKeyBusy(true);
    try {
      const res = await apiRequest<{ api_key: string; enabled: boolean }>("/api/auth/api-key", {
        method: "PUT",
        body: JSON.stringify({ api_key: apiKeyInput.trim() }),
      });
      setApiKey(res.api_key);
      setApiKeyEnabled(res.enabled);
      setApiKeyInput("");
      setShowApiKey(true);
      onToast("自定义 API Key 已保存");
    } catch (err) {
      onToast((err as Error).message, "err");
    } finally {
      setApiKeyBusy(false);
    }
  };

  const handleClearApiKey = () => {
    onConfirm({
      title: "停用固定 API Key",
      message: "停用后将清空当前 API Key，外部脚本只能使用登录 Token 访问。",
      confirmLabel: "确认停用",
      danger: true,
      onConfirm: async () => {
        setApiKeyBusy(true);
        try {
          await apiRequest("/api/auth/api-key", { method: "DELETE" });
          setApiKey("");
          setApiKeyEnabled(false);
          setShowApiKey(false);
          onToast("固定 API Key 已停用");
        } catch (err) {
          onToast((err as Error).message, "err");
        } finally {
          setApiKeyBusy(false);
        }
      },
    });
  };

  const handleCopyApiKey = async () => {
    if (!apiKey) return;
    try {
      if (navigator.clipboard && window.isSecureContext) {
        await navigator.clipboard.writeText(apiKey);
      } else {
        const textarea = document.createElement("textarea");
        textarea.value = apiKey;
        textarea.setAttribute("readonly", "");
        textarea.style.position = "fixed";
        textarea.style.top = "-9999px";
        textarea.style.left = "-9999px";
        document.body.appendChild(textarea);
        textarea.focus();
        textarea.select();
        textarea.setSelectionRange(0, apiKey.length);
        const copied = document.execCommand("copy");
        document.body.removeChild(textarea);
        if (!copied) {
          throw new Error("execCommand copy returned false");
        }
      }
      setCopiedKey(true);
      onToast("API Key 已复制到剪贴板");
      window.setTimeout(() => setCopiedKey(false), 2000);
    } catch {
      onToast("复制失败，请手动选中复制", "err");
    }
  };

  return (
    <div className="dash-card p-5 space-y-3.5">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <Terminal className="h-4 w-4 text-indigo-600 dark:text-indigo-400" />
          <h3 className="text-sm font-semibold text-slate-800 dark:text-slate-200">
            固定 API Key（脚本 / 自动化免登录调用）
          </h3>
          <span
            className={`rounded-full px-2 py-0.5 text-[11px] font-medium ${
              apiKeyEnabled
                ? "bg-emerald-500/15 text-emerald-700 dark:text-emerald-300"
                : "bg-slate-200 text-slate-500 dark:bg-slate-800 dark:text-slate-400"
            }`}
          >
            {apiKeyEnabled ? "已启用" : "未启用"}
          </span>
        </div>
        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={handleGenerateApiKey}
            disabled={apiKeyBusy}
            className="rounded-lg bg-cyan-600 px-3 py-1.5 text-xs font-medium text-white hover:bg-cyan-500 disabled:opacity-40 inline-flex items-center gap-1.5"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${apiKeyBusy ? "animate-spin" : ""}`} />
            {apiKeyEnabled ? "重新生成" : "一键生成"}
          </button>
          {apiKeyEnabled && (
            <button
              type="button"
              onClick={handleClearApiKey}
              disabled={apiKeyBusy}
              className="rounded-lg border border-rose-400/50 px-2.5 py-1.5 text-xs text-rose-600 hover:bg-rose-50 dark:border-rose-500/40 dark:text-rose-400 dark:hover:bg-rose-500/10 disabled:opacity-40 inline-flex items-center gap-1"
            >
              <Trash2 className="h-3.5 w-3.5" />
              停用
            </button>
          )}
        </div>
      </div>

      {apiKeyEnabled && (
        <div className="dash-inset flex flex-wrap items-center justify-between gap-2 px-3 py-2.5">
          <code className="font-mono text-xs text-slate-800 dark:text-slate-200 break-all">
            {showApiKey ? apiKey : `${apiKey.slice(0, 8)}${"•".repeat(20)}${apiKey.slice(-4)}`}
          </code>
          <div className="flex shrink-0 items-center gap-1.5">
            <button
              type="button"
              onClick={() => setShowApiKey((v) => !v)}
              className="dash-btn-secondary p-1.5"
              title={showApiKey ? "隐藏" : "显示"}
            >
              {showApiKey ? <EyeOff className="h-3.5 w-3.5" /> : <Eye className="h-3.5 w-3.5" />}
            </button>
            <button
              type="button"
              onClick={() => void handleCopyApiKey()}
              className="dash-btn-secondary inline-flex items-center gap-1 px-2.5 py-1.5 text-xs"
            >
              {copiedKey ? (
                <Check className="h-3.5 w-3.5 text-emerald-500" />
              ) : (
                <Copy className="h-3.5 w-3.5" />
              )}
              {copiedKey ? "已复制" : "复制"}
            </button>
          </div>
        </div>
      )}

      <form onSubmit={handleSaveCustomApiKey} className="flex flex-col gap-2 sm:flex-row">
        <input
          type="password"
          value={apiKeyInput}
          onChange={(e) => setApiKeyInput(e.target.value)}
          placeholder="或输入自定义固定 API Key（至少 16 位）"
          className="dash-input flex-1 px-3 py-2 font-mono text-xs"
        />
        <button
          type="submit"
          disabled={apiKeyBusy || apiKeyInput.trim().length < 16}
          className="dash-btn-subtle px-4 py-2 text-xs font-medium disabled:opacity-40"
        >
          保存自定义 Key
        </button>
      </form>

      <p className="text-[11px] text-slate-500 dark:text-slate-400 font-mono">
        请求头传 <span className="text-slate-700 dark:text-slate-300">X-API-Key: &lt;key&gt;</span>{" "}
        或 <span className="text-slate-700 dark:text-slate-300">Authorization: Bearer &lt;key&gt;</span>
        ，支持快捷切卡 <span className="text-slate-700 dark:text-slate-300">POST /api/esim/profiles/switch</span>{" "}
        与短信查询 <span className="text-slate-700 dark:text-slate-300">GET /api/sms</span>。
      </p>
    </div>
  );
};
