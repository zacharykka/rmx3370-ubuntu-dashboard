"""eSIM (lpac over QMI QRTR) management routes."""

from __future__ import annotations

import asyncio
from typing import Any, Callable

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from ..esim_lpac import EsimManager
from ..modem_manager import ModemController
from ..schemas import (
    EsimDownloadRequest,
    EsimNotificationRequest,
    EsimProfileActionRequest,
    EsimProfileSwitchRequest,
)


def build_esim_router(
    esim: EsimManager,
    modem: ModemController,
    auth_guard: Callable[[Request], None],
) -> APIRouter:
    router = APIRouter(dependencies=[Depends(auth_guard)])

    @router.get("/api/esim/overview")
    async def api_esim_overview(
        slot: int = Query(default=1, ge=1, le=2), refresh: bool = False
    ) -> dict[str, Any]:
        try:
            return await asyncio.to_thread(esim.overview, slot, refresh)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.get("/api/esim/chip")
    async def api_esim_chip(slot: int = Query(default=1, ge=1, le=2)) -> dict[str, Any]:
        try:
            return await asyncio.to_thread(esim.chip_info, slot)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.get("/api/esim/profiles")
    async def api_esim_profiles(slot: int = Query(default=1, ge=1, le=2)) -> dict[str, Any]:
        try:
            profiles = await asyncio.to_thread(esim.list_profiles, slot)
            return {"slot": slot, "profiles": profiles}
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.post("/api/esim/profiles/download")
    async def api_esim_download(body: EsimDownloadRequest) -> dict[str, Any]:
        try:
            return await asyncio.to_thread(
                esim.download_profile, body.activation_code, body.slot, body.confirmation_code
            )
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.post("/api/esim/profiles/switch")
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
                with modem.suppress_uim_monitor():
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

    @router.post("/api/esim/profiles/enable")
    async def api_esim_enable(body: EsimProfileActionRequest) -> dict[str, Any]:
        try:
            with modem.suppress_uim_monitor():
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

    @router.post("/api/esim/profiles/disable")
    async def api_esim_disable(body: EsimProfileActionRequest) -> dict[str, Any]:
        try:
            with modem.suppress_uim_monitor():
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

    @router.post("/api/esim/profiles/delete")
    async def api_esim_delete(body: EsimProfileActionRequest) -> dict[str, Any]:
        try:
            res = await asyncio.to_thread(esim.delete_profile, body.iccid, body.slot)
            modem.invalidate_status_cache()
            return res
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.post("/api/esim/profiles/nickname")
    async def api_esim_nickname(body: EsimProfileActionRequest) -> dict[str, Any]:
        try:
            return await asyncio.to_thread(esim.set_nickname, body.iccid, body.nickname, body.slot)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.get("/api/esim/notifications")
    async def api_esim_notifications(slot: int = Query(default=1, ge=1, le=2)) -> dict[str, Any]:
        try:
            items = await asyncio.to_thread(esim.list_notifications, slot)
            return {"slot": slot, "notifications": items}
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.post("/api/esim/notifications/process")
    async def api_esim_notifications_process(body: EsimNotificationRequest) -> dict[str, Any]:
        try:
            return await asyncio.to_thread(
                esim.process_notifications, body.slot, body.seq_number, body.remove
            )
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.post("/api/esim/notifications/remove")
    async def api_esim_notifications_remove(body: EsimNotificationRequest) -> dict[str, Any]:
        if body.seq_number is None:
            raise HTTPException(status_code=400, detail="seq_number is required")
        try:
            return await asyncio.to_thread(esim.remove_notification, body.seq_number, body.slot)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    return router
