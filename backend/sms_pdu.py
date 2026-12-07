"""3GPP TS 23.040 SMS PDU encoder and decoder (GSM-7, UCS-2/UTF-16BE, multipart UDH)."""

from __future__ import annotations

import datetime
import hashlib
import random
from dataclasses import dataclass, field
from typing import Any

# Standard GSM 03.38 7-bit default alphabet
GSM7_BASIC = (
    "@£$¥èéùìòÇ\nØø\rÅåΔ_ΦΓΛΩΠΨΣΘΞ\x1bÆæßÉ !\"#¤%&'()*+,-./0123456789:;<=>?"
    "¡ABCDEFGHIJKLMNOPQRSTUVWXYZÄÖÑÜ§¿abcdefghijklmnopqrstuvwxyzäöñüà"
)

GSM7_EXT = {
    0x0A: "\f",
    0x14: "^",
    0x28: "{",
    0x29: "}",
    0x2F: "\\",
    0x3C: "[",
    0x3D: "~",
    0x3E: "]",
    0x40: "|",
    0x65: "€",
}

GSM7_ENCODE_BASIC = {ch: idx for idx, ch in enumerate(GSM7_BASIC) if ch != "\x1b"}
GSM7_ENCODE_EXT = {ch: code for code, ch in GSM7_EXT.items()}


@dataclass
class DecodedSMS:
    sender: str
    text: str
    timestamp: str
    concat_ref: int | None = None
    concat_total: int = 1
    concat_seq: int = 1
    storage_indices: list[int] = field(default_factory=list)
    raw_digest: str = ""
    segment_digests: list[str] = field(default_factory=list)


def _decode_semi_octets(raw: bytes, digits_count: int | None = None) -> str:
    out = []
    for byte in raw:
        lo = byte & 0x0F
        hi = (byte >> 4) & 0x0F
        if lo <= 9:
            out.append(str(lo))
        elif lo == 0x0A:
            out.append("*")
        elif lo == 0x0B:
            out.append("#")
        if hi <= 9:
            out.append(str(hi))
        elif hi == 0x0A:
            out.append("*")
        elif hi == 0x0B:
            out.append("#")
    text = "".join(out)
    return text[:digits_count] if digits_count is not None else text


def _encode_semi_octets(digits: str) -> bytes:
    cleaned = "".join(ch for ch in digits if ch.isdigit() or ch in "*#")
    if len(cleaned) % 2 == 1:
        cleaned += "F"
    out = bytearray()
    nibble_map = {"*": 0xA, "#": 0xB, "F": 0xF}
    for i in range(0, len(cleaned), 2):
        lo = nibble_map[cleaned[i]] if cleaned[i] in nibble_map else int(cleaned[i])
        hi = nibble_map[cleaned[i + 1]] if cleaned[i + 1] in nibble_map else int(cleaned[i + 1])
        out.append((hi << 4) | lo)
    return bytes(out)


def _unpack_gsm7(data: bytes, septet_count: int, skip_bits: int = 0) -> str:
    septets: list[int] = []
    bit_pos = skip_bits
    total_bits = len(data) * 8
    while len(septets) < septet_count and bit_pos + 7 <= total_bits:
        val = 0
        for b in range(7):
            byte_idx = (bit_pos + b) // 8
            bit_idx = (bit_pos + b) % 8
            if data[byte_idx] & (1 << bit_idx):
                val |= 1 << b
        septets.append(val)
        bit_pos += 7

    chars: list[str] = []
    escaped = False
    for code in septets:
        if escaped:
            chars.append(GSM7_EXT.get(code, " "))
            escaped = False
        elif code == 0x1B:
            escaped = True
        elif code < len(GSM7_BASIC):
            chars.append(GSM7_BASIC[code])
    return "".join(chars)


