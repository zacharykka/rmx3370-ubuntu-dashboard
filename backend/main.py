"""FastAPI entrypoint for RMX3370 Ubuntu 24.04 Dashboard."""

from __future__ import annotations

import asyncio
import json
import logging
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Request, Response, status
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .auth import (
    SESSION_COOKIE,
    LoginRateLimiter,
    authenticate_password,
    create_session_token,
    get_client_ip,
    require_auth,
    verify_request_auth,
)
from .config import DashboardConfig
from .db import DashboardDB
from .device_control import (
    control_desktop,
    read_sensors_snapshot,
    schedule_power_action,
    set_charge_behaviour,
    trigger_haptics_buzz,
    update_charge_limit_config,
)
from .esim_lpac import EsimManager
from .modem_manager import ModemController
from .sms_forwarder import SUPPORTED_CHANNELS, SmsForwarder
from .system_monitor import SystemMonitor

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("rmx3370.dashboard")

config = DashboardConfig()
db = DashboardDB(config.data_dir / "dashboard.db")
rate_limiter = LoginRateLimiter(max_attempts=5, window_seconds=300)
monitor = SystemMonitor(history_size=90)
forwarder = SmsForwarder(db)
modem = ModemController(
    db=db,
    on_new_sms=forwarder.forward_sms,
    node=int(config.get("qmi_node", 3)),
    poll_seconds=int(config.get("sms_poll_seconds", 5)),
)
esim = EsimManager(
    lpac_bin=str(config.get("lpac_bin", "/usr/local/bin/lpac")),
    node=int(config.get("qmi_node", 3)),
)


_shutdown_event = asyncio.Event()


@asynccontextmanager
async def lifespan(_app: FastAPI):
    _shutdown_event.clear()
    if config.initial_password_generated:
        logger.warning(
            "Initialized default admin password in %s (change it in Settings immediately!)",
            config.path,
        )
    modem.start()
    # Warm eSIM Slot 1 overview cache in background so first tab switch is instant
    asyncio.create_task(asyncio.to_thread(_warm_esim_cache))
    yield
    _shutdown_event.set()
    modem.stop()


def _warm_esim_cache() -> None:
    for slot in (1, 2):
        try:
            esim.overview(slot=slot, force_refresh=True)
        except Exception:
            pass


app = FastAPI(title="RMX3370 Ubuntu Dashboard", version="1.0.0", lifespan=lifespan)


def auth_guard(request: Request) -> None:
    require_auth(request, config)


# --- Pydantic Schemas ---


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
    iccid: str = Field(min_length=10, max_length=32)
    nickname: str = Field(default="", max_length=64)
    refresh: bool = True


class EsimProfileSwitchRequest(BaseModel):
    slot: int | None = Field(default=None, ge=1, le=2)
    nickname: str = Field(default="", max_length=64)
    iccid: str = Field(default="", max_length=32)
    refresh: bool = True
    force: bool = False


class EsimNotificationRequest(BaseModel):
    slot: int = Field(default=1, ge=1, le=2)
    seq_number: int | None = None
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


# --- Auth API ---


@app.post("/api/auth/login")
def api_login(body: LoginRequest, request: Request, response: Response) -> dict[str, Any]:
    client_ip = get_client_ip(request)
    allowed, retry_after = rate_limiter.check(client_ip)
    if not allowed:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"登录失败次数过多，请在 {retry_after} 秒后再试",
            headers={"Retry-After": str(retry_after)},
        )

    if not authenticate_password(config, body.password):
        remaining, lock_sec = rate_limiter.record_failure(client_ip)
        if remaining == 0:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail=f"密码错误次数过多，已锁定 {lock_sec} 秒",
                headers={"Retry-After": str(lock_sec)},
            )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=f"密码错误（剩余 {remaining} 次尝试机会）",
        )

    rate_limiter.reset(client_ip)
    token = create_session_token(config)
    response.set_cookie(
        key=SESSION_COOKIE,
        value=token,
        httponly=True,
        samesite="lax",
        max_age=7 * 24 * 3600,
    )
    return {"ok": True, "token": token}


