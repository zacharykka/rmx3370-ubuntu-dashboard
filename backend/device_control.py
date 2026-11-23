"""RMX3370 hardware controls: anti-swelling charger, OLED/Phosh, haptics, sensors, power."""

from __future__ import annotations

import fcntl
import os
import struct
import subprocess
import threading
import time
from pathlib import Path
from typing import Any

CHARGER_BEHAVIOUR_PATH = Path("/sys/class/power_supply/mp2650-charger/charge_behaviour")
CHARGE_LIMIT_CONF = Path("/etc/bitra-charge-limit.conf")

# Linux input force-feedback ioctl constants (arm64)
EVIOCSFF = 0x40304580
EVIOCRMFF = 0x40044581
FF_RUMBLE = 0x50
EV_FF = 0x15


def set_charge_behaviour(mode: str) -> dict[str, Any]:
    if mode not in ("auto", "inhibit-charge", "force-discharge"):
        raise ValueError("Invalid charge_behaviour mode")
    CHARGER_BEHAVIOUR_PATH.write_text(mode + "\n", encoding="utf-8")
    return {"ok": True, "charge_behaviour": mode}


def update_charge_limit_config(
    enabled: bool, low_pct: int, high_pct: int, drain_above_pct: int
) -> dict[str, Any]:
    if not (25 <= low_pct <= 85):
        raise ValueError("LOW_PCT must be between 25 and 85")
    if not (low_pct < high_pct <= 95):
        raise ValueError("HIGH_PCT must be greater than LOW_PCT and <= 95")
    if not (high_pct <= drain_above_pct <= 100):
        raise ValueError("DRAIN_ABOVE_PCT must be >= HIGH_PCT and <= 100")

    content = (
        "# 24/7 headless server battery anti-swelling thresholds (%)\n"
        "# Managed by rmx3370-ubuntu-dashboard\n"
        f"ENABLED={1 if enabled else 0}\n"
        f"LOW_PCT={low_pct}\n"
        f"HIGH_PCT={high_pct}\n"
        f"DRAIN_ABOVE_PCT={drain_above_pct}\n"
    )
    CHARGE_LIMIT_CONF.write_text(content, encoding="utf-8")
    subprocess.run(["/usr/sbin/bitra-charge-limit.sh"], timeout=10.0, check=False)
    return {
        "ok": True,
        "ENABLED": 1 if enabled else 0,
        "LOW_PCT": low_pct,
        "HIGH_PCT": high_pct,
        "DRAIN_ABOVE_PCT": drain_above_pct,
    }


def control_desktop(action: str) -> dict[str, Any]:
    if action not in ("start", "stop", "status"):
        raise ValueError("action must be start, stop, or status")
    res = subprocess.run(
        ["/usr/sbin/bitra-desktop", action],
        capture_output=True,
        text=True,
        timeout=25.0,
        check=False,
    )
    return {
        "ok": res.returncode == 0,
        "action": action,
        "output": (res.stdout + "\n" + res.stderr).strip(),
    }


def trigger_haptics_buzz(duration_ms: int = 180, strength: int = 50000) -> dict[str, Any]:
    """Trigger a brief rumble pulse on the Awinic AW8697 linear haptics motor."""
    duration_ms = max(40, min(1000, duration_ms))
    strength = max(8000, min(65535, strength))
    evdev_path: str | None = None
    for event_dir in sorted(Path("/sys/class/input").glob("event*")):
        name_file = event_dir / "device" / "name"
        if name_file.exists() and "aw8697" in name_file.read_text(encoding="utf-8", errors="ignore").lower():
            evdev_path = f"/dev/input/{event_dir.name}"
            break
    if not evdev_path:
        raise RuntimeError("AW8697 haptics input device not found")

    fd = os.open(evdev_path, os.O_RDWR)
    try:
        # struct ff_effect (48 bytes on arm64):
        # u16 type, s16 id, u16 direction, trigger(2*u16), replay(u16 len, u16 delay), union(u16 strong, u16 weak + pad)
        buf = bytearray(48)
        struct.pack_into("<HhHHHHHH", buf, 0, FF_RUMBLE, -1, 0, 0, 0, duration_ms, 0, strength)
        struct.pack_into("<H", buf, 16, strength)
        fcntl.ioctl(fd, EVIOCSFF, buf, True)
        effect_id, = struct.unpack_from("<h", buf, 2)
        # struct input_event on 64-bit Linux: 8s tv_sec, 8s tv_usec, u16 type, u16 code, s32 value
        play_ev = struct.pack("<qqHHi", 0, 0, EV_FF, effect_id, 1)
        os.write(fd, play_ev)
        time.sleep(duration_ms / 1000.0 + 0.05)
        fcntl.ioctl(fd, EVIOCRMFF, effect_id)
    finally:
        os.close(fd)
    return {"ok": True, "device": evdev_path, "duration_ms": duration_ms}


def read_sensors_snapshot() -> dict[str, Any]:
    """Read a live snapshot from Qualcomm SLPI sensors via ssccli (non-blocking)."""
    sensors: dict[str, Any] = {}
    for name in ("accelerometer", "magnetometer", "light", "proximity"):
        try:
            res = subprocess.run(
                ["ssccli", "--sensor", name, "--timeout", "1"],
                capture_output=True,
                text=True,
                timeout=3.0,
                check=False,
            )
            lines = [ln.strip() for ln in (res.stdout + "\n" + res.stderr).splitlines() if ln.strip()]
            sensors[name] = lines[-1] if lines else "no reading"
        except Exception as exc:
            sensors[name] = f"error: {exc}"
    return {"sensors": sensors}


def schedule_power_action(action: str) -> dict[str, Any]:
    if action not in ("reboot", "bootloader", "poweroff"):
        raise ValueError("action must be reboot, bootloader, or poweroff")

    def _run_delayed() -> None:
        time.sleep(1.2)
        if action == "bootloader":
            subprocess.run(["reboot", "bootloader"], check=False)
        elif action == "poweroff":
            subprocess.run(["systemctl", "poweroff"], check=False)
        else:
            subprocess.run(["systemctl", "reboot"], check=False)

    threading.Thread(target=_run_delayed, daemon=True).start()
    return {"ok": True, "scheduled": action}
