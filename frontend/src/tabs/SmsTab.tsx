import React from "react";
import {
  BellRing,
  CheckCircle2,
  MessageSquare,
  Plus,
  RefreshCw,
  Search,
  Send,
  Trash2,
  XCircle,
} from "lucide-react";
import { apiRequest } from "../api";
import { ConfirmState } from "../components/ConfirmModal";
import { ForwardLog, ForwardRule, SmsMessage } from "../types";

interface Props {
  onConfirm: (state: ConfirmState) => void;
  onToast: (msg: string, type?: "ok" | "err") => void;
}

const CHANNEL_LABELS: Record<string, string> = {
  webhook: "自定义 Webhook (JSON)",
  telegram: "Telegram Bot",
  bark: "Bark (iOS)",
  feishu: "飞书机器人",
  dingtalk: "钉钉机器人",
  wecom: "企业微信机器人",
  smtp: "SMTP 邮件",
};

function formatSmsTime(raw: string): string {
  if (!raw) return "";
  const normalized = raw.replace(/([+-]\d{2})(\d{2})$/, "$1:$2");
  const d = new Date(normalized);
  if (Number.isNaN(d.getTime())) return raw;
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`;
}

export const SmsTab: React.FC<Props> = ({ onConfirm, onToast }) => {
  const [subTab, setSubTab] = React.useState<"messages" | "forward">("messages");
  const [messages, setMessages] = React.useState<SmsMessage[]>([]);
  const [freshIds, setFreshIds] = React.useState<number[]>([]);
  const [slotFilter, setSlotFilter] = React.useState<number>(0);
  const [search, setSearch] = React.useState("");
  const [loading, setLoading] = React.useState(false);

  const initializedRef = React.useRef(false);
  const maxSeenIdRef = React.useRef(0);
  const freshTimersRef = React.useRef<Record<number, number>>({});

  const [sendSlot, setSendSlot] = React.useState<number>(1);
  const [toNumber, setToNumber] = React.useState("");
  const [smsText, setSmsText] = React.useState("");
  const [sending, setSending] = React.useState(false);

  const [rules, setRules] = React.useState<ForwardRule[]>([]);
  const [logs, setLogs] = React.useState<ForwardLog[]>([]);
  const [ruleForm, setRuleForm] = React.useState({
    name: "",
    channel: "telegram",
    filter_slot: 0,
    filter_sender: "",
    filter_keyword: "",
    config: {} as Record<string, string>,
  });

  const markFresh = React.useCallback((ids: number[]) => {
    if (ids.length === 0) return;
    setFreshIds((prev) => Array.from(new Set([...prev, ...ids])));
    for (const id of ids) {
      if (freshTimersRef.current[id]) {
        window.clearTimeout(freshTimersRef.current[id]);
      }
      freshTimersRef.current[id] = window.setTimeout(() => {
        setFreshIds((prev) => prev.filter((item) => item !== id));
        delete freshTimersRef.current[id];
      }, 25000);
    }
  }, []);

  const dismissFresh = (id: number) => {
    if (freshTimersRef.current[id]) {
      window.clearTimeout(freshTimersRef.current[id]);
      delete freshTimersRef.current[id];
    }
    setFreshIds((prev) => prev.filter((item) => item !== id));
  };

  React.useEffect(() => {
    return () => {
      Object.values(freshTimersRef.current).forEach((t) => window.clearTimeout(t));
    };
  }, []);

  const loadSms = React.useCallback(
    async (opts?: { silent?: boolean }) => {
      if (!opts?.silent) setLoading(true);
      try {
        const qs = new URLSearchParams();
        if (slotFilter in { 1: 1, 2: 1 }) qs.set("slot", String(slotFilter));
        if (search.trim()) qs.set("search", search.trim());
        const res = await apiRequest<{ messages: SmsMessage[] }>(`/api/sms?${qs.toString()}`);
        const list = res.messages || [];

        const maxId = list.reduce((acc, item) => (item.id > acc ? item.id : acc), 0);
        if (!initializedRef.current) {
          maxSeenIdRef.current = maxId;
          initializedRef.current = true;
        } else if (maxId > maxSeenIdRef.current) {
          const prevMax = maxSeenIdRef.current;
          maxSeenIdRef.current = maxId;
          const newlyArrived = list.filter((m) => m.direction === "in" && m.id > prevMax);
          if (newlyArrived.length > 0) {
            markFresh(newlyArrived.map((m) => m.id));
            if (opts?.silent) {
              const latest = newlyArrived[0];
              onToast(
                newlyArrived.length === 1
                  ? `收到 SIM ${latest.slot} 新短信（${latest.number}）`
                  : `收到 ${newlyArrived.length} 条新短信`
              );
            }
          }
        }

        setMessages(list);
      } catch (err) {
        if (!opts?.silent) onToast((err as Error).message, "err");
      } finally {
        if (!opts?.silent) setLoading(false);
      }
    },
    [slotFilter, search, onToast, markFresh]
  );

  const loadForwarding = React.useCallback(async () => {
    try {
      const [rRes, lRes] = await Promise.all([
        apiRequest<{ rules: ForwardRule[] }>("/api/forward/rules"),
        apiRequest<{ logs: ForwardLog[] }>("/api/forward/logs"),
      ]);
      setRules(rRes.rules || []);
      setLogs(lRes.logs || []);
    } catch (err) {
      onToast((err as Error).message, "err");
    }
  }, [onToast]);

  React.useEffect(() => {
    void loadSms();
    void loadForwarding();
  }, [loadSms, loadForwarding]);

  // Silently poll every 4s while on SMS tab so newly received SMS animate in immediately
  React.useEffect(() => {
    const timer = window.setInterval(() => {
      void loadSms({ silent: true });
    }, 4000);
    return () => window.clearInterval(timer);
  }, [loadSms]);

  const handleSync = async () => {
    setLoading(true);
    try {
      const res = await apiRequest<{ new_messages: number }>("/api/sms/sync", { method: "POST" });
      onToast(`同步完成，新增 ${res.new_messages} 条短信`);
      await loadSms();
    } catch (err) {
      onToast((err as Error).message, "err");
    } finally {
      setLoading(false);
    }
  };

  const handleSendSms = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!toNumber.trim() || !smsText.trim()) return;
    setSending(true);
    try {
      await apiRequest("/api/sms/send", {
        method: "POST",
        body: JSON.stringify({ number: toNumber.trim(), text: smsText.trim(), slot: sendSlot }),
      });
      onToast(`短信已通过 SIM ${sendSlot} 发送`);
      setSmsText("");
      await loadSms();
    } catch (err) {
      onToast((err as Error).message, "err");
    } finally {
      setSending(false);
    }
  };

  const handleDeleteSms = (msg: SmsMessage) => {
    onConfirm({
      title: "删除短信",
      message: "确定删除这条短信记录？",
      detail: `${msg.number}: ${msg.text.slice(0, 80)}`,
      confirmLabel: "删除",
      danger: true,
      onConfirm: async () => {
        try {
          await apiRequest(`/api/sms/${msg.id}`, { method: "DELETE" });
          onToast("短信已删除");
          await loadSms();
        } catch (err) {
          onToast((err as Error).message, "err");
        }
      },
    });
  };

  const handleCreateRule = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!ruleForm.name.trim()) return;
    try {
      await apiRequest("/api/forward/rules", {
        method: "POST",
        body: JSON.stringify({
          name: ruleForm.name.trim(),
          enabled: true,
          channel: ruleForm.channel,
          config: ruleForm.config,
          filter_slot: ruleForm.filter_slot,
          filter_sender: ruleForm.filter_sender,
          filter_keyword: ruleForm.filter_keyword,
        }),
      });
      onToast("转发规则已创建");
      setRuleForm({
        name: "",
        channel: ruleForm.channel,
        filter_slot: 0,
        filter_sender: "",
        filter_keyword: "",
        config: {},
      });
      await loadForwarding();
    } catch (err) {
      onToast((err as Error).message, "err");
    }
  };

  const handleToggleRule = async (rule: ForwardRule) => {
    try {
      await apiRequest(`/api/forward/rules/${rule.id}`, {
        method: "PUT",
        body: JSON.stringify({ ...rule, enabled: !rule.enabled }),
      });
      await loadForwarding();
    } catch (err) {
      onToast((err as Error).message, "err");
    }
  };

  const handleTestRule = async (rule: ForwardRule) => {
    try {
      const res = await apiRequest<{ ok: boolean; detail: string }>(
        `/api/forward/rules/${rule.id}/test`,
        { method: "POST" }
      );
      onToast(
        res.ok ? `测试推送成功 (${res.detail})` : `推送失败: ${res.detail}`,
        res.ok ? "ok" : "err"
      );
      await loadForwarding();
    } catch (err) {
      onToast((err as Error).message, "err");
    }
  };

  const handleDeleteRule = (rule: ForwardRule) => {
    onConfirm({
      title: "删除转发规则",
      message: `确定删除转发规则「${rule.name}」？`,
      confirmLabel: "删除",
      danger: true,
      onConfirm: async () => {
        try {
          await apiRequest(`/api/forward/rules/${rule.id}`, { method: "DELETE" });
          onToast("规则已删除");
          await loadForwarding();
        } catch (err) {
          onToast((err as Error).message, "err");
        }
      },
    });
  };

  const setCfg = (k: string, v: string) =>
    setRuleForm((prev) => ({ ...prev, config: { ...prev.config, [k]: v } }));

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex gap-2">
          <button
            onClick={() => setSubTab("messages")}
            className={`inline-flex items-center gap-1.5 rounded-lg px-3.5 py-1.5 text-xs font-medium ${
              subTab === "messages" ? "bg-cyan-600 text-white" : "dash-btn-secondary"
            }`}
          >
            <MessageSquare className="h-3.5 w-3.5" /> 双卡短信 ({messages.length})
          </button>
          <button
            onClick={() => setSubTab("forward")}
            className={`inline-flex items-center gap-1.5 rounded-lg px-3.5 py-1.5 text-xs font-medium ${
              subTab === "forward" ? "bg-cyan-600 text-white" : "dash-btn-secondary"
            }`}
          >
            <BellRing className="h-3.5 w-3.5" /> 短信转发规则 ({rules.length})
          </button>
        </div>

        <button
          onClick={() => (subTab === "messages" ? void handleSync() : void loadForwarding())}
          disabled={loading}
          className="dash-btn-secondary inline-flex items-center gap-1.5 px-3 py-1.5 text-xs"
        >
          <RefreshCw className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`} />
          {subTab === "messages" ? "拉取双卡短信" : "刷新日志"}
        </button>
      </div>

      {subTab === "messages" ? (
        <div className="grid grid-cols-1 gap-5 lg:grid-cols-3">
          <form onSubmit={handleSendSms} className="dash-card p-5 space-y-3 self-start">
            <h3 className="flex items-center gap-2 text-sm font-semibold text-slate-800 dark:text-slate-200">
              <Send className="h-4 w-4 text-cyan-600 dark:text-cyan-400" /> 发送短信
            </h3>
            <label className="block text-xs text-slate-500 dark:text-slate-400">
              发送卡槽
              <select
                value={sendSlot}
                onChange={(e) => setSendSlot(Number(e.target.value))}
                className="dash-input mt-1 w-full px-2.5 py-2 text-sm"
              >
                <option value={1}>SIM 卡槽 1</option>
                <option value={2}>SIM 卡槽 2</option>
              </select>
            </label>
            <label className="block text-xs text-slate-500 dark:text-slate-400">
              收件人号码
              <input
                type="text"
                value={toNumber}
                onChange={(e) => setToNumber(e.target.value)}
                placeholder="+8613800138000 或 10086"
                className="dash-input mt-1 w-full px-3 py-2 font-mono text-sm"
              />
            </label>
            <label className="block text-xs text-slate-500 dark:text-slate-400">
              短信内容（自动支持中文长短信分段）
              <textarea
                rows={4}
                value={smsText}
                onChange={(e) => setSmsText(e.target.value)}
                placeholder="输入短信内容..."
                className="dash-input mt-1 w-full px-3 py-2 text-sm"
              />
            </label>
            <button
              type="submit"
              disabled={sending || !toNumber.trim() || !smsText.trim()}
              className="w-full rounded-lg bg-cyan-600 py-2 text-xs font-medium text-white hover:bg-cyan-500 disabled:opacity-40"
            >
              {sending ? "发送中..." : `通过 SIM ${sendSlot} 发送`}
            </button>
          </form>

          <div className="dash-card lg:col-span-2 p-5 space-y-3">
            <div className="flex flex-wrap items-center gap-2">
              {[0, 1, 2].map((s) => (
                <button
                  key={s}
                  onClick={() => setSlotFilter(s)}
                  className={`rounded-lg px-2.5 py-1 text-xs ${
                    slotFilter === s
                      ? "bg-slate-800 text-white dark:bg-slate-700"
                      : "dash-inset text-slate-600 hover:text-slate-900 dark:text-slate-400 dark:hover:text-slate-200"
                  }`}
                >
                  {s === 0 ? "全部卡槽" : `SIM ${s}`}
                </button>
              ))}
              <div className="relative ml-auto flex-1 min-w-[180px]">
                <Search className="pointer-events-none absolute left-2.5 top-2 h-3.5 w-3.5 text-slate-400" />
                <input
                  type="text"
                  value={search}
                  onChange={(e) => setSearch(e.target.value)}
                  placeholder="搜索号码或关键词"
                  className="dash-input w-full py-1.5 pl-8 pr-3 text-xs"
                />
              </div>
            </div>

            {messages.length === 0 ? (
              <div className="rounded-lg border border-dashed border-slate-300 dark:border-slate-800 py-10 text-center text-xs text-slate-500">
                暂无短信记录（SIM 1 / SIM 2 双卡实时监听运行中）
              </div>
            ) : (
              <div className="space-y-2.5 max-h-[560px] overflow-y-auto pr-1">
                {messages.map((m) => {
                  const isFresh = freshIds.includes(m.id);
                  return (
                    <div
                      key={m.id}
                      onClick={() => isFresh && dismissFresh(m.id)}
                      className={`p-3.5 text-xs transition-colors duration-500 ${
                        isFresh
                          ? "sms-card-fresh cursor-pointer rounded-lg border border-emerald-400/70 border-l-4 border-l-emerald-500 bg-emerald-50/75 dark:border-emerald-500/40 dark:border-l-emerald-400 dark:bg-emerald-950/25"
                          : "dash-inset"
                      }`}
                    >
                      <div className="flex items-center justify-between gap-2">
                        <div className="flex flex-wrap items-center gap-2">
                          {isFresh && (
                            <span className="relative flex h-2 w-2" title="刚刚收到">
                              <span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-emerald-400 opacity-75" />
                              <span className="relative inline-flex h-2 w-2 rounded-full bg-emerald-500" />
                            </span>
                          )}
                          <span
                            className={`rounded px-1.5 py-0.5 font-mono text-[10px] font-semibold ${
                              m.direction === "in"
                                ? "bg-emerald-500/15 text-emerald-700 dark:text-emerald-300"
                                : "bg-cyan-500/15 text-cyan-700 dark:text-cyan-300"
                            }`}
                          >
                            {m.direction === "in" ? "收" : "发"}
                          </span>
                          <span className="rounded bg-slate-200 px-1.5 py-0.5 font-mono text-[10px] text-slate-700 dark:bg-slate-800 dark:text-slate-300">
                            SIM {m.slot}
                          </span>
                          <span className="font-mono font-medium text-slate-900 dark:text-slate-100">
                            {m.number}
                          </span>
                          {isFresh && (
                            <span className="text-[11px] font-medium text-emerald-600 dark:text-emerald-400">
                              刚刚
                            </span>
                          )}
                        </div>
                        <div className="flex items-center gap-2 text-slate-400 dark:text-slate-500">
                          <span className="font-mono text-[11px]">
                            {formatSmsTime(m.sms_timestamp)}
                          </span>
                          <button
                            onClick={(e) => {
                              e.stopPropagation();
                              handleDeleteSms(m);
                            }}
                            className="rounded p-1 hover:bg-slate-200 hover:text-rose-600 dark:hover:bg-slate-800 dark:hover:text-rose-400"
                          >
                            <Trash2 className="h-3.5 w-3.5" />
                          </button>
                        </div>
                      </div>
                      <p className="mt-2 whitespace-pre-wrap text-sm leading-relaxed text-slate-800 dark:text-slate-200">
                        {m.text}
                      </p>
                    </div>
                  );
                })}
              </div>
            )}
          </div>
        </div>
      ) : (
        <div className="space-y-5">
          <form onSubmit={handleCreateRule} className="dash-card p-5 space-y-3">
            <h3 className="flex items-center gap-2 text-sm font-semibold text-slate-800 dark:text-slate-200">
              <Plus className="h-4 w-4 text-cyan-600 dark:text-cyan-400" /> 新建短信转发规则
            </h3>
            <div className="grid grid-cols-1 gap-3 md:grid-cols-4">
              <input
                type="text"
                value={ruleForm.name}
                onChange={(e) => setRuleForm({ ...ruleForm, name: e.target.value })}
                placeholder="规则名称 (如: 验证码转发)"
                className="dash-input px-3 py-2 text-xs"
              />
              <select
                value={ruleForm.channel}
                onChange={(e) =>
                  setRuleForm({ ...ruleForm, channel: e.target.value, config: {} })
                }
                className="dash-input px-3 py-2 text-xs"
              >
                {Object.entries(CHANNEL_LABELS).map(([k, label]) => (
                  <option key={k} value={k}>
                    {label}
                  </option>
                ))}
              </select>
              <select
                value={ruleForm.filter_slot}
                onChange={(e) =>
                  setRuleForm({ ...ruleForm, filter_slot: Number(e.target.value) })
                }
                className="dash-input px-3 py-2 text-xs"
              >
                <option value={0}>全部卡槽 (SIM 1 & 2)</option>
                <option value={1}>仅 SIM 卡槽 1</option>
                <option value={2}>仅 SIM 卡槽 2</option>
              </select>
              <input
                type="text"
                value={ruleForm.filter_keyword}
                onChange={(e) => setRuleForm({ ...ruleForm, filter_keyword: e.target.value })}
                placeholder="关键词过滤 (逗号分隔，留空全部)"
                className="dash-input px-3 py-2 text-xs"
              />
            </div>

            <div className="grid grid-cols-1 gap-3 md:grid-cols-3">
              {ruleForm.channel === "telegram" && (
                <>
                  <input
                    type="text"
                    value={ruleForm.config.bot_token || ""}
                    onChange={(e) => setCfg("bot_token", e.target.value)}
                    placeholder="Bot Token (123456:ABC...)"
                    className="dash-input px-3 py-2 font-mono text-xs"
                  />
                  <input
                    type="text"
                    value={ruleForm.config.chat_id || ""}
                    onChange={(e) => setCfg("chat_id", e.target.value)}
                    placeholder="Chat ID"
                    className="dash-input px-3 py-2 font-mono text-xs"
                  />
                  <input
                    type="text"
                    value={ruleForm.config.api_base || ""}
                    onChange={(e) => setCfg("api_base", e.target.value)}
                    placeholder="API 反代地址 (可选，默认 api.telegram.org)"
                    className="dash-input px-3 py-2 font-mono text-xs"
                  />
                </>
              )}
              {ruleForm.channel === "bark" && (
                <>
                  <input
                    type="text"
                    value={ruleForm.config.device_key || ""}
                    onChange={(e) => setCfg("device_key", e.target.value)}
                    placeholder="Bark Device Key"
                    className="dash-input px-3 py-2 font-mono text-xs"
                  />
                  <input
                    type="text"
                    value={ruleForm.config.server_url || ""}
                    onChange={(e) => setCfg("server_url", e.target.value)}
                    placeholder="Bark Server (默认 https://api.day.app)"
                    className="dash-input px-3 py-2 font-mono text-xs"
                  />
                  <input
                    type="text"
                    value={ruleForm.config.group || ""}
                    onChange={(e) => setCfg("group", e.target.value)}
                    placeholder="分组名 (默认 RMX3370-SMS)"
                    className="dash-input px-3 py-2 text-xs"
                  />
                </>
              )}
              {ruleForm.channel === "webhook" && (
                <>
                  <input
                    type="text"
                    value={ruleForm.config.url || ""}
                    onChange={(e) => setCfg("url", e.target.value)}
                    placeholder="Webhook POST URL"
                    className="dash-input md:col-span-2 px-3 py-2 font-mono text-xs"
                  />
                  <input
                    type="text"
                    value={ruleForm.config.secret || ""}
                    onChange={(e) => setCfg("secret", e.target.value)}
                    placeholder="Bearer Secret (可选)"
                    className="dash-input px-3 py-2 font-mono text-xs"
                  />
                </>
              )}
              {(ruleForm.channel === "feishu" ||
                ruleForm.channel === "dingtalk" ||
                ruleForm.channel === "wecom") && (
                <input
                  type="text"
                  value={ruleForm.config.webhook_url || ""}
                  onChange={(e) => setCfg("webhook_url", e.target.value)}
                  placeholder="机器人 Webhook URL"
                  className="dash-input md:col-span-3 px-3 py-2 font-mono text-xs"
                />
              )}
              {ruleForm.channel === "smtp" && (
                <>
                  <input
                    type="text"
                    value={ruleForm.config.host || ""}
                    onChange={(e) => setCfg("host", e.target.value)}
                    placeholder="SMTP 服务器 (如 smtp.qq.com)"
                    className="dash-input px-3 py-2 font-mono text-xs"
                  />
                  <input
                    type="text"
                    value={ruleForm.config.username || ""}
                    onChange={(e) => setCfg("username", e.target.value)}
                    placeholder="发件邮箱账号"
                    className="dash-input px-3 py-2 font-mono text-xs"
                  />
                  <input
                    type="password"
                    value={ruleForm.config.password || ""}
                    onChange={(e) => setCfg("password", e.target.value)}
                    placeholder="SMTP 授权码 / 密码"
                    className="dash-input px-3 py-2 font-mono text-xs"
                  />
                  <input
                    type="text"
                    value={ruleForm.config.to || ""}
                    onChange={(e) => setCfg("to", e.target.value)}
                    placeholder="收件邮箱"
                    className="dash-input px-3 py-2 font-mono text-xs"
                  />
                </>
              )}
            </div>

            <div className="flex justify-end">
              <button
                type="submit"
                disabled={!ruleForm.name.trim()}
                className="rounded-lg bg-cyan-600 px-4 py-2 text-xs font-medium text-white hover:bg-cyan-500 disabled:opacity-40"
              >
                添加规则
              </button>
            </div>
          </form>

          <div className="dash-card p-5 space-y-2.5">
            <h3 className="text-sm font-semibold text-slate-800 dark:text-slate-200">已配置规则</h3>
            {rules.length === 0 ? (
              <div className="text-xs text-slate-500">尚未配置转发规则</div>
            ) : (
              rules.map((r) => (
                <div
                  key={r.id}
                  className="dash-inset flex flex-wrap items-center justify-between gap-3 px-3.5 py-2.5 text-xs"
                >
                  <div className="space-y-0.5">
                    <div className="flex items-center gap-2">
                      <span className="font-medium text-slate-900 dark:text-slate-100">
                        {r.name}
                      </span>
                      <span className="rounded bg-slate-200 px-1.5 py-0.5 text-[11px] text-cyan-700 dark:bg-slate-800 dark:text-cyan-300">
                        {CHANNEL_LABELS[r.channel] || r.channel}
                      </span>
                      <span className="text-slate-500 dark:text-slate-400">
                        {r.filter_slot ? `SIM ${r.filter_slot}` : "双卡"}
                      </span>
                    </div>
                    {(r.filter_sender || r.filter_keyword) && (
                      <div className="text-[11px] text-slate-500 dark:text-slate-400">
                        {r.filter_sender ? `发件人: ${r.filter_sender} ` : ""}
                        {r.filter_keyword ? `关键词: ${r.filter_keyword}` : ""}
                      </div>
                    )}
                  </div>
                  <div className="flex items-center gap-2">
                    <button
                      onClick={() => void handleToggleRule(r)}
                      className={`rounded-lg px-2.5 py-1 text-xs ${
                        r.enabled
                          ? "bg-emerald-500/15 text-emerald-700 dark:text-emerald-300"
                          : "bg-slate-200 text-slate-600 dark:bg-slate-800 dark:text-slate-400"
                      }`}
                    >
                      {r.enabled ? "已启用" : "已暂停"}
                    </button>
                    <button
                      onClick={() => void handleTestRule(r)}
                      className="dash-btn-secondary px-2.5 py-1 text-xs"
                    >
                      测试推送
                    </button>
                    <button
                      onClick={() => handleDeleteRule(r)}
                      className="rounded-lg border border-rose-400/50 p-1.5 text-rose-600 hover:bg-rose-50 dark:border-rose-500/40 dark:text-rose-400 dark:hover:bg-rose-500/10"
                    >
                      <Trash2 className="h-3.5 w-3.5" />
                    </button>
                  </div>
                </div>
              ))
            )}
          </div>

          <div className="dash-card p-5">
            <h3 className="text-sm font-semibold text-slate-800 dark:text-slate-200">
              最近转发日志
            </h3>
            {logs.length === 0 ? (
              <div className="mt-2 text-xs text-slate-500">暂无转发记录</div>
            ) : (
              <div className="mt-3 space-y-1.5 max-h-64 overflow-y-auto">
                {logs.map((l) => (
                  <div
                    key={l.id}
                    className="dash-inset flex items-center justify-between gap-3 px-3 py-1.5 text-xs"
                  >
                    <div className="flex items-center gap-2 min-w-0">
                      {l.status === "ok" ? (
                        <CheckCircle2 className="h-3.5 w-3.5 shrink-0 text-emerald-600 dark:text-emerald-400" />
                      ) : (
                        <XCircle className="h-3.5 w-3.5 shrink-0 text-rose-600 dark:text-rose-400" />
                      )}
                      <span className="font-medium text-slate-800 dark:text-slate-200">
                        {l.rule_name}
                      </span>
                      <span className="truncate font-mono text-[11px] text-slate-500 dark:text-slate-400">
                        {l.detail}
                      </span>
                    </div>
                    <span className="shrink-0 font-mono text-[11px] text-slate-400 dark:text-slate-500">
                      {new Date(l.created_at * 1000).toLocaleTimeString()}
                    </span>
                  </div>
                ))}
              </div>
            )}
          </div>
        </div>
      )}
    </div>
  );
};
