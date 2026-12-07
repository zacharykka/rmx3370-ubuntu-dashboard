"""Native Qualcomm QMI-over-QRTR (AF_QIPCRTR) clients for SDX55M UIM, NAS, and WMS."""

from __future__ import annotations

import os
import socket
import struct
import subprocess
import threading
import time
from typing import Any

AF_QIPCRTR = 42
SOCK_DGRAM = 2

SVC_WDS = 1
SVC_DMS = 2
SVC_NAS = 3
SVC_WMS = 5
SVC_UIM = 11
SVC_WDA = 26

NODE_MPSS = 3

_QRTR_LOCK = threading.Lock()
_QRTR_PORT_CACHE: dict[tuple[int, int], int] = {}
_QRTR_CACHE_TS = 0.0
_QRTR_CACHE_TTL = 120.0


def invalidate_qrtr_cache() -> None:
    global _QRTR_CACHE_TS
    with _QRTR_LOCK:
        _QRTR_PORT_CACHE.clear()
        _QRTR_CACHE_TS = 0.0


def _refresh_qrtr_cache(node: int = NODE_MPSS) -> None:
    global _QRTR_CACHE_TS
    out = subprocess.check_output(["qrtr-lookup"], text=True, stderr=subprocess.DEVNULL)
    found: dict[tuple[int, int], int] = {}
    for line in out.splitlines():
        parts = line.split()
        if len(parts) >= 5 and parts[0].isdigit() and parts[3].isdigit() and parts[4].isdigit():
            found[(int(parts[3]), int(parts[0]))] = int(parts[4])
    _QRTR_PORT_CACHE.update(found)
    _QRTR_CACHE_TS = time.monotonic()


def ensure_mhi0_qrtr(node: int = NODE_MPSS) -> None:
    """Safely rebind mhi0_IPCR (never Wi-Fi mhi1_IPCR) if MPSS QMI services are missing."""
    global _QRTR_CACHE_TS
    with _QRTR_LOCK:
        if (node, SVC_UIM) in _QRTR_PORT_CACHE and (time.monotonic() - _QRTR_CACHE_TS) < _QRTR_CACHE_TTL:
            return
        try:
            _refresh_qrtr_cache(node)
            if (node, SVC_UIM) in _QRTR_PORT_CACHE:
                return
        except Exception:
            pass

        unbind = "/sys/bus/mhi/drivers/qcom_mhi_qrtr/unbind"
        bind = "/sys/bus/mhi/drivers/qcom_mhi_qrtr/bind"
        if os.path.exists(unbind) and os.path.exists("/sys/bus/mhi/devices/mhi0_IPCR"):
            try:
                with open(unbind, "w", encoding="utf-8") as fh:
                    fh.write("mhi0_IPCR")
                time.sleep(0.25)
                with open(bind, "w", encoding="utf-8") as fh:
                    fh.write("mhi0_IPCR")
                time.sleep(1.0)
                _QRTR_PORT_CACHE.clear()
                _QRTR_CACHE_TS = 0.0
                try:
                    _refresh_qrtr_cache(node)
                except Exception:
                    pass
            except OSError:
                pass


def find_qrtr_port(service_id: int, node: int = NODE_MPSS) -> int:
    now = time.monotonic()
    with _QRTR_LOCK:
        if (now - _QRTR_CACHE_TS) < _QRTR_CACHE_TTL and (node, service_id) in _QRTR_PORT_CACHE:
            return _QRTR_PORT_CACHE[(node, service_id)]
    ensure_mhi0_qrtr(node)
    with _QRTR_LOCK:
        if (node, service_id) not in _QRTR_PORT_CACHE:
            _refresh_qrtr_cache(node)
        port = _QRTR_PORT_CACHE.get((node, service_id))
        if port is not None:
            return port
    raise RuntimeError(f"QRTR service {service_id} not found on node {node}")


def pack_tlvs(tlvs: list[tuple[int, bytes]]) -> bytes:
    return b"".join(struct.pack("<BH", t, len(v)) + v for t, v in tlvs)


def parse_tlvs(payload: bytes) -> dict[int, bytes]:
    result: dict[int, bytes] = {}
    idx = 0
    while idx + 3 <= len(payload):
        t, length = struct.unpack_from("<BH", payload, idx)
        idx += 3
        result[t] = payload[idx : idx + length]
        idx += length
    return result


