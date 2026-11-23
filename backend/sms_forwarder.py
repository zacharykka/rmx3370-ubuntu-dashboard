"""Multi-channel SMS forwarding engine (Webhook, Telegram, Bark, Feishu, DingTalk, WeCom, SMTP)."""

from __future__ import annotations

import logging
import smtplib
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


class SmsForwarder:
    def __init__(self, db: DashboardDB) -> None:
        self.db = db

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
                api_base = str(cfg.get("api_base", "https://api.telegram.org")).rstrip("/")
                if not token or not chat_id:
                    return False, "Missing Telegram bot_token or chat_id"
                resp = requests.post(
                    f"{api_base}/bot{token}/sendMessage",
                    json={"chat_id": chat_id, "text": f"{title}\n\n{body}"},
                    timeout=timeout,
                )
                resp.raise_for_status()
                return True, f"HTTP {resp.status_code}"

            if channel == "bark":
                server = str(cfg.get("server_url", "https://api.day.app")).rstrip("/")
                device_key = str(cfg.get("device_key", "")).strip()
                if not device_key:
                    return False, "Missing Bark device_key"
                payload = {
                    "title": title,
                    "body": sms.get("text", ""),
                    "group": cfg.get("group", "RMX3370-SMS"),
                }
                resp = requests.post(f"{server}/{urllib.parse.quote(device_key)}", json=payload, timeout=timeout)
                resp.raise_for_status()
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
                return True, f"HTTP {resp.status_code}"

            if channel == "smtp":
                host = str(cfg.get("host", "")).strip()
                port = int(cfg.get("port", 465))
                username = str(cfg.get("username", "")).strip()
                password = str(cfg.get("password", "")).strip()
                to_addr = str(cfg.get("to", "")).strip()
                use_ssl = bool(cfg.get("use_ssl", True))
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

    def forward_sms(self, sms: dict[str, Any]) -> None:
        rules = self.db.list_rules()
        matched_any = False
        for rule in rules:
            if not self.matches_rule(rule, sms):
                continue
            matched_any = True
            ok, detail = self.dispatch_to_rule(rule, sms)
            self.db.add_forward_log(
                sms_id=sms.get("id"),
                rule_id=rule.get("id"),
                rule_name=rule.get("name", ""),
                channel=rule.get("channel", ""),
                status="ok" if ok else "error",
                detail=detail,
            )
            if not ok:
                logger.warning("Forward rule '%s' failed: %s", rule.get("name"), detail)
        if sms.get("id") is not None:
            self.db.mark_sms_forwarded(int(sms["id"]))
        if not matched_any:
            logger.debug("No enabled forward rule matched SMS id=%s", sms.get("id"))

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
