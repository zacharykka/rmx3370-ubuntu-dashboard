"""FastAPI entrypoint for RMX3370 Ubuntu 24.04 Dashboard."""

from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from .auth import LoginRateLimiter, require_auth
from .config import DashboardConfig
from .db import DashboardDB
from .esim_lpac import EsimManager
from .modem_manager import ModemController
from .routes.auth import build_auth_router
from .routes.esim import build_esim_router
from .routes.hardware import build_hardware_router
from .routes.sim_wwan import build_sim_wwan_router
from .routes.sms import build_sms_router
from .sms_forwarder import SmsForwarder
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
    on_new_sms=forwarder.enqueue_sms,
    node=int(config.get("qmi_node", 3)),
    poll_seconds=int(config.get("sms_poll_seconds", 5)),
)
esim = EsimManager(
    lpac_bin=str(config.get("lpac_bin", "/usr/local/bin/lpac")),
    node=int(config.get("qmi_node", 3)),
)

_shutdown_event = asyncio.Event()


def _warm_esim_cache() -> None:
    for slot in (1, 2):
        try:
            esim.overview(slot=slot, force_refresh=True)
        except Exception:
            pass


@asynccontextmanager
async def lifespan(_app: FastAPI):
    _shutdown_event.clear()
    if config.initial_password_generated:
        logger.warning(
            "Initialized default admin password in %s (change it in Settings immediately!)",
            config.path,
        )
    forwarder.start()
    modem.start()
    # Warm eSIM Slot 1/2 overview cache in background so first tab switch is instant
    asyncio.create_task(asyncio.to_thread(_warm_esim_cache))
    yield
    _shutdown_event.set()
    modem.stop()
    forwarder.stop()


def auth_guard(request: Request) -> None:
    require_auth(request, config)


app = FastAPI(title="RMX3370 Ubuntu Dashboard", version="1.0.0", lifespan=lifespan)

app.include_router(build_auth_router(config=config, rate_limiter=rate_limiter, auth_guard=auth_guard))
app.include_router(build_sim_wwan_router(modem=modem, auth_guard=auth_guard))
app.include_router(build_esim_router(esim=esim, modem=modem, auth_guard=auth_guard))
app.include_router(build_sms_router(db=db, modem=modem, forwarder=forwarder, auth_guard=auth_guard))
app.include_router(
    build_hardware_router(
        config=config,
        monitor=monitor,
        shutdown_event=_shutdown_event,
        auth_guard=auth_guard,
    )
)

# --- Frontend Static Hosting (Vite dist/) ---

FRONTEND_DIST = (Path(__file__).resolve().parent.parent / "frontend" / "dist").resolve()
if (FRONTEND_DIST / "assets").is_dir():
    app.mount("/assets", StaticFiles(directory=str(FRONTEND_DIST / "assets")), name="assets")


@app.get("/{full_path:path}")
def serve_spa(full_path: str) -> Response:
    if full_path == "api" or full_path.startswith("api/"):
        raise HTTPException(status_code=404, detail="API endpoint not found")
    if full_path:
        try:
            candidate = (FRONTEND_DIST / full_path).resolve()
        except (ValueError, OSError) as exc:
            raise HTTPException(status_code=404, detail="Not found") from exc
        if not candidate.is_relative_to(FRONTEND_DIST):
            raise HTTPException(status_code=404, detail="Not found")
        if candidate.is_file():
            return FileResponse(str(candidate))
    index_html = FRONTEND_DIST / "index.html"
    if index_html.is_file():
        return FileResponse(str(index_html))
    return Response(
        content="Frontend not built yet. Run `cd frontend && npm install && npm run build`.",
        media_type="text/plain",
        status_code=503,
    )
