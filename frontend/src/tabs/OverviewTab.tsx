import React from "react";
import { BatteryCharging, Cpu, HardDrive, Network, Thermometer, Zap } from "lucide-react";
import { apiRequest, formatUptime } from "../api";
import { ConfirmState } from "../components/ConfirmModal";
import { Sparkline } from "../components/Sparkline";
import { TelemetrySnapshot } from "../types";

interface Props {
  telemetry: TelemetrySnapshot | null;
  onConfirm: (state: ConfirmState) => void;
  onToast: (msg: string, type?: "ok" | "err") => void;
}

export const OverviewTab: React.FC<Props> = ({ telemetry, onConfirm, onToast }) => {
  const [limitForm, setLimitForm] = React.useState({
    enabled: true,
    low_pct: 55,
    high_pct: 75,
    drain_above_pct: 80,
  });
  const [initialized, setInitialized] = React.useState(false);

  React.useEffect(() => {
    if (telemetry && !initialized) {
      const a = telemetry.power.anti_swelling;
      setLimitForm({
        enabled: a.ENABLED === 1,
        low_pct: a.LOW_PCT,
        high_pct: a.HIGH_PCT,
        drain_above_pct: a.DRAIN_ABOVE_PCT,
      });
      setInitialized(true);
    }
  }, [telemetry, initialized]);

  if (!telemetry) {
    return (
      <div className="dash-card p-8 text-center text-sm text-slate-500 dark:text-slate-400">
        正在建立实时遥测连接...
      </div>
    );
  }

  const { cpu, memory_disk: md, power, thermals, network, history } = telemetry;
  const maxTemp = thermals.reduce((acc, z) => Math.max(acc, z.temp_c), 0);

  const switchChargeMode = (mode: "auto" | "inhibit-charge" | "force-discharge") => {
    const run = async () => {
      try {
        await apiRequest("/api/hardware/charge-behaviour", {
          method: "POST",
          body: JSON.stringify({ mode }),
        });
        onToast(`充电模式已切换为 ${mode}`);
      } catch (err) {
        onToast((err as Error).message, "err");
      }
    };

    if (mode === "force-discharge") {
      onConfirm({
        title: "切换为强制放电 (HIZ)",
        message: "手机将断开 USB 供电并消耗电池电量，仅用于将高电量降回安全区间。",
        confirmLabel: "确认放电",
        danger: true,
        onConfirm: run,
      });
    } else {
      void run();
    }
  };

  const saveAntiSwelling = async (e: React.FormEvent) => {
    e.preventDefault();
    try {
      await apiRequest("/api/hardware/charge-limit", {
        method: "PUT",
        body: JSON.stringify(limitForm),
      });
      onToast("防鼓包充电阈值已保存并立即生效");
    } catch (err) {
      onToast((err as Error).message, "err");
    }
  };

  return (
    <div className="space-y-5">
      {/* Top KPI Cards */}
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
        <div className="dash-card p-4">
          <div className="flex items-center justify-between text-xs text-slate-500 dark:text-slate-400">
            <span className="flex items-center gap-1.5">
              <Cpu className="h-3.5 w-3.5 text-cyan-600 dark:text-cyan-400" /> CPU 占用
            </span>
            <span className="font-mono tabular-nums">
              Load {cpu.load_avg[0].toFixed(2)}
            </span>
          </div>
          <div className="mt-1.5 flex items-baseline justify-between">
            <span className="text-2xl font-semibold tabular-nums text-slate-900 dark:text-slate-100">
              {cpu.percent.toFixed(1)}%
            </span>
            <span className="text-xs text-slate-500 dark:text-slate-400 tabular-nums">
              运行 {formatUptime(telemetry.uptime_seconds)}
            </span>
          </div>
          <div className="mt-3">
            <Sparkline data={history.map((p) => p.cpu)} color="#06b6d4" max={100} />
          </div>
        </div>

        <div className="dash-card p-4">
          <div className="flex items-center justify-between text-xs text-slate-500 dark:text-slate-400">
            <span className="flex items-center gap-1.5">
              <HardDrive className="h-3.5 w-3.5 text-indigo-600 dark:text-indigo-400" /> 内存 / 磁盘
            </span>
            <span className="font-mono tabular-nums">
              UFS {md.disk_used_gb}/{md.disk_total_gb} GB
            </span>
          </div>
          <div className="mt-1.5 flex items-baseline justify-between">
            <span className="text-2xl font-semibold tabular-nums text-slate-900 dark:text-slate-100">
              {md.ram_percent.toFixed(1)}%
            </span>
            <span className="text-xs text-slate-500 dark:text-slate-400 tabular-nums">
              {(md.ram_used_mb / 1024).toFixed(1)} / {(md.ram_total_mb / 1024).toFixed(1)} GiB
            </span>
          </div>
          <div className="mt-3">
            <Sparkline data={history.map((p) => p.ram)} color="#6366f1" max={100} />
          </div>
        </div>

        <div className="dash-card p-4">
          <div className="flex items-center justify-between text-xs text-slate-500 dark:text-slate-400">
            <span className="flex items-center gap-1.5">
              <Thermometer className="h-3.5 w-3.5 text-amber-500 dark:text-amber-400" /> 峰值温度
            </span>
            <span className="font-mono tabular-nums">
              电池 {power.battery.temp_c ?? "--"}°C
            </span>
          </div>
          <div className="mt-1.5 flex items-baseline justify-between">
            <span className="text-2xl font-semibold tabular-nums text-slate-900 dark:text-slate-100">
              {maxTemp.toFixed(1)}°C
            </span>
            <span className="text-xs text-slate-500 dark:text-slate-400">{telemetry.kernel}</span>
          </div>
          <div className="mt-3">
            <Sparkline data={history.map((p) => p.temp)} color="#f59e0b" min={20} max={80} />
          </div>
        </div>

        <div className="dash-card p-4">
          <div className="flex items-center justify-between text-xs text-slate-500 dark:text-slate-400">
            <span className="flex items-center gap-1.5">
              <BatteryCharging className="h-3.5 w-3.5 text-emerald-600 dark:text-emerald-400" /> 2S 电池电量
            </span>
            <span className="font-mono text-emerald-600 dark:text-emerald-400">
              {power.charger.charge_behaviour}
            </span>
          </div>
          <div className="mt-1.5 flex items-baseline justify-between">
            <span className="text-2xl font-semibold tabular-nums text-slate-900 dark:text-slate-100">
              {power.battery.soc_pct ?? "--"}%
            </span>
            <span className="text-xs text-slate-500 dark:text-slate-400 tabular-nums">
              {power.battery.voltage_v?.toFixed(2) ?? "--"} V · {power.battery.current_ma ?? "--"} mA
            </span>
          </div>
          <div className="mt-3">
            <Sparkline
              data={history.map((p) => p.soc ?? 0)}
              color="#10b981"
              min={0}
              max={100}
            />
          </div>
        </div>
      </div>

      {/* CPU Clusters + Battery & Anti-Swelling */}
      <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
        <div className="dash-card p-5">
          <h2 className="text-sm font-semibold text-slate-800 dark:text-slate-200">
            SM8250-AC 三丛集与 PSCI 休眠
          </h2>
          <div className="mt-4 space-y-3">
            {cpu.clusters.map((c) => (
              <div key={c.name} className="dash-inset p-3">
                <div className="flex items-center justify-between text-xs">
                  <span className="font-medium text-slate-800 dark:text-slate-200">{c.name}</span>
                  <span className="font-mono tabular-nums text-cyan-700 dark:text-cyan-300">
                    {c.freq_mhz} / {c.max_mhz} MHz
                  </span>
                </div>
                <div className="mt-2 h-1.5 w-full overflow-hidden rounded-full bg-slate-200 dark:bg-slate-800">
                  <div
                    className="h-full rounded-full bg-cyan-500 transition-all"
                    style={{ width: `${Math.min(100, c.load_pct)}%` }}
                  />
                </div>
                <div className="mt-1.5 flex items-center justify-between text-[11px] text-slate-500 dark:text-slate-400 tabular-nums">
                  <span>负载 {c.load_pct.toFixed(1)}%</span>
                  <span>
                    PSCI {c.sleep_state}: {c.deep_idle_pct.toFixed(1)}%
                  </span>
                </div>
              </div>
            ))}
          </div>

          <h3 className="mt-5 text-xs font-semibold uppercase tracking-wider text-slate-500 dark:text-slate-400">
            关键温区
          </h3>
          <div className="mt-2.5 grid grid-cols-3 gap-2">
            {thermals.map((z) => (
              <div
                key={z.id}
                className="dash-inset flex items-center justify-between px-2.5 py-1.5 text-xs"
              >
                <span className="truncate text-slate-500 dark:text-slate-400">{z.label}</span>
                <span
                  className={`font-mono tabular-nums ${
                    z.temp_c >= 55
                      ? "text-rose-600 dark:text-rose-400"
                      : z.temp_c >= 45
                      ? "text-amber-600 dark:text-amber-400"
                      : "text-slate-800 dark:text-slate-200"
                  }`}
                >
                  {z.temp_c.toFixed(1)}°
                </span>
              </div>
            ))}
          </div>
        </div>

        {/* Battery & Anti-Swelling */}
        <div className="dash-card p-5">
          <div className="flex items-center justify-between">
            <h2 className="flex items-center gap-2 text-sm font-semibold text-slate-800 dark:text-slate-200">
              <Zap className="h-4 w-4 text-emerald-600 dark:text-emerald-400" /> 2S 电池与防鼓包控制
            </h2>
            <span className="font-mono text-xs text-slate-500 dark:text-slate-400">
              循环 {power.battery.cycle_count ?? "--"} 次 · 满充 {power.battery.charge_full_mah ?? "--"} mAh
            </span>
          </div>

          <div className="mt-3 grid grid-cols-3 gap-2 text-xs">
            <div className="dash-inset p-2.5">
              <div className="text-slate-500 dark:text-slate-400">USB 输入</div>
              <div className="mt-0.5 font-mono text-sm tabular-nums text-slate-900 dark:text-slate-100">
                {power.charger.online
                  ? `${power.charger.vbus_v ?? "--"}V / ${power.charger.ibus_ma ?? "--"}mA`
                  : "未插电"}
              </div>
            </div>
            <div className="dash-inset p-2.5">
              <div className="text-slate-500 dark:text-slate-400">电池功率</div>
              <div className="mt-0.5 font-mono text-sm tabular-nums text-slate-900 dark:text-slate-100">
                {power.battery.power_w !== null ? `${power.battery.power_w} W` : "--"}
              </div>
            </div>
            <div className="dash-inset p-2.5">
              <div className="text-slate-500 dark:text-slate-400">电池状态</div>
              <div className="mt-0.5 font-mono text-sm text-slate-900 dark:text-slate-100">
                {power.battery.status}
              </div>
            </div>
          </div>

          <div className="mt-4">
            <div className="text-xs text-slate-500 dark:text-slate-400">即时切换 MP2650 充电模式</div>
            <div className="mt-2 grid grid-cols-3 gap-2">
              {(
                [
                  ["auto", "正常充电"],
                  ["inhibit-charge", "旁路供电 (Bypass)"],
                  ["force-discharge", "强制放电 (HIZ)"],
                ] as const
              ).map(([mode, label]) => {
                const active = power.charger.charge_behaviour === mode;
                return (
                  <button
                    key={mode}
                    onClick={() => switchChargeMode(mode)}
                    className={`rounded-lg border px-3 py-2 text-xs font-medium transition ${
                      active
                        ? "border-emerald-500/60 bg-emerald-500/15 text-emerald-700 dark:text-emerald-300"
                        : "dash-btn-secondary"
                    }`}
                  >
                    {label}
                  </button>
                );
              })}
            </div>
          </div>

          <form
            onSubmit={saveAntiSwelling}
            className="mt-5 space-y-3 border-t border-slate-200 dark:border-slate-800 pt-4"
          >
            <div className="flex items-center justify-between">
              <span className="text-xs font-medium text-slate-700 dark:text-slate-300">
                24/7 自动防鼓包策略
              </span>
              <label className="flex items-center gap-2 text-xs text-slate-700 dark:text-slate-300">
                <input
                  type="checkbox"
                  checked={limitForm.enabled}
                  onChange={(e) => setLimitForm({ ...limitForm, enabled: e.target.checked })}
                  className="h-4 w-4 rounded border-slate-400 accent-emerald-600 dark:border-slate-600"
                />
                启用定时守护
              </label>
            </div>
            <div className="grid grid-cols-3 gap-2.5">
              <label className="text-xs text-slate-500 dark:text-slate-400">
                恢复充电 (%)
                <input
                  type="number"
                  min={25}
                  max={85}
                  value={limitForm.low_pct}
                  onChange={(e) => setLimitForm({ ...limitForm, low_pct: Number(e.target.value) })}
                  className="dash-input mt-1 w-full px-2.5 py-1.5 font-mono text-sm"
                />
              </label>
              <label className="text-xs text-slate-500 dark:text-slate-400">
                旁路停充 (%)
                <input
                  type="number"
                  min={30}
                  max={95}
                  value={limitForm.high_pct}
                  onChange={(e) => setLimitForm({ ...limitForm, high_pct: Number(e.target.value) })}
                  className="dash-input mt-1 w-full px-2.5 py-1.5 font-mono text-sm"
                />
              </label>
              <label className="text-xs text-slate-500 dark:text-slate-400">
                自动放电 (%)
                <input
                  type="number"
                  min={35}
                  max={100}
                  value={limitForm.drain_above_pct}
                  onChange={(e) =>
                    setLimitForm({ ...limitForm, drain_above_pct: Number(e.target.value) })
                  }
                  className="dash-input mt-1 w-full px-2.5 py-1.5 font-mono text-sm"
                />
              </label>
            </div>
            <button type="submit" className="dash-btn-subtle w-full px-3 py-2 text-xs font-medium">
              保存防鼓包策略
            </button>
          </form>
        </div>
      </div>

      {/* Network Interfaces */}
      <div className="dash-card p-5">
        <h2 className="flex items-center gap-2 text-sm font-semibold text-slate-800 dark:text-slate-200">
          <Network className="h-4 w-4 text-cyan-600 dark:text-cyan-400" /> 网络接口实时吞吐
        </h2>
        <div className="mt-3 grid grid-cols-1 gap-3 md:grid-cols-3">
          {network.map((n) => (
            <div key={n.name} className="dash-inset p-3.5">
              <div className="flex items-center justify-between">
                <span className="font-mono text-sm font-semibold text-slate-900 dark:text-slate-100">
                  {n.name}
                </span>
                <span
                  className={`rounded-full px-2 py-0.5 text-[11px] font-medium ${
                    n.up
                      ? "bg-emerald-500/15 text-emerald-700 dark:text-emerald-300"
                      : "bg-slate-200 text-slate-500 dark:bg-slate-800 dark:text-slate-400"
                  }`}
                >
                  {n.up ? "UP" : "DOWN"}
                </span>
              </div>
              <div className="mt-1 font-mono text-xs text-slate-500 dark:text-slate-400">
                {n.ipv4 || "未分配 IPv4"}
                {n.ssid ? ` · ${n.ssid} (${n.signal_pct ?? "--"}%)` : ""}
              </div>
              <div className="mt-2.5 flex items-center justify-between font-mono text-xs tabular-nums">
                <span className="text-cyan-700 dark:text-cyan-300">↓ {n.rx_kbps.toFixed(1)} KB/s</span>
                <span className="text-indigo-700 dark:text-indigo-300">↑ {n.tx_kbps.toFixed(1)} KB/s</span>
              </div>
              <div className="mt-1 text-[11px] text-slate-400 dark:text-slate-500 tabular-nums">
                累计 ↓ {n.rx_mb} MB / ↑ {n.tx_mb} MB
              </div>
            </div>
          ))}
        </div>
      </div>
    </div>
  );
};