class QmiServiceSocket:
    """Lightweight QMI-over-QRTR RPC socket."""

    def __init__(self, service_id: int, node: int = NODE_MPSS, timeout: float = 8.0) -> None:
        self.service_id = service_id
        self.node = node
        self.port = find_qrtr_port(service_id, node)
        self.sock = socket.socket(AF_QIPCRTR, SOCK_DGRAM)
        self.sock.settimeout(timeout)
        self._txn = 1

    def close(self) -> None:
        try:
            self.sock.close()
        except Exception:
            pass

    def rpc(
        self, msg_id: int, tlvs: list[tuple[int, bytes]] | None = None
    ) -> tuple[int, int, dict[int, bytes]]:
        txn = self._txn
        self._txn = (self._txn % 0xFFFE) + 1
        body = pack_tlvs(tlvs or [])
        hdr = struct.pack("<BHHH", 0x00, txn, msg_id, len(body))
        orig_timeout = self.sock.gettimeout()
        effective_timeout = orig_timeout if orig_timeout is not None and orig_timeout > 0 else 8.0
        try:
            self.sock.sendto(hdr + body, (self.node, self.port))
        except OSError:
            invalidate_qrtr_cache()
            raise

        deadline = time.monotonic() + effective_timeout
        try:
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    invalidate_qrtr_cache()
                    raise TimeoutError(f"QMI svc={self.service_id} msg=0x{msg_id:04x} timed out")
                self.sock.settimeout(remaining)
                try:
                    pkt, _ = self.sock.recvfrom(16384)
                except socket.timeout as exc:
                    invalidate_qrtr_cache()
                    raise TimeoutError(
                        f"QMI svc={self.service_id} msg=0x{msg_id:04x} timed out"
                    ) from exc
                except OSError:
                    invalidate_qrtr_cache()
                    raise
                if len(pkt) < 7:
                    continue
                flags, rtxn, rmsg, rlen = struct.unpack_from("<BHHH", pkt, 0)
                if flags == 0x02 and rtxn == txn and rmsg == msg_id:
                    parsed = parse_tlvs(pkt[7 : 7 + rlen])
                    if 0x02 in parsed and len(parsed[0x02]) >= 4:
                        rc, err = struct.unpack_from("<HH", parsed[0x02], 0)
                    else:
                        rc, err = (1, 0xFFFF)
                    return rc, err, parsed
        finally:
            try:
                self.sock.settimeout(orig_timeout)
            except OSError:
                pass

    def recv_indication(self, timeout: float = 0.5) -> tuple[int, dict[int, bytes]] | None:
        old_timeout = self.sock.gettimeout()
        self.sock.settimeout(timeout)
        try:
            pkt, _ = self.sock.recvfrom(16384)
            if len(pkt) < 7:
                return None
            flags, _rtxn, rmsg, rlen = struct.unpack_from("<BHHH", pkt, 0)
            if flags == 0x04:  # QMI Indication
                return rmsg, parse_tlvs(pkt[7 : 7 + rlen])
            return None
        except socket.timeout:
            return None
        finally:
            self.sock.settimeout(old_timeout)


