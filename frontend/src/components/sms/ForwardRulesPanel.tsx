import React from "react";
import { Plus, Trash2 } from "lucide-react";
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

export const ForwardRulesPanel: React.FC<Props> = ({
  rules,
  onReload,
  onConfirm,
  onToast,
}) => {
  const [ruleForm, setRuleForm] = React.useState({
    name: "",
    channel: "telegram",
    filter_slot: 0,
    filter_sender: "",
    filter_keyword: "",
    config: {} as Record<string, string>,
  });

  const setCfg = (k: string, v: string) =>
    setRuleForm((prev) => ({ ...prev, config: { ...prev.config, [k]: v } }));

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
      await onReload();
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
            onChange={(e) => setRuleForm({ ...ruleForm, channel: e.target.value, config: {} })}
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
