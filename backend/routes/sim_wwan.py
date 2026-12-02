"""Dual-SIM status and 5G WWAN (bitra-wwan) routes."""

from __future__ import annotations

import asyncio
from typing import Any, Callable

from fastapi import APIRouter, Depends, HTTPException, Request

from ..modem_manager import ModemController
from ..schemas import SimSlotRequest, WwanActionRequest, WwanConfigRequest


def build_sim_wwan_router(
    modem: ModemController,
    auth_guard: Callable[[Request], None],
) -> APIRouter:
    router = APIRouter(dependencies=[Depends(auth_guard)])

    @router.get("/api/sim/status")
    async def api_sim_status(refresh: bool = False) -> dict[str, Any]:
        return await asyncio.to_thread(modem.get_sim_and_cellular_status, refresh)

    @router.post("/api/sim/switch-at-slot")
    async def api_sim_switch_at_slot(body: SimSlotRequest) -> dict[str, Any]:
        try:
            return await asyncio.to_thread(modem.switch_at_sim_slot, body.slot)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.put("/api/wwan/config")
    async def api_wwan_config(body: WwanConfigRequest) -> dict[str, Any]:
        try:
            return await asyncio.to_thread(
                modem.write_wwan_config, body.autostart, body.slot, body.apn, body.metric
            )
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.post("/api/wwan/action")
    async def api_wwan_action(body: WwanActionRequest) -> dict[str, Any]:
        try:
            return await asyncio.to_thread(modem.wwan_action, body.action)
        except Exception as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc

    return router
