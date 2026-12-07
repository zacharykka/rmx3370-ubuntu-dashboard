"""Native eSIM LPA manager using lpac stdio APDU bridged directly to QMI UIM over QRTR."""

from __future__ import annotations

import json
import os
import re
import select
import struct
import subprocess
import threading
import time
from typing import Any

from .qmi_client import NODE_MPSS, SVC_UIM, QmiServiceSocket


class QmiUimApduBridge:
    """Implements ISO 7816-4 logical channel & APDU transport over QMI SVC_UIM."""

    def __init__(self, slot: int = 1, node: int = NODE_MPSS) -> None:
        self.slot = slot
        self.client = QmiServiceSocket(SVC_UIM, node=node, timeout=15.0)
        self.active_channel = 0

    def close(self) -> None:
        if self.active_channel > 0:
            try:
                self.close_channel(self.active_channel)
            except Exception:
                pass
        self.client.close()

    def open_channel(self, aid_bytes: bytes) -> int:
        tlvs = [(0x01, struct.pack("<B", self.slot))]
        if aid_bytes:
            tlvs.append((0x10, struct.pack("<B", len(aid_bytes)) + aid_bytes))
        rc, err, res = self.client.rpc(0x0042, tlvs)
        if rc != 0 or 0x10 not in res or len(res[0x10]) < 1:
            raise RuntimeError(f"QMI UIM open logical channel failed (rc={rc}, err=0x{err:x})")
        self.active_channel = res[0x10][0]
        return self.active_channel

    def close_channel(self, channel: int) -> None:
        self.client.rpc(
            0x003F,
            [(0x01, struct.pack("<B", self.slot)), (0x11, struct.pack("<B", channel))],
        )
        if channel == self.active_channel:
            self.active_channel = 0

    def send_apdu(self, apdu_bytes: bytes) -> bytes:
        tlvs = [
            (0x01, struct.pack("<B", self.slot)),
            (0x02, struct.pack("<H", len(apdu_bytes)) + apdu_bytes),
            (0x10, struct.pack("<B", self.active_channel)),
        ]
        rc, err, res = self.client.rpc(0x003B, tlvs)
        if rc != 0 or 0x10 not in res or len(res[0x10]) < 2:
            raise RuntimeError(f"QMI UIM send APDU failed (rc={rc}, err=0x{err:x})")
        resp_len, = struct.unpack_from("<H", res[0x10], 0)
        return res[0x10][2 : 2 + resp_len]


