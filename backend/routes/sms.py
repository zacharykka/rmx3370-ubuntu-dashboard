"""Dual-SIM SMS and multi-channel forwarding routes."""

from __future__ import annotations

import asyncio
from typing import Any, Callable

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from ..db import DashboardDB
from ..modem_manager import ModemController
from ..schemas import ForwardRuleRequest, SmsSendRequest
from ..sms_forwarder import SUPPORTED_CHANNELS, SmsForwarder


def build_sms_router(
    db: DashboardDB,
    modem: ModemController,
    forwarder: SmsForwarder,
    auth_guard: Callable[[Request], None],
) -> APIRouter:
    router = APIRouter(dependencies=[Depends(auth_guard)])

    @router.get("/api/sms")
    def api_list_sms(
        direction: str | None = None,
        slot: int | None = None,
        search: str = "",
        limit: int = Query(default=120, ge=1, le=500),
    ) -> dict[str, Any]:
        return {"messages": db.list_sms(direction=direction, slot=slot, search=search, limit=limit)}

    @router.post("/api/sms/sync")
    async def api_sync_sms() -> dict[str, Any]:
        added = await asyncio.to_thread(modem.sync_all_sms)
        return {"ok": True, "new_messages": added}

    @router.post("/api/sms/send")
    async def api_send_sms(body: SmsSendRequest) -> dict[str, Any]:
        try:
            return await asyncio.to_thread(modem.send_sms, body.number, body.text, body.slot)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.delete("/api/sms/{sms_id}")
    async def api_delete_sms(sms_id: int) -> dict[str, Any]:
        deleted = await asyncio.to_thread(modem.delete_sms, sms_id)
        if not deleted:
            raise HTTPException(status_code=404, detail="SMS not found")
        return {"ok": True}

    @router.get("/api/forward/rules")
    def api_list_rules() -> dict[str, Any]:
        return {"rules": db.list_rules(), "channels": list(SUPPORTED_CHANNELS)}

    @router.post("/api/forward/rules")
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

    @router.put("/api/forward/rules/{rule_id}")
    def api_update_rule(rule_id: int, body: ForwardRuleRequest) -> dict[str, Any]:
        if body.channel not in SUPPORTED_CHANNELS:
            raise HTTPException(status_code=400, detail=f"Unsupported channel: {body.channel}")
        rule = db.update_rule(rule_id, body.model_dump())
        if not rule:
            raise HTTPException(status_code=404, detail="Rule not found")
        return {"rule": rule}

    @router.delete("/api/forward/rules/{rule_id}")
    def api_delete_rule(rule_id: int) -> dict[str, Any]:
        if not db.delete_rule(rule_id):
            raise HTTPException(status_code=404, detail="Rule not found")
        return {"ok": True}

    @router.post("/api/forward/rules/{rule_id}/test")
    async def api_test_rule(rule_id: int) -> dict[str, Any]:
        try:
            return await asyncio.to_thread(forwarder.test_rule, rule_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="Rule not found") from exc

    @router.get("/api/forward/logs")
    def api_forward_logs(limit: int = Query(default=80, ge=1, le=500)) -> dict[str, Any]:
        return {"logs": db.list_forward_logs(limit=limit)}

    return router
