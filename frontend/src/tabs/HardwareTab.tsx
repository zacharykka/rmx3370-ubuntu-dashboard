import React from "react";
import {
  Activity,
  KeyRound,
  Monitor,
  Power,
  RotateCcw,
  ShieldCheck,
  Vibrate,
} from "lucide-react";
import { apiRequest } from "../api";
import { ConfirmState } from "../components/ConfirmModal";
import { TelemetrySnapshot } from "../types";

interface Props {
  telemetry: TelemetrySnapshot | null;
  onConfirm: (state: ConfirmState) => void;
  onToast: (msg: string, type?: "ok" | "err") => void;
}

export const HardwareTab: React.FC<Props> = ({ telemetry, onConfirm, onToast }) => {
  const [sensors, setSensors] = React.useState<Record<string, string> | null>(null);
  const [sensorLoading, setSensorLoading] = React.useState(false);
  const [pwForm, setPwForm] = React.useState({ current: "", next: "", confirm: "" });

  const hw = telemetry?.hardware;

  const handleDesktop = async (action: "start" | "stop") => {
    try {
      await apiRequest("/api/hardware/desktop", {
        method: "POST",
        body: JSON.stringify({ action }),
      });
      onToast(action === "start" ? "Phosh 桌面已启动并点亮屏幕" : "桌面已关闭，OLED 已断电");
    } catch (err) {
      onToast((err as Error).message, "err");
    }
  };

  const handleBuzz = async () => {
    try {
      await apiRequest("/api/hardware/haptics-test", {
        method: "POST",
        body: JSON.stringify({ duration_ms: 200, strength: 52000 }),
      });
      onToast("AW8697 线性马达已触发震动");
    } catch (err) {
      onToast((err as Error).message, "err");
    }
  };

  const loadSensors = async () => {
    setSensorLoading(true);
    try {
      const res = await apiRequest<{ sensors: Record<string, string> }>("/api/hardware/sensors");
      setSensors(res.sensors);
    } catch (err) {
      onToast((err as Error).message, "err");
    } finally {
      setSensorLoading(false);
    }
  };

  const handlePower = (action: "reboot" | "bootloader" | "poweroff") => {
    const labels = {
      reboot: ["重启设备", "手机将立即重启进入 Ubuntu 系统。"],
      bootloader: [
        "重启至 Fastboot",
        "手机将进入 Bootloader 模式，需通过电脑 USB 执行 fastboot 命令。",
      ],
      poweroff: ["关闭电源", "手机将完全关机，需要长按电源键才能重新开机。"],
    };
    onConfirm({
      title: labels[action][0],
      message: labels[action][1],
      confirmLabel: labels[action][0],
      danger: true,
      requireKeyword: action === "poweroff" ? "POWEROFF" : undefined,
      onConfirm: async () => {
        try {
          await apiRequest("/api/hardware/power", {
            method: "POST",
            body: JSON.stringify({ action }),
          });
          onToast(`已下发 ${action} 指令`);
        } catch (err) {
          onToast((err as Error).message, "err");
        }
      },
    });
  };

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
    <div className="space-y-5">
      <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
        <div className="dash-card p-5 space-y-4">
          <div className="flex items-center justify-between">
            <h3 className="flex items-center gap-2 text-sm font-semibold text-slate-800 dark:text-slate-200">
              <Monitor className="h-4 w-4 text-cyan-600 dark:text-cyan-400" /> OLED 屏幕与 Phosh 桌面
            </h3>
            <span
              className={`rounded-full px-2 py-0.5 text-[11px] font-medium ${
                hw?.oled.powered
                  ? "bg-amber-500/15 text-amber-700 dark:text-amber-300"
                  : "bg-emerald-500/15 text-emerald-700 dark:text-emerald-300"
              }`}
            >
              {hw?.oled.powered ? "屏幕已通电" : "4 路供电全关"}
            </span>
          </div>

          <div className="grid grid-cols-2 gap-2 text-xs">
            {Object.entries(hw?.oled.rails || {}).map(([rail, st]) => (
              <div
                key={rail}
                className="dash-inset flex items-center justify-between px-3 py-2 font-mono"
              >
                <span className="text-slate-500 dark:text-slate-400">{rail}</span>
                <span
                  className={
                    st === "disabled"
                      ? "text-emerald-700 dark:text-emerald-400"
                      : "text-amber-700 dark:text-amber-300"
                  }
                >
                  {st}
                </span>
              </div>
            ))}
          </div>

          <div className="flex gap-2.5">
            <button
              onClick={() => void handleDesktop("start")}
              className="flex-1 rounded-lg bg-cyan-600 py-2 text-xs font-medium text-white hover:bg-cyan-500"
            >
              唤醒屏幕并启动 Phosh
            </button>
            <button
              onClick={() => void handleDesktop("stop")}
              className="dash-btn-secondary flex-1 py-2 text-xs font-medium"
            >
              关闭桌面并断电防烧屏
            </button>
          </div>
        </div>

        <div className="dash-card p-5 space-y-4">
          <h3 className="flex items-center gap-2 text-sm font-semibold text-slate-800 dark:text-slate-200">
            <ShieldCheck className="h-4 w-4 text-emerald-600 dark:text-emerald-400" /> 核心硬件与系统健康
          </h3>
          <div className="grid grid-cols-2 gap-2 text-xs">
            {[
              [
                "Venus 视频硬编解码",
                hw?.venus_vpu_ready ? "就绪 (/dev/video0..1)" : "未就绪",
                hw?.venus_vpu_ready,
              ],
              [
                "AW8697 X轴线性马达",
                hw?.haptics_ready ? "就绪 (170 Hz)" : "未检测",
                hw?.haptics_ready,
              ],
              ["SLPI 6轴/光距传感器", hw?.sensors_active ? "运行中" : "未启动", hw?.sensors_active],
              [
                "PM8150 离线硬件时钟",
                hw?.rtc_offset_saved ? "已保存偏移" : "待同步",
                hw?.rtc_offset_saved,
              ],
            ].map(([name, val, ok]) => (
              <div key={String(name)} className="dash-inset px-3 py-2">
                <div className="text-slate-500 dark:text-slate-400">{name}</div>
                <div
                  className={`mt-0.5 font-mono ${
                    ok
                      ? "text-emerald-700 dark:text-emerald-300"
                      : "text-amber-700 dark:text-amber-300"
                  }`}
                >
                  {val}
                </div>
              </div>
            ))}
          </div>

          <div className="flex flex-wrap items-center justify-between gap-2 border-t border-slate-200 dark:border-slate-800 pt-3">
            <span className="text-xs text-slate-500 dark:text-slate-400">
              Systemd 异常单元：
              <span
                className={`ml-1 font-mono ${
                  (hw?.systemd_failed_count || 0) === 0
                    ? "text-emerald-600 dark:text-emerald-400"
                    : "text-rose-600 dark:text-rose-400"
                }`}
              >
                {hw?.systemd_failed_count ?? 0}
              </span>
            </span>
            <button
              onClick={() => void handleBuzz()}
              className="dash-btn-secondary inline-flex items-center gap-1.5 px-3 py-1.5 text-xs"
            >
              <Vibrate className="h-3.5 w-3.5 text-cyan-600 dark:text-cyan-400" /> 测试马达震动
            </button>
          </div>
        </div>
      </div>

      <div className="dash-card p-5">
        <div className="flex items-center justify-between">
          <h3 className="flex items-center gap-2 text-sm font-semibold text-slate-800 dark:text-slate-200">
            <Activity className="h-4 w-4 text-indigo-600 dark:text-indigo-400" /> SLPI 传感器实时采样
          </h3>
          <button
            onClick={() => void loadSensors()}
            disabled={sensorLoading}
            className="dash-btn-secondary px-3 py-1.5 text-xs disabled:opacity-50"
          >
            {sensorLoading ? "采集中..." : "读取当前读数"}
          </button>
        </div>
        {sensors && (
          <div className="mt-3 grid grid-cols-1 gap-2 sm:grid-cols-2 text-xs">
            {Object.entries(sensors).map(([k, v]) => (
              <div key={k} className="dash-inset p-2.5">
                <div className="font-medium capitalize text-slate-500 dark:text-slate-400">{k}</div>
                <div className="mt-0.5 font-mono text-slate-800 dark:text-slate-200 break-all">
                  {v}
                </div>
              </div>
            ))}
          </div>
        )}
      </div>

      <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
        <div className="dash-card p-5 space-y-3">
          <h3 className="flex items-center gap-2 text-sm font-semibold text-slate-800 dark:text-slate-200">
            <Power className="h-4 w-4 text-rose-500 dark:text-rose-400" /> 电源控制
          </h3>
          <div className="grid grid-cols-3 gap-2.5">
            <button
              onClick={() => handlePower("reboot")}
              className="dash-btn-secondary inline-flex items-center justify-center gap-1.5 py-2.5 text-xs font-medium"
            >
              <RotateCcw className="h-3.5 w-3.5" /> 重启
            </button>
            <button
              onClick={() => handlePower("bootloader")}
              className="rounded-lg border border-amber-400/60 bg-amber-50 py-2.5 text-xs font-medium text-amber-800 hover:bg-amber-100 dark:border-amber-500/40 dark:bg-amber-500/10 dark:text-amber-300 dark:hover:bg-amber-500/20"
            >
              Fastboot 模式
            </button>
            <button
              onClick={() => handlePower("poweroff")}
              className="rounded-lg border border-rose-400/60 bg-rose-50 py-2.5 text-xs font-medium text-rose-700 hover:bg-rose-100 dark:border-rose-500/40 dark:bg-rose-500/10 dark:text-rose-300 dark:hover:bg-rose-500/20"
            >
              关机
            </button>
          </div>
        </div>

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
      </div>
    </div>
  );
};
