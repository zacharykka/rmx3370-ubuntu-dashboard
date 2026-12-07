"""Thread-safe Qualcomm SDX55M AT channel supporting Dual-SIM Slot 1 & Slot 2 via AT$QCSIMAPP."""

from __future__ import annotations

import logging
import os
import re
import select
import termios
import threading
import time
from typing import Any

logger = logging.getLogger("rmx3370.modem")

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

    def _write_all_unlocked(self, fd: int, data: bytes, timeout: float = 5.0) -> None:
        """Write every byte to an O_NONBLOCK AT descriptor before deadline or fail."""
        view = memoryview(data)
        total = 0
        deadline = time.monotonic() + max(0.2, timeout)
        while total < len(view):
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError(f"Timed out writing to AT device {self.device}")
            _, writable, _ = select.select([], [fd], [], min(0.2, remaining))
            if not writable:
                continue
            try:
                written = os.write(fd, view[total:])
            except BlockingIOError:
                continue
            except OSError:
                self.close()
                raise
            if written <= 0:
                self.close()
                raise EOFError(f"AT device {self.device} closed during write")
            total += written

    @staticmethod
    def _has_terminal_response(buf: bytes) -> bool:
        if (
            b"\r\nOK\r\n" in buf
            or buf.startswith(b"OK\r\n")
            or buf.endswith(b"\nOK\r\n")
            or b"\r\nERROR\r\n" in buf
            or buf.startswith(b"ERROR\r\n")
            or buf.endswith(b"\nERROR\r\n")
        ):
            return True
        return re.search(rb"(?:^|\r\n|\n)\+CM[ES] ERROR:[^\r\n]*\r?\n", buf) is not None

    def _cmd_unlocked(self, command: str, timeout: float = 2.5) -> str:
        fd = self._ensure_open()
        try:
            self._drain_unlocked(fd)
            self._write_all_unlocked(fd, (command + "\r").encode("ascii"), timeout=min(timeout, 2.0))
            buf = bytearray()
            deadline = time.monotonic() + timeout
            completed = False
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
                    self.close()
                    raise EOFError(f"AT device {self.device} closed (EOF) during {command}")
                buf.extend(chunk)
                if self._has_terminal_response(buf):
                    completed = True
                    break
            if not completed:
                partial = buf.decode("latin1", errors="replace").strip()
                raise TimeoutError(
                    f"AT command {command!r} timed out after {timeout:.1f}s (partial={partial!r})"
                )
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
                time.sleep(min(max(wait_seconds, 0.0), 0.5))
                return False
            try:
                ready, _, _ = select.select([fd], [], [], wait_seconds)
            except OSError:
                self.close()
                return False
            if not ready:
                return False
            try:
                chunk = os.read(fd, 4096)
            except BlockingIOError:
                return False
            except OSError:
                self.close()
                return False
            if not chunk:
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
            if not m:
                i += 1
                continue
            mem_idx = int(m.group(1))
            stat = int(m.group(2))
            j = i + 1
            while j < len(lines):
                cand = lines[j]
                if re.fullmatch(r"[0-9A-Fa-f]+", cand) and len(cand) % 2 == 0:
                    entries.append((mem_idx, stat, bytes.fromhex(cand)))
                    j += 1
                    break
                if (
                    cand.startswith("+CMGL:")
                    or cand in ("OK", "ERROR")
                    or cand.startswith("+CMS ERROR:")
                    or cand.startswith("+CME ERROR:")
                ):
                    break
                # Skip interleaved URCs such as +CMTI: or +CEREG:
                j += 1
            i = j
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
                self._write_all_unlocked(fd, f"AT+CMGS={tpdu_len}\r".encode("ascii"), timeout=3.0)

                prompt_buf = bytearray()
                prompt_deadline = time.monotonic() + 5.0
                got_prompt = False
                while time.monotonic() < prompt_deadline:
                    wait = min(0.1, max(0.01, prompt_deadline - time.monotonic()))
                    ready, _, _ = select.select([fd], [], [], wait)
                    if not ready:
                        continue
                    try:
                        chunk = os.read(fd, 1024)
                    except BlockingIOError:
                        continue
                    except OSError:
                        self.close()
                        raise
                    if not chunk:
                        self.close()
                        raise EOFError(f"AT device {self.device} closed while waiting for AT+CMGS '>' prompt")
                    prompt_buf.extend(chunk)
                    if b">" in prompt_buf:
                        got_prompt = True
                        break
                    if (
                        b"\r\nERROR\r\n" in prompt_buf
                        or prompt_buf.startswith(b"ERROR\r\n")
                        or re.search(rb"(?:^|\r\n|\n)\+CM[ES] ERROR:[^\r\n]*\r?\n", prompt_buf)
                    ):
                        raise RuntimeError(
                            f"AT+CMGS prompt rejected: {prompt_buf.decode('latin1', 'replace').strip()}"
                        )
                if not got_prompt:
                    try:
                        self._write_all_unlocked(fd, b"\x1b", timeout=1.0)  # ESC to abort
                    except Exception:
                        pass
                    raise TimeoutError("Timed out waiting for AT+CMGS '>' prompt")

                self._write_all_unlocked(
                    fd, pdu.hex().upper().encode("ascii") + b"\x1a", timeout=5.0
                )

                resp_buf = bytearray()
                send_deadline = time.monotonic() + 30.0
                while time.monotonic() < send_deadline:
                    wait = min(0.2, max(0.01, send_deadline - time.monotonic()))
                    ready, _, _ = select.select([fd], [], [], wait)
                    if not ready:
                        continue
                    try:
                        chunk = os.read(fd, 4096)
                    except BlockingIOError:
                        continue
                    except OSError:
                        self.close()
                        raise
                    if not chunk:
                        self.close()
                        raise EOFError(f"AT device {self.device} closed while sending SMS on SIM {slot}")
                    resp_buf.extend(chunk)
                    if b"\r\nOK\r\n" in resp_buf or resp_buf.startswith(b"OK\r\n"):
                        break
                    if (
                        b"\r\nERROR\r\n" in resp_buf
                        or resp_buf.startswith(b"ERROR\r\n")
                        or re.search(rb"(?:^|\r\n|\n)\+CM[ES] ERROR:[^\r\n]*\r?\n", resp_buf)
                    ):
                        detail = resp_buf.decode("latin1", errors="replace").strip()
                        raise RuntimeError(f"AT+CMGS failed on SIM {slot}: {detail}")
                else:
                    raise TimeoutError(f"Timed out waiting for SMS send confirmation on SIM {slot}")