def query_nas_slot_status(slot: int, node: int = NODE_MPSS) -> dict[str, Any]:
    """Query live 5G/4G/3G signal and serving system for primary SIM slot 1 via QMI NAS."""
    if slot != 1:
        return {
            "registration": "unavailable",
            "error": "QMI NAS over raw QRTR only supports primary subscription (slot 1)",
        }
    client = QmiServiceSocket(SVC_NAS, node=node, timeout=4.0)
    try:
        rc_ss, _, res_ss = client.rpc(0x0024)  # GET_SERVING_SYSTEM
        rc_si, _, res_si = client.rpc(0x004F)  # GET_SIGNAL_INFO

        reg_map = {
            0: "not-registered",
            1: "registered",
            2: "searching",
            3: "registration-denied",
            4: "unknown",
        }
        reg_state = "unknown"
        cs_attached = False
        ps_attached = False
        if rc_ss == 0 and 0x01 in res_ss and len(res_ss[0x01]) >= 4:
            reg_code, cs_code, ps_code = res_ss[0x01][0], res_ss[0x01][1], res_ss[0x01][2]
            reg_state = reg_map.get(reg_code, f"state-{reg_code}")
            cs_attached = cs_code == 1
            ps_attached = ps_code == 1

        mcc = ""
        mnc = ""
        operator = ""
        if rc_ss == 0 and 0x12 in res_ss and len(res_ss[0x12]) >= 5:
            mcc_n, mnc_n, desc_len = struct.unpack_from("<HHB", res_ss[0x12], 0)
            mcc = str(mcc_n)
            mnc = f"{mnc_n:02d}"
            operator = res_ss[0x12][5 : 5 + desc_len].decode("utf-8", errors="ignore").strip()

        rat = ""
        rsrp: int | None = None
        rsrq: int | None = None
        snr: float | None = None
        if rc_si == 0:
            # 5G NR5G Signal Strength: TLV 0x17 = (s16 rsrp, s16 snr*10), TLV 0x18 = (s16 rsrq)
            if 0x17 in res_si and len(res_si[0x17]) >= 4:
                rat = "5G NR"
                rsrp_v, snr_raw = struct.unpack_from("<hh", res_si[0x17], 0)
                if rsrp_v != -32768:
                    rsrp = rsrp_v
                if snr_raw != -32768:
                    snr = round(snr_raw / 10.0, 1)
                if 0x18 in res_si and len(res_si[0x18]) >= 2:
                    rsrq_v, = struct.unpack_from("<h", res_si[0x18], 0)
                    if rsrq_v != -32768:
                        rsrq = rsrq_v
            # LTE Signal Strength: TLV 0x14 = (s8 rssi, s8 rsrq, s16 rsrp, s16 snr*10)
            elif 0x14 in res_si and len(res_si[0x14]) >= 6:
                rat = "4G LTE"
                _rssi, rsrq_b, rsrp_v, snr_raw = struct.unpack_from("<bbhh", res_si[0x14], 0)
                if rsrp_v != -32768 and -160 <= rsrp_v <= 0:
                    rsrp = rsrp_v
                if rsrq_b != -128 and -40 <= rsrq_b <= 0:
                    rsrq = rsrq_b
                if snr_raw != -32768 and -500 <= snr_raw <= 500:
                    snr = round(snr_raw / 10.0, 1)

        return {
            "registration": reg_state,
            "cs_attached": cs_attached,
            "ps_attached": ps_attached,
            "mcc": mcc,
            "mnc": mnc,
            "operator": operator,
            "rat": rat,
            "rsrp_dbm": rsrp,
            "rsrq_db": rsrq,
            "snr_db": snr,
        }
    except Exception as exc:
        return {"registration": "unavailable", "error": str(exc)}
    finally:
        client.close()


def _decode_ef_msisdn_record(raw: bytes) -> str:
    """Decode a 3GPP TS 31.102 EF_MSISDN (0x6F40) record into a phone number string."""
    if len(raw) < 14:
        return ""
    tail = raw[-14:]
    bcd_len = tail[0]
    if bcd_len == 0xFF or bcd_len < 2 or bcd_len > 11:
        return ""
    ton_npi = tail[1]
    bcd = tail[2 : 2 + (bcd_len - 1)]
    digits: list[str] = []
    done = False
    for byte in bcd:
        lo = byte & 0x0F
        hi = (byte >> 4) & 0x0F
        for nib in (lo, hi):
            if nib == 0x0F:
                done = True
                break
            if nib <= 9:
                digits.append(str(nib))
            elif nib == 0x0A:
                digits.append("*")
            elif nib == 0x0B:
                digits.append("#")
        if done:
            break
    number = "".join(digits)
    if not number:
        return ""
    if (ton_npi & 0x70) == 0x10:
        return f"+{number}"
    return number


def read_slot_msisdn_ex(slot: int, node: int = NODE_MPSS) -> tuple[bool, str]:
    """Read EF_MSISDN (0x6F40) from the active SIM/eSIM profile via QMI UIM.

    Returns (session_ready, msisdn). session_ready is True when the USIM/SIM
    provisioning session answered QMI_UIM_READ_RECORD with rc=0, even if the
    file record itself is blank (all 0xFF). Falls back to CARD_ON_SLOT_1/2
    so EF_MSISDN can still be read even while a GW provisioning session is
    unprovisioned or re-initializing.
    """
    if slot not in (1, 2):
        return False, ""
    prov_sess = 0 if slot == 1 else 2  # 0=PRIMARY_GW_PROVISIONING, 2=SECONDARY_GW_PROVISIONING
    card_sess = 6 if slot == 1 else 7  # 6=CARD_ON_SLOT_1, 7=CARD_ON_SLOT_2
    client = QmiServiceSocket(SVC_UIM, node=node, timeout=1.5)
    session_ready = False
    try:
        # 1. Try active GW provisioning session (USIM 3F00/7FFF, then DF_TELECOM 3F00/7F10)
        for path_le in (b"\x00\x3f\xff\x7f", b"\x00\x3f\x10\x7f"):
            tlv_sess = struct.pack("<BB", prov_sess, 0)
            tlv_file = struct.pack("<HB", 0x6F40, len(path_le)) + path_le
            tlv_read = struct.pack("<HH", 1, 0)
            rc, _err, res = client.rpc(0x0021, [(0x01, tlv_sess), (0x02, tlv_file), (0x03, tlv_read)])
            if rc == 0 and 0x11 in res and len(res[0x11]) >= 16:
                session_ready = True
                number = _decode_ef_msisdn_record(res[0x11][2:])
                if number:
                    return True, number

        # 2. Fallback: direct card-level read on DF_TELECOM (works even when GW session is absent)
        path_telecom = b"\x00\x3f\x10\x7f"
        tlv_sess = struct.pack("<BB", card_sess, 0)
        tlv_file = struct.pack("<HB", 0x6F40, len(path_telecom)) + path_telecom
        tlv_read = struct.pack("<HH", 1, 0)
        rc, _err, res = client.rpc(0x0021, [(0x01, tlv_sess), (0x02, tlv_file), (0x03, tlv_read)])
        if rc == 0 and 0x11 in res and len(res[0x11]) >= 16:
            number = _decode_ef_msisdn_record(res[0x11][2:])
            if number:
                return session_ready, number

        return session_ready, ""
    except Exception:
        return session_ready, ""
    finally:
        client.close()


