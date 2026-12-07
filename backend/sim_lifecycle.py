"""SDX55M SIM/eUICC slot lifecycle, DMS online recovery, GW provisioning, and QMI UIM event monitor."""

from __future__ import annotations

import logging
import re
import subprocess
import threading
import time
from contextlib import contextmanager
from typing import Any, Callable, Iterator

from .qmi_client import (
    NODE_MPSS,
    SVC_UIM,
    QmiServiceSocket,
    ensure_mhi0_qrtr,
    power_cycle_sim_slot,
    read_slot_msisdn_ex,
    register_uim_events,
)

logger = logging.getLogger("rmx3370.modem")


def run_cmd(cmd: list[str], timeout: float = 10.0) -> subprocess.CompletedProcess[str]:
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


def normalize_iccid(iccid: str) -> str:
    return iccid.strip().upper().rstrip("F")


def extract_slot_usim_aid(card_status_text: str, slot: int) -> str:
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


class SimLifecycleManager:
    """Handles SIM hot-swap recovery, eSIM profile refresh, DMS online state, and UIM event monitoring."""

    def __init__(
        self,
        node: int = NODE_MPSS,
        stop_event: threading.Event | None = None,
        on_invalidate_cache: Callable[[], None] | None = None,
        on_force_refresh: Callable[[], Any] | None = None,
    ) -> None:
        self.node = node
        self._stop_event = stop_event or threading.Event()
        self._on_invalidate_cache = on_invalidate_cache or (lambda: None)
        self._on_force_refresh = on_force_refresh
        self._switch_lock = threading.Lock()
        self._switch_count = 0
        self.profile_switch_active = threading.Event()
        self._provision_lock = threading.Lock()
        self._uim_thread: threading.Thread | None = None

    @contextmanager
    def suppress_uim_monitor(self) -> Iterator[None]:
        """Reference-counted guard suppressing UIM auto-recovery during concurrent eSIM switches."""
        with self._switch_lock:
            self._switch_count += 1
            self.profile_switch_active.set()
        try:
            yield
        finally:
            with self._switch_lock:
                self._switch_count = max(0, self._switch_count - 1)
                if self._switch_count == 0:
                    self.profile_switch_active.clear()

    def start_uim_monitor(self) -> None:
        if self._uim_thread and self._uim_thread.is_alive():
            return
        self._uim_thread = threading.Thread(
            target=self._uim_event_loop, name="qmi-uim-event-monitor", daemon=True
        )
        self._uim_thread.start()

    def stop_uim_monitor(self) -> None:
        if self._uim_thread:
            self._uim_thread.join(timeout=3.0)

    def read_slot_entry(self, slot: int) -> dict[str, Any] | None:
        ensure_mhi0_qrtr(self.node)
        res = run_cmd(["qmicli", "-d", f"qrtr://{self.node}", "--uim-get-slot-status"], timeout=8.0)
        if res.returncode != 0:
            return None
        for entry in parse_slot_status_output(res.stdout):
            if entry["slot"] == slot:
                return entry
        return None

    def ensure_dms_online(self) -> bool:
        """Ensure SDX55M DMS operating mode is 'online' (not stuck in shutting-down / low-power).

        After a cold boot or QMI UIM slot power-cycle, SDX55M can enter 'shutting-down' or
        'low-power', leaving all SIM slots stuck in 'not-registered' until DMS is set online.
        """
        ensure_mhi0_qrtr(self.node)
        chk = run_cmd(["qmicli", "-d", f"qrtr://{self.node}", "--dms-get-operating-mode"], timeout=6.0)
        if chk.returncode == 0 and "Mode: 'online'" in chk.stdout:
            return True

        mode_match = re.search(r"Mode:\s*'([^']+)'", chk.stdout or "")
        cur_mode = mode_match.group(1) if mode_match else "unknown"
        logger.info("SDX55M DMS mode is '%s'; setting operating mode to online", cur_mode)
        res = run_cmd(
            ["qmicli", "-d", f"qrtr://{self.node}", "--dms-set-operating-mode=online"],
            timeout=8.0,
        )
        if res.returncode == 0:
            return True

        # Fallback: cycle low-power -> online if direct transition failed
        run_cmd(
            ["qmicli", "-d", f"qrtr://{self.node}", "--dms-set-operating-mode=low-power"],
            timeout=6.0,
        )
        time.sleep(1.5)
        res2 = run_cmd(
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

    def ensure_all_present_slots_provisioned(self) -> list[int]:
        """Auto-activate missing Primary/Secondary GW sessions on any present SIM slot.

        Recovers automatically from physical SIM tray hot-swaps, cold boots, or on-card
        Multi-IMSI STK REFRESH resets where SDX55M drops the GW provisioning session
        back to 'session doesn't exist' while the USIM app sits in 'detected' state.
        """
        if self.profile_switch_active.is_set():
            return []
        with self._provision_lock:
            if self.profile_switch_active.is_set():
                return []
            ensure_mhi0_qrtr(self.node)
            res = run_cmd(["qmicli", "-d", f"qrtr://{self.node}", "--uim-get-card-status"], timeout=6.0)
            if res.returncode != 0:
                return []
            txt = res.stdout
            activated: list[int] = []
            for slot_num, sess_label, sess_type in (
                (1, "Primary GW:", "primary-gw-provisioning"),
                (2, "Secondary GW:", "secondary-gw-provisioning"),
            ):
                session_missing = (
                    f"{sess_label}   session doesn't exist" in txt
                    or f"{sess_label} session doesn't exist" in txt
                )
                if not session_missing:
                    continue
                marker = f"Slot [{slot_num}]:"
                idx = txt.find(marker)
                if idx == -1:
                    continue
                next_idx = txt.find(f"Slot [{slot_num + 1}]:", idx)
                block = txt[idx:next_idx] if next_idx != -1 else txt[idx:]
                if "Card state: 'present'" not in block:
                    continue
                aid = extract_slot_usim_aid(txt, slot_num)
                if not aid:
                    continue
                logger.info(
                    "Auto-recovering %s on Slot %d after hot-swap/refresh (AID %s...)",
                    sess_type,
                    slot_num,
                    aid[:14],
                )
                act = run_cmd(
                    [
                        "qmicli",
                        "-d",
                        f"qrtr://{self.node}",
                        f"--uim-change-provisioning-session=slot={slot_num},activate=yes,session-type={sess_type},aid={aid}",
                    ],
                    timeout=8.0,
                )
                if act.returncode == 0:
                    activated.append(slot_num)
                else:
                    logger.warning(
                        "Auto-recovery of %s on Slot %d failed: %s",
                        sess_type,
                        slot_num,
                        (act.stdout + " " + act.stderr).strip(),
                    )
            if activated:
                time.sleep(1.5)
                self.ensure_dms_online()
                self._on_invalidate_cache()
            return activated

    def ensure_slot_uim_provisioned(self, slot: int, wait_seconds: float = 4.0) -> bool:
        """Activate Primary/Secondary GW provisioning session on SDX55M after a SIM/eSIM swap."""
        if slot not in (1, 2):
            return False
        with self._provision_lock:
            ensure_mhi0_qrtr(self.node)
            sess_label = "Primary GW:" if slot == 1 else "Secondary GW:"
            sess_type = "primary-gw-provisioning" if slot == 1 else "secondary-gw-provisioning"

            deadline = time.monotonic() + max(0.5, wait_seconds)
            while True:
                res = run_cmd(["qmicli", "-d", f"qrtr://{self.node}", "--uim-get-card-status"], timeout=6.0)
                if res.returncode == 0:
                    txt = res.stdout
                    session_missing = (
                        f"{sess_label}   session doesn't exist" in txt
                        or f"{sess_label} session doesn't exist" in txt
                    )
                    if not session_missing:
                        self.ensure_dms_online()
                        return True
                    aid = extract_slot_usim_aid(txt, slot)
                    if aid:
                        logger.info(
                            "Activating %s on Slot %d (AID %s...)", sess_type, slot, aid[:14]
                        )
                        act = run_cmd(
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
        entry = self.read_slot_entry(slot)
        if not entry:
            return False, None, ""
        card_present = entry.get("card_status") == "present" and entry.get("slot_status") != "inactive"
        cur_iccid = normalize_iccid(str(entry.get("iccid") or ""))
        logical_slot = entry.get("logical_slot") or slot

        if expected_iccid:
            target = normalize_iccid(expected_iccid)
            if not card_present or cur_iccid != target:
                return False, entry, ""
            session_ready, cur_msisdn = read_slot_msisdn_ex(logical_slot, node=self.node)
            if not session_ready:
                return False, entry, cur_msisdn
            # If we switched to a different ICCID and the old profile had a number,
            # ensure Qualcomm MMGSDI is no longer serving the previous profile's cached MSISDN.
            if prev_msisdn and normalize_iccid(prev_iccid) != target and cur_msisdn == prev_msisdn:
                return False, entry, cur_msisdn
            return True, entry, cur_msisdn

        if disabled_iccid:
            disabled = normalize_iccid(disabled_iccid)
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
        """Ensure SDX55M reloads the eUICC profile, activates its GW session, and flushes cached MSISDN."""
        with self.suppress_uim_monitor():
            self._on_invalidate_cache()
            target = normalize_iccid(expected_iccid) if expected_iccid else ""
            disabled = normalize_iccid(disabled_iccid) if disabled_iccid else ""

            # Phase 1: Give proactive eUICC STK REFRESH up to 2.0s to update slot ICCID
            iccid_updated = False
            last_entry: dict[str, Any] | None = None
            deadline = time.monotonic() + 2.0
            while time.monotonic() < deadline:
                last_entry = self.read_slot_entry(slot)
                if last_entry:
                    present = (
                        last_entry.get("card_status") == "present"
                        and last_entry.get("slot_status") != "inactive"
                    )
                    cur_iccid = normalize_iccid(str(last_entry.get("iccid") or ""))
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
                    last_entry = self.read_slot_entry(slot)
                    if last_entry:
                        present = (
                            last_entry.get("card_status") == "present"
                            and last_entry.get("slot_status") != "inactive"
                        )
                        cur_iccid = normalize_iccid(str(last_entry.get("iccid") or ""))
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
                if not settled and not powered_cycled:
                    logger.info(
                        "Slot %d GW session/MSISDN still stale after eSIM switch (msisdn=%s); power-cycling slot",
                        slot,
                        last_msisdn,
                    )
                    power_cycle_sim_slot(slot, node=self.node, off_seconds=0.8)
                    self.ensure_slot_uim_provisioned(slot, wait_seconds=6.0)

            self.ensure_dms_online()
            self._on_invalidate_cache()
        if self._on_force_refresh:
            try:
                self._on_force_refresh()
            except Exception as exc:
                logger.debug("Post-eSIM-switch status refresh warning: %s", exc)

    def _uim_event_loop(self) -> None:
        """Passively listen to QMI UIM card/slot/REFRESH indications for hot-swap & Multi-IMSI recovery."""
        while not self._stop_event.is_set():
            client: QmiServiceSocket | None = None
            try:
                ensure_mhi0_qrtr(self.node)
                client = QmiServiceSocket(SVC_UIM, node=self.node, timeout=2.0)
                reg = register_uim_events(client)
                logger.info("QMI UIM monitor subscribed: %s", reg)
                while not self._stop_event.is_set():
                    ind = client.recv_indication(timeout=1.0)
                    if ind is None:
                        continue
                    msg_id, _tlvs = ind
                    if self.profile_switch_active.is_set():
                        continue
                    logger.info(
                        "QMI UIM indication received (msg=0x%04x); invalidating cache & checking GW sessions",
                        msg_id,
                    )
                    self._on_invalidate_cache()
                    drain_deadline = time.monotonic() + 1.0
                    while time.monotonic() < drain_deadline and not self._stop_event.is_set():
                        if client.recv_indication(timeout=0.2) is None:
                            break
                    if not self.profile_switch_active.is_set():
                        try:
                            self.ensure_all_present_slots_provisioned()
                        except Exception as exc:
                            logger.debug("UIM indication auto-recovery warning: %s", exc)
            except Exception as exc:
                logger.debug("QMI UIM event monitor reconnect after error: %s", exc)
                self._stop_event.wait(5.0)
            finally:
                if client is not None:
                    client.close()
