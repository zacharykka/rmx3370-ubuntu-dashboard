"""Dual-SIM cellular telemetry, concurrent AT+PDU SMS engine (Slot 1 & Slot 2), and bitra-wwan control."""

from __future__ import annotations

import hashlib
import logging
import re
import threading
import time
from pathlib import Path
from typing import Any, Callable

from .at_client import ACT_LABELS, AT_DEVICE, REG_STATUS_MAP, AtDualSimClient
from .db import DashboardDB
from .qmi_client import NODE_MPSS, ensure_mhi0_qrtr, query_nas_slot_status, read_slot_msisdn
from .sim_lifecycle import (
    SimLifecycleManager,
    extract_slot_usim_aid,
    normalize_iccid,
    parse_slot_status_output,
    run_cmd,
)
from .sms_pdu import DecodedSMS, MultipartAssembler, decode_sms_deliver_pdu, encode_sms_submit_pdus

logger = logging.getLogger("rmx3370.modem")

WWAN_CONF = Path("/etc/default/bitra-wwan")
SDX55_CONF = Path("/etc/default/bitra-sdx55")

__all__ = [
    "ACT_LABELS",
    "AT_DEVICE",
    "AtDualSimClient",
    "ModemController",
    "REG_STATUS_MAP",
    "parse_slot_status_output",
]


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
        self._lifecycle = SimLifecycleManager(
            node=node,
            stop_event=self._stop_event,
            on_invalidate_cache=self.invalidate_status_cache,
            on_force_refresh=lambda: self.get_sim_and_cellular_status(force_refresh=True),
        )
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
        self._lifecycle.start_uim_monitor()

    def stop(self) -> None:
        self._stop_event.set()
        if self._thread:
            self._thread.join(timeout=3.0)
        self._lifecycle.stop_uim_monitor()
        self._at.close()

    # --- WWAN & AT Slot Config ---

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
        clean_apn = apn.strip()
        if clean_apn and not re.fullmatch(r"[A-Za-z0-9._-]{1,64}", clean_apn):
            raise ValueError("APN 仅允许字母、数字、点、下划线和连字符（最长 64 位）")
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
        res = run_cmd(["/usr/sbin/bitra-wwan", action], timeout=30.0)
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

    # --- SIM Lifecycle Facade ---

    @staticmethod
    def _normalize_iccid(iccid: str) -> str:
        return normalize_iccid(iccid)

    @staticmethod
    def _extract_slot_usim_aid(card_status_text: str, slot: int) -> str:
        return extract_slot_usim_aid(card_status_text, slot)

    def get_slot_identity(self, slot: int) -> tuple[str, str]:
        """Return current (iccid, msisdn) for a slot, preferring the live cache when fresh."""
        with self._status_cache_lock:
            cached = self._status_cache
        if cached:
            for entry in cached.get("slots", []):
                if entry.get("slot") == slot:
                    return str(entry.get("iccid") or ""), str(entry.get("msisdn") or "")

        entry = self._lifecycle.read_slot_entry(slot)
        if not entry or entry.get("card_status") != "present":
            return "", ""
        logical_slot = entry.get("logical_slot") or slot
        return str(entry.get("iccid") or ""), read_slot_msisdn(logical_slot, node=self.node)

    def suppress_uim_monitor(self):
        return self._lifecycle.suppress_uim_monitor()

    def ensure_dms_online(self) -> bool:
        return self._lifecycle.ensure_dms_online()

    def ensure_all_present_slots_provisioned(self) -> list[int]:
        return self._lifecycle.ensure_all_present_slots_provisioned()

    def ensure_slot_uim_provisioned(self, slot: int, wait_seconds: float = 4.0) -> bool:
        return self._lifecycle.ensure_slot_uim_provisioned(slot, wait_seconds=wait_seconds)

    def refresh_sim_slot_after_profile_change(
        self,
        slot: int,
        expected_iccid: str = "",
        disabled_iccid: str = "",
        prev_iccid: str = "",
        prev_msisdn: str = "",
    ) -> None:
        self._lifecycle.refresh_sim_slot_after_profile_change(
            slot=slot,
            expected_iccid=expected_iccid,
            disabled_iccid=disabled_iccid,
            prev_iccid=prev_iccid,
            prev_msisdn=prev_msisdn,
        )

    # --- Dual-SIM & Cellular Status Snapshot ---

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
        res = run_cmd(["qmicli", "-d", f"qrtr://{self.node}", "--uim-get-slot-status"], timeout=8.0)
        slots = parse_slot_status_output(res.stdout) if res.returncode == 0 else []

        # Read QMI UIM MSISDN and Slot 1 QMI NAS metrics outside the AT serial lock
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

        slot1_active = any(
            s["slot"] == 1
            and s.get("card_status") == "present"
            and s.get("slot_status") != "inactive"
            for s in slots
        )
        slot1_qmi_net = query_nas_slot_status(1, node=self.node) if slot1_active else None

        at_fallback_slots: list[dict[str, Any]] = []
        with self._at._lock:
            for slot_info in slots:
                slot_num = slot_info["slot"]
                card_active = (
                    slot_info.get("card_status") == "present"
                    and slot_info.get("slot_status") != "inactive"
                )
                if not card_active:
                    slot_info["network"] = {
                        "registration": (
                            "absent"
                            if slot_info.get("card_status") != "present"
                            else "not-registered"
                        ),
                        "cs_attached": False,
                        "ps_attached": False,
                        "operator": "",
                        "rat": "",
                        "rsrp_dbm": None,
                        "rsrq_db": None,
                        "snr_db": None,
                    }
                    continue
                try:
                    net = self._at.query_slot_network(slot_num)
                    if not slot_info["msisdn"]:
                        try:
                            slot_info["msisdn"] = self._at.query_current_slot_msisdn_unlocked()
                        except Exception:
                            pass
                    slot_info["network"] = net
                except Exception as exc:
                    logger.debug("AT network query failed for slot %d: %s", slot_num, exc)
                    at_fallback_slots.append(slot_info)

            try:
                self._at.select_slot(self.read_at_sim_slot())
            except Exception:
                pass

        for slot_info in at_fallback_slots:
            if slot_info["slot"] == 1 and slot1_qmi_net is not None:
                slot_info["network"] = slot1_qmi_net
            else:
                slot_info["network"] = {"registration": "unavailable", "error": "AT query failed"}

        # Enrich Slot 1 with detailed QMI 5G NR / LTE RSRP+SNR if available
        if slot1_qmi_net:
            for slot_info in slots:
                if slot_info["slot"] == 1 and isinstance(slot_info.get("network"), dict):
                    net = slot_info["network"]
                    if (
                        slot1_qmi_net.get("rat") in ("5G NR", "4G LTE")
                        and slot1_qmi_net.get("rsrp_dbm") is not None
                    ):
                        net["rat"] = slot1_qmi_net["rat"]
                        net["rsrp_dbm"] = slot1_qmi_net["rsrp_dbm"]
                        net["rsrq_db"] = slot1_qmi_net.get("rsrq_db")
                        net["snr_db"] = slot1_qmi_net.get("snr_db")
                    if slot1_qmi_net.get("mcc") and not net.get("mcc"):
                        net["mcc"] = slot1_qmi_net["mcc"]
                        net["mnc"] = slot1_qmi_net.get("mnc", "")

        ip_res = run_cmd(["ip", "-4", "-br", "addr", "show", "dev", "rmnet_data0"], timeout=3.0)
        rmnet_up = ip_res.returncode == 0 and "UP" in ip_res.stdout
        rmnet_ip = ""
        if rmnet_up:
            parts = ip_res.stdout.split()
            if len(parts) >= 3:
                rmnet_ip = parts[2].split("/")[0]

        if force_refresh and not self._lifecycle.profile_switch_active.is_set():
            active_slots = [
                s
                for s in slots
                if s.get("card_status") == "present" and s.get("slot_status") != "inactive"
            ]
            if any((s.get("network") or {}).get("registration") == "unknown" for s in active_slots):
                self.ensure_all_present_slots_provisioned()
            elif active_slots and all(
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
        storage_indices: list[int] | None = None,
    ) -> bool:
        indices = sorted(
            {
                int(i)
                for i in (
                    storage_indices
                    if storage_indices is not None
                    else (msg.storage_indices or ([storage_index] if storage_index >= 0 else []))
                )
                if int(i) >= 0
            }
        )
        primary_index = indices[0] if indices else storage_index
        if msg.timestamp:
            ts_key = msg.timestamp[:19]
            basis = f"{slot}|{msg.sender}|{ts_key}|{msg.text}"
        else:
            stable_ref = msg.raw_digest or ",".join(str(i) for i in indices)
            basis = f"{slot}|{msg.sender}|notime|{stable_ref}|{msg.text}"
        digest = hashlib.sha256(basis.encode("utf-8")).hexdigest()[:24]
        dedup_key = f"in:{digest}"
        seg_digests = (
            list(msg.segment_digests)
            if msg.segment_digests
            else ([msg.raw_digest] if msg.raw_digest else [])
        )
        sms_id, is_new = self.db.upsert_incoming_sms(
            dedup_key=dedup_key,
            number=msg.sender,
            text=msg.text,
            sms_timestamp=msg.timestamp or time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            slot=slot,
            source=source,
            storage_type=storage_type,
            storage_index=primary_index,
            storage_indices=indices,
            segment_digests=seg_digests,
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
        persisted_groups: list[list[int]] = []

        for mem_idx, stat, pdu in entries:
            # 0 = REC UNREAD, 1 = REC READ; skip outgoing drafts/sent (2, 3)
            if stat not in (0, 1):
                continue
            try:
                decoded = decode_sms_deliver_pdu(pdu)
            except Exception as exc:
                logger.warning("Failed to decode AT SMS PDU (slot=%d idx=%d): %s", slot, mem_idx, exc)
                continue

            if decoded.raw_digest and self.db.is_deleted_key(f"seg:{decoded.raw_digest}"):
                # Leftover segment from a deleted multipart SMS whose AT+CMGD failed earlier:
                # re-attempt modem cleanup and do not re-feed MultipartAssembler.
                try:
                    self._at.delete_slot_sms(slot, mem_idx)
                except Exception as exc:
                    logger.debug("Retry modem delete for tombstoned idx %d slot %d failed: %s", mem_idx, slot, exc)
                continue

            assembled = self._assembler.feed(slot, decoded, time.monotonic(), mem_index=mem_idx)
            if assembled is not None:
                group_indices = assembled.storage_indices or [mem_idx]
                if self._store_and_notify(
                    slot=slot,
                    msg=assembled,
                    source="at-pdu",
                    storage_type=1,
                    storage_index=group_indices[0],
                    storage_indices=group_indices,
                ):
                    added += 1
                persisted_groups.append(group_indices)

        # Protect the small modem SMS buffer (typically 11 slots on SDX55M) from ever filling up:
        # once >= (total - 2) slots are occupied, prune oldest persisted messages as WHOLE segment
        # groups so multipart prefixes are never orphaned in modem MT storage.
        if total > 0 and used >= max(1, total - 2) and persisted_groups:
            need = max(1, used - (total - 4))
            to_prune: list[int] = []
            seen: set[int] = set()
            for group in sorted(persisted_groups, key=lambda g: min(g)):
                for idx in group:
                    if idx not in seen:
                        seen.add(idx)
                        to_prune.append(idx)
                if len(to_prune) >= need:
                    break
            for idx in to_prune:
                try:
                    self._at.delete_slot_sms(slot, idx)
                    logger.info(
                        "Pruned persisted SMS index %d from SIM %d modem buffer (%d/%d)",
                        idx,
                        slot,
                        used,
                        total,
                    )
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
            raw_csv = str(record.get("storage_indices") or "").strip()
            indices: list[int] = []
            if raw_csv:
                for tok in raw_csv.split(","):
                    tok = tok.strip()
                    if tok.isdigit():
                        indices.append(int(tok))
            if not indices and int(record.get("storage_index", -1)) >= 0:
                indices = [int(record["storage_index"])]
            slot = int(record.get("slot") or 1)
            for mem_idx in sorted(set(indices)):
                try:
                    self._at.delete_slot_sms(slot, mem_idx)
                except Exception as exc:
                    logger.debug(
                        "Modem SMS delete failed (slot=%d idx=%s): %s",
                        slot,
                        mem_idx,
                        exc,
                    )
            return True

    def _flush_expired_partials(self, now: float) -> None:
        with self._sync_lock:
            expired = self._assembler.flush_expired(now)
            for slot, partial in expired:
                self._store_and_notify(
                    slot=slot,
                    msg=partial,
                    source="at-partial",
                    storage_type=1,
                    storage_index=partial.storage_indices[0] if partial.storage_indices else -1,
                    storage_indices=partial.storage_indices,
                )
                # Remove timed-out orphaned segments from modem MT after DB persistence so they
                # neither re-enter the assembler endlessly nor exhaust the 11-slot buffer.
                for idx in partial.storage_indices:
                    try:
                        self._at.delete_slot_sms(slot, idx)
                    except Exception as exc:
                        logger.debug("Cleanup expired partial idx %d slot %d failed: %s", idx, slot, exc)

    def _background_loop(self) -> None:
        last_poll = 0.0
        last_status_warm = 0.0
        try:
            self.ensure_all_present_slots_provisioned()
            self.ensure_dms_online()
        except Exception as exc:
            logger.debug("Initial SIM provisioning/DMS online check error: %s", exc)
        while not self._stop_event.is_set():
            now = time.monotonic()
            if now - last_poll >= self.poll_seconds:
                try:
                    self.sync_all_sms()
                except Exception as exc:
                    logger.debug("SMS sync loop error: %s", exc)
                try:
                    self._flush_expired_partials(now)
                except Exception as exc:
                    logger.debug("Flush expired partial SMS error: %s", exc)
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
                elif self._at._fd is None:
                    self._stop_event.wait(0.25)
            except Exception:
                self._stop_event.wait(1.0)
