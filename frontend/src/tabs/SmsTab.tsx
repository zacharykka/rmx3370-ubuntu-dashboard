import React from "react";
import { BellRing, MessageSquare, RefreshCw } from "lucide-react";
import { apiRequest } from "../api";
import { ConfirmState } from "../components/ConfirmModal";
import { ForwardLogsPanel } from "../components/sms/ForwardLogsPanel";
import { ForwardRulesPanel } from "../components/sms/ForwardRulesPanel";
import { SmsInboxPanel } from "../components/sms/SmsInboxPanel";
import { ForwardLog, ForwardRule, SmsMessage } from "../types";

interface Props {
  onConfirm: (state: ConfirmState) => void;
  onToast: (msg: string, type?: "ok" | "err") => void;
}

export const SmsTab: React.FC<Props> = ({ onConfirm, onToast }) => {
  const [subTab, setSubTab] = React.useState<"messages" | "forward">("messages");
  const [messages, setMessages] = React.useState<SmsMessage[]>([]);
  const [freshIds, setFreshIds] = React.useState<number[]>([]);
  const [slotFilter, setSlotFilter] = React.useState<number>(0);
  const [search, setSearch] = React.useState("");
  const [debouncedSearch, setDebouncedSearch] = React.useState("");
  const [loading, setLoading] = React.useState(false);

  const initializedRef = React.useRef(false);
  const maxSeenIdRef = React.useRef(0);
  const freshTimersRef = React.useRef<Record<number, number>>({});
  const smsReqIdRef = React.useRef(0);

  const [rules, setRules] = React.useState<ForwardRule[]>([]);
  const [logs, setLogs] = React.useState<ForwardLog[]>([]);

  React.useEffect(() => {
    const timer = window.setTimeout(() => setDebouncedSearch(search), 250);
    return () => window.clearTimeout(timer);
  }, [search]);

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
      const reqId = ++smsReqIdRef.current;
      if (!opts?.silent) setLoading(true);
      try {
        const qs = new URLSearchParams();
        if (slotFilter in { 1: 1, 2: 1 }) qs.set("slot", String(slotFilter));
        if (debouncedSearch.trim()) qs.set("search", debouncedSearch.trim());
        const res = await apiRequest<{ messages: SmsMessage[] }>(`/api/sms?${qs.toString()}`);
        if (reqId !== smsReqIdRef.current) return;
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
        if (reqId !== smsReqIdRef.current) return;
        if (!opts?.silent) onToast((err as Error).message, "err");
      } finally {
        if (!opts?.silent && reqId === smsReqIdRef.current) setLoading(false);
      }
    },
    [slotFilter, debouncedSearch, onToast, markFresh]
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
  }, [loadSms]);

  React.useEffect(() => {
    void loadForwarding();
  }, [loadForwarding]);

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
        <SmsInboxPanel
          messages={messages}
          freshIds={freshIds}
          slotFilter={slotFilter}
          search={search}
          onSlotFilterChange={setSlotFilter}
          onSearchChange={setSearch}
          onDismissFresh={dismissFresh}
          onReload={() => loadSms()}
          onConfirm={onConfirm}
          onToast={onToast}
        />
      ) : (
        <div className="space-y-5">
          <ForwardRulesPanel
            rules={rules}
            onReload={loadForwarding}
            onConfirm={onConfirm}
            onToast={onToast}
          />
          <ForwardLogsPanel logs={logs} />
        </div>
      )}
    </div>
  );
};
