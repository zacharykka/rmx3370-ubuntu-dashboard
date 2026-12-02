import React from "react";
import { Search, Send, Trash2 } from "lucide-react";
import { apiRequest } from "../../api";
import { ConfirmState } from "../ConfirmModal";
import { SmsMessage } from "../../types";

interface Props {
  messages: SmsMessage[];
  freshIds: number[];
  slotFilter: number;
  search: string;
  onSlotFilterChange: (slot: number) => void;
  onSearchChange: (q: string) => void;
  onDismissFresh: (id: number) => void;
  onReload: () => Promise<void>;
  onConfirm: (state: ConfirmState) => void;
  onToast: (msg: string, type?: "ok" | "err") => void;
}

function formatSmsTime(raw: string): string {
  if (!raw) return "";
  const normalized = raw.replace(/([+-]\d{2})(\d{2})$/, "$1:$2");
  const d = new Date(normalized);
  if (Number.isNaN(d.getTime())) return raw;
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`;
}

export const SmsInboxPanel: React.FC<Props> = ({
  messages,
  freshIds,
  slotFilter,
  search,
  onSlotFilterChange,
  onSearchChange,
  onDismissFresh,
  onReload,
  onConfirm,
  onToast,
}) => {
  const [sendSlot, setSendSlot] = React.useState<number>(1);
  const [toNumber, setToNumber] = React.useState("");
  const [smsText, setSmsText] = React.useState("");
  const [sending, setSending] = React.useState(false);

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
      await onReload();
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
          await onReload();
        } catch (err) {
          onToast((err as Error).message, "err");
        }
      },
    });
  };

  return (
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
              onClick={() => onSlotFilterChange(s)}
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
              onChange={(e) => onSearchChange(e.target.value)}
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
                  onClick={() => isFresh && onDismissFresh(m.id)}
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
  );
};
