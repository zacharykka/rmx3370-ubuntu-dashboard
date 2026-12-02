import React from "react";
import jsQR from "jsqr";
import {
  Bell,
  Cpu,
  Download,
  Edit3,
  Power,
  QrCode,
  RefreshCw,
  Trash2,
} from "lucide-react";
import { apiRequest } from "../api";
import { ConfirmState } from "../components/ConfirmModal";
import { EsimChipInfo, EsimNotification, EsimProfile } from "../types";

interface Props {
  onConfirm: (state: ConfirmState) => void;
  onToast: (msg: string, type?: "ok" | "err") => void;
  onProfileChanged?: () => void;
}

export const EsimTab: React.FC<Props> = ({ onConfirm, onToast, onProfileChanged }) => {
  const [slot, setSlot] = React.useState<number>(1);
  const [chip, setChip] = React.useState<EsimChipInfo | null>(null);
  const [profiles, setProfiles] = React.useState<EsimProfile[]>([]);
  const [notifications, setNotifications] = React.useState<EsimNotification[]>([]);
  const [loading, setLoading] = React.useState(false);
  const [errorMsg, setErrorMsg] = React.useState("");

  const [activationCode, setActivationCode] = React.useState("");
  const [confirmCode, setConfirmCode] = React.useState("");
  const [downloading, setDownloading] = React.useState(false);

  const [editingIccid, setEditingIccid] = React.useState<string | null>(null);
  const [nicknameInput, setNicknameInput] = React.useState("");
  const reqIdRef = React.useRef(0);
  const activeSlotRef = React.useRef(slot);
  activeSlotRef.current = slot;

  const load = React.useCallback(async (targetSlot: number, refresh = false) => {
    const reqId = ++reqIdRef.current;
    setLoading(true);
    setErrorMsg("");
    try {
      const url = `/api/esim/overview?slot=${targetSlot}${refresh ? "&refresh=1" : ""}`;
      const data = await apiRequest<{
        chip: EsimChipInfo;
        profiles: EsimProfile[];
        notifications: EsimNotification[];
      }>(url);
      if (reqId !== reqIdRef.current || targetSlot !== activeSlotRef.current) return;
      setChip(data.chip);
      setProfiles(data.profiles || []);
      setNotifications(data.notifications || []);
    } catch (err) {
      if (reqId !== reqIdRef.current || targetSlot !== activeSlotRef.current) return;
      setChip(null);
      setProfiles([]);
      setNotifications([]);
      setErrorMsg((err as Error).message);
    } finally {
      if (reqId === reqIdRef.current && targetSlot === activeSlotRef.current) {
        setLoading(false);
      }
    }
  }, []);

  React.useEffect(() => {
    setChip(null);
    setProfiles([]);
    setNotifications([]);
    setEditingIccid(null);
    void load(slot, false);
  }, [slot, load]);

  const handleQrFile = (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;
    const reader = new FileReader();
    reader.onload = () => {
      const img = new Image();
      img.onload = () => {
        const canvas = document.createElement("canvas");
        canvas.width = img.width;
        canvas.height = img.height;
        const ctx = canvas.getContext("2d");
        if (!ctx) return;
        ctx.drawImage(img, 0, 0);
        const imageData = ctx.getImageData(0, 0, canvas.width, canvas.height);
        const decoded = jsQR(imageData.data, imageData.width, imageData.height);
        if (decoded?.data) {
          setActivationCode(decoded.data.trim());
          onToast("已从二维码识别激活码");
        } else {
          onToast("未能识别图片中的二维码，请直接粘贴 LPA 激活码", "err");
        }
      };
      img.src = String(reader.result);
    };
    reader.readAsDataURL(file);
    e.target.value = "";
  };

  const handleDownload = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!activationCode.trim()) return;
    const opSlot = slot;
    setDownloading(true);
    try {
      await apiRequest("/api/esim/profiles/download", {
        method: "POST",
        body: JSON.stringify({
          slot: opSlot,
          activation_code: activationCode.trim(),
          confirmation_code: confirmCode.trim(),
        }),
      });
      onToast("eSIM Profile 写入成功");
      setActivationCode("");
      setConfirmCode("");
      if (activeSlotRef.current === opSlot) {
        await load(opSlot, true);
      }
    } catch (err) {
      onToast((err as Error).message, "err");
    } finally {
      setDownloading(false);
    }
  };

  const toggleProfile = (p: EsimProfile) => {
    const opSlot = slot;
    const isEnabled = p.profileState === "enabled";
    const endpoint = isEnabled ? "/api/esim/profiles/disable" : "/api/esim/profiles/enable";
    onConfirm({
      title: isEnabled ? "停用 eSIM Profile" : "启用 eSIM Profile",
      message: isEnabled
        ? "停用后该号码将离线，直到重新启用。"
        : "启用此 Profile 会自动停用同一卡槽当前启用的其他 eSIM。",
      detail: `${p.serviceProviderName || p.profileName || "eSIM"} · ${p.iccid}`,
      confirmLabel: isEnabled ? "确认停用" : "确认启用",
      onConfirm: async () => {
        try {
          await apiRequest(endpoint, {
            method: "POST",
            body: JSON.stringify({ slot: opSlot, iccid: p.iccid, refresh: true }),
          });
          onProfileChanged?.();
          onToast(isEnabled ? "已停用 Profile" : "已启用 Profile");
          if (activeSlotRef.current === opSlot) {
            await load(opSlot, true);
          }
        } catch (err) {
          onToast((err as Error).message, "err");
        }
      },
    });
  };

  const deleteProfile = (p: EsimProfile) => {
    const opSlot = slot;
    onConfirm({
      title: "永久删除 eSIM Profile",
      message:
        "删除后该 eSIM 配置文件将从芯片中彻底清除（通常无法用原激活码重复下载，请先确认该 Profile 已停用）。",
      detail: `${p.serviceProviderName || p.profileName || "eSIM"} · ICCID: ${p.iccid}`,
      confirmLabel: "永久删除",
      danger: true,
      requireKeyword: "DELETE",
      onConfirm: async () => {
        try {
          await apiRequest("/api/esim/profiles/delete", {
            method: "POST",
            body: JSON.stringify({ slot: opSlot, iccid: p.iccid }),
          });
          onProfileChanged?.();
          onToast("eSIM Profile 已删除，如需通知运营商请处理下方通知队列");
          if (activeSlotRef.current === opSlot) {
            await load(opSlot, true);
          }
        } catch (err) {
          onToast((err as Error).message, "err");
        }
      },
    });
  };

  const saveNickname = async (iccid: string) => {
    const opSlot = slot;
    try {
      await apiRequest("/api/esim/profiles/nickname", {
        method: "POST",
        body: JSON.stringify({ slot: opSlot, iccid, nickname: nicknameInput }),
      });
      onToast("备注名已更新");
      setEditingIccid(null);
      if (activeSlotRef.current === opSlot) {
        await load(opSlot, true);
      }
    } catch (err) {
      onToast((err as Error).message, "err");
    }
  };

  const processNotifications = async (seq?: number) => {
    const opSlot = slot;
    setLoading(true);
    try {
      await apiRequest("/api/esim/notifications/process", {
        method: "POST",
        body: JSON.stringify({ slot: opSlot, seq_number: seq ?? null, remove: true }),
      });
      onToast("通知队列已发送并清理");
      if (activeSlotRef.current === opSlot) {
        await load(opSlot, true);
      }
    } catch (err) {
      onToast((err as Error).message, "err");
    } finally {
      if (activeSlotRef.current === opSlot) {
        setLoading(false);
      }
    }
  };

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-2">
          {[1, 2].map((s) => (
            <button
              key={s}
              onClick={() => setSlot(s)}
              className={`rounded-lg px-3.5 py-1.5 text-xs font-medium transition ${
                slot === s ? "bg-cyan-600 text-white" : "dash-btn-secondary"
              }`}
            >
              SIM 卡槽 {s}
            </button>
          ))}
        </div>
        <button
          onClick={() => void load(slot, true)}
          disabled={loading}
          className="dash-btn-secondary inline-flex items-center gap-1.5 px-3 py-1.5 text-xs disabled:opacity-50"
        >
          <RefreshCw className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`} />
          读取芯片
        </button>
      </div>

      {errorMsg && (
        <div className="rounded-xl border border-rose-300 bg-rose-50 p-4 text-xs text-rose-700 dark:border-rose-500/30 dark:bg-rose-950/30 dark:text-rose-300">
          卡槽 {slot} 未检测到可管理的 eUICC 芯片：{errorMsg}
        </div>
      )}

      {chip && (
        <>
          <div className="dash-card p-5">
            <div className="flex items-center gap-2 text-sm font-semibold text-slate-800 dark:text-slate-200">
              <Cpu className="h-4 w-4 text-indigo-600 dark:text-indigo-400" /> eUICC 芯片信息（卡槽{" "}
              {slot}）
            </div>
            <div className="mt-3 grid grid-cols-1 gap-3 sm:grid-cols-3 text-xs">
              <div className="dash-inset p-3">
                <div className="text-slate-500 dark:text-slate-400">EID</div>
                <div className="mt-1 font-mono text-slate-900 dark:text-slate-100 break-all">
                  {chip.eid || "--"}
                </div>
              </div>
              <div className="dash-inset p-3">
                <div className="text-slate-500 dark:text-slate-400">剩余非易失存储 (Free NVM)</div>
                <div className="mt-1 font-mono text-sm tabular-nums text-emerald-700 dark:text-emerald-300">
                  {chip.free_nvm_bytes !== null
                    ? `${(chip.free_nvm_bytes / 1024).toFixed(1)} KB`
                    : "--"}
                </div>
              </div>
              <div className="dash-inset p-3">
                <div className="text-slate-500 dark:text-slate-400">SAS 认证 / 协议版本</div>
                <div className="mt-1 font-mono text-slate-800 dark:text-slate-200">
                  {chip.sas_accreditation || "--"} · v{chip.profile_version || "--"}
                </div>
              </div>
            </div>
          </div>

          <form onSubmit={handleDownload} className="dash-card p-5 space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h3 className="flex items-center gap-2 text-sm font-semibold text-slate-800 dark:text-slate-200">
                <Download className="h-4 w-4 text-cyan-600 dark:text-cyan-400" /> 写入新 eSIM Profile
              </h3>
              <label className="dash-btn-secondary inline-flex cursor-pointer items-center gap-1.5 px-3 py-1.5 text-xs text-cyan-700 dark:text-cyan-300 hover:border-cyan-500/60">
                <QrCode className="h-3.5 w-3.5" />
                上传二维码图片识别
                <input
                  type="file"
                  accept="image/*"
                  onChange={handleQrFile}
                  className="hidden"
                />
              </label>
            </div>

            <div className="grid grid-cols-1 gap-3 md:grid-cols-3">
              <input
                type="text"
                value={activationCode}
                onChange={(e) => setActivationCode(e.target.value)}
                placeholder="LPA:1$SM-DP+$MatchingID"
                className="dash-input md:col-span-2 px-3 py-2 font-mono text-xs"
              />
              <input
                type="text"
                value={confirmCode}
                onChange={(e) => setConfirmCode(e.target.value)}
                placeholder="确认码 (可选)"
                className="dash-input px-3 py-2 font-mono text-xs"
              />
            </div>

            <div className="flex justify-end">
              <button
                type="submit"
                disabled={downloading || !activationCode.trim()}
                className="rounded-lg bg-cyan-600 px-4 py-2 text-xs font-medium text-white hover:bg-cyan-500 disabled:opacity-40"
              >
                {downloading ? "正在连接 SM-DP+ 下载并写入..." : "下载并写入 eSIM"}
              </button>
            </div>
          </form>

          <div className="dash-card p-5">
            <h3 className="text-sm font-semibold text-slate-800 dark:text-slate-200">
              已安装 Profile ({profiles.length})
            </h3>
            {profiles.length === 0 ? (
              <div className="mt-4 rounded-lg border border-dashed border-slate-300 dark:border-slate-800 py-8 text-center text-xs text-slate-500">
                当前 eUICC 芯片为空，请在上方粘贴激活码或上传二维码写入。
              </div>
            ) : (
              <div className="mt-3 space-y-2.5">
                {profiles.map((p) => {
                  const enabled = p.profileState === "enabled";
                  const isEditing = editingIccid === p.iccid;
                  return (
                    <div
                      key={p.iccid}
                      className="dash-inset flex flex-col justify-between gap-3 p-3.5 sm:flex-row sm:items-center"
                    >
                      <div className="min-w-0 space-y-1">
                        <div className="flex items-center gap-2">
                          <span
                            className={`rounded-full px-2 py-0.5 text-[11px] font-medium ${
                              enabled
                                ? "bg-emerald-500/15 text-emerald-700 dark:text-emerald-300"
                                : "bg-slate-200 text-slate-600 dark:bg-slate-800 dark:text-slate-400"
                            }`}
                          >
                            {enabled ? "已启用" : "已停用"}
                          </span>
                          <span className="font-medium text-sm text-slate-900 dark:text-slate-100 truncate">
                            {p.profileNickname || p.profileName || p.serviceProviderName || "未命名"}
                          </span>
                          {p.serviceProviderName && (
                            <span className="text-xs text-slate-500 dark:text-slate-400">
                              ({p.serviceProviderName})
                            </span>
                          )}
                        </div>
                        <div className="font-mono text-xs text-slate-500 dark:text-slate-400 break-all">
                          ICCID: {p.iccid}
                        </div>
                        {isEditing && (
                          <div className="flex items-center gap-2 pt-1.5">
                            <input
                              type="text"
                              value={nicknameInput}
                              onChange={(e) => setNicknameInput(e.target.value)}
                              placeholder="输入新备注名"
                              className="dash-input px-2.5 py-1 text-xs"
                            />
                            <button
                              onClick={() => void saveNickname(p.iccid)}
                              className="rounded bg-cyan-600 px-2.5 py-1 text-xs text-white"
                            >
                              保存
                            </button>
                            <button
                              onClick={() => setEditingIccid(null)}
                              className="dash-btn-secondary px-2.5 py-1 text-xs"
                            >
                              取消
                            </button>
                          </div>
                        )}
                      </div>

                      <div className="flex shrink-0 items-center gap-2">
                        <button
                          onClick={() => toggleProfile(p)}
                          className={`inline-flex items-center gap-1 rounded-lg px-2.5 py-1.5 text-xs font-medium ${
                            enabled
                              ? "border border-amber-400/60 text-amber-700 hover:bg-amber-50 dark:border-amber-500/40 dark:text-amber-300 dark:hover:bg-amber-500/10"
                              : "bg-emerald-600/15 text-emerald-700 hover:bg-emerald-600/25 dark:bg-emerald-600/20 dark:text-emerald-300 dark:hover:bg-emerald-600/30"
                          }`}
                        >
                          <Power className="h-3.5 w-3.5" />
                          {enabled ? "停用" : "启用"}
                        </button>
                        <button
                          onClick={() => {
                            setEditingIccid(p.iccid);
                            setNicknameInput(p.profileNickname || "");
                          }}
                          className="dash-btn-secondary p-1.5"
                          title="修改备注"
                        >
                          <Edit3 className="h-3.5 w-3.5" />
                        </button>
                        <button
                          onClick={() => deleteProfile(p)}
                          disabled={enabled}
                          className="rounded-lg border border-rose-400/50 p-1.5 text-rose-600 hover:bg-rose-50 dark:border-rose-500/40 dark:text-rose-400 dark:hover:bg-rose-500/10 disabled:opacity-30"
                          title={enabled ? "请先停用再删除" : "删除 Profile"}
                        >
                          <Trash2 className="h-3.5 w-3.5" />
                        </button>
                      </div>
                    </div>
                  );
                })}
              </div>
            )}
          </div>

          <div className="dash-card p-5">
            <div className="flex items-center justify-between">
              <h3 className="flex items-center gap-2 text-sm font-semibold text-slate-800 dark:text-slate-200">
                <Bell className="h-4 w-4 text-amber-500 dark:text-amber-400" /> 运营商通知队列 (
                {notifications.length})
              </h3>
              {notifications.length > 0 && (
                <button
                  onClick={() => void processNotifications()}
                  className="dash-btn-subtle px-3 py-1.5 text-xs"
                >
                  全部上报并清理
                </button>
              )}
            </div>
            {notifications.length === 0 ? (
              <div className="mt-2 text-xs text-slate-500">暂无待处理通知</div>
            ) : (
              <div className="mt-3 space-y-2">
                {notifications.map((n) => (
                  <div
                    key={n.seqNumber}
                    className="dash-inset flex flex-wrap items-center justify-between gap-2 px-3 py-2 text-xs"
                  >
                    <div className="font-mono text-slate-700 dark:text-slate-300">
                      #{n.seqNumber} · {n.profileManagementOperation} · {n.notificationAddress}
                    </div>
                    <button
                      onClick={() => void processNotifications(n.seqNumber)}
                      className="rounded bg-cyan-600/15 px-2.5 py-1 text-cyan-700 hover:bg-cyan-600/25 dark:bg-cyan-600/20 dark:text-cyan-300"
                    >
                      上报
                    </button>
                  </div>
                ))}
              </div>
            )}
          </div>
        </>
      )}
    </div>
  );
};