@app.post("/api/auth/logout")
def api_logout(response: Response) -> dict[str, Any]:
    response.delete_cookie(SESSION_COOKIE)
    return {"ok": True}


@app.get("/api/auth/me")
def api_auth_me(request: Request) -> dict[str, Any]:
    return {"authenticated": verify_request_auth(config, request)}


@app.get("/api/auth/api-key", dependencies=[Depends(auth_guard)])
def api_get_api_key() -> dict[str, Any]:
    key = config.get_api_key()
    return {"enabled": bool(key), "api_key": key}


@app.post("/api/auth/api-key/generate", dependencies=[Depends(auth_guard)])
def api_generate_api_key() -> dict[str, Any]:
    key = config.generate_api_key()
    return {"ok": True, "enabled": True, "api_key": key}


@app.put("/api/auth/api-key", dependencies=[Depends(auth_guard)])
def api_set_api_key(body: ApiKeyUpdateRequest) -> dict[str, Any]:
    try:
        key = config.set_api_key(body.api_key)
        return {"ok": True, "enabled": bool(key), "api_key": key}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.delete("/api/auth/api-key", dependencies=[Depends(auth_guard)])
def api_delete_api_key() -> dict[str, Any]:
    config.set_api_key("")
    return {"ok": True, "enabled": False, "api_key": ""}


@app.post("/api/auth/password", dependencies=[Depends(auth_guard)])
def api_change_password(body: PasswordChangeRequest, response: Response) -> dict[str, Any]:
    if not authenticate_password(config, body.current_password):
        raise HTTPException(status_code=400, detail="当前密码不正确")
    config.set_password(body.new_password)
    token = create_session_token(config)
    response.set_cookie(
        key=SESSION_COOKIE,
        value=token,
        httponly=True,
        samesite="lax",
        max_age=7 * 24 * 3600,
    )
    return {"ok": True, "token": token}


# --- Telemetry & Live Stream ---


@app.get("/api/telemetry", dependencies=[Depends(auth_guard)])
def api_telemetry() -> dict[str, Any]:
    return monitor.snapshot()


