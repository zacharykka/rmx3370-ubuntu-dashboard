import React from "react";
import { CheckCircle2, XCircle } from "lucide-react";
import { ForwardLog } from "../../types";

interface Props {
  logs: ForwardLog[];
}

export const ForwardLogsPanel: React.FC<Props> = ({ logs }) => (
  <div className="dash-card p-5">
    <h3 className="text-sm font-semibold text-slate-800 dark:text-slate-200">最近转发日志</h3>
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
              <span className="font-medium text-slate-800 dark:text-slate-200">{l.rule_name}</span>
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
);