class EsimManager:
    """Thread-safe wrapper around lpac v2.3.0 with QMI QRTR stdio APDU bridge."""

    def __init__(self, lpac_bin: str = "/usr/local/bin/lpac", node: int = NODE_MPSS) -> None:
        self.lpac_bin = lpac_bin
        self.node = node
        self._lock = threading.Lock()
        self._cache_lock = threading.Lock()
        self._overview_cache: dict[int, tuple[float, dict[str, Any] | None, str | None]] = {}
        self._cache_ttl = 60.0
        self._err_cache_ttl = 3.0

    def invalidate_cache(self, slot: int | None = None) -> None:
        with self._cache_lock:
            if slot is None:
                self._overview_cache.clear()
            else:
                self._overview_cache.pop(slot, None)

    def overview(self, slot: int = 1, force_refresh: bool = False) -> dict[str, Any]:
        """Return combined {slot, chip, profiles, notifications} with 60s success / 3s error caching."""
        if slot not in (1, 2):
            raise ValueError("slot must be 1 or 2")
        now = time.monotonic()
        if not force_refresh:
            with self._cache_lock:
                entry = self._overview_cache.get(slot)
                if entry is not None:
                    ts, cached_data, cached_err = entry
                    ttl = self._err_cache_ttl if cached_err is not None else self._cache_ttl
                    if (now - ts) < ttl:
                        if cached_err is not None:
                            raise RuntimeError(cached_err)
                        if cached_data is not None:
                            return cached_data

        try:
            chip = self.chip_info(slot)
            profiles = self.list_profiles(slot)
            notifications = self.list_notifications(slot)
            data = {
                "slot": slot,
                "chip": chip,
                "profiles": profiles,
                "notifications": notifications,
            }
            with self._cache_lock:
                self._overview_cache[slot] = (time.monotonic(), data, None)
            return data
        except Exception as exc:
            err_msg = str(exc)
            with self._cache_lock:
                self._overview_cache[slot] = (time.monotonic(), None, err_msg)
            raise

    def _run_lpac(self, args: list[str], slot: int = 1, timeout: int = 120) -> dict[str, Any]:
        if not os.path.isfile(self.lpac_bin):
            raise RuntimeError(f"lpac binary not found at {self.lpac_bin}")
        if slot not in (1, 2):
            raise ValueError("slot must be 1 or 2")

        env = {
            "LPAC_APDU": "stdio",
            "LPAC_HTTP": "curl",
            "PATH": "/usr/local/bin:/usr/bin:/bin",
        }

        with self._lock:
            bridge: QmiUimApduBridge | None = None
            proc: subprocess.Popen[bytes] | None = None
            events: list[dict[str, Any]] = []
            lpa_result: dict[str, Any] | None = None
            stderr_buf = bytearray()
            stdout_buf = bytearray()
            deadline = time.monotonic() + max(5, timeout)

            def handle_stdout_line(raw_bytes: bytes) -> None:
                nonlocal lpa_result
                line = raw_bytes.decode("utf-8", errors="replace").strip()
                if not line:
                    return
                try:
                    msg = json.loads(line)
                except json.JSONDecodeError:
                    return

                msg_type = msg.get("type")
                if msg_type == "apdu":
                    assert bridge is not None and proc is not None and proc.stdin is not None
                    payload = msg.get("payload") or {}
                    fn = payload.get("func")
                    param = payload.get("param")
                    try:
                        if fn in ("connect", "disconnect"):
                            reply = {"type": "apdu", "payload": {"ecode": 0}}
                        elif fn == "logic_channel_open":
                            ch = bridge.open_channel(bytes.fromhex(param) if param else b"")
                            reply = {"type": "apdu", "payload": {"ecode": ch}}
                        elif fn == "logic_channel_close":
                            ch = bytes.fromhex(param)[0] if param else bridge.active_channel
                            bridge.close_channel(ch)
                            reply = {"type": "apdu", "payload": {"ecode": 0}}
                        elif fn == "transmit":
                            rx = bridge.send_apdu(bytes.fromhex(param))
                            reply = {
                                "type": "apdu",
                                "payload": {"ecode": 0, "data": rx.hex().upper()},
                            }
                        else:
                            reply = {"type": "apdu", "payload": {"ecode": -1}}
                    except Exception:
                        reply = {"type": "apdu", "payload": {"ecode": -1}}
                    try:
                        proc.stdin.write((json.dumps(reply) + "\n").encode("utf-8"))
                        proc.stdin.flush()
                    except (BrokenPipeError, OSError):
                        pass
                elif msg_type == "progress":
                    events.append(msg.get("payload") or {})
                elif msg_type == "lpa":
                    lpa_result = msg.get("payload") or {}

            try:
                bridge = QmiUimApduBridge(slot=slot, node=self.node)
                proc = subprocess.Popen(
                    [self.lpac_bin] + args,
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    env=env,
                    bufsize=0,
                )
                assert proc.stdout is not None and proc.stderr is not None and proc.stdin is not None
                stdout_fd = proc.stdout.fileno()
                stderr_fd = proc.stderr.fileno()
                open_fds = {stdout_fd, stderr_fd}

                while open_fds:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise TimeoutError(
                            f"lpac {' '.join(args[:2])} timed out after {timeout}s"
                        )
                    ready, _, _ = select.select(list(open_fds), [], [], min(0.5, remaining))
                    for fd in ready:
                        try:
                            chunk = os.read(fd, 4096)
                        except OSError:
                            chunk = b""
                        if not chunk:
                            open_fds.discard(fd)
                            continue
                        if fd == stderr_fd:
                            if len(stderr_buf) < 65536:
                                stderr_buf.extend(chunk[: 65536 - len(stderr_buf)])
                        else:
                            stdout_buf.extend(chunk)
                            while b"\n" in stdout_buf:
                                raw_line, _, rest = stdout_buf.partition(b"\n")
                                stdout_buf = bytearray(rest)
                                handle_stdout_line(bytes(raw_line))

                if stdout_buf:
                    handle_stdout_line(bytes(stdout_buf))

                wait_left = max(1.0, deadline - time.monotonic())
                proc.wait(timeout=wait_left)
                stderr_text = stderr_buf.decode("utf-8", errors="replace").strip()
            finally:
                if proc is not None:
                    for pipe in (proc.stdin, proc.stdout, proc.stderr):
                        if pipe is not None:
                            try:
                                pipe.close()
                            except OSError:
                                pass
                    if proc.poll() is None:
                        try:
                            proc.kill()
                        except OSError:
                            pass
                        try:
                            proc.wait(timeout=5.0)
                        except Exception:
                            pass
                if bridge is not None:
                    bridge.close()

            if lpa_result is None:
                raise RuntimeError(stderr_text or f"lpac exited with code {proc.returncode}")
            if lpa_result.get("code", 0) != 0:
                detail = lpa_result.get("data") or lpa_result.get("message") or stderr_text
                raise RuntimeError(f"eSIM operation failed: {detail}")
            return {
                "ok": True,
                "data": lpa_result.get("data"),
                "message": lpa_result.get("message", "success"),
                "progress": events,
            }

    def chip_info(self, slot: int = 1) -> dict[str, Any]:
        res = self._run_lpac(["chip", "info"], slot=slot, timeout=20)
        raw = res.get("data") or {}
        info2 = raw.get("EUICCInfo2") or {}
        ext_res = info2.get("extCardResource") or {}
        cfg_addr = raw.get("EuiccConfiguredAddresses") or {}
        return {
            "slot": slot,
            "eid": raw.get("eidValue", ""),
            "default_smdp": cfg_addr.get("defaultDpAddress") or "",
            "root_smds": cfg_addr.get("rootDsAddress") or "",
            "free_nvm_bytes": ext_res.get("freeNonVolatileMemory"),
            "free_ram_bytes": ext_res.get("freeVolatileMemory"),
            "installed_apps": ext_res.get("installedApplication"),
            "sas_accreditation": info2.get("sasAcreditationNumber", ""),
            "profile_version": info2.get("profileVersion", ""),
            "svn": info2.get("svn", ""),
            "raw": raw,
        }

    def list_profiles(self, slot: int = 1) -> list[dict[str, Any]]:
        res = self._run_lpac(["profile", "list"], slot=slot, timeout=20)
        return res.get("data") or []

    @staticmethod
    def _normalize_iccid(iccid: str) -> str:
        return iccid.strip().upper().rstrip("F")

    @staticmethod
    def _profile_label(profile: dict[str, Any]) -> str:
        return (
            (profile.get("profileNickname") or "").strip()
            or (profile.get("profileName") or "").strip()
            or (profile.get("serviceProviderName") or "").strip()
            or str(profile.get("iccid") or "")
        )

    def resolve_profile(
        self,
        slot: int | None = None,
        nickname: str = "",
        iccid: str = "",
    ) -> tuple[int, dict[str, Any]]:
        """Find a single eSIM profile by exact ICCID or nickname/provider name (across slot 1/2 if slot is None)."""
        target_iccid = self._normalize_iccid(iccid)
        target_name = nickname.strip().lower()
        if not target_iccid and not target_name:
            raise ValueError("请提供 nickname 或 iccid")

        slots_to_check = [slot] if slot in (1, 2) else [1, 2]
        candidates: list[tuple[int, dict[str, Any]]] = []
        last_err: Exception | None = None
        for s in slots_to_check:
            try:
                for p in self.list_profiles(s):
                    candidates.append((s, p))
            except Exception as exc:
                last_err = exc
                if slot in (1, 2):
                    raise

        if not candidates and last_err is not None:
            raise last_err

        if target_iccid:
            for s, p in candidates:
                if self._normalize_iccid(str(p.get("iccid") or "")) == target_iccid:
                    return s, p
            raise LookupError(f"未找到 ICCID 为 {iccid.strip()} 的 eSIM Profile")

        # Match priority: 1) exact profileNickname, 2) exact profileName/serviceProviderName, 3) unambiguous substring
        tier1: list[tuple[int, dict[str, Any]]] = []
        tier2: list[tuple[int, dict[str, Any]]] = []
        tier3: list[tuple[int, dict[str, Any]]] = []
        for s, p in candidates:
            nick = (p.get("profileNickname") or "").strip().lower()
            pname = (p.get("profileName") or "").strip().lower()
            spn = (p.get("serviceProviderName") or "").strip().lower()
            if nick and nick == target_name:
                tier1.append((s, p))
            elif (pname and pname == target_name) or (spn and spn == target_name):
                tier2.append((s, p))
            elif target_name in nick or target_name in pname or target_name in spn:
                tier3.append((s, p))

        for bucket in (tier1, tier2, tier3):
            if len(bucket) == 1:
                return bucket[0]
            if len(bucket) > 1:
                matched = ", ".join(
                    f"Slot {s}:{self._profile_label(p)}({p.get('iccid', '')})" for s, p in bucket
                )
                raise ValueError(f"名称 '{nickname.strip()}' 匹配到多个 Profile，请指定更精确的名称或卡槽: {matched}")

        available = ", ".join(f"Slot {s}:{self._profile_label(p)}" for s, p in candidates) or "无"
        raise LookupError(f"未找到名为 '{nickname.strip()}' 的 eSIM Profile（可用: {available}）")

    @staticmethod
    def _validate_iccid(iccid: str) -> str:
        cleaned = iccid.strip()
        if not re.fullmatch(r"[0-9A-Fa-f]{10,22}", cleaned):
            raise ValueError("Invalid ICCID format (expected 10-22 hex digits)")
        return cleaned

    @staticmethod
    def _validate_cli_arg(value: str, field_name: str, allow_empty: bool = False) -> str:
        if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in value):
            raise ValueError(f"{field_name} cannot contain control characters")
        cleaned = value.strip()
        if not cleaned and not allow_empty:
            raise ValueError(f"{field_name} is required")
        if cleaned.startswith("-"):
            raise ValueError(f"{field_name} cannot start with '-'")
        return cleaned

    def download_profile(
        self,
        activation_code: str,
        slot: int = 1,
        confirmation_code: str = "",
        imei: str = "",
    ) -> dict[str, Any]:
        code = self._validate_cli_arg(activation_code, "Activation code")
        args = ["profile", "download", "-a", code]
        if confirmation_code.strip():
            args.extend(["-c", self._validate_cli_arg(confirmation_code, "Confirmation code")])
        if imei.strip():
            args.extend(["-i", self._validate_cli_arg(imei, "IMEI")])
        res = self._run_lpac(args, slot=slot, timeout=180)
        self.invalidate_cache(slot)
        return res

    def enable_profile(self, iccid: str, slot: int = 1, refresh: bool = True) -> dict[str, Any]:
        clean_iccid = self._validate_iccid(iccid)
        args = ["profile", "enable", clean_iccid]
        if not refresh:
            args.append("--no-refresh")
        res = self._run_lpac(args, slot=slot, timeout=30)
        self.invalidate_cache(slot)
        return res

    def disable_profile(self, iccid: str, slot: int = 1, refresh: bool = True) -> dict[str, Any]:
        clean_iccid = self._validate_iccid(iccid)
        args = ["profile", "disable", clean_iccid]
        if not refresh:
            args.append("--no-refresh")
        res = self._run_lpac(args, slot=slot, timeout=30)
        self.invalidate_cache(slot)
        return res

    def delete_profile(self, iccid: str, slot: int = 1) -> dict[str, Any]:
        clean_iccid = self._validate_iccid(iccid)
        res = self._run_lpac(["profile", "delete", clean_iccid], slot=slot, timeout=30)
        self.invalidate_cache(slot)
        return res

    def set_nickname(self, iccid: str, nickname: str, slot: int = 1) -> dict[str, Any]:
        clean_iccid = self._validate_iccid(iccid)
        clean_nick = self._validate_cli_arg(nickname, "Nickname", allow_empty=True)
        res = self._run_lpac(
            ["profile", "nickname", clean_iccid, clean_nick], slot=slot, timeout=20
        )
        self.invalidate_cache(slot)
        return res

    def list_notifications(self, slot: int = 1) -> list[dict[str, Any]]:
        res = self._run_lpac(["notification", "list"], slot=slot, timeout=20)
        return res.get("data") or []

    def process_notifications(
        self, slot: int = 1, seq_number: int | None = None, remove: bool = True
    ) -> dict[str, Any]:
        args = ["notification", "process"]
        if seq_number is not None:
            if seq_number < 0:
                raise ValueError("seq_number must be non-negative")
            args.append(str(seq_number))
        else:
            args.append("-a")
        if remove:
            args.append("-r")
        res = self._run_lpac(args, slot=slot, timeout=60)
        self.invalidate_cache(slot)
        return res

    def remove_notification(self, seq_number: int, slot: int = 1) -> dict[str, Any]:
        if seq_number < 0:
            raise ValueError("seq_number must be non-negative")
        res = self._run_lpac(["notification", "remove", str(seq_number)], slot=slot, timeout=20)
        self.invalidate_cache(slot)
        return res
