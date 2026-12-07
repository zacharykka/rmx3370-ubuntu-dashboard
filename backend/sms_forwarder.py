"""Multi-channel SMS forwarding engine (Webhook, Telegram, Bark, Feishu, DingTalk, WeCom, SMTP)."""

from __future__ import annotations

import logging
import smtplib
import threading
import time
import urllib.parse
from email.message import EmailMessage
from typing import Any

import requests

from .db import DashboardDB

logger = logging.getLogger("rmx3370.forwarder")

SUPPORTED_CHANNELS = (
    "webhook",
    "telegram",
    "bark",
    "feishu",
    "dingtalk",
    "wecom",
    "smtp",
)


def _parse_bool(value: Any, default: bool = True) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        low = value.strip().lower()
        if low in ("1", "true", "yes", "on"):
            return True
        if low in ("0", "false", "no", "off", ""):
            return False
    return default


class SmsForwarder:
    RETRY_BACKOFF_SECONDS = (15.0, 60.0, 180.0, 600.0, 1800.0)

    def __init__(self, db: DashboardDB) -> None:
        self.db = db
        self._stop_event = threading.Event()
        self._wake_event = threading.Event()
        self._retry_lock = threading.Lock()
        self._retry_state: dict[int, tuple[int, float]] = {}
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._wake_event.set()
        self._thread = threading.Thread(
            target=self._worker_loop, name="sms-forwarder-worker", daemon=True
        )
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        self._wake_event.set()
        if self._thread:
            self._thread.join(timeout=3.0)

    def enqueue_sms(self, sms: dict[str, Any]) -> None:
        """Non-blocking trigger so SMS sync never blocks on external webhook/SMTP I/O."""
        sms_id = sms.get("id")
        if sms_id is not None:
            with self._retry_lock:
                self._retry_state.pop(int(sms_id), None)
        if self._thread and self._thread.is_alive():
            self._wake_event.set()
        else:
            self.forward_sms(sms)

    def matches_rule(self, rule: dict[str, Any], sms: dict[str, Any]) -> bool:
        if not rule.get("enabled"):
            return False
        filter_slot = int(rule.get("filter_slot") or 0)
        if filter_slot in (1, 2) and int(sms.get("slot") or 1) != filter_slot:
            return False
        sender_pat = (rule.get("filter_sender") or "").strip().lower()
        if sender_pat and sender_pat not in str(sms.get("number", "")).lower():
            return False
        kw_pat = (rule.get("filter_keyword") or "").strip().lower()
        if kw_pat:
            keywords = [k.strip() for k in kw_pat.split(",") if k.strip()]
            text_lower = str(sms.get("text", "")).lower()
            if keywords and not any(k in text_lower for k in keywords):
                return False
        return True

    def format_summary(self, sms: dict[str, Any]) -> tuple[str, str]:
        slot = sms.get("slot") or 1
        sender = sms.get("number") or "Unknown"
        raw_ts = sms.get("sms_timestamp") or ""
        ts = raw_ts.replace("T", " ") if "T" in raw_ts else raw_ts
        text = sms.get("text") or ""
        title = f"[SIM {slot}] SMS from {sender}"
        body = f"From: {sender}\nSIM: Slot {slot}\nTime: {ts}\n\n{text}"
        return title, body

    def dispatch_to_rule(self, rule: dict[str, Any], sms: dict[str, Any]) -> tuple[bool, str]:
        channel = rule.get("channel", "")
        cfg = rule.get("config") or {}
        title, body = self.format_summary(sms)
        timeout = 12

        try:
            if channel == "webhook":
                url = str(cfg.get("url", "")).strip()
                if not url:
                    return False, "Missing webhook URL"
                headers = {"Content-Type": "application/json"}
                secret = str(cfg.get("secret", "")).strip()
                if secret:
                    headers["Authorization"] = f"Bearer {secret}"
                payload = {
                    "event": "sms.received",
                    "slot": sms.get("slot", 1),
                    "sender": sms.get("number", ""),
                    "text": sms.get("text", ""),
                    "timestamp": sms.get("sms_timestamp", ""),
                    "title": title,
                    "body": body,
                }
                resp = requests.post(url, json=payload, headers=headers, timeout=timeout)
                resp.raise_for_status()
                return True, f"HTTP {resp.status_code}"

            if channel == "telegram":
                token = str(cfg.get("bot_token", "")).strip()
                chat_id = str(cfg.get("chat_id", "")).strip()
                api_base = (
                    str(cfg.get("api_base") or "").strip() or "https://api.telegram.org"
                ).rstrip("/")
                if not token or not chat_id:
                    return False, "Missing Telegram bot_token or chat_id"
                resp = requests.post(
                    f"{api_base}/bot{token}/sendMessage",
                    json={"chat_id": chat_id, "text": f"{title}\n\n{body}"},
                    timeout=timeout,
                )
                resp.raise_for_status()
                try:
                    data = resp.json()
                except ValueError:
                    return False, f"Telegram returned non-JSON body (HTTP {resp.status_code})"
                if not isinstance(data, dict) or data.get("ok") is not True:
                    err_desc = data.get("description") if isinstance(data, dict) else data
                    return False, f"Telegram API error: {err_desc}"
                return True, f"HTTP {resp.status_code}"

            if channel == "bark":
                server = (
                    str(cfg.get("server_url") or "").strip() or "https://api.day.app"
                ).rstrip("/")
                device_key = str(cfg.get("device_key", "")).strip()
                if not device_key:
                    return False, "Missing Bark device_key"
                payload = {
                    "title": title,
                    "body": sms.get("text", ""),
                    "group": str(cfg.get("group") or "").strip() or "RMX3370-SMS",
                }
                resp = requests.post(f"{server}/{urllib.parse.quote(device_key)}", json=payload, timeout=timeout)
                resp.raise_for_status()
                try:
                    data = resp.json()
                except ValueError:
                    data = None
                if isinstance(data, dict) and "code" in data and data.get("code") != 200:
                    return False, f"Bark error (code={data.get('code')}): {data.get('message', '')}"
                return True, f"HTTP {resp.status_code}"

            if channel == "feishu":
                url = str(cfg.get("webhook_url", "")).strip()
                if not url:
                    return False, "Missing Feishu webhook_url"
                resp = requests.post(
                    url,
                    json={"msg_type": "text", "content": {"text": f"{title}\n{body}"}},
                    timeout=timeout,
                )
                resp.raise_for_status()
                try:
                    data = resp.json()
                except ValueError:
                    return False, f"Feishu returned non-JSON body (HTTP {resp.status_code})"
                if isinstance(data, dict):
                    code = data.get("code", data.get("StatusCode", 0))
                    if code != 0:
                        msg = data.get("msg") or data.get("StatusMessage") or str(data)
                        return False, f"Feishu error (code={code}): {msg}"
                return True, f"HTTP {resp.status_code}"

            if channel == "dingtalk":
                url = str(cfg.get("webhook_url", "")).strip()
                if not url:
                    return False, "Missing DingTalk webhook_url"
                resp = requests.post(
                    url,
                    json={"msgtype": "text", "text": {"content": f"{title}\n{body}"}},
                    timeout=timeout,
                )
                resp.raise_for_status()
                try:
                    data = resp.json()
                except ValueError:
                    return False, f"DingTalk returned non-JSON body (HTTP {resp.status_code})"
                if isinstance(data, dict) and data.get("errcode", 0) != 0:
                    return False, f"DingTalk error (errcode={data.get('errcode')}): {data.get('errmsg', '')}"
                return True, f"HTTP {resp.status_code}"

            if channel == "wecom":
                url = str(cfg.get("webhook_url", "")).strip()
                if not url:
                    return False, "Missing WeCom webhook_url"
                resp = requests.post(
                    url,
                    json={"msgtype": "text", "text": {"content": f"{title}\n{body}"}},
                    timeout=timeout,
                )
                resp.raise_for_status()
                try:
                    data = resp.json()
                except ValueError:
                    return False, f"WeCom returned non-JSON body (HTTP {resp.status_code})"
                if isinstance(data, dict) and data.get("errcode", 0) != 0:
                    return False, f"WeCom error (errcode={data.get('errcode')}): {data.get('errmsg', '')}"
                return True, f"HTTP {resp.status_code}"

            if channel == "smtp":
                host = str(cfg.get("host", "")).strip()
                use_ssl = _parse_bool(cfg.get("use_ssl"), default=True)
                raw_port = str(cfg.get("port") or "").strip()
                port = int(raw_port) if raw_port else (465 if use_ssl else 587)
                username = str(cfg.get("username", "")).strip()
                password = str(cfg.get("password", "")).strip()
                to_addr = str(cfg.get("to", "")).strip()
                if not host or not to_addr:
                    return False, "Missing SMTP host or recipient address"
                email_msg = EmailMessage()
                email_msg["Subject"] = title
                email_msg["From"] = username or "rmx3370@localhost"
                email_msg["To"] = to_addr
                email_msg.set_content(body)
                if use_ssl:
                    with smtplib.SMTP_SSL(host, port, timeout=timeout) as smtp:
                        if username and password:
                            smtp.login(username, password)
                        smtp.send_message(email_msg)
                else:
                    with smtplib.SMTP(host, port, timeout=timeout) as smtp:
                        smtp.starttls()
                        if username and password:
                            smtp.login(username, password)
                        smtp.send_message(email_msg)
                return True, "SMTP sent"

            return False, f"Unsupported channel: {channel}"
        except Exception as exc:
            return False, str(exc)

    def forward_sms(self, sms: dict[str, Any]) -> bool:
        rules = self.db.list_rules()
        sms_id = sms.get("id")
        matched_any = False
        all_ok = True
        for rule in rules:
            if not self.matches_rule(rule, sms):
                continue
            matched_any = True
            rule_id = rule.get("id")
            if (
                sms_id is not None
                and rule_id is not None
                and self.db.has_successful_forward_log(int(sms_id), int(rule_id))
            ):
                continue
            ok, detail = self.dispatch_to_rule(rule, sms)
            self.db.add_forward_log(
                sms_id=sms_id,
                rule_id=rule_id,
                rule_name=rule.get("name", ""),
                channel=rule.get("channel", ""),
                status="ok" if ok else "error",
                detail=detail,
            )
            if not ok:
                all_ok = False
                logger.warning("Forward rule '%s' failed: %s", rule.get("name"), detail)
        if sms_id is not None and (not matched_any or all_ok):
            self.db.mark_sms_forwarded(int(sms_id))
        if not matched_any:
            logger.debug("No enabled forward rule matched SMS id=%s", sms_id)
        return not matched_any or all_ok

    def process_pending(self) -> float | None:
        """Process unforwarded incoming SMS with exponential backoff. Returns seconds until next retry."""
        pending = self.db.get_unforwarded_incoming()
        pending_ids = {int(s["id"]) for s in pending}
        with self._retry_lock:
            for stale_id in [sid for sid in self._retry_state if sid not in pending_ids]:
                self._retry_state.pop(stale_id, None)
        now = time.monotonic()
        next_wait: float | None = None
        for sms in pending:
            if self._stop_event.is_set():
                break
            sms_id = int(sms["id"])
            with self._retry_lock:
                attempts, due_at = self._retry_state.get(sms_id, (0, 0.0))
            if due_at > now:
                wait = due_at - now
                next_wait = wait if next_wait is None else min(next_wait, wait)
                continue

            if self.forward_sms(sms):
                with self._retry_lock:
                    self._retry_state.pop(sms_id, None)
            else:
                if attempts >= len(self.RETRY_BACKOFF_SECONDS):
                    logger.warning(
                        "SMS id=%d exceeded max forward retries (%d); marking permanently failed",
                        sms_id,
                        attempts + 1,
                    )
                    self.db.mark_sms_forwarded(sms_id)
                    with self._retry_lock:
                        self._retry_state.pop(sms_id, None)
                else:
                    delay = self.RETRY_BACKOFF_SECONDS[attempts]
                    with self._retry_lock:
                        self._retry_state[sms_id] = (attempts + 1, time.monotonic() + delay)
                    next_wait = delay if next_wait is None else min(next_wait, delay)
        return next_wait

    def _worker_loop(self) -> None:
        while not self._stop_event.is_set():
            self._wake_event.clear()
            try:
                next_wait = self.process_pending()
            except Exception as exc:
                logger.debug("SMS forwarder worker error: %s", exc)
                next_wait = 15.0
            timeout = min(next_wait, 60.0) if next_wait is not None else 30.0
            self._wake_event.wait(timeout=max(0.5, timeout))

    def test_rule(self, rule_id: int) -> dict[str, Any]:
        rule = self.db.get_rule(rule_id)
        if not rule:
            raise KeyError("Rule not found")
        sample = {
            "id": None,
            "slot": rule.get("filter_slot") or 1,
            "number": "+10000000000",
            "text": "RMX3370 Dashboard test forwarding message / 短信转发测试成功",
            "sms_timestamp": "test",
        }
        ok, detail = self.dispatch_to_rule(rule, sample)
        self.db.add_forward_log(
            sms_id=None,
            rule_id=rule["id"],
            rule_name=rule["name"],
            channel=rule["channel"],
            status="ok" if ok else "error",
            detail=f"[TEST] {detail}",
        )
        return {"ok": ok, "detail": detail}
