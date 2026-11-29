"""Dual-SIM cellular telemetry, concurrent AT+PDU SMS engine (Slot 1 & Slot 2), and bitra-wwan control."""

from __future__ import annotations

import hashlib
import logging
import os
import re
import select
import subprocess
import termios
import threading
import time
from pathlib import Path
from typing import Any, Callable

from .db import DashboardDB
from .qmi_client import (
    NODE_MPSS,
    ensure_mhi0_qrtr,
    power_cycle_sim_slot,
    query_nas_slot_status,
    read_slot_msisdn,
    read_slot_msisdn_ex,
)
from .sms_pdu import DecodedSMS, MultipartAssembler, decode_sms_deliver_pdu, encode_sms_submit_pdus

logger = logging.getLogger("rmx3370.modem")

WWAN_CONF = Path("/etc/default/bitra-wwan")
SDX55_CONF = Path("/etc/default/bitra-sdx55")
AT_DEVICE = "/dev/wwan0at0"

ACT_LABELS = {
    0: "2G GSM",
    1: "2G GSM Compact",
    2: "3G UTRAN",
    3: "2G EGPRS",
    4: "3G HSDPA",
    5: "3G HSUPA",
    6: "3G HSPA",
    7: "4G LTE",
    10: "5G NR",
    11: "5G NR",
    12: "5G NR",
    13: "5G NR",
}

REG_STATUS_MAP = {
    0: "not-registered",
    1: "registered",
    2: "searching",
    3: "registration-denied",
    4: "unknown",
    5: "roaming",
}


def _run(cmd: list[str], timeout: float = 10.0) -> subprocess.CompletedProcess[str]:
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, check=False)


def parse_slot_status_output(text: str) -> list[dict[str, Any]]:
    """Parse `qmicli -d qrtr://3 --uim-get-slot-status` into structured slot dicts."""
    slots: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    for raw_line in text.splitlines():
        line = raw_line.strip()
        m = re.match(r"Physical slot (\d+):", line)
        if m:
            if current:
                slots.append(current)
            current = {
                "slot": int(m.group(1)),
                "card_status": "absent",
                "slot_status": "inactive",
                "logical_slot": None,
                "iccid": "",
                "protocol": "",
                "is_euicc": False,
                "eid": "",
            }
            continue
        if current is None or ":" not in line:
            continue
        key, val = [x.strip() for x in line.split(":", 1)]
        kl = key.lower()
        if kl == "card status":
            current["card_status"] = val
        elif kl == "slot status":
            current["slot_status"] = val
        elif kl == "logical slot":
            try:
                current["logical_slot"] = int(val)
            except ValueError:
                pass
        elif kl == "iccid":
            current["iccid"] = val
        elif kl == "protocol":
            current["protocol"] = val
        elif kl == "is euicc":
            current["is_euicc"] = val.lower() == "yes"
        elif kl == "eid":
            current["eid"] = val
    if current:
        slots.append(current)
    return slots


