import React from "react";
import { Radio, RefreshCw, Signal, Smartphone } from "lucide-react";
import { apiRequest } from "../api";
import { ConfirmState } from "../components/ConfirmModal";
import { SimCellularStatus } from "../types";

interface Props {
  onConfirm: (state: ConfirmState) => void;
  onToast: (msg: string, type?: "ok" | "err") => void;
  forceRefreshOnMount?: boolean;
  onRefreshed?: () => void;
}

export const SimTab: React.FC<Props> = ({
  onConfirm,
  onToast,
  forceRefreshOnMount = false,
  onRefreshed,
}) => {
  const [status, setStatus] = React.useState<SimCellularStatus | null>(null);
  const [loading, setLoading] = React.useState(false);
  const [wwanForm, setWwanForm] = React.useState({
    autostart: false,
    slot: 1,
    apn: "",
    metric: 700,
  });
  const wwanInitializedRef = React.useRef(false);
  const wwanDirtyRef = React.useRef(false);
  const [actionOut, setActionOut] = React.useState("");

  const load = React.useCallback(
    async (refresh = false): Promise<SimCellularStatus | null> => {
      setLoading(true);
      try {
        const url = refresh ? "/api/sim/status?refresh=1" : "/api/sim/status";
        const data = await apiRequest<SimCellularStatus>(url);
        setStatus(data);
        if (!wwanInitializedRef.current || !wwanDirtyRef.current) {
          setWwanForm(data.wwan.config);
          wwanInitializedRef.current = true;
        }
        return data;
      } catch (err) {
        onToast((err as Error).message, "err");
        return null;
      } finally {
        setLoading(false);
      }
    },
    [onToast]
  );

  const initialForceRef = React.useRef(forceRefreshOnMount);
  const onRefreshedRef = React.useRef(onRefreshed);
  onRefreshedRef.current = onRefreshed;

  React.useEffect(() => {
    let cancelled = false;
    let retryTimer: number | undefined;
    const shouldForce = initialForceRef.current;

    const scheduleFollowUp = (data: SimCellularStatus | null, remaining: number) => {
      if (cancelled || remaining <= 0) return;
      const simSettling = (data?.slots || []).some(
        (s) =>
          s.card_status === "present" &&
          (!s.msisdn ||
            s.network?.registration === "searching" ||
            s.network?.registration === "not-registered" ||
            s.network?.registration === "unknown")
      );
      if (simSettling) {
        retryTimer = window.setTimeout(() => {
          if (cancelled) return;
          void load(true).then((next) => scheduleFollowUp(next, remaining - 1));
        }, 4000);
      }
    };

    void load(shouldForce).then((data) => {
      if (cancelled) return;
      if (shouldForce) {
        onRefreshedRef.current?.();
        scheduleFollowUp(data, 5);
      }
    });

    return () => {
      cancelled = true;
      if (retryTimer !== undefined) {
        window.clearTimeout(retryTimer);
      }
    };
  }, [load]);

  const handleSwitchAtSlot = (slot: number) => {
    onConfirm({
      title: `切换默认 AT 卡槽至 Slot ${slot}`,
      message: "将更新默认活动卡槽配置（双卡短信与 eSIM 均支持两张卡同时工作）。",
      confirmLabel: "确认切换",
      onConfirm: async () => {
        try {
          await apiRequest("/api/sim/switch-at-slot", {
            method: "POST",
            body: JSON.stringify({ slot }),
          });
          onToast(`已切换至 SIM 卡槽 ${slot}`);
          await load();
        } catch (err) {
          onToast((err as Error).message, "err");
        }
      },
    });
  };

  const handleSaveWwan = async (e: React.FormEvent) => {
    e.preventDefault();
    try {
      await apiRequest("/api/wwan/config", {
        method: "PUT",
        body: JSON.stringify(wwanForm),
      });
      wwanDirtyRef.current = false;
      onToast("5G 蜂窝网络配置已保存");
      await load();
    } catch (err) {
      onToast((err as Error).message, "err");
    }
  };

  const handleWwanAction = async (action: "up" | "down") => {
    setLoading(true);
    try {
      const res = await apiRequest<{ ok: boolean; output: string }>("/api/wwan/action", {
        method: "POST",
        body: JSON.stringify({ action }),
      });
      setActionOut(res.output);
      onToast(
        res.ok ? `5G 数据已${action === "up" ? "连接" : "断开"}` : "操作返回异常",
        res.ok ? "ok" : "err"
      );
      await load();
    } catch (err) {
      onToast((err as Error).message, "err");
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="space-y-5">
      <div className="flex items-center justify-between">
        <h2 className="text-sm font-semibold text-slate-800 dark:text-slate-200">
          SDX55M 双卡槽状态
        </h2>
        <button
          onClick={() => void load(true)}
          disabled={loading}
          className="dash-btn-secondary inline-flex items-center gap-1.5 px-3 py-1.5 text-xs disabled:opacity-50"
        >
          <RefreshCw className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`} />
          刷新
        </button>
      </div>

      <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
        {(status?.slots || []).map((s) => {
          const isAtActive = status?.active_at_slot === s.slot;
          return (
            <div key={s.slot} className="dash-card p-5">
              <div className="flex items-center justify-between">
                <div className="flex items-center gap-2">
                  <Smartphone className="h-4 w-4 text-cyan-600 dark:text-cyan-400" />
                  <span className="font-semibold text-slate-900 dark:text-slate-100">
                    SIM 卡槽 {s.slot}
                  </span>
                  {s.is_euicc && (
                    <span className="rounded bg-indigo-500/15 px-1.5 py-0.5 text-[11px] font-medium text-indigo-700 dark:text-indigo-300">
                      eUICC
                    </span>
                  )}
                </div>
                <span
                  className={`rounded-full px-2 py-0.5 text-[11px] font-medium ${
                    s.card_status === "present"
                      ? "bg-emerald-500/15 text-emerald-700 dark:text-emerald-300"
                      : "bg-slate-200 text-slate-500 dark:bg-slate-800 dark:text-slate-400"
                  }`}
                >
                  {s.card_status === "present" ? "已插卡" : "无卡"}
                </span>
              </div>

              <dl className="mt-4 space-y-2 text-xs">
                <div className="flex justify-between gap-2">
                  <dt className="text-slate-500 dark:text-slate-400">本机号码</dt>
                  <dd className="font-mono font-medium text-slate-900 dark:text-slate-100">
                    {s.msisdn || (s.card_status === "present" ? "未写入" : "--")}
                  </dd>
                </div>
                <div className="flex justify-between gap-2">
                  <dt className="text-slate-500 dark:text-slate-400">ICCID</dt>
                  <dd className="font-mono text-slate-800 dark:text-slate-200 break-all">
                    {s.iccid || "--"}
                  </dd>
                </div>
                {s.eid && (
                  <div className="flex justify-between gap-2">
                    <dt className="text-slate-500 dark:text-slate-400">EID</dt>
                    <dd className="font-mono text-slate-800 dark:text-slate-200 break-all">
                      {s.eid}
                    </dd>
                  </div>
                )}
                <div className="flex justify-between gap-2">
                  <dt className="text-slate-500 dark:text-slate-400">网络注册</dt>
                  <dd className="font-mono text-slate-800 dark:text-slate-200 text-right">
                    {s.network?.registration || "--"}
                    {s.network?.operator ? ` · ${s.network.operator}` : ""}
                    {!s.network?.operator && s.network?.mcc ? ` (${s.network.mcc}-${s.network.mnc})` : ""}
                  </dd>
                </div>
                <div className="flex justify-between gap-2">
                  <dt className="text-slate-500 dark:text-slate-400">制式 / 信号</dt>
                  <dd className="flex items-center gap-1.5 font-mono text-cyan-700 dark:text-cyan-300 tabular-nums">
                    <Signal className="h-3.5 w-3.5" />
                    {s.network?.rat || "--"} ·{" "}
                    {s.network?.rsrp_dbm != null ? `${s.network.rsrp_dbm} dBm` : "--"}
                    {s.network?.snr_db != null ? ` · SNR ${s.network.snr_db} dB` : ""}
                  </dd>
                </div>
              </dl>

              <div className="mt-4 flex justify-end border-t border-slate-200 dark:border-slate-800 pt-3">
                <button
                  onClick={() => handleSwitchAtSlot(s.slot)}
                  disabled={isAtActive}
                  className={`rounded-lg px-3 py-1.5 text-xs font-medium ${
                    isAtActive
                      ? "bg-slate-200 text-slate-500 dark:bg-slate-800 dark:text-slate-400 cursor-default"
                      : "bg-cyan-600/15 text-cyan-700 hover:bg-cyan-600/25 dark:bg-cyan-600/20 dark:text-cyan-300 dark:hover:bg-cyan-600/30"
                  }`}
                >
                  {isAtActive ? "当前 AT 主槽" : "设为 AT 主槽"}
                </button>
              </div>
            </div>
          );
        })}
      </div>

      {/* 5G WWAN Control */}
      <div className="dash-card p-5">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-2">
            <Radio className="h-4 w-4 text-emerald-600 dark:text-emerald-400" />
            <h3 className="text-sm font-semibold text-slate-800 dark:text-slate-200">
              5G/4G 蜂窝数据 (bitra-wwan)
            </h3>
            <span
              className={`rounded-full px-2 py-0.5 text-[11px] font-medium ${
                status?.wwan.connected
                  ? "bg-emerald-500/15 text-emerald-700 dark:text-emerald-300"
                  : "bg-slate-200 text-slate-500 dark:bg-slate-800 dark:text-slate-400"
              }`}
            >
              {status?.wwan.connected ? `已连接 ${status.wwan.ipv4}` : "未连接"}
            </span>
          </div>
          <div className="flex gap-2">
            <button
              onClick={() => void handleWwanAction("up")}
              disabled={loading}
              className="rounded-lg bg-emerald-600 px-3.5 py-1.5 text-xs font-medium text-white hover:bg-emerald-500 disabled:opacity-50"
            >
              连接 5G 数据
            </button>
            <button
              onClick={() => void handleWwanAction("down")}
              disabled={loading}
              className="dash-btn-secondary px-3.5 py-1.5 text-xs font-medium disabled:opacity-50"
            >
              断开
            </button>
          </div>
        </div>

        <form onSubmit={handleSaveWwan} className="mt-4 grid grid-cols-1 gap-3 sm:grid-cols-4">
          <label className="text-xs text-slate-500 dark:text-slate-400">
            数据卡槽
            <select
              value={wwanForm.slot}
              onChange={(e) => {
                wwanDirtyRef.current = true;
                setWwanForm({ ...wwanForm, slot: Number(e.target.value) });
              }}
              className="dash-input mt-1 w-full px-2.5 py-2 text-sm"
            >
              <option value={1}>SIM 卡槽 1</option>
              <option value={2}>SIM 卡槽 2</option>
            </select>
          </label>
          <label className="text-xs text-slate-500 dark:text-slate-400">
            APN (留空使用默认)
            <input
              type="text"
              value={wwanForm.apn}
              onChange={(e) => {
                wwanDirtyRef.current = true;
                setWwanForm({ ...wwanForm, apn: e.target.value });
              }}
              placeholder="cmnet / 3gnet / ctnet"
              className="dash-input mt-1 w-full px-2.5 py-2 font-mono text-sm"
            />
          </label>
          <label className="text-xs text-slate-500 dark:text-slate-400">
            路由优先级 Metric
            <input
              type="number"
              min={10}
              max={10000}
              value={wwanForm.metric}
              onChange={(e) => {
                wwanDirtyRef.current = true;
                setWwanForm({ ...wwanForm, metric: Number(e.target.value) });
              }}
              className="dash-input mt-1 w-full px-2.5 py-2 font-mono text-sm"
            />
          </label>
          <div className="flex flex-col justify-end gap-2">
            <label className="flex items-center gap-2 text-xs text-slate-700 dark:text-slate-300">
              <input
                type="checkbox"
                checked={wwanForm.autostart}
                onChange={(e) => {
                  wwanDirtyRef.current = true;
                  setWwanForm({ ...wwanForm, autostart: e.target.checked });
                }}
                className="h-4 w-4 accent-cyan-600"
              />
              开机自动拨号
            </label>
            <button type="submit" className="dash-btn-subtle px-3 py-2 text-xs font-medium">
              保存配置
            </button>
          </div>
        </form>

        {actionOut && (
          <pre className="dash-inset mt-3 max-h-40 overflow-auto p-3 font-mono text-[11px] text-slate-700 dark:text-slate-300">
            {actionOut}
          </pre>
        )}
      </div>
    </div>
  );
};
