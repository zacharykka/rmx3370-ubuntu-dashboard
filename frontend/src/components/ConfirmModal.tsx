import React from "react";
import { AlertTriangle, X } from "lucide-react";

export interface ConfirmState {
  title: string;
  message: string;
  detail?: string;
  confirmLabel?: string;
  danger?: boolean;
  requireKeyword?: string;
  onConfirm: () => Promise<void> | void;
}

interface Props {
  state: ConfirmState | null;
  busy?: boolean;
  onClose: () => void;
}

export const ConfirmModal: React.FC<Props> = ({ state, busy = false, onClose }) => {
  const [typed, setTyped] = React.useState("");

  React.useEffect(() => {
    setTyped("");
  }, [state]);

  if (!state) return null;

  const canConfirm =
    !busy && (!state.requireKeyword || typed.trim() === state.requireKeyword);

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/50 dark:bg-black/70 p-4 backdrop-blur-sm">
      <div className="w-full max-w-md rounded-xl border border-slate-200 bg-white shadow-2xl dark:border-slate-700/80 dark:bg-[#131a26]">
        <div className="flex items-center justify-between border-b border-slate-200 dark:border-slate-800 px-5 py-4">
          <div className="flex items-center gap-2.5">
            <AlertTriangle
              className={`h-5 w-5 ${
                state.danger
                  ? "text-rose-500 dark:text-rose-400"
                  : "text-amber-500 dark:text-amber-400"
              }`}
            />
            <h3 className="text-base font-semibold text-slate-900 dark:text-slate-100">
              {state.title}
            </h3>
          </div>
          <button
            onClick={onClose}
            disabled={busy}
            className="rounded-lg p-1 text-slate-400 hover:bg-slate-100 hover:text-slate-700 dark:hover:bg-slate-800 dark:hover:text-slate-200"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <div className="space-y-3 px-5 py-4 text-sm text-slate-600 dark:text-slate-300">
          <p>{state.message}</p>
          {state.detail && (
            <div className="dash-inset px-3 py-2 font-mono text-xs text-slate-700 dark:text-slate-300 break-all">
              {state.detail}
            </div>
          )}
          {state.requireKeyword && (
            <div className="space-y-1.5 pt-1">
              <label className="block text-xs text-slate-500 dark:text-slate-400">
                请输入{" "}
                <span className="font-mono text-rose-600 dark:text-rose-400">
                  {state.requireKeyword}
                </span>{" "}
                以确认操作
              </label>
              <input
                type="text"
                value={typed}
                onChange={(e) => setTyped(e.target.value)}
                placeholder={state.requireKeyword}
                className="dash-input w-full px-3 py-2 font-mono text-sm focus:border-rose-500"
              />
            </div>
          )}
        </div>

        <div className="flex justify-end gap-2.5 border-t border-slate-200 dark:border-slate-800 px-5 py-3.5">
          <button
            onClick={onClose}
            disabled={busy}
            className="dash-btn-secondary px-4 py-2 text-sm disabled:opacity-50"
          >
            取消
          </button>
          <button
            onClick={async () => {
              await state.onConfirm();
            }}
            disabled={!canConfirm}
            className={`rounded-lg px-4 py-2 text-sm font-medium text-white disabled:opacity-40 ${
              state.danger
                ? "bg-rose-600 hover:bg-rose-500"
                : "bg-cyan-600 hover:bg-cyan-500"
            }`}
          >
            {busy ? "执行中..." : state.confirmLabel || "确认"}
          </button>
        </div>
      </div>
    </div>
  );
};