@app.get("/api/stream", dependencies=[Depends(auth_guard)])
async def api_stream(request: Request) -> StreamingResponse:
    interval = max(1, int(config.get("telemetry_interval_seconds", 2)))

    async def event_gen():
        while not _shutdown_event.is_set() and not await request.is_disconnected():
            snap = await asyncio.to_thread(monitor.snapshot)
            yield f"data: {json.dumps(snap, ensure_ascii=False)}\n\n"
            try:
                await asyncio.wait_for(_shutdown_event.wait(), timeout=interval)
            except asyncio.TimeoutError:
                pass

    return StreamingResponse(
        event_gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


# --- SIM & 5G WWAN ---


@app.get("/api/sim/status", dependencies=[Depends(auth_guard)])
async def api_sim_status(refresh: bool = False) -> dict[str, Any]:
    return await asyncio.to_thread(modem.get_sim_and_cellular_status, refresh)


@app.post("/api/sim/switch-at-slot", dependencies=[Depends(auth_guard)])
async def api_sim_switch_at_slot(body: SimSlotRequest) -> dict[str, Any]:
    try:
        return await asyncio.to_thread(modem.switch_at_sim_slot, body.slot)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.put("/api/wwan/config", dependencies=[Depends(auth_guard)])
async def api_wwan_config(body: WwanConfigRequest) -> dict[str, Any]:
    try:
        return await asyncio.to_thread(
            modem.write_wwan_config, body.autostart, body.slot, body.apn, body.metric
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/wwan/action", dependencies=[Depends(auth_guard)])
async def api_wwan_action(body: WwanActionRequest) -> dict[str, Any]:
    try:
        return await asyncio.to_thread(modem.wwan_action, body.action)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


# --- eSIM (lpac over QMI QRTR) ---


@app.get("/api/esim/overview", dependencies=[Depends(auth_guard)])
async def api_esim_overview(slot: int = 1, refresh: bool = False) -> dict[str, Any]:
    try:
        return await asyncio.to_thread(esim.overview, slot, refresh)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/esim/chip", dependencies=[Depends(auth_guard)])
async def api_esim_chip(slot: int = 1) -> dict[str, Any]:
    try:
        return await asyncio.to_thread(esim.chip_info, slot)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/esim/profiles", dependencies=[Depends(auth_guard)])
async def api_esim_profiles(slot: int = 1) -> dict[str, Any]:
    try:
        profiles = await asyncio.to_thread(esim.list_profiles, slot)
        return {"slot": slot, "profiles": profiles}
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/esim/profiles/download", dependencies=[Depends(auth_guard)])
async def api_esim_download(body: EsimDownloadRequest) -> dict[str, Any]:
    try:
        return await asyncio.to_thread(
            esim.download_profile, body.activation_code, body.slot, body.confirmation_code
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/esim/profiles/switch", dependencies=[Depends(auth_guard)])
async def api_esim_switch(body: EsimProfileSwitchRequest) -> dict[str, Any]:
    """Shortcut endpoint to switch an eSIM profile by nickname (or ICCID), auto-detecting slot if omitted."""
    try:
        resolved_slot, profile = await asyncio.to_thread(
            esim.resolve_profile, body.slot, body.nickname, body.iccid
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    target_iccid = str(profile.get("iccid") or "").strip()
    already_enabled = profile.get("profileState") == "enabled"

    try:
        if not already_enabled or body.force:
            prev_iccid, prev_msisdn = await asyncio.to_thread(
                modem.get_slot_identity, resolved_slot
            )
            await asyncio.to_thread(esim.enable_profile, target_iccid, resolved_slot, body.refresh)
            modem.invalidate_status_cache()
            if body.refresh:
                await asyncio.to_thread(
                    modem.refresh_sim_slot_after_profile_change,
                    resolved_slot,
                    target_iccid,
                    "",
                    prev_iccid,
                    prev_msisdn,
                )
                esim.invalidate_cache(resolved_slot)

        sim_status = await asyncio.to_thread(
            modem.get_sim_and_cellular_status, not already_enabled or body.force
        )
        slot_info = next(
            (s for s in sim_status.get("slots", []) if s.get("slot") == resolved_slot), None
        )
        return {
            "ok": True,
            "already_enabled": already_enabled and not body.force,
            "slot": resolved_slot,
            "iccid": target_iccid,
            "nickname": profile.get("profileNickname") or "",
            "profile_name": profile.get("profileName") or "",
            "service_provider": profile.get("serviceProviderName") or "",
            "msisdn": (slot_info or {}).get("msisdn", ""),
            "network": (slot_info or {}).get("network"),
        }
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/esim/profiles/enable", dependencies=[Depends(auth_guard)])
async def api_esim_enable(body: EsimProfileActionRequest) -> dict[str, Any]:
    try:
        prev_iccid, prev_msisdn = await asyncio.to_thread(modem.get_slot_identity, body.slot)
        res = await asyncio.to_thread(esim.enable_profile, body.iccid, body.slot, body.refresh)
        modem.invalidate_status_cache()
        if body.refresh:
            await asyncio.to_thread(
                modem.refresh_sim_slot_after_profile_change,
                body.slot,
                body.iccid,
                "",
                prev_iccid,
                prev_msisdn,
            )
            esim.invalidate_cache(body.slot)
        return res
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/esim/profiles/disable", dependencies=[Depends(auth_guard)])
async def api_esim_disable(body: EsimProfileActionRequest) -> dict[str, Any]:
    try:
        prev_iccid, prev_msisdn = await asyncio.to_thread(modem.get_slot_identity, body.slot)
        res = await asyncio.to_thread(esim.disable_profile, body.iccid, body.slot, body.refresh)
        modem.invalidate_status_cache()
        if body.refresh:
            await asyncio.to_thread(
                modem.refresh_sim_slot_after_profile_change,
                body.slot,
                "",
                body.iccid,
                prev_iccid,
                prev_msisdn,
            )
            esim.invalidate_cache(body.slot)
        return res
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/esim/profiles/delete", dependencies=[Depends(auth_guard)])
async def api_esim_delete(body: EsimProfileActionRequest) -> dict[str, Any]:
    try:
        res = await asyncio.to_thread(esim.delete_profile, body.iccid, body.slot)
        modem.invalidate_status_cache()
        return res
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/esim/profiles/nickname", dependencies=[Depends(auth_guard)])
async def api_esim_nickname(body: EsimProfileActionRequest) -> dict[str, Any]:
    try:
        return await asyncio.to_thread(esim.set_nickname, body.iccid, body.nickname, body.slot)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/esim/notifications", dependencies=[Depends(auth_guard)])
async def api_esim_notifications(slot: int = 1) -> dict[str, Any]:
    try:
        items = await asyncio.to_thread(esim.list_notifications, slot)
        return {"slot": slot, "notifications": items}
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/esim/notifications/process", dependencies=[Depends(auth_guard)])
async def api_esim_notifications_process(body: EsimNotificationRequest) -> dict[str, Any]:
    try:
        return await asyncio.to_thread(
            esim.process_notifications, body.slot, body.seq_number, body.remove
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/esim/notifications/remove", dependencies=[Depends(auth_guard)])
async def api_esim_notifications_remove(body: EsimNotificationRequest) -> dict[str, Any]:
    if body.seq_number is None:
        raise HTTPException(status_code=400, detail="seq_number is required")
    try:
        return await asyncio.to_thread(esim.remove_notification, body.seq_number, body.slot)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


# --- SMS & Forwarding ---


@app.get("/api/sms", dependencies=[Depends(auth_guard)])
def api_list_sms(
    direction: str | None = None,
    slot: int | None = None,
    search: str = "",
    limit: int = 120,
) -> dict[str, Any]:
    return {"messages": db.list_sms(direction=direction, slot=slot, search=search, limit=limit)}


@app.post("/api/sms/sync", dependencies=[Depends(auth_guard)])
async def api_sync_sms() -> dict[str, Any]:
    added = await asyncio.to_thread(modem.sync_all_sms)
    return {"ok": True, "new_messages": added}


@app.post("/api/sms/send", dependencies=[Depends(auth_guard)])
async def api_send_sms(body: SmsSendRequest) -> dict[str, Any]:
    try:
        return await asyncio.to_thread(modem.send_sms, body.number, body.text, body.slot)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.delete("/api/sms/{sms_id}", dependencies=[Depends(auth_guard)])
async def api_delete_sms(sms_id: int) -> dict[str, Any]:
    deleted = await asyncio.to_thread(modem.delete_sms, sms_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="SMS not found")
    return {"ok": True}


@app.get("/api/forward/rules", dependencies=[Depends(auth_guard)])
def api_list_rules() -> dict[str, Any]:
    return {"rules": db.list_rules(), "channels": list(SUPPORTED_CHANNELS)}


@app.post("/api/forward/rules", dependencies=[Depends(auth_guard)])
def api_create_rule(body: ForwardRuleRequest) -> dict[str, Any]:
    if body.channel not in SUPPORTED_CHANNELS:
        raise HTTPException(status_code=400, detail=f"Unsupported channel: {body.channel}")
    rule = db.create_rule(
        name=body.name,
        channel=body.channel,
        config=body.config,
        enabled=body.enabled,
        filter_slot=body.filter_slot,
        filter_sender=body.filter_sender,
        filter_keyword=body.filter_keyword,
    )
    return {"rule": rule}


@app.put("/api/forward/rules/{rule_id}", dependencies=[Depends(auth_guard)])
def api_update_rule(rule_id: int, body: ForwardRuleRequest) -> dict[str, Any]:
    if body.channel not in SUPPORTED_CHANNELS:
        raise HTTPException(status_code=400, detail=f"Unsupported channel: {body.channel}")
    rule = db.update_rule(rule_id, body.model_dump())
    if not rule:
        raise HTTPException(status_code=404, detail="Rule not found")
    return {"rule": rule}


@app.delete("/api/forward/rules/{rule_id}", dependencies=[Depends(auth_guard)])
def api_delete_rule(rule_id: int) -> dict[str, Any]:
    if not db.delete_rule(rule_id):
        raise HTTPException(status_code=404, detail="Rule not found")
    return {"ok": True}


@app.post("/api/forward/rules/{rule_id}/test", dependencies=[Depends(auth_guard)])
async def api_test_rule(rule_id: int) -> dict[str, Any]:
    try:
        return await asyncio.to_thread(forwarder.test_rule, rule_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Rule not found") from exc


@app.get("/api/forward/logs", dependencies=[Depends(auth_guard)])
def api_forward_logs(limit: int = 80) -> dict[str, Any]:
    return {"logs": db.list_forward_logs(limit=limit)}


# --- Hardware & Power Controls ---


@app.post("/api/hardware/charge-behaviour", dependencies=[Depends(auth_guard)])
async def api_charge_behaviour(body: ChargeBehaviourRequest) -> dict[str, Any]:
    try:
        return await asyncio.to_thread(set_charge_behaviour, body.mode)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.put("/api/hardware/charge-limit", dependencies=[Depends(auth_guard)])
async def api_charge_limit(body: ChargeLimitRequest) -> dict[str, Any]:
    try:
        return await asyncio.to_thread(
            update_charge_limit_config,
            body.enabled,
            body.low_pct,
            body.high_pct,
            body.drain_above_pct,
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/hardware/desktop", dependencies=[Depends(auth_guard)])
async def api_desktop_action(body: DesktopActionRequest) -> dict[str, Any]:
    try:
        return await asyncio.to_thread(control_desktop, body.action)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/hardware/haptics-test", dependencies=[Depends(auth_guard)])
async def api_haptics_test(body: HapticsRequest) -> dict[str, Any]:
    try:
        return await asyncio.to_thread(trigger_haptics_buzz, body.duration_ms, body.strength)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/hardware/sensors", dependencies=[Depends(auth_guard)])
async def api_sensors_snapshot() -> dict[str, Any]:
    return await asyncio.to_thread(read_sensors_snapshot)


@app.post("/api/hardware/power", dependencies=[Depends(auth_guard)])
def api_power_action(body: PowerActionRequest) -> dict[str, Any]:
    return schedule_power_action(body.action)


# --- Frontend Static Hosting (Vite dist/) ---

FRONTEND_DIST = Path(__file__).resolve().parent.parent / "frontend" / "dist"
if (FRONTEND_DIST / "assets").is_dir():
    app.mount("/assets", StaticFiles(directory=str(FRONTEND_DIST / "assets")), name="assets")


@app.get("/{full_path:path}")
def serve_spa(full_path: str) -> Response:
    if full_path.startswith("api/"):
        raise HTTPException(status_code=404, detail="API endpoint not found")
    candidate = FRONTEND_DIST / full_path
    if full_path and candidate.is_file():
        return FileResponse(str(candidate))
    index_html = FRONTEND_DIST / "index.html"
    if index_html.is_file():
        return FileResponse(str(index_html))
    return Response(
        content="Frontend not built yet. Run `cd frontend && npm install && npm run build`.",
        media_type="text/plain",
        status_code=503,
    )
