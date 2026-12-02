"""Live hardware & system telemetry collector tailored for RMX3370 (SM8250-AC)."""

from __future__ import annotations

import os
import platform
import shutil
import socket
import subprocess
import threading
import time
from collections import deque
from pathlib import Path
from typing import Any

import psutil

BATTERY_PATH = Path("/sys/class/power_supply/bq28z610-0")
CHARGER_PATH = Path("/sys/class/power_supply/mp2650-charger")
CHARGE_LIMIT_CONF = Path("/etc/bitra-charge-limit.conf")
RTC_OFFSET_PATH = Path("/var/lib/bitra/rtc-offset")
OLED_REGULATOR_NAMES = ("vreg_panel_vout", "vreg_l13a_3p0", "vreg_l14a_1p8", "vreg_l2c_1p15")

THERMAL_INTERESTING = {
    "cpu0-thermal": "CPU Silver",
    "cpu4-top-thermal": "CPU Gold",
    "cpu7-top-thermal": "CPU Prime",
    "gpu-top-thermal": "Adreno 650 GPU",
    "video-thermal": "Venus VPU",
    "wlan-thermal": "Wi-Fi 6",
    "pm8150-thermal": "PM8150",
    "pm8150b-thermal": "PM8150B",
    "bq28z610-0": "Battery 2S",
}


def _read_text(path: Path, default: str = "") -> str:
    try:
        return path.read_text(encoding="utf-8").strip()
    except OSError:
        return default


def _read_int(path: Path, default: int | None = None) -> int | None:
    raw = _read_text(path)
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        return default


def _run_quick(cmd: list[str], timeout: float = 2.0) -> str:
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, check=False)
        return res.stdout.strip()
    except Exception:
        return ""