def _pack_gsm7(septets: list[int], pad_bits: int = 0) -> bytes:
    total_bits = pad_bits + len(septets) * 7
    out = bytearray((total_bits + 7) // 8)
    bit_pos = pad_bits
    for code in septets:
        for b in range(7):
            if code & (1 << b):
                out[bit_pos // 8] |= 1 << (bit_pos % 8)
            bit_pos += 1
    return bytes(out)


def _decode_scts(raw: bytes) -> str:
    if len(raw) < 7:
        return ""
    parts: list[int] = []
    for b in raw[:6]:
        lo = b & 0x0F
        hi = (b >> 4) & 0x0F
        if lo > 9 or hi > 9:
            return ""
        parts.append(lo * 10 + hi)
    year, month, day, hour, minute, second = parts
    if not (0 <= hour <= 23 and 0 <= minute <= 59 and 0 <= second <= 59):
        return ""
    try:
        datetime.date(2000 + year, month, day)
    except ValueError:
        return ""
    tz_byte = raw[6]
    tz_lo = tz_byte & 0x07
    tz_hi = (tz_byte >> 4) & 0x0F
    if tz_lo > 9 or tz_hi > 9:
        return ""
    sign = "-" if (tz_byte & 0x08) else "+"
    tz_q = tz_lo * 10 + tz_hi
    if tz_q > 56:  # max valid UTC offset is +-14:00 (56 quarter-hours)
        return ""
    tz_h, tz_m = divmod(tz_q * 15, 60)
    return f"20{year:02d}-{month:02d}-{day:02d}T{hour:02d}:{minute:02d}:{second:02d}{sign}{tz_h:02d}:{tz_m:02d}"


def _dcs_to_coding(dcs: int) -> int:
    """Map 3GPP TS 23.038 Data Coding Scheme byte to (0=GSM-7, 1=8-bit, 2=UCS-2)."""
    if (dcs & 0xC0) in (0x00, 0x40):
        return (dcs >> 2) & 0x03
    if (dcs & 0xF0) == 0xE0:
        return 2
    if (dcs & 0xF0) == 0xF0:
        return 1 if (dcs & 0x04) else 0
    return 0


def decode_sms_deliver_pdu(pdu: bytes) -> DecodedSMS:
    """Decode a 3GPP SMS-DELIVER PDU (with leading SMSC length byte)."""
    if len(pdu) < 8:
        raise ValueError("PDU too short")
    idx = 0
    smsc_len = pdu[idx]
    idx += 1 + smsc_len
    if idx + 3 > len(pdu):
        raise ValueError("Invalid SMSC length or truncated PDU header")

    first_octet = pdu[idx]
    idx += 1
    has_udhi = bool(first_octet & 0x40)

    # Originating address
    oa_len = pdu[idx]
    oa_toa = pdu[idx + 1]
    idx += 2
    oa_bytes_len = (oa_len + 1) // 2
    if idx + oa_bytes_len + 10 > len(pdu):
        raise ValueError("Truncated SMS-DELIVER PDU")
    oa_raw = pdu[idx : idx + oa_bytes_len]
    idx += oa_bytes_len

    ton = (oa_toa >> 4) & 0x07
    if ton == 5:  # Alphanumeric sender ID (GSM-7 packed)
        sender = _unpack_gsm7(oa_raw, (oa_len * 4) // 7).strip()
    else:
        digits = _decode_semi_octets(oa_raw, oa_len)
        sender = f"+{digits}" if ton == 1 and digits else digits

    _pid = pdu[idx]
    dcs = pdu[idx + 1]
    idx += 2
    timestamp = _decode_scts(pdu[idx : idx + 7])
    idx += 7
    udl = pdu[idx]
    idx += 1
    ud = pdu[idx:]

    concat_ref: int | None = None
    concat_total = 1
    concat_seq = 1
    udh_bytes = 0

    if has_udhi and len(ud) >= 1:
        udhl = ud[0]
        udh_bytes = min(1 + udhl, len(ud))
        pos = 1
        while pos + 2 <= udh_bytes:
            iei = ud[pos]
            iedl = ud[pos + 1]
            if pos + 2 + iedl > udh_bytes:
                break
            ied = ud[pos + 2 : pos + 2 + iedl]
            if iei == 0x00 and len(ied) >= 3:
                concat_ref, concat_total, concat_seq = ied[0], ied[1], ied[2]
            elif iei == 0x08 and len(ied) >= 4:
                concat_ref = (ied[0] << 8) | ied[1]
                concat_total, concat_seq = ied[2], ied[3]
            pos += 2 + iedl

    # Determine coding from DCS (3GPP TS 23.038: 00xx, 01xx auto-delete, 1110xxxx, 1111xxxx)
    coding = _dcs_to_coding(dcs)
    if coding == 2:  # UCS-2 (UTF-16BE)
        ud_end = min(udl, len(ud))
        payload = ud[udh_bytes:ud_end] if udh_bytes < ud_end else b""
        text = payload.decode("utf-16-be", errors="replace")
    elif coding == 1:  # 8-bit binary / UTF-8 fallback
        ud_end = min(udl, len(ud))
        payload = ud[udh_bytes:ud_end] if udh_bytes < ud_end else b""
        text = payload.decode("utf-8", errors="replace")
    else:  # GSM 7-bit
        if udh_bytes > 0:
            header_septets = (udh_bytes * 8 + 6) // 7
            fill_bits = (header_septets * 7) - (udh_bytes * 8)
            msg_septets = max(0, udl - header_septets)
            text = _unpack_gsm7(ud[udh_bytes:], msg_septets, skip_bits=fill_bits)
        else:
            text = _unpack_gsm7(ud, udl, skip_bits=0)

    digest = hashlib.sha256(pdu).hexdigest()[:24]
    return DecodedSMS(
        sender=sender or "Unknown",
        text=text,
        timestamp=timestamp,
        concat_ref=concat_ref,
        concat_total=concat_total,
        concat_seq=concat_seq,
        raw_digest=digest,
        segment_digests=[digest],
    )


def _to_gsm7_septets(text: str) -> list[int] | None:
    septets: list[int] = []
    for ch in text:
        if ch in GSM7_ENCODE_BASIC:
            septets.append(GSM7_ENCODE_BASIC[ch])
        elif ch in GSM7_ENCODE_EXT:
            septets.append(0x1B)
            septets.append(GSM7_ENCODE_EXT[ch])
        else:
            return None
    return septets


def _split_gsm7_chunks(septets: list[int], max_len: int = 153) -> list[list[int]]:
    """Split GSM-7 septets without severing a 0x1B extension escape across segments."""
    chunks: list[list[int]] = []
    i = 0
    n = len(septets)
    while i < n:
        end = min(i + max_len, n)
        if end < n and end > i + 1 and septets[end - 1] == 0x1B:
            end -= 1
        chunks.append(septets[i:end])
        i = end
    return chunks


def _split_ucs2_chunks(raw_u16: bytes, max_bytes: int = 134) -> list[bytes]:
    """Split UTF-16BE bytes without severing a UTF-16 surrogate pair across segments."""
    chunks: list[bytes] = []
    i = 0
    n = len(raw_u16)
    while i < n:
        end = min(i + max_bytes, n)
        if (end - i) % 2 == 1:
            end -= 1
        if end < n and end - i >= 4:
            last_unit = (raw_u16[end - 2] << 8) | raw_u16[end - 1]
            if 0xD800 <= last_unit <= 0xDBFF:
                end -= 2
        chunks.append(raw_u16[i:end])
        i = end
    return chunks


def encode_sms_submit_pdus(destination: str, text: str) -> list[bytes]:
    """Encode a 3GPP SMS-SUBMIT PDU list (supports GSM-7 and UCS-2 + multipart UDH)."""
    dest = destination.strip().replace(" ", "").replace("-", "")
    is_intl = dest.startswith("+")
    digits = dest[1:] if is_intl else dest
    if not digits or not all(ch.isdigit() or ch in "*#" for ch in digits):
        raise ValueError(f"Invalid destination phone number: {destination!r}")

    toa = 0x91 if is_intl else 0x81
    da_bytes = _encode_semi_octets(digits)
    da_hdr = bytes([len(digits), toa]) + da_bytes

    gsm7 = _to_gsm7_septets(text)
    pdus: list[bytes] = []
    ref = random.randint(1, 255)

    if gsm7 is not None:
        dcs = 0x00
        if len(gsm7) <= 160:
            ud = _pack_gsm7(gsm7)
            pdu = bytes([0x00, 0x11, 0x00]) + da_hdr + bytes([0x00, dcs, 0xAA, len(gsm7)]) + ud
            pdus.append(pdu)
        else:
            # Multipart GSM-7: 6-byte UDH takes 7 septets -> max 153 septets/part
            chunks = _split_gsm7_chunks(gsm7, max_len=153)
            total = len(chunks)
            if total > 255:
                raise ValueError(f"Message too long ({total} segments; 3GPP UDH limit is 255)")
            for seq, chunk in enumerate(chunks, start=1):
                udh = bytes([0x05, 0x00, 0x03, ref, total, seq])
                udl = 7 + len(chunk)
                ud = udh + _pack_gsm7(chunk, pad_bits=1)
                pdu = bytes([0x00, 0x51, 0x00]) + da_hdr + bytes([0x00, dcs, 0xAA, udl]) + ud
                pdus.append(pdu)
    else:
        dcs = 0x08  # UCS-2 (UTF-16BE)
        raw_u16 = text.encode("utf-16-be")
        if len(raw_u16) <= 140:
            pdu = bytes([0x00, 0x11, 0x00]) + da_hdr + bytes([0x00, dcs, 0xAA, len(raw_u16)]) + raw_u16
            pdus.append(pdu)
        else:
            # Multipart UCS-2: 6-byte UDH -> max 134 bytes (67 code units) per part
            chunks = _split_ucs2_chunks(raw_u16, max_bytes=134)
            total = len(chunks)
            if total > 255:
                raise ValueError(f"Message too long ({total} segments; 3GPP UDH limit is 255)")
            for seq, chunk in enumerate(chunks, start=1):
                udh = bytes([0x05, 0x00, 0x03, ref, total, seq])
                ud = udh + chunk
                pdu = bytes([0x00, 0x51, 0x00]) + da_hdr + bytes([0x00, dcs, 0xAA, len(ud)]) + ud
                pdus.append(pdu)

    return pdus


class MultipartAssembler:
    """Reassembles concatenated multipart SMS PDUs and tracks all segment storage indices."""

    def __init__(self, ttl_seconds: float = 90.0) -> None:
        self._ttl = ttl_seconds
        self._buckets: dict[tuple[int, str, int, int], dict[str, Any]] = {}

    def feed(
        self,
        slot: int,
        msg: DecodedSMS,
        now: float,
        mem_index: int | None = None,
    ) -> DecodedSMS | None:
        if (
            msg.concat_total <= 1
            or msg.concat_ref is None
            or not (1 <= msg.concat_seq <= msg.concat_total)
        ):
            indices = [mem_index] if mem_index is not None else list(msg.storage_indices)
            seg_digests = (
                list(msg.segment_digests)
                if msg.segment_digests
                else ([msg.raw_digest] if msg.raw_digest else [])
            )
            return DecodedSMS(
                sender=msg.sender,
                text=msg.text,
                timestamp=msg.timestamp,
                storage_indices=indices,
                raw_digest=msg.raw_digest,
                segment_digests=seg_digests,
            )
        key = (slot, msg.sender, msg.concat_ref, msg.concat_total)
        bucket = self._buckets.setdefault(
            key,
            {
                "parts": {},
                "indices": set(),
                "digests": {},
                "all_digests": set(),
                "timestamp": msg.timestamp,
                "created": now,
            },
        )
        bucket["parts"][msg.concat_seq] = msg.text
        if mem_index is not None:
            bucket["indices"].add(mem_index)
        if msg.raw_digest:
            bucket["digests"][msg.concat_seq] = msg.raw_digest
            bucket["all_digests"].add(msg.raw_digest)
        for d in msg.segment_digests:
            if d:
                bucket["all_digests"].add(d)
        if not bucket["timestamp"] and msg.timestamp:
            bucket["timestamp"] = msg.timestamp
        if len(bucket["parts"]) >= msg.concat_total:
            combined = "".join(
                bucket["parts"].get(i, "") for i in range(1, msg.concat_total + 1)
            )
            indices = sorted(bucket["indices"])
            digest_parts = [bucket["digests"].get(i, "") for i in range(1, msg.concat_total + 1)]
            raw_digest = (
                hashlib.sha256("|".join(digest_parts).encode("ascii")).hexdigest()[:24]
                if any(digest_parts)
                else ""
            )
            seg_digests = sorted(bucket["all_digests"])
            ts = bucket["timestamp"]
            self._buckets.pop(key, None)
            return DecodedSMS(
                sender=msg.sender,
                text=combined,
                timestamp=ts,
                storage_indices=indices,
                raw_digest=raw_digest,
                segment_digests=seg_digests,
            )
        return None

    def flush_expired(self, now: float) -> list[tuple[int, DecodedSMS]]:
        ready: list[tuple[int, DecodedSMS]] = []
        expired_keys = [
            key for key, b in self._buckets.items() if now - b["created"] >= self._ttl
        ]
        for key in expired_keys:
            b = self._buckets.pop(key)
            slot, sender, _, total = key
            combined = "".join(b["parts"].get(i, "") for i in range(1, total + 1))
            indices = sorted(b["indices"])
            digest_parts = [b["digests"].get(i, "") for i in range(1, total + 1)]
            raw_digest = (
                hashlib.sha256("|".join(digest_parts).encode("ascii")).hexdigest()[:24]
                if any(digest_parts)
                else ""
            )
            seg_digests = sorted(b["all_digests"])
            ready.append(
                (
                    slot,
                    DecodedSMS(
                        sender=sender,
                        text=combined,
                        timestamp=b["timestamp"],
                        storage_indices=indices,
                        raw_digest=raw_digest,
                        segment_digests=seg_digests,
                    ),
                )
            )
        return ready