def read_slot_msisdn(slot: int, node: int = NODE_MPSS) -> str:
    """Read EF_MSISDN (0x6F40) from the active SIM/eSIM profile in slot 1 or 2 via QMI UIM."""
    _, number = read_slot_msisdn_ex(slot, node=node)
    return number


def power_cycle_sim_slot(slot: int, node: int = NODE_MPSS, off_seconds: float = 0.8) -> bool:
    """Power-cycle a single physical SIM/eUICC slot via QMI UIM (0x0030 POWER_DOWN -> 0x0031 POWER_UP).

    Forces Qualcomm MPSS/MMGSDI to drop cached EF_ICCID/EF_MSISDN and re-initialize the newly
    enabled eSIM profile without rebooting the modem or disrupting the other SIM slot.
    """
    if slot not in (1, 2):
        return False
    ensure_mhi0_qrtr(node)
    slot_tlv = [(0x01, struct.pack("<B", slot))]
    powered_off = False
    client = QmiServiceSocket(SVC_UIM, node=node, timeout=8.0)
    try:
        rc_off, err_off, _ = client.rpc(0x0030, slot_tlv)
        if rc_off != 0 and err_off != 0x001A:  # 0x001A = QMI_ERR_NO_EFFECT
            raise RuntimeError(f"QMI UIM power down failed (rc={rc_off}, err=0x{err_off:x})")
        powered_off = True
        time.sleep(max(0.3, off_seconds))
        rc_on, err_on, _ = client.rpc(0x0031, slot_tlv)
        if rc_on != 0 and err_on != 0x001A:
            raise RuntimeError(f"QMI UIM power up failed (rc={rc_on}, err=0x{err_on:x})")
        return True
    except Exception:
        if not powered_off:
            subprocess.run(
                ["qmicli", "-d", f"qrtr://{node}", f"--uim-sim-power-off={slot}"],
                capture_output=True,
                text=True,
                timeout=10.0,
                check=False,
            )
            time.sleep(max(0.3, off_seconds))
        on_res = subprocess.run(
            ["qmicli", "-d", f"qrtr://{node}", f"--uim-sim-power-on={slot}"],
            capture_output=True,
            text=True,
            timeout=10.0,
            check=False,
        )
        return on_res.returncode == 0
    finally:
        client.close()


def register_uim_events(client: QmiServiceSocket) -> dict[str, bool]:
    """Subscribe a QMI UIM socket to card-status, physical-slot-status, and per-slot REFRESH events.

    Uses message IDs and TLVs verified directly against SDX55M via `qmicli -v`:
    - 0x002E QMI_UIM_REGISTER_EVENTS: TLV 0x01 = u32 mask (0x01 card-status | 0x10 physical-slot-status)
    - 0x0044 QMI_UIM_REFRESH_REGISTER_ALL: TLV 0x01 = (session_type, 0), TLV 0x02 = u8 register_flag=1
      (passive refresh notifications without blocking modem refresh execution)
    """
    status = {"events": False, "refresh_slot1": False, "refresh_slot2": False}
    try:
        rc, _err, _res = client.rpc(0x002E, [(0x01, struct.pack("<I", 0x00000011))])
        status["events"] = rc == 0
    except Exception:
        pass

    for key, sess_type in (("refresh_slot1", 6), ("refresh_slot2", 7)):
        try:
            rc, _err, _res = client.rpc(
                0x0044,
                [(0x01, struct.pack("<BB", sess_type, 0)), (0x02, struct.pack("<B", 1))],
            )
            status[key] = rc == 0
        except Exception:
            pass
    return status