class SystemMonitor:
    """Collects RMX3370 telemetry and keeps a rolling history ring for charts."""

    def __init__(
        self,
        history_size: int = 90,
        snapshot_min_interval: float = 1.0,
        slow_cmd_ttl: float = 8.0,
    ) -> None:
        self._lock = threading.Lock()
        self._last_net_ts = time.monotonic()
        self._last_net_io = psutil.net_io_counters(pernic=True)
        self._last_idle_ts = time.monotonic()
        self._last_idle_us = self._read_cpuidle_times()
        psutil.cpu_percent(interval=None, percpu=True)
        self.history: deque[dict[str, Any]] = deque(maxlen=history_size)
        self._oled_reg_paths: dict[str, Path] = self._discover_oled_regulators()
        self._snapshot_min_interval = max(0.0, snapshot_min_interval)
        self._cached_snapshot: dict[str, Any] | None = None
        self._cached_snapshot_ts: float = 0.0
        self._slow_cmd_ttl = max(0.0, slow_cmd_ttl)
        self._wifi_cache_ts: float = 0.0
        self._wifi_cache: tuple[str, int | None] = ("", None)
        self._systemd_cache_ts: float = 0.0
        self._systemd_cache: tuple[bool, bool, list[str]] = (False, False, [])

    def _discover_oled_regulators(self) -> dict[str, Path]:
        mapping: dict[str, Path] = {}
        reg_root = Path("/sys/class/regulator")
        if not reg_root.exists():
            return mapping
        for entry in reg_root.iterdir():
            name = _read_text(entry / "name")
            if name in OLED_REGULATOR_NAMES:
                mapping[name] = entry / "state"
        return mapping

    def _read_cpuidle_times(self) -> dict[int, int]:
        times: dict[int, int] = {}
        for cpu in range(8):
            val = _read_int(Path(f"/sys/devices/system/cpu/cpu{cpu}/cpuidle/state1/time"), 0)
            times[cpu] = val or 0
        return times

    def read_charge_limit_config(self) -> dict[str, Any]:
        cfg = {"ENABLED": 1, "LOW_PCT": 55, "HIGH_PCT": 75, "DRAIN_ABOVE_PCT": 80}
        if CHARGE_LIMIT_CONF.exists():
            for line in CHARGE_LIMIT_CONF.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, val = line.split("=", 1)
                key = key.strip()
                if key in cfg:
                    try:
                        cfg[key] = int(val.strip().strip('"').strip("'"))
                    except ValueError:
                        pass
        return cfg

    def _collect_cpu(self) -> dict[str, Any]:
        per_core = psutil.cpu_percent(interval=None, percpu=True)
        overall = round(sum(per_core) / max(len(per_core), 1), 1)

        now = time.monotonic()
        elapsed_us = max((now - self._last_idle_ts) * 1_000_000.0, 1.0)
        cur_idle = self._read_cpuidle_times()
        deep_idle_pct: dict[int, float] = {}
        for cpu, cur_val in cur_idle.items():
            prev_val = self._last_idle_us.get(cpu, cur_val)
            delta = max(cur_val - prev_val, 0)
            deep_idle_pct[cpu] = round(min(delta / elapsed_us * 100.0, 100.0), 1)
        self._last_idle_ts = now
        self._last_idle_us = cur_idle

        clusters = []
        for name, cores in [("Silver (0–3)", [0, 1, 2, 3]), ("Gold (4–6)", [4, 5, 6]), ("Prime (7)", [7])]:
            freq_khz = _read_int(Path(f"/sys/devices/system/cpu/cpu{cores[0]}/cpufreq/scaling_cur_freq"), 0) or 0
            max_khz = _read_int(Path(f"/sys/devices/system/cpu/cpu{cores[0]}/cpufreq/scaling_max_freq"), 0) or 0
            sleep_name = _read_text(Path(f"/sys/devices/system/cpu/cpu{cores[0]}/cpuidle/state1/name"), "none")
            cluster_load = round(sum(per_core[c] for c in cores if c < len(per_core)) / len(cores), 1)
            cluster_idle = round(sum(deep_idle_pct.get(c, 0.0) for c in cores) / len(cores), 1)
            clusters.append(
                {
                    "name": name,
                    "freq_mhz": round(freq_khz / 1000.0),
                    "max_mhz": round(max_khz / 1000.0),
                    "load_pct": cluster_load,
                    "deep_idle_pct": cluster_idle,
                    "sleep_state": sleep_name,
                }
            )

        load1, load5, load15 = os.getloadavg()
        return {
            "percent": overall,
            "per_core": per_core,
            "clusters": clusters,
            "load_avg": [round(load1, 2), round(load5, 2), round(load15, 2)],
        }

    def _collect_memory_disk(self) -> dict[str, Any]:
        vm = psutil.virtual_memory()
        sw = psutil.swap_memory()
        root_disk = shutil.disk_usage("/")
        return {
            "ram_total_mb": round(vm.total / (1024 * 1024)),
            "ram_used_mb": round((vm.total - vm.available) / (1024 * 1024)),
            "ram_percent": vm.percent,
            "swap_total_mb": round(sw.total / (1024 * 1024)),
            "swap_used_mb": round(sw.used / (1024 * 1024)),
            "swap_percent": sw.percent,
            "disk_total_gb": round(root_disk.total / (1024**3), 1),
            "disk_used_gb": round(root_disk.used / (1024**3), 1),
            "disk_percent": round(root_disk.used / max(root_disk.total, 1) * 100.0, 1),
        }

    def _collect_power(self) -> dict[str, Any]:
        soc = _read_int(BATTERY_PATH / "capacity")
        v_uv = _read_int(BATTERY_PATH / "voltage_now")
        i_ua = _read_int(BATTERY_PATH / "current_now")
        temp_dc = _read_int(BATTERY_PATH / "temp")
        cycles = _read_int(BATTERY_PATH / "cycle_count")
        charge_full = _read_int(BATTERY_PATH / "charge_full")
        charge_now = _read_int(BATTERY_PATH / "charge_now")

        voltage_v = round(v_uv / 1_000_000.0, 3) if v_uv is not None else None
        current_ma = round(i_ua / 1_000.0, 1) if i_ua is not None else None
        power_w = (
            round((voltage_v * current_ma) / 1000.0, 2)
            if voltage_v is not None and current_ma is not None
            else None
        )

        raw_behav = _read_text(CHARGER_PATH / "charge_behaviour")
        active_behav = "unknown"
        for tok in raw_behav.split():
            if tok.startswith("[") and tok.endswith("]"):
                active_behav = tok[1:-1]
                break

        vbus_uv = _read_int(CHARGER_PATH / "voltage_now")
        ibus_ua = _read_int(CHARGER_PATH / "current_now")

        return {
            "battery": {
                "soc_pct": soc,
                "status": _read_text(BATTERY_PATH / "status", "Unknown"),
                "voltage_v": voltage_v,
                "current_ma": current_ma,
                "power_w": power_w,
                "temp_c": round(temp_dc / 10.0, 1) if temp_dc is not None else None,
                "cycle_count": cycles,
                "charge_full_mah": round(charge_full / 1000.0) if charge_full is not None else None,
                "charge_now_mah": round(charge_now / 1000.0) if charge_now is not None else None,
            },
            "charger": {
                "online": _read_int(CHARGER_PATH / "online", 0) == 1,
                "status": _read_text(CHARGER_PATH / "status", "Unknown"),
                "charge_behaviour": active_behav,
                "vbus_v": round(vbus_uv / 1_000_000.0, 2) if vbus_uv is not None else None,
                "ibus_ma": round(ibus_ua / 1_000.0, 1) if ibus_ua is not None else None,
            },
            "anti_swelling": self.read_charge_limit_config(),
        }

    def _collect_thermals(self) -> list[dict[str, Any]]:
        zones = []
        root = Path("/sys/class/thermal")
        if not root.exists():
            return zones
        seen: set[str] = set()
        for zone in sorted(root.glob("thermal_zone*")):
            ztype = _read_text(zone / "type")
            if ztype in THERMAL_INTERESTING and ztype not in seen:
                temp_mc = _read_int(zone / "temp")
                if temp_mc is not None:
                    seen.add(ztype)
                    zones.append(
                        {
                            "id": ztype,
                            "label": THERMAL_INTERESTING[ztype],
                            "temp_c": round(temp_mc / 1000.0, 1),
                        }
                    )
        return zones

    def _read_wifi_info(self, now: float) -> tuple[str, int | None]:
        if self._wifi_cache_ts > 0.0 and (now - self._wifi_cache_ts) < self._slow_cmd_ttl:
            return self._wifi_cache
        wifi_ssid = ""
        wifi_signal: int | None = None
        wifi_line = _run_quick(["nmcli", "-t", "-f", "ACTIVE,SSID,SIGNAL", "dev", "wifi"])
        for line in wifi_line.splitlines():
            if line.startswith("yes:"):
                parts = line.split(":")
                wifi_ssid = parts[1] if len(parts) > 1 else ""
                try:
                    wifi_signal = int(parts[2]) if len(parts) > 2 and parts[2] else None
                except ValueError:
                    wifi_signal = None
                break
        self._wifi_cache = (wifi_ssid, wifi_signal)
        self._wifi_cache_ts = now
        return self._wifi_cache

    def _read_systemd_status(self, now: float) -> tuple[bool, bool, list[str]]:
        if self._systemd_cache_ts > 0.0 and (now - self._systemd_cache_ts) < self._slow_cmd_ttl:
            return self._systemd_cache
        phosh_active = _run_quick(["systemctl", "is-active", "phosh.service"]) == "active"
        iio_active = _run_quick(["systemctl", "is-active", "iio-sensor-proxy.service"]) == "active"
        failed_out = _run_quick(["systemctl", "--failed", "--no-legend", "--no-pager"])
        failed_units = [line.split()[0] for line in failed_out.splitlines() if line.strip()]
        self._systemd_cache = (phosh_active, iio_active, failed_units)
        self._systemd_cache_ts = now
        return self._systemd_cache

    def _collect_network(self) -> list[dict[str, Any]]:
        now = time.monotonic()
        dt = max(now - self._last_net_ts, 0.2)
        cur_io = psutil.net_io_counters(pernic=True)
        addrs = psutil.net_if_addrs()
        stats = psutil.net_if_stats()

        wifi_ssid, wifi_signal = self._read_wifi_info(now)

        interfaces = []
        for iface in ("wlp1s0", "usb0", "rmnet_data0"):
            if iface not in stats:
                continue
            st = stats[iface]
            ipv4 = next((a.address for a in addrs.get(iface, []) if a.family == socket.AF_INET), "")
            prev = self._last_net_io.get(iface)
            curr = cur_io.get(iface)
            rx_kbps = 0.0
            tx_kbps = 0.0
            if prev and curr:
                rx_kbps = round(max(curr.bytes_recv - prev.bytes_recv, 0) / dt / 1024.0, 1)
                tx_kbps = round(max(curr.bytes_sent - prev.bytes_sent, 0) / dt / 1024.0, 1)
            entry: dict[str, Any] = {
                "name": iface,
                "up": st.isup,
                "ipv4": ipv4,
                "rx_kbps": rx_kbps,
                "tx_kbps": tx_kbps,
                "rx_mb": round((curr.bytes_recv if curr else 0) / (1024 * 1024), 1),
                "tx_mb": round((curr.bytes_sent if curr else 0) / (1024 * 1024), 1),
            }
            if iface == "wlp1s0":
                entry["ssid"] = wifi_ssid
                entry["signal_pct"] = wifi_signal
            interfaces.append(entry)

        self._last_net_ts = now
        self._last_net_io = cur_io
        return interfaces

    def _collect_hardware_status(self) -> dict[str, Any]:
        oled_rails = {name: _read_text(path, "unknown") for name, path in self._oled_reg_paths.items()}
        oled_powered = any(state == "enabled" for state in oled_rails.values())
        phosh_active, iio_active, failed_units = self._read_systemd_status(time.monotonic())
        venus_ready = Path("/dev/video0").exists() and Path("/dev/video1").exists()
        haptics_ready = any(
            "aw8697" in _read_text(p / "name").lower()
            for p in Path("/sys/class/input").glob("event*/device")
        )
        rtc_offset = _read_text(RTC_OFFSET_PATH)

        return {
            "oled": {
                "powered": oled_powered,
                "phosh_active": phosh_active,
                "rails": oled_rails,
            },
            "venus_vpu_ready": venus_ready,
            "haptics_ready": haptics_ready,
            "sensors_active": iio_active,
            "rtc_offset_saved": bool(rtc_offset),
            "systemd_failed_count": len(failed_units),
            "systemd_failed_units": failed_units,
        }

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            now = time.monotonic()
            if (
                self._cached_snapshot is not None
                and (now - self._cached_snapshot_ts) < self._snapshot_min_interval
            ):
                return self._cached_snapshot

            cpu = self._collect_cpu()
            mem_disk = self._collect_memory_disk()
            power = self._collect_power()
            thermals = self._collect_thermals()
            network = self._collect_network()
            hw = self._collect_hardware_status()

            uptime_sec = int(time.time() - psutil.boot_time())
            max_temp = max((z["temp_c"] for z in thermals), default=0.0)
            total_rx = round(sum(n["rx_kbps"] for n in network), 1)
            total_tx = round(sum(n["tx_kbps"] for n in network), 1)

            point = {
                "ts": int(time.time()),
                "cpu": cpu["percent"],
                "ram": mem_disk["ram_percent"],
                "temp": max_temp,
                "soc": power["battery"]["soc_pct"],
                "rx_kbps": total_rx,
                "tx_kbps": total_tx,
            }
            self.history.append(point)

            snap = {
                "timestamp": point["ts"],
                "hostname": socket.gethostname(),
                "kernel": platform.release(),
                "uptime_seconds": uptime_sec,
                "cpu": cpu,
                "memory_disk": mem_disk,
                "power": power,
                "thermals": thermals,
                "network": network,
                "hardware": hw,
                "history": list(self.history),
            }
            self._cached_snapshot = snap
            self._cached_snapshot_ts = time.monotonic()
            return snap