class AtDualSimClient:
    """Thread-safe Qualcomm SDX55M AT channel supporting Slot 1 & Slot 2 via AT$QCSIMAPP."""

    def __init__(self, device: str = AT_DEVICE) -> None:
        self.device = device
        self._lock = threading.RLock()
        self._fd: int | None = None
        self._current_slot: int | None = None

    def close(self) -> None:
        with self._lock:
            if self._fd is not None:
                try:
                    os.close(self._fd)
                except OSError:
                    pass
                self._fd = None
                self._current_slot = None

    def _ensure_open(self) -> int:
        if self._fd is not None:
            return self._fd
        if not os.path.exists(self.device):
            raise FileNotFoundError(f"AT device {self.device} not found")
        fd = os.open(self.device, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
        try:
            attrs = termios.tcgetattr(fd)
            attrs[0] = 0
            attrs[1] = 0
            attrs[2] = (attrs[2] & ~termios.CSIZE) | termios.CS8 | termios.CREAD | termios.CLOCAL
            attrs[3] = 0
            termios.tcsetattr(fd, termios.TCSANOW, attrs)
        except Exception:
            pass
        self._fd = fd
        self._current_slot = None
        try:
            self._cmd_unlocked("ATE0", timeout=1.5)
            self._cmd_unlocked("AT+CMEE=1", timeout=1.5)
            self._cmd_unlocked('AT+CSCS="IRA"', timeout=1.5)
            self._cmd_unlocked("AT+CMGF=0", timeout=1.5)
        except Exception as exc:
            logger.debug("AT init command warning: %s", exc)
        return fd

    def _drain_unlocked(self, fd: int) -> bytes:
        drained = bytearray()
        while select.select([fd], [], [], 0.02)[0]:
            try:
                chunk = os.read(fd, 4096)
                if not chunk:
                    break
                drained.extend(chunk)
            except BlockingIOError:
                break
        return bytes(drained)

    def _cmd_unlocked(self, command: str, timeout: float = 2.5) -> str:
        fd = self._ensure_open()
        try:
            self._drain_unlocked(fd)
            os.write(fd, (command + "\r").encode("ascii"))
            buf = bytearray()
            deadline = time.monotonic() + timeout
            while time.monotonic() < deadline:
                wait = min(0.15, max(0.01, deadline - time.monotonic()))
                ready, _, _ = select.select([fd], [], [], wait)
                if not ready:
                    continue
                try:
                    chunk = os.read(fd, 4096)
                except BlockingIOError:
                    continue
                if not chunk:
                    continue
                buf.extend(chunk)
                if (
                    b"\r\nOK\r\n" in buf
                    or buf.startswith(b"OK\r\n")
                    or buf.endswith(b"\nOK\r\n")
                    or b"\r\nERROR\r\n" in buf
                    or buf.startswith(b"ERROR\r\n")
                    or b"+CMS ERROR:" in buf
                    or b"+CME ERROR:" in buf
                ):
                    break
            return buf.decode("latin1", errors="replace").strip()
        except OSError:
            self.close()
            raise

    def select_slot_unlocked(self, slot: int) -> None:
        if slot not in (1, 2):
            raise ValueError("slot must be 1 or 2")
        sub_idx = slot - 1
        out = self._cmd_unlocked(f"AT$QCSIMAPP={sub_idx}", timeout=2.0)
        if "OK" not in out:
            raise RuntimeError(f"AT$QCSIMAPP={sub_idx} failed: {out}")
        self._current_slot = slot

    def select_slot(self, slot: int) -> None:
        with self._lock:
            self.select_slot_unlocked(slot)

    def poll_unsolicited(self, wait_seconds: float = 0.5) -> bool:
        """Wait briefly on the AT port; returns True if a +CMTI incoming-SMS URC arrived."""
        with self._lock:
            try:
                fd = self._ensure_open()
            except Exception:
                return False
            ready, _, _ = select.select([fd], [], [], wait_seconds)
            if not ready:
                return False
            try:
                chunk = os.read(fd, 4096)
            except OSError:
                self.close()
                return False
            return b"+CMTI:" in chunk

    def query_slot_network(self, slot: int) -> dict[str, Any]:
        """Query registration, operator, RAT, and signal strength for a SIM slot in one AT round-trip."""
        with self._lock:
            self.select_slot_unlocked(slot)
            combined = self._cmd_unlocked("AT+CREG?;+CEREG?;+COPS?;+CSQ", timeout=2.0)
            if "OK" in combined and "+CREG:" in combined:
                creg_out = cereg_out = cops_out = csq_out = combined
            else:
                creg_out = self._cmd_unlocked("AT+CREG?", timeout=1.2)
                cereg_out = self._cmd_unlocked("AT+CEREG?", timeout=1.2)
                cops_out = self._cmd_unlocked("AT+COPS?", timeout=1.5)
                csq_out = self._cmd_unlocked("AT+CSQ", timeout=1.2)

        cs_stat = 4
        m_creg = re.search(r"\+CREG:\s*\d+,(\d+)", creg_out)
        if m_creg:
            cs_stat = int(m_creg.group(1))

        ps_stat = 4
        m_cereg = re.search(r"\+CEREG:\s*\d+,(\d+)", cereg_out)
        if m_cereg:
            ps_stat = int(m_cereg.group(1))

        # Prefer registered/roaming status if either CS (2G/3G) or EPS (4G/5G) is attached
        if ps_stat in (1, 5):
            reg_state = REG_STATUS_MAP[ps_stat]
        elif cs_stat in (1, 5):
            reg_state = REG_STATUS_MAP[cs_stat]
        else:
            reg_state = REG_STATUS_MAP.get(cs_stat, "unknown")

        operator = ""
        rat = ""
        m_cops = re.search(r'\+COPS:\s*\d+,\d+,"([^"]*)"(?:,(\d+))?', cops_out)
        if m_cops:
            operator = m_cops.group(1).strip()
            if m_cops.group(2) is not None:
                rat = ACT_LABELS.get(int(m_cops.group(2)), f"AcT {m_cops.group(2)}")

        signal_dbm: int | None = None
        m_csq = re.search(r"\+CSQ:\s*(\d+),(\d+)", csq_out)
        if m_csq:
            rssi = int(m_csq.group(1))
            if 0 <= rssi <= 31:
                signal_dbm = -113 + 2 * rssi

        return {
            "registration": reg_state,
            "cs_attached": cs_stat in (1, 5),
            "ps_attached": ps_stat in (1, 5),
            "operator": operator,
            "rat": rat,
            "rsrp_dbm": signal_dbm,
            "rsrq_db": None,
            "snr_db": None,
        }

    def query_current_slot_msisdn_unlocked(self) -> str:
        """Query subscriber number on the already-selected AT SIM slot via AT+CNUM."""
        out = self._cmd_unlocked("AT+CNUM", timeout=1.5)
        m = re.search(r'\+CNUM:\s*(?:"[^"]*")?\s*,\s*"([^"]+)"(?:\s*,\s*(\d+))?', out)
        if not m:
            return ""
        number = m.group(1).strip()
        if not number:
            return ""
        num_type = int(m.group(2)) if m.group(2) else 0
        if num_type == 145 and not number.startswith("+"):
            return f"+{number}"
        return number

    def list_slot_pdus(self, slot: int) -> tuple[list[tuple[int, int, bytes]], int, int]:
        """Return ([(mem_index, stat, pdu_bytes), ...], used, total) from MT storage on slot."""
        with self._lock:
            self.select_slot_unlocked(slot)
            self._cmd_unlocked("AT+CMGF=0", timeout=1.5)
            cpms_out = self._cmd_unlocked('AT+CPMS="MT","MT","MT"', timeout=2.0)
            used, total = 0, 0
            m_cpms = re.search(r"\+CPMS:\s*(\d+),(\d+)", cpms_out)
            if m_cpms:
                used = int(m_cpms.group(1))
                total = int(m_cpms.group(2))
            if used == 0 and m_cpms:
                return [], used, total
            cmgl_out = self._cmd_unlocked("AT+CMGL=4", timeout=4.0)

        entries: list[tuple[int, int, bytes]] = []
        lines = [ln.strip() for ln in cmgl_out.splitlines() if ln.strip()]
        i = 0
        while i < len(lines):
            m = re.match(r"\+CMGL:\s*(\d+),(\d+),", lines[i])
            if m and i + 1 < len(lines):
                mem_idx = int(m.group(1))
                stat = int(m.group(2))
                pdu_hex = lines[i + 1]
                if re.fullmatch(r"[0-9A-Fa-f]+", pdu_hex) and len(pdu_hex) % 2 == 0:
                    entries.append((mem_idx, stat, bytes.fromhex(pdu_hex)))
                i += 2
            else:
                i += 1
        return entries, used, total

    def delete_slot_sms(self, slot: int, mem_index: int) -> bool:
        with self._lock:
            self.select_slot_unlocked(slot)
            self._cmd_unlocked('AT+CPMS="MT","MT","MT"', timeout=1.5)
            out = self._cmd_unlocked(f"AT+CMGD={mem_index}", timeout=2.5)
            return "OK" in out

    def send_pdus(self, slot: int, pdus: list[bytes]) -> None:
        """Send one or more 3GPP SMS-SUBMIT PDUs on the exact SIM slot via AT+CMGS."""
        with self._lock:
            self.select_slot_unlocked(slot)
            self._cmd_unlocked("AT+CMGF=0", timeout=1.5)
            fd = self._ensure_open()

            for pdu in pdus:
                smsc_prefix_len = 1 + pdu[0]
                tpdu_len = len(pdu) - smsc_prefix_len
                if tpdu_len <= 0:
                    raise ValueError("Encoded SMS PDU has invalid TPDU length")

                self._drain_unlocked(fd)
                os.write(fd, f"AT+CMGS={tpdu_len}\r".encode("ascii"))

                # Wait for '>' prompt
                prompt_buf = bytearray()
                prompt_deadline = time.monotonic() + 5.0
                got_prompt = False
                while time.monotonic() < prompt_deadline:
                    ready, _, _ = select.select([fd], [], [], 0.1)
                    if not ready:
                        continue
                    chunk = os.read(fd, 1024)
                    prompt_buf.extend(chunk)
                    if b">" in prompt_buf:
                        got_prompt = True
                        break
                    if b"ERROR" in prompt_buf:
                        raise RuntimeError(
                            f"AT+CMGS prompt rejected: {prompt_buf.decode('latin1', 'replace').strip()}"
                        )
                if not got_prompt:
                    os.write(fd, b"\x1b")  # ESC to abort
                    raise TimeoutError("Timed out waiting for AT+CMGS '>' prompt")

                os.write(fd, pdu.hex().upper().encode("ascii") + b"\x1a")

                resp_buf = bytearray()
                send_deadline = time.monotonic() + 30.0
                while time.monotonic() < send_deadline:
                    ready, _, _ = select.select([fd], [], [], 0.2)
                    if not ready:
                        continue
                    chunk = os.read(fd, 4096)
                    resp_buf.extend(chunk)
                    if b"\r\nOK\r\n" in resp_buf:
                        break
                    if b"\r\nERROR\r\n" in resp_buf or b"+CMS ERROR:" in resp_buf:
                        detail = resp_buf.decode("latin1", errors="replace").strip()
                        raise RuntimeError(f"AT+CMGS failed on SIM {slot}: {detail}")
                else:
                    raise TimeoutError(f"Timed out waiting for SMS send confirmation on SIM {slot}")


class ModemController:
    """Manages Dual-SIM status, concurrent Dual-SIM AT+PDU SMS (Slot 1 & 2), and 5G WWAN."""

    def __init__(
        self,
        db: DashboardDB,
        on_new_sms: Callable[[dict[str, Any]], None] | None = None,
        node: int = NODE_MPSS,
        poll_seconds: int = 5,
    ) -> None:
        self.db = db
        self.on_new_sms = on_new_sms
        self.node = node
        self.poll_seconds = max(2, poll_seconds)
        self._stop_event = threading.Event()
        self._sync_lock = threading.Lock()
        self._status_cache_lock = threading.Lock()
        self._status_cache: dict[str, Any] | None = None
        self._status_cache_ts: float = 0.0
        self._status_cache_gen: int = 0
        self._status_cache_ttl: float = 20.0
        self._assembler = MultipartAssembler(ttl_seconds=90.0)
        self._at = AtDualSimClient(AT_DEVICE)
        self._thread: threading.Thread | None = None

    def invalidate_status_cache(self) -> None:
        with self._status_cache_lock:
            self._status_cache = None
            self._status_cache_ts = 0.0
            self._status_cache_gen += 1

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(
            target=self._background_loop, name="dual-sim-sms-listener", daemon=True
        )
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        if self._thread:
            self._thread.join(timeout=3.0)
        self._at.close()

    # --- Dual-SIM Status & WWAN ---

    def read_wwan_config(self) -> dict[str, Any]:
        cfg = {"WWAN_AUTOSTART": "0", "WWAN_SLOT": "1", "WWAN_APN": "", "WWAN_METRIC": "700"}
        if WWAN_CONF.exists():
            for line in WWAN_CONF.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                if k.strip() in cfg:
                    cfg[k.strip()] = v.strip().strip('"').strip("'")
        return {
            "autostart": cfg["WWAN_AUTOSTART"] == "1",
            "slot": int(cfg["WWAN_SLOT"]) if cfg["WWAN_SLOT"] in ("1", "2") else 1,
            "apn": cfg["WWAN_APN"],
            "metric": int(cfg["WWAN_METRIC"]) if cfg["WWAN_METRIC"].isdigit() else 700,
        }

    def write_wwan_config(self, autostart: bool, slot: int, apn: str, metric: int) -> dict[str, Any]:
        if slot not in (1, 2):
            raise ValueError("WWAN slot must be 1 or 2")
        if not (10 <= metric <= 10000):
            raise ValueError("Metric must be between 10 and 10000")
        clean_apn = re.sub(r'["\'\n\r;`$]', "", apn.strip())
        content = (
            "# Managed by rmx3370-ubuntu-dashboard\n"
            f'WWAN_AUTOSTART={"1" if autostart else "0"}\n'
            f"WWAN_SLOT={slot}\n"
            f'WWAN_APN="{clean_apn}"\n'
            f"WWAN_METRIC={metric}\n"
        )
        WWAN_CONF.write_text(content, encoding="utf-8")
        self.invalidate_status_cache()
        return self.read_wwan_config()

    def wwan_action(self, action: str) -> dict[str, Any]:
        if action not in ("up", "down", "status"):
            raise ValueError("action must be up, down, or status")
        res = _run(["/usr/sbin/bitra-wwan", action], timeout=30.0)
        self.invalidate_status_cache()
        return {
            "ok": res.returncode == 0,
            "action": action,
            "output": (res.stdout + "\n" + res.stderr).strip(),
        }

    def read_at_sim_slot(self) -> int:
        if SDX55_CONF.exists():
            for line in SDX55_CONF.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if line.startswith("SIM_SLOT="):
                    val = line.split("=", 1)[1].strip().strip('"').strip("'")
                    if val in ("1", "2"):
                        return int(val)
        return 1

    def switch_at_sim_slot(self, slot: int) -> dict[str, Any]:
        """Persist default SIM_SLOT in /etc/default/bitra-sdx55 and select it on AT channel."""
        if slot not in (1, 2):
            raise ValueError("slot must be 1 or 2")
        SDX55_CONF.write_text(
            "# Managed by rmx3370-ubuntu-dashboard\n" f'SIM_SLOT="{slot}"\n',
            encoding="utf-8",
        )
        try:
            self._at.select_slot(slot)
        except Exception as exc:
            logger.warning("AT slot select warning: %s", exc)
        self.invalidate_status_cache()
        return {"ok": True, "active_at_slot": slot}

    @staticmethod
    def _normalize_iccid(iccid: str) -> str:
        return iccid.strip().upper().rstrip("F")

    def _read_slot_entry(self, slot: int) -> dict[str, Any] | None:
        ensure_mhi0_qrtr(self.node)
        res = _run(["qmicli", "-d", f"qrtr://{self.node}", "--uim-get-slot-status"], timeout=8.0)
        if res.returncode != 0:
            return None
        for entry in parse_slot_status_output(res.stdout):
            if entry["slot"] == slot:
                return entry
        return None

    def get_slot_identity(self, slot: int) -> tuple[str, str]:
        """Return current (iccid, msisdn) for a slot, preferring the live cache when fresh."""
        with self._status_cache_lock:
            cached = self._status_cache
        if cached:
            for entry in cached.get("slots", []):
                if entry.get("slot") == slot:
                    return str(entry.get("iccid") or ""), str(entry.get("msisdn") or "")

        entry = self._read_slot_entry(slot)
        if not entry or entry.get("card_status") != "present":
            return "", ""
        logical_slot = entry.get("logical_slot") or slot
        return str(entry.get("iccid") or ""), read_slot_msisdn(logical_slot, node=self.node)

    @staticmethod
    def _extract_slot_usim_aid(card_status_text: str, slot: int) -> str:
        """Extract the first USIM (or SIM) Application ID under `Slot [N]:` from qmicli --uim-get-card-status."""
        marker = f"Slot [{slot}]:"
        idx = card_status_text.find(marker)
        if idx == -1:
            return ""
        next_idx = card_status_text.find(f"Slot [{slot + 1}]:", idx)
        block = card_status_text[idx:next_idx] if next_idx != -1 else card_status_text[idx:]

        fallback_aid = ""
        current_app_type = ""
        lines = block.splitlines()
        for i, line in enumerate(lines):
            stripped = line.strip()
            if stripped.startswith("Application type:"):
                current_app_type = stripped.lower()
            elif stripped.startswith("Application ID:") and i + 1 < len(lines):
                aid = lines[i + 1].strip()
                if aid and ":" in aid:
                    if "'usim" in current_app_type or "'sim" in current_app_type:
                        return aid
                    if not fallback_aid:
                        fallback_aid = aid
        return fallback_aid

    def ensure_dms_online(self) -> bool:
        """Ensure SDX55M DMS operating mode is 'online' (not stuck in shutting-down / low-power).

        After a cold boot or QMI UIM slot power-cycle, SDX55M can enter 'shutting-down' or
        'low-power', leaving all SIM slots stuck in 'not-registered' until DMS is set online.
        """
        ensure_mhi0_qrtr(self.node)
        chk = _run(["qmicli", "-d", f"qrtr://{self.node}", "--dms-get-operating-mode"], timeout=6.0)
        if chk.returncode == 0 and "Mode: 'online'" in chk.stdout:
            return True

        mode_match = re.search(r"Mode:\s*'([^']+)'", chk.stdout or "")
        cur_mode = mode_match.group(1) if mode_match else "unknown"
        logger.info("SDX55M DMS mode is '%s'; setting operating mode to online", cur_mode)
        res = _run(
            ["qmicli", "-d", f"qrtr://{self.node}", "--dms-set-operating-mode=online"],
            timeout=8.0,
        )
        if res.returncode == 0:
            return True

        # Fallback: cycle low-power -> online if direct transition failed
        _run(
            ["qmicli", "-d", f"qrtr://{self.node}", "--dms-set-operating-mode=low-power"],
            timeout=6.0,
        )
        time.sleep(1.5)
        res2 = _run(
            ["qmicli", "-d", f"qrtr://{self.node}", "--dms-set-operating-mode=online"],
            timeout=8.0,
        )
        if res2.returncode != 0:
            logger.warning(
                "Failed to set SDX55M DMS online: %s",
                (res2.stdout + " " + res2.stderr).strip(),
            )
            return False
        return True

    def ensure_slot_uim_provisioned(self, slot: int, wait_seconds: float = 4.0) -> bool:
        """Activate Primary/Secondary GW provisioning session on SDX55M after a SIM/eSIM swap.

        Qualcomm SDX55M does not automatically re-bind Primary/Secondary GW provisioning
        sessions when an eSIM profile is switched or a slot is power-cycled, leaving the
        new USIM app in `detected` state (no signal, no SMS, and QMI GW read failures).
        """
        if slot not in (1, 2):
            return False
        ensure_mhi0_qrtr(self.node)
        sess_label = "Primary GW:" if slot == 1 else "Secondary GW:"
        sess_type = "primary-gw-provisioning" if slot == 1 else "secondary-gw-provisioning"

        deadline = time.monotonic() + max(0.5, wait_seconds)
        while True:
            res = _run(["qmicli", "-d", f"qrtr://{self.node}", "--uim-get-card-status"], timeout=6.0)
            if res.returncode == 0:
                txt = res.stdout
                session_missing = (
                    f"{sess_label}   session doesn't exist" in txt
                    or f"{sess_label} session doesn't exist" in txt
                )
                if not session_missing:
                    self.ensure_dms_online()
                    return True
                aid = self._extract_slot_usim_aid(txt, slot)
                if aid:
                    logger.info(
                        "Activating %s on Slot %d (AID %s...)", sess_type, slot, aid[:14]
                    )
                    act = _run(
                        [
                            "qmicli",
                            "-d",
                            f"qrtr://{self.node}",
                            f"--uim-change-provisioning-session=slot={slot},activate=yes,session-type={sess_type},aid={aid}",
                        ],
                        timeout=8.0,
                    )
                    if act.returncode == 0:
                        time.sleep(1.5)
                        self.ensure_dms_online()
                        return True
                    logger.warning(
                        "Failed to activate %s on Slot %d: %s",
                        sess_type,
                        slot,
                        (act.stdout + " " + act.stderr).strip(),
                    )
            if time.monotonic() >= deadline:
                return False
            time.sleep(0.5)

    def _slot_change_settled(
        self,
        slot: int,
        expected_iccid: str,
        disabled_iccid: str,
        prev_iccid: str,
        prev_msisdn: str,
    ) -> tuple[bool, dict[str, Any] | None, str]:
        entry = self._read_slot_entry(slot)
        if not entry:
            return False, None, ""
        card_present = entry.get("card_status") == "present" and entry.get("slot_status") != "inactive"
        cur_iccid = self._normalize_iccid(str(entry.get("iccid") or ""))
        logical_slot = entry.get("logical_slot") or slot

        if expected_iccid:
            target = self._normalize_iccid(expected_iccid)
            if not card_present or cur_iccid != target:
                return False, entry, ""
            session_ready, cur_msisdn = read_slot_msisdn_ex(logical_slot, node=self.node)
            if not session_ready:
                return False, entry, cur_msisdn
            # If we switched to a different ICCID and the old profile had a number,
            # ensure Qualcomm MMGSDI is no longer serving the previous profile's cached MSISDN.
            if prev_msisdn and self._normalize_iccid(prev_iccid) != target and cur_msisdn == prev_msisdn:
                return False, entry, cur_msisdn
            return True, entry, cur_msisdn

        if disabled_iccid:
            disabled = self._normalize_iccid(disabled_iccid)
            if not card_present:
                return True, entry, ""
            if cur_iccid == disabled:
                return False, entry, ""
            _session_ready, cur_msisdn = read_slot_msisdn_ex(logical_slot, node=self.node)
            if prev_msisdn and cur_msisdn == prev_msisdn:
                return False, entry, cur_msisdn
            return True, entry, cur_msisdn

        return card_present, entry, ""

    def refresh_sim_slot_after_profile_change(
        self,
        slot: int,
        expected_iccid: str = "",
        disabled_iccid: str = "",
        prev_iccid: str = "",
        prev_msisdn: str = "",
    ) -> None:
        """Ensure SDX55M reloads the eUICC profile, activates its GW session, and flushes cached MSISDN.

        1. Waits briefly for proactive eUICC STK REFRESH to update the slot ICCID.
        2. If the slot ICCID did not change (or GW MSISDN stays stale), power-cycles that
           single SIM slot via QMI UIM (POWER_DOWN -> POWER_UP).
        3. For enabled profiles, activates Primary/Secondary GW provisioning session via
           QMI UIM so the new USIM transitions from `detected` to `ready` and registers.
        """
        self.invalidate_status_cache()
        target = self._normalize_iccid(expected_iccid) if expected_iccid else ""
        disabled = self._normalize_iccid(disabled_iccid) if disabled_iccid else ""

        # Phase 1: Give proactive eUICC STK REFRESH up to 2.0s to update slot ICCID
        iccid_updated = False
        last_entry: dict[str, Any] | None = None
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline:
            last_entry = self._read_slot_entry(slot)
            if last_entry:
                present = (
                    last_entry.get("card_status") == "present"
                    and last_entry.get("slot_status") != "inactive"
                )
                cur_iccid = self._normalize_iccid(str(last_entry.get("iccid") or ""))
                if target and present and cur_iccid == target:
                    iccid_updated = True
                    break
                if disabled and (not present or cur_iccid != disabled):
                    iccid_updated = True
                    break
            time.sleep(0.4)

        # Phase 2: Power-cycle the SIM slot if proactive refresh did not switch ICCID
        powered_cycled = False
        if not iccid_updated:
            logger.info(
                "eSIM change on slot %d not yet reflected by modem (iccid=%s); power-cycling slot",
                slot,
                (last_entry or {}).get("iccid", ""),
            )
            power_cycle_sim_slot(slot, node=self.node, off_seconds=0.8)
            powered_cycled = True

            wait_iccid_deadline = time.monotonic() + (6.0 if target else 3.0)
            while time.monotonic() < wait_iccid_deadline:
                last_entry = self._read_slot_entry(slot)
                if last_entry:
                    present = (
                        last_entry.get("card_status") == "present"
                        and last_entry.get("slot_status") != "inactive"
                    )
                    cur_iccid = self._normalize_iccid(str(last_entry.get("iccid") or ""))
                    if target and present and cur_iccid == target:
                        break
                    if disabled and (not present or cur_iccid != disabled):
                        break
                time.sleep(0.4)

        # Phase 3: Activate Primary/Secondary GW provisioning session for the newly enabled USIM
        if target:
            self.ensure_slot_uim_provisioned(slot, wait_seconds=4.0)
            settled, last_entry, last_msisdn = self._slot_change_settled(
                slot, expected_iccid, disabled_iccid, prev_iccid, prev_msisdn
            )
            # If ICCID matched via proactive refresh but MMGSDI still served the old cached MSISDN,
            # force a clean SIM power cycle + re-provision.
            if not settled and not powered_cycled:
                logger.info(
                    "Slot %d GW session/MSISDN still stale after eSIM switch (msisdn=%s); power-cycling slot",
                    slot,
                    last_msisdn,
                )
                power_cycle_sim_slot(slot, node=self.node, off_seconds=0.8)
                self.ensure_slot_uim_provisioned(slot, wait_seconds=6.0)

        self.ensure_dms_online()
        self.invalidate_status_cache()
        try:
            self.get_sim_and_cellular_status(force_refresh=True)
        except Exception as exc:
            logger.debug("Post-eSIM-switch status refresh warning: %s", exc)

    def get_sim_and_cellular_status(self, force_refresh: bool = False) -> dict[str, Any]:
        now = time.monotonic()
        with self._status_cache_lock:
            if (
                not force_refresh
                and self._status_cache is not None
                and (now - self._status_cache_ts) < self._status_cache_ttl
            ):
                return self._status_cache
            cache_gen = self._status_cache_gen

        ensure_mhi0_qrtr(self.node)
        res = _run(["qmicli", "-d", f"qrtr://{self.node}", "--uim-get-slot-status"], timeout=8.0)
        slots = parse_slot_status_output(res.stdout) if res.returncode == 0 else []

        with self._at._lock:
            for slot_info in slots:
                slot_num = slot_info["slot"]
                card_active = (
                    slot_info.get("card_status") == "present"
                    and slot_info.get("slot_status") != "inactive"
                )
                logical_slot = slot_info.get("logical_slot") or slot_num
                slot_info["msisdn"] = (
                    read_slot_msisdn(logical_slot, node=self.node) if card_active else ""
                )
                try:
                    net = self._at.query_slot_network(slot_num)
                    if card_active and not slot_info["msisdn"]:
                        try:
                            slot_info["msisdn"] = self._at.query_current_slot_msisdn_unlocked()
                        except Exception:
                            pass
                    # Enrich Slot 1 with detailed QMI 5G NR / LTE RSRP+SNR if available
                    if slot_num == 1:
                        qmi_net = query_nas_slot_status(1, node=self.node)
                        if qmi_net.get("rat") in ("5G NR", "4G LTE") and qmi_net.get("rsrp_dbm") is not None:
                            net["rat"] = qmi_net["rat"]
                            net["rsrp_dbm"] = qmi_net["rsrp_dbm"]
                            net["rsrq_db"] = qmi_net.get("rsrq_db")
                            net["snr_db"] = qmi_net.get("snr_db")
                        if qmi_net.get("mcc") and not net.get("mcc"):
                            net["mcc"] = qmi_net["mcc"]
                            net["mnc"] = qmi_net.get("mnc", "")
                    slot_info["network"] = net
                except Exception as exc:
                    logger.debug("AT network query failed for slot %d: %s", slot_num, exc)
                    slot_info["network"] = query_nas_slot_status(slot_num, node=self.node)

            try:
                self._at.select_slot(self.read_at_sim_slot())
            except Exception:
                pass

        ip_res = _run(["ip", "-4", "-br", "addr", "show", "dev", "rmnet_data0"], timeout=3.0)
        rmnet_up = ip_res.returncode == 0 and "UP" in ip_res.stdout
        rmnet_ip = ""
        if rmnet_up:
            parts = ip_res.stdout.split()
            if len(parts) >= 3:
                rmnet_ip = parts[2].split("/")[0]

        if force_refresh:
            active_slots = [
                s
                for s in slots
                if s.get("card_status") == "present" and s.get("slot_status") != "inactive"
            ]
            if active_slots and all(
                (s.get("network") or {}).get("registration") == "not-registered"
                for s in active_slots
            ):
                self.ensure_dms_online()

        snapshot = {
            "slots": slots,
            "active_at_slot": self.read_at_sim_slot(),
            "wwan": {
                "connected": rmnet_up and bool(rmnet_ip),
                "interface": "rmnet_data0",
                "ipv4": rmnet_ip,
                "config": self.read_wwan_config(),
            },
        }
        with self._status_cache_lock:
            if self._status_cache_gen == cache_gen:
                self._status_cache = snapshot
                self._status_cache_ts = time.monotonic()
        return snapshot

    # --- Dual-SIM AT+PDU SMS Engine ---

    def _store_and_notify(
        self,
        slot: int,
        msg: DecodedSMS,
        source: str,
        storage_type: int = -1,
        storage_index: int = -1,
    ) -> bool:
        ts_key = msg.timestamp[:19] if msg.timestamp else time.strftime("%Y-%m-%dT%H:%M:%S")
        digest = hashlib.sha256(
            f"{slot}|{msg.sender}|{ts_key}|{msg.text}".encode("utf-8")
        ).hexdigest()[:24]
        dedup_key = f"in:{digest}"
        sms_id, is_new = self.db.upsert_incoming_sms(
            dedup_key=dedup_key,
            number=msg.sender,
            text=msg.text,
            sms_timestamp=msg.timestamp or time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            slot=slot,
            source=source,
            storage_type=storage_type,
            storage_index=storage_index,
        )
        if is_new:
            logger.info("Received SMS on SIM %d from %s (%d chars)", slot, msg.sender, len(msg.text))
            if self.on_new_sms:
                record = self.db.get_sms(sms_id)
                if record:
                    self.on_new_sms(record)
        return is_new

    def _sync_slot_at(self, slot: int) -> int:
        entries, used, total = self._at.list_slot_pdus(slot)
        added = 0
        persisted_indices: list[int] = []

        for mem_idx, stat, pdu in entries:
            # 0 = REC UNREAD, 1 = REC READ; skip outgoing drafts/sent (2, 3)
            if stat not in (0, 1):
                continue
            try:
                decoded = decode_sms_deliver_pdu(pdu)
            except Exception as exc:
                logger.warning("Failed to decode AT SMS PDU (slot=%d idx=%d): %s", slot, mem_idx, exc)
                continue

            assembled = self._assembler.feed(slot, decoded, time.monotonic())
            if assembled is not None:
                if self._store_and_notify(
                    slot=slot,
                    msg=assembled,
                    source="at-pdu",
                    storage_type=1,
                    storage_index=mem_idx,
                ):
                    added += 1
                persisted_indices.append(mem_idx)

        # Protect the small modem SMS buffer (typically 11 slots on SDX55M) from ever filling up:
        # once >= (total - 2) slots are occupied, prune oldest already-saved entries from modem MT.
        if total > 0 and used >= max(1, total - 2) and persisted_indices:
            to_prune = sorted(persisted_indices)[: max(1, used - (total - 4))]
            for idx in to_prune:
                try:
                    self._at.delete_slot_sms(slot, idx)
                    logger.info("Pruned persisted SMS index %d from SIM %d modem buffer (%d/%d)", idx, slot, used, total)
                except Exception as exc:
                    logger.debug("Prune SMS idx %d slot %d failed: %s", idx, slot, exc)

        return added

    def sync_all_sms(self) -> int:
        """Poll both SIM Slot 1 and SIM Slot 2 via AT$QCSIMAPP + AT+CMGL=4."""
        with self._sync_lock:
            total_added = 0
            for slot in (1, 2):
                try:
                    total_added += self._sync_slot_at(slot)
                except Exception as exc:
                    logger.warning("Dual-SIM AT sync error on slot %d: %s", slot, exc)
            # Leave AT channel resting on Slot 2 if Slot 1 has no service, or configured default slot
            try:
                self._at.select_slot(self.read_at_sim_slot())
            except Exception:
                pass
            return total_added

    def send_sms(self, number: str, text: str, slot: int = 1) -> dict[str, Any]:
        """Send an SMS (supports ASCII, Chinese UCS-2, and multipart) via chosen SIM slot."""
        dest = number.strip()
        body = text.strip()
        if not dest or not body:
            raise ValueError("Recipient number and message text are required")
        if slot not in (1, 2):
            raise ValueError("slot must be 1 or 2")

        pdus = encode_sms_submit_pdus(dest, body)
        self._at.send_pdus(slot, pdus)
        sms_id = self.db.record_outgoing_sms(
            number=dest, text=body, slot=slot, state="sent", source="at-pdu"
        )
        return {"ok": True, "id": sms_id, "slot": slot, "parts": len(pdus), "via": "at-pdu"}

    def delete_sms(self, sms_id: int) -> bool:
        with self._sync_lock:
            record = self.db.delete_sms_record(sms_id)
            if not record:
                return False
            if record.get("storage_index", -1) >= 0:
                slot = int(record.get("slot") or 1)
                try:
                    self._at.delete_slot_sms(slot, int(record["storage_index"]))
                except Exception as exc:
                    logger.debug(
                        "Modem SMS delete failed (slot=%d idx=%s): %s",
                        slot,
                        record["storage_index"],
                        exc,
                    )
            return True

    def _background_loop(self) -> None:
        last_poll = 0.0
        last_status_warm = 0.0
        try:
            self.ensure_dms_online()
        except Exception as exc:
            logger.debug("Initial DMS online check error: %s", exc)
        while not self._stop_event.is_set():
            now = time.monotonic()
            if now - last_poll >= self.poll_seconds:
                try:
                    self.sync_all_sms()
                except Exception as exc:
                    logger.debug("SMS sync loop error: %s", exc)
                for slot, partial in self._assembler.flush_expired(now):
                    self._store_and_notify(slot=slot, msg=partial, source="at-partial")
                last_poll = now

            if now - last_status_warm >= 18.0:
                try:
                    self.get_sim_and_cellular_status(force_refresh=True)
                except Exception as exc:
                    logger.debug("SIM status background refresh error: %s", exc)
                last_status_warm = time.monotonic()

            try:
                got_urc = self._at.poll_unsolicited(wait_seconds=0.25)
                if got_urc:
                    # Immediate sync when +CMTI arrives
                    last_poll = 0.0
            except Exception:
                self._stop_event.wait(1.0)
