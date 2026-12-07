"""Pydantic request schemas for RMX3370 Ubuntu Dashboard APIs."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class LoginRequest(BaseModel):
    password: str = Field(min_length=1, max_length=256)


class PasswordChangeRequest(BaseModel):
    current_password: str = Field(min_length=1)
    new_password: str = Field(min_length=6, max_length=256)


class ApiKeyUpdateRequest(BaseModel):
    api_key: str = Field(default="", max_length=128)


class SmsSendRequest(BaseModel):
    number: str = Field(min_length=1, max_length=40)
    text: str = Field(min_length=1, max_length=1000)
    slot: int = Field(default=1, ge=1, le=2)


class SimSlotRequest(BaseModel):
    slot: int = Field(ge=1, le=2)


class WwanConfigRequest(BaseModel):
    autostart: bool = False
    slot: int = Field(default=1, ge=1, le=2)
    apn: str = Field(default="", max_length=64)
    metric: int = Field(default=700, ge=10, le=10000)


class WwanActionRequest(BaseModel):
    action: str = Field(pattern="^(up|down|status)$")


class EsimDownloadRequest(BaseModel):
    slot: int = Field(default=1, ge=1, le=2)
    activation_code: str = Field(min_length=5, max_length=512)
    confirmation_code: str = Field(default="", max_length=64)


class EsimProfileActionRequest(BaseModel):
    slot: int = Field(default=1, ge=1, le=2)
    iccid: str = Field(min_length=10, max_length=22, pattern="^[0-9A-Fa-f]{10,22}$")
    nickname: str = Field(default="", max_length=64)
    refresh: bool = True


class EsimProfileSwitchRequest(BaseModel):
    slot: int | None = Field(default=None, ge=1, le=2)
    nickname: str = Field(default="", max_length=64)
    iccid: str = Field(default="", max_length=22, pattern="^$|^[0-9A-Fa-f]{10,22}$")
    refresh: bool = True
    force: bool = False


class EsimNotificationRequest(BaseModel):
    slot: int = Field(default=1, ge=1, le=2)
    seq_number: int | None = Field(default=None, ge=0)
    remove: bool = True


class ForwardRuleRequest(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    enabled: bool = True
    channel: str
    config: dict[str, Any] = Field(default_factory=dict)
    filter_slot: int = Field(default=0, ge=0, le=2)
    filter_sender: str = Field(default="", max_length=80)
    filter_keyword: str = Field(default="", max_length=200)


class ChargeBehaviourRequest(BaseModel):
    mode: str = Field(pattern="^(auto|inhibit-charge|force-discharge)$")


class ChargeLimitRequest(BaseModel):
    enabled: bool = True
    low_pct: int = Field(ge=25, le=85)
    high_pct: int = Field(ge=30, le=95)
    drain_above_pct: int = Field(ge=35, le=100)


class DesktopActionRequest(BaseModel):
    action: str = Field(pattern="^(start|stop|status)$")


class HapticsRequest(BaseModel):
    duration_ms: int = Field(default=180, ge=40, le=1000)
    strength: int = Field(default=50000, ge=8000, le=65535)


class PowerActionRequest(BaseModel):
    action: str = Field(pattern="^(reboot|bootloader|poweroff)$")
