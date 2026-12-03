from __future__ import annotations

import logging
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from xgpt_os import __version__
from xgpt_os.api.routes import router
from xgpt_os.config import Settings
from xgpt_os.core.memory import MemoryManager
from xgpt_os.core.missions import MissionManager
from xgpt_os.core.policy import ApprovalManager, ExecutionGateway, PolicyEngine
from xgpt_os.database import Database
from xgpt_os.device.registry import CapabilityRegistry
from xgpt_os.providers.router import ModelRouter
from xgpt_os.security import (
    BrowserSecurityMiddleware,
    InMemoryRateLimitMiddleware,
    PairingService,
    RequestSizeLimitMiddleware,
    SecurityHeadersMiddleware,
)

logger = logging.getLogger("xgpt")
PROJECT_ROOT = Path(__file__).resolve().parent.parent
FRONTEND_DIST = PROJECT_ROOT / "frontend" / "dist"


def create_app(
    settings: Settings | None = None,
    *,
    pairing_code: str | None = None,
    database: Database | None = None,
) -> FastAPI:
    settings = settings or Settings.from_env()
    database = database or Database(settings.database_path)
    memory = MemoryManager(database)
    model_router = ModelRouter(settings)
    policy_engine = PolicyEngine()
    approval_manager = ApprovalManager(database)
    execution_gateway = ExecutionGateway(database, policy_engine, approval_manager)
    if settings.enable_termux_actions:
        from xgpt_os.device.actions import register_termux_actions

        register_termux_actions(execution_gateway)
    pairing = PairingService(
        database,
        settings,
        pairing_code,
        pairing_code_path=settings.data_dir / "pairing-code.json",
    )
    mission_manager = MissionManager(database, model_router, memory, settings)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        interrupted = database.interrupt_running_missions()
        if interrupted:
            logger.warning("Marked %s interrupted mission(s) after runtime restart", interrupted)
        app.state.started_at = time.monotonic()
        if settings.environment != "test":
            logger.info(
                "A one-time pairing code is stored in the private state directory; "
                "run `xgpt pairing-code` in a local terminal to view it."
            )
        try:
            yield
        finally:
            await mission_manager.shutdown()

    app = FastAPI(
        title="XGPT OS Local API",
        version=__version__,
        docs_url="/api/docs" if settings.is_development else None,
        redoc_url=None,
        openapi_url="/api/openapi.json" if settings.is_development else None,
        lifespan=lifespan,
    )
    app.state.settings = settings
    app.state.database = database
    app.state.pairing = pairing
    app.state.memory_manager = memory
    app.state.model_router = model_router
    app.state.policy_engine = policy_engine
    app.state.approval_manager = approval_manager
    app.state.execution_gateway = execution_gateway
    app.state.mission_manager = mission_manager
    app.state.capability_registry = CapabilityRegistry(database)
    app.state.started_at = time.monotonic()

    app.add_middleware(RequestSizeLimitMiddleware, max_bytes=settings.max_request_bytes)
    app.add_middleware(
        InMemoryRateLimitMiddleware, requests_per_minute=settings.rate_limit_per_minute
    )
    app.add_middleware(BrowserSecurityMiddleware, settings=settings)
    app.add_middleware(SecurityHeadersMiddleware, settings=settings)
    app.include_router(router)

    @app.get("/healthz", include_in_schema=False)
    def healthz() -> JSONResponse:
        healthy = database.health()
        return JSONResponse(
            {"status": "ok" if healthy else "degraded", "service": "xgpt-os"},
            status_code=200 if healthy else 503,
        )

    if FRONTEND_DIST.exists():
        assets_dir = FRONTEND_DIST / "assets"
        if assets_dir.exists():
            app.mount("/assets", StaticFiles(directory=assets_dir), name="assets")

        @app.get("/{path:path}", include_in_schema=False)
        def frontend_fallback(path: str) -> FileResponse:
            requested = FRONTEND_DIST / path
            if path and requested.is_file() and FRONTEND_DIST in requested.resolve().parents:
                return FileResponse(requested)
            index = FRONTEND_DIST / "index.html"
            if index.exists():
                return FileResponse(index)
            return FileResponse(FRONTEND_DIST / "index.html", status_code=503)

    return app


app = create_app()
