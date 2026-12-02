"""Telemetry, SSE stream, and RMX3370 hardware/power control routes."""

from __future__ import annotations

import asyncio
import json
from typing import Any, Callable

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse

from ..config import DashboardConfig
from ..device_control import (
    control_desktop,
    read_sensors_snapshot,
    schedule_power_action,
    set_charge_behaviour,
    trigger_haptics_buzz,
    update_charge_limit_config,
)
from ..schemas import (
    ChargeBehaviourRequest,
    ChargeLimitRequest,
    DesktopActionRequest,
    HapticsRequest,
    PowerActionRequest,
)
from ..system_monitor import SystemMonitor


def build_hardware_router(
    config: DashboardConfig,
    monitor: SystemMonitor,
    shutdown_event: asyncio.Event,
    auth_guard: Callable[[Request], None],
) -> APIRouter:
    router = APIRouter(dependencies=[Depends(auth_guard)])

    @router.get("/api/telemetry")
    def api_telemetry() -> dict[str, Any]:
        return monitor.snapshot()

    @router.get("/api/stream")
    async def api_stream(request: Request) -> StreamingResponse:
        interval = max(1, int(config.get("telemetry_interval_seconds", 2)))

        async def event_gen():
            while not shutdown_event.is_set() and not await request.is_disconnected():
                snap = await asyncio.to_thread(monitor.snapshot)
                yield f"data: {json.dumps(snap, ensure_ascii=False)}\n\n"
                try:
                    await asyncio.wait_for(shutdown_event.wait(), timeout=interval)
                except asyncio.TimeoutError:
                    pass

        return StreamingResponse(
            event_gen(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @router.post("/api/hardware/charge-behaviour")
    async def api_charge_behaviour(body: ChargeBehaviourRequest) -> dict[str, Any]:
        try:
            return await asyncio.to_thread(set_charge_behaviour, body.mode)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.put("/api/hardware/charge-limit")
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

    @router.post("/api/hardware/desktop")
    async def api_desktop_action(body: DesktopActionRequest) -> dict[str, Any]:
        try:
            return await asyncio.to_thread(control_desktop, body.action)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.post("/api/hardware/haptics-test")
    async def api_haptics_test(body: HapticsRequest) -> dict[str, Any]:
        try:
            return await asyncio.to_thread(trigger_haptics_buzz, body.duration_ms, body.strength)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.get("/api/hardware/sensors")
    async def api_sensors_snapshot() -> dict[str, Any]:
        return await asyncio.to_thread(read_sensors_snapshot)

    @router.post("/api/hardware/power")
    def api_power_action(body: PowerActionRequest) -> dict[str, Any]:
        return schedule_power_action(body.action)

    return router
