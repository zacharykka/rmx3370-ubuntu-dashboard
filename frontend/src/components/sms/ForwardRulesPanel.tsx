import React from "react";
import { Edit3, Plus, Trash2 } from "lucide-react";
import { apiRequest } from "../../api";
import { ConfirmState } from "../ConfirmModal";
import { ForwardRule } from "../../types";

interface Props {
  rules: ForwardRule[];
  onReload: () => Promise<void>;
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

interface RuleFormState {
  name: string;
  channel: string;
  enabled: boolean;
  filter_slot: number;
  filter_sender: string;
  filter_keyword: string;
  config: Record<string, string>;
  smtpUseSsl: boolean;
}

const defaultRuleForm = (channel = "telegram"): RuleFormState => ({
  name: "",
  channel,
  enabled: true,
  filter_slot: 0,
  filter_sender: "",
  filter_keyword: "",
  config: channel === "smtp" ? { port: "465" } : {},
  smtpUseSsl: true,
});

export const ForwardRulesPanel: React.FC<Props> = ({
  rules,
  onReload,
  onConfirm,
  onToast,
}) => {
  const [editingId, setEditingId] = React.useState<number | null>(null);
  const [ruleForm, setRuleForm] = React.useState<RuleFormState>(() => defaultRuleForm());

  const setCfg = (k: string, v: string) =>
    setRuleForm((prev) => ({ ...prev, config: { ...prev.config, [k]: v } }));

  const resetForm = (keepChannel?: string) => {
    setEditingId(null);
    setRuleForm(defaultRuleForm(keepChannel || "telegram"));
  };

  const startEdit = (rule: ForwardRule) => {
    const rawCfg = rule.config || {};
    const strCfg: Record<string, string> = {};
    for (const [k, v] of Object.entries(rawCfg)) {
      if (k === "use_ssl") continue;
      if (v !== null && v !== undefined) {
        strCfg[k] = String(v);
      }
    }
    const rawUseSsl = rawCfg.use_ssl;
    const useSsl =
      rawUseSsl === undefined || rawUseSsl === null
        ? true
        : typeof rawUseSsl === "string"
          ? !["0", "false", "no", "off", ""].includes(rawUseSsl.trim().toLowerCase())
          : Boolean(rawUseSsl);
    if (rule.channel === "smtp" && !strCfg.port) {
      strCfg.port = useSsl ? "465" : "587";
    }
    setEditingId(rule.id);
    setRuleForm({
      name: rule.name,
      channel: rule.channel,
      enabled: rule.enabled,
      filter_slot: rule.filter_slot || 0,
      filter_sender: rule.filter_sender || "",
      filter_keyword: rule.filter_keyword || "",
      config: strCfg,
      smtpUseSsl: useSsl,
    });
  };

  const buildPayloadConfig = (): Record<string, unknown> => {
    const out: Record<string, unknown> = {};
    for (const [k, v] of Object.entries(ruleForm.config)) {
      const trimmed = v.trim();
      if (trimmed) {
        out[k] = trimmed;
      }
    }
    if (ruleForm.channel === "smtp") {
      const parsedPort = Number(ruleForm.config.port);
      out.port =
        Number.isFinite(parsedPort) && parsedPort >= 1 && parsedPort <= 65535
          ? Math.trunc(parsedPort)
          : ruleForm.smtpUseSsl
            ? 465
            : 587;
      out.use_ssl = ruleForm.smtpUseSsl;
    }
    return out;
  };

  const handleSaveRule = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!ruleForm.name.trim()) return;
    const payload = {
      name: ruleForm.name.trim(),
      enabled: editingId !== null ? ruleForm.enabled : true,
      channel: ruleForm.channel,
      config: buildPayloadConfig(),
      filter_slot: ruleForm.filter_slot,
      filter_sender: ruleForm.filter_sender.trim(),
      filter_keyword: ruleForm.filter_keyword.trim(),
    };
    try {
      if (editingId !== null) {
        await apiRequest(`/api/forward/rules/${editingId}`, {
          method: "PUT",
          body: JSON.stringify(payload),
        });
        onToast("转发规则已更新");
        resetForm(ruleForm.channel);
      } else {
        await apiRequest("/api/forward/rules", {
          method: "POST",
          body: JSON.stringify(payload),
        });
        onToast("转发规则已创建");
        resetForm(ruleForm.channel);
      }
      await onReload();
    } catch (err) {
      onToast((err as Error).message, "err");
    }
  };

  const handleToggleRule = async (rule: ForwardRule) => {
    try {
      const nextEnabled = !rule.enabled;
      await apiRequest(`/api/forward/rules/${rule.id}`, {
        method: "PUT",
        body: JSON.stringify({ ...rule, enabled: nextEnabled }),
      });
      if (editingId === rule.id) {
        setRuleForm((prev) => ({ ...prev, enabled: nextEnabled }));
      }
      await onReload();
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
      await onReload();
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
          if (editingId === rule.id) {
            resetForm();
          }
          onToast("规则已删除");
          await onReload();
        } catch (err) {
          onToast((err as Error).message, "err");
        }
      },
    });
  };

  return (
    <>
      <form onSubmit={handleSaveRule} className="dash-card p-5 space-y-3">
        <div className="flex items-center justify-between gap-2">
          <h3 className="flex items-center gap-2 text-sm font-semibold text-slate-800 dark:text-slate-200">
            {editingId !== null ? (
              <>
                <Edit3 className="h-4 w-4 text-cyan-600 dark:text-cyan-400" /> 编辑短信转发规则 (#
                {editingId})
              </>
            ) : (
              <>
                <Plus className="h-4 w-4 text-cyan-600 dark:text-cyan-400" /> 新建短信转发规则
              </>
            )}
          </h3>
          {editingId !== null && (
            <button
              type="button"
              onClick={() => resetForm()}
              className="dash-btn-secondary px-2.5 py-1 text-xs"
            >
              取消编辑
            </button>
          )}
        </div>
        <div className="grid grid-cols-1 gap-3 md:grid-cols-5">
          <input
            type="text"
            value={ruleForm.name}
            onChange={(e) => setRuleForm({ ...ruleForm, name: e.target.value })}
            placeholder="规则名称 (如: 验证码转发)"
            className="dash-input px-3 py-2 text-xs"
          />
          <select
            value={ruleForm.channel}
            onChange={(e) => {
              const nextCh = e.target.value;
              setRuleForm({
                ...ruleForm,
                channel: nextCh,
                config: nextCh === "smtp" ? { port: "465" } : {},
                smtpUseSsl: true,
              });
            }}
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
            onChange={(e) => setRuleForm({ ...ruleForm, filter_slot: Number(e.target.value) })}
            className="dash-input px-3 py-2 text-xs"
          >
            <option value={0}>全部卡槽 (SIM 1 & 2)</option>
            <option value={1}>仅 SIM 卡槽 1</option>
            <option value={2}>仅 SIM 卡槽 2</option>
          </select>
          <input
            type="text"
            value={ruleForm.filter_sender}
            onChange={(e) => setRuleForm({ ...ruleForm, filter_sender: e.target.value })}
            placeholder="发件人过滤 (包含匹配，留空全部)"
            className="dash-input px-3 py-2 text-xs"
          />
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
                type="number"
                min={1}
                max={65535}
                value={ruleForm.config.port || ""}
                onChange={(e) => setCfg("port", e.target.value)}
                placeholder="端口 (SSL 默认 465 / STARTTLS 587)"
                className="dash-input px-3 py-2 font-mono text-xs"
              />
              <label className="dash-inset flex items-center gap-2 px-3 py-2 text-xs text-slate-700 dark:text-slate-300">
                <input
                  type="checkbox"
                  checked={ruleForm.smtpUseSsl}
                  onChange={(e) => {
                    const useSsl = e.target.checked;
                    setRuleForm((prev) => {
                      const curPort = prev.config.port || "";
                      const nextPort =
                        curPort === "465" && !useSsl
                          ? "587"
                          : curPort === "587" && useSsl
                            ? "465"
                            : curPort;
                      return {
                        ...prev,
                        smtpUseSsl: useSsl,
                        config: { ...prev.config, port: nextPort },
                      };
                    });
                  }}
                  className="h-4 w-4 accent-cyan-600"
                />
                启用 SSL (取消则走 STARTTLS)
              </label>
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

        <div className="flex justify-end gap-2">
          {editingId !== null && (
            <button
              type="button"
              onClick={() => resetForm()}
              className="dash-btn-secondary px-4 py-2 text-xs font-medium"
            >
              取消
            </button>
          )}
          <button
            type="submit"
            disabled={!ruleForm.name.trim()}
            className="rounded-lg bg-cyan-600 px-4 py-2 text-xs font-medium text-white hover:bg-cyan-500 disabled:opacity-40"
          >
            {editingId !== null ? "保存修改" : "添加规则"}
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
                  <span className="font-medium text-slate-900 dark:text-slate-100">{r.name}</span>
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
                  onClick={() => startEdit(r)}
                  className="dash-btn-secondary p-1.5"
                  title="编辑规则"
                >
                  <Edit3 className="h-3.5 w-3.5" />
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
    </>
  );
};
